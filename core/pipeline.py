"""Collection pipeline: collect -> dedupe -> filter -> tag -> validate -> store.

Runs outside the HTTP request path (background thread or CLI). Each run writes
a report to data/reports, the runs table, and data/logs/collector.log.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from . import collector_prefs, db, topic_keywords
from .candidates import pool_summary
from .config import (
    app_settings,
    cache_dir,
    deep_merge,
    load_filters,
    load_plugins,
    load_sources,
    reports_dir,
)
from .models import Item, SOURCES, now_iso, today_str, to_iso_date
from .registry import Registry, get_registry
from .summarize import enrich_item

logger = logging.getLogger("redharvest.pipeline")

_state_lock = threading.Lock()
_state: dict[str, Any] = {
    "running": False,
    "cancel_requested": False,
    "started_at": None,
    "finished_at": None,
    "last_error": None,
    "trigger": None,
    "last_run_id": None,
    "last_status": None,
}
_cancel_event = threading.Event()


class RunCancelled(Exception):
    """Raised internally when the user stops a running sweep."""


def _check_cancel() -> None:
    if _cancel_event.is_set():
        raise RunCancelled()

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def get_state() -> dict:
    with _state_lock:
        return dict(_state)


def is_running() -> bool:
    with _state_lock:
        return bool(_state["running"])


def cancel_refresh() -> bool:
    """Ask the active sweep to stop. Returns True if a run was signalled."""
    with _state_lock:
        if not _state["running"]:
            return False
        _state["cancel_requested"] = True
    _cancel_event.set()
    return True


# ---------------------------------------------------------------------------
# Plugin config helpers
# ---------------------------------------------------------------------------
def plugin_settings(plugins_cfg: dict, type_dir: str, name: str, manifest: dict) -> tuple[bool, dict]:
    registry_cfg = plugins_cfg.get("plugins", {}) or {}
    entry = registry_cfg.get(f"{type_dir}/{name}")
    if entry is None:
        entry = registry_cfg.get(name) or {}
    enabled = entry.get("enabled", manifest.get("enabled", True))
    override = entry.get("config") or {}
    return bool(enabled), override


def enabled_collectors(reg: Registry, sources: dict, plugins_cfg: dict) -> list[dict]:
    out = []
    user_overrides = collector_prefs.load()
    for name, entry in reg.all("collectors").items():
        manifest = entry["manifest"]
        enabled, override = plugin_settings(plugins_cfg, "collectors", name, manifest)
        if name in user_overrides:
            enabled = bool(user_overrides[name])
        section = manifest.get("config_section") or name
        base = sources.get(section, {}) or {}
        out.append({
            "name": name,
            "plugin": entry["plugin"],
            "manifest": manifest,
            "enabled": enabled,
            "config": deep_merge(base, override),
            "source": manifest.get("source") or getattr(entry["plugin"], "source", "") or "",
            "label": manifest.get("label") or name,
        })
    return out


def enabled_filters(reg: Registry, filters_cfg: dict, plugins_cfg: dict) -> list[dict]:
    out = []
    for name, entry in reg.all("filters").items():
        manifest = entry["manifest"]
        enabled, override = plugin_settings(plugins_cfg, "filters", name, manifest)
        section = manifest.get("config_section") or name
        base = filters_cfg.get(section, {}) or {}
        out.append({
            "name": name,
            "plugin": entry["plugin"],
            "manifest": manifest,
            "enabled": enabled,
            "config": deep_merge(base, override),
            "order": int(manifest.get("order", 100)),
        })
    out.sort(key=lambda e: (e["order"], e["name"]))
    return out


# ---------------------------------------------------------------------------
# Dedupe
# ---------------------------------------------------------------------------
def _merge_item(a: Item, b: Item) -> None:
    a.sources = list(dict.fromkeys(list(a.sources or [a.source]) + list(b.sources or [b.source])))
    a.origins = list(dict.fromkeys(list(a.origins or []) + list(b.origins or [])))
    a.topic_tags = list(dict.fromkeys(list(a.topic_tags or []) + list(b.topic_tags or [])))
    a.matched_keywords = list(dict.fromkeys(list(a.matched_keywords or []) + list(b.matched_keywords or [])))
    if len(b.description or "") > len(a.description or ""):
        a.description = b.description
    if b.has_code_link:
        a.has_code_link = True
    if b.priority_score > a.priority_score:
        a.priority_score = b.priority_score
        a.score_breakdown = b.score_breakdown
    if not a.summary and b.summary:
        a.summary = b.summary
    if b.stars is not None and (a.stars is None or b.stars > a.stars):
        a.stars = b.stars
        a.language = b.language or a.language
    if not a.language and b.language:
        a.language = b.language
    if b.published and (not a.published or b.published < a.published):
        a.published = b.published
    if b.last_updated and (not a.last_updated or b.last_updated > a.last_updated):
        a.last_updated = b.last_updated
    if b.read_time and not a.read_time:
        a.read_time = b.read_time
    if not a.author and b.author:
        a.author = b.author
    for k, v in (b.extra or {}).items():
        if k not in a.extra or a.extra[k] in (None, "", [], {}):
            a.extra[k] = v
    for k in ("topics", "feed_tags"):
        if isinstance(b.extra.get(k), list) and isinstance(a.extra.get(k), list):
            a.extra[k] = list(dict.fromkeys(a.extra[k] + b.extra[k]))


def dedupe_items(items: list[Item]) -> tuple[list[Item], int]:
    """Dedupe by normalized URL. Merges sources/keywords/topics into one entry."""
    by_url: dict[str, Item] = {}
    order: list[str] = []
    duplicates = 0
    for it in items:
        key = it.url_norm
        if not key:
            duplicates += 1
            continue
        existing = by_url.get(key)
        if existing is None:
            by_url[key] = it
            order.append(key)
        else:
            duplicates += 1
            _merge_item(existing, it)
    return [by_url[k] for k in order], duplicates


# ---------------------------------------------------------------------------
# URL validation
# ---------------------------------------------------------------------------
def validate_urls(items: list[Item], cfg: dict, cancel_event: threading.Event | None = None) -> tuple[list[Item], list[Item]]:
    """HEAD (5s) -> HTTP 200 required; optionally retry once with GET.
    Returns (passed, failed). Raises RunCancelled if cancel_event is set."""
    if not cfg.get("enabled", True) or not items:
        return list(items), []
    timeout = float(cfg.get("timeout_seconds", 5))
    workers = int(cfg.get("workers", 12))
    fallback_get = bool(cfg.get("fallback_get", True))
    accepted = set(int(x) for x in (cfg.get("accepted_status") or [200]))
    retry_statuses = {400, 403, 405, 406, 409, 429, 501, 503}

    def check(client: httpx.Client, url: str) -> tuple[bool, str]:
        try:
            r = client.head(url)
            if r.status_code in accepted:
                return True, str(r.status_code)
            status = r.status_code
            if fallback_get and status in retry_statuses:
                try:
                    with client.stream("GET", url) as g:
                        if g.status_code in accepted:
                            return True, f"{g.status_code} (GET)"
                        return False, str(g.status_code)
                except httpx.TimeoutException:
                    return False, "timeout(GET)"
                except Exception as exc:
                    return False, type(exc).__name__
            return False, str(status)
        except httpx.TimeoutException:
            return False, "timeout"
        except httpx.HTTPError as exc:
            return False, type(exc).__name__
        except Exception as exc:
            return False, type(exc).__name__

    limits = httpx.Limits(max_connections=max(16, workers * 2), max_keepalive_connections=workers)
    timeout_cfg = httpx.Timeout(timeout, connect=timeout)
    passed: list[Item] = []
    failed: list[Item] = []
    with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=timeout_cfg, limits=limits, max_redirects=5) as client:
        pool = ThreadPoolExecutor(max_workers=workers)
        futures = {pool.submit(check, client, it.url): it for it in items}
        results: dict[int, tuple[bool, str]] = {}
        pending = set(futures)
        try:
            while pending:
                done, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                for fut in done:
                    it = futures[fut]
                    try:
                        results[id(it)] = fut.result()
                    except Exception as exc:
                        results[id(it)] = (False, type(exc).__name__)
                if cancel_event is not None and cancel_event.is_set():
                    for fut in pending:
                        fut.cancel()
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise RunCancelled()
            pool.shutdown(wait=True)
        except RunCancelled:
            raise
        except Exception:
            for fut in pending:
                fut.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    for it in items:
        ok, detail = results.get(id(it), (False, "unknown"))
        if ok:
            passed.append(it)
        else:
            it.mark_excluded(f"url_unreachable:{detail}", "url_validation")
            failed.append(it)
    return passed, failed


# ---------------------------------------------------------------------------
# Collector execution
# ---------------------------------------------------------------------------
def _run_one_collector(spec: dict, since: date) -> dict:
    name = spec["name"]
    plugin = spec["plugin"]
    cfg = spec["config"]
    source_type = spec["source"]
    label = spec["label"]
    started = time.monotonic()
    try:
        try:
            plugin.last_errors = []
        except Exception:
            pass
        items = plugin.fetch(cfg, since) or []
        items = [it for it in items if isinstance(it, Item)]
        for it in items:
            if not it.published and it.last_updated:
                it.published = it.last_updated
            if it.published:
                iso = to_iso_date(it.published)
                it.published = iso or ""
            if not it.sources:
                it.sources = [it.source]
        warnings = list(getattr(plugin, "last_errors", []) or [])
        duration_ms = int((time.monotonic() - started) * 1000)
        db.record_health_success(name, source_type, label, len(items), duration_ms, warnings)
        return {
            "name": name, "label": label, "source": source_type, "ok": True,
            "items": items, "count": len(items), "duration_ms": duration_ms,
            "warnings": warnings[:12], "error": None,
        }
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        err = f"{type(exc).__name__}: {exc}"
        try:
            db.record_health_failure(name, source_type, label, err, duration_ms)
        except Exception:
            logger.exception("failed to record health failure for %s", name)
        logger.error("collector %s failed: %s", name, err)
        return {
            "name": name, "label": label, "source": source_type, "ok": False,
            "items": [], "count": 0, "duration_ms": duration_ms,
            "warnings": [], "error": err,
        }


def _base_reason(reason: str) -> str:
    return (reason or "excluded").split(":", 1)[0]


# ---------------------------------------------------------------------------
# Main run
# ---------------------------------------------------------------------------
def _execute(trigger: str) -> dict:
    started_wall = now_iso()
    run_id = db.create_run(trigger, started_wall)
    t_run = time.monotonic()
    sources_cfg = load_sources()
    filters_cfg = topic_keywords.apply_to_filters(load_filters())
    plugins_cfg = load_plugins()
    app = app_settings()
    reg = get_registry()
    lookback_days = app["lookback_days"]
    until = date.today()
    since = until - timedelta(days=lookback_days)

    logger.info("=== RedHarvest collection run #%s (%s) since %s ===", run_id, trigger, since.isoformat())

    report: dict[str, Any] = {
        "run_id": run_id,
        "trigger": trigger,
        "status": "completed",
        "started_at": started_wall,
        "finished_at": None,
        "duration_ms": 0,
        "window": {"since": since.isoformat(), "until": until.isoformat(), "lookback_days": lookback_days},
        "collectors": {},
        "disabled_collectors": [],
        "items_per_source": {s: 0 for s in SOURCES},
        "collected": 0,
        "duplicates_removed": 0,
        "after_dedupe": 0,
        "kept": 0,
        "kept_by_source": {s: 0 for s in SOURCES},
        "excluded_total": 0,
        "excluded_by_filter": {},
        "exclusion_reasons": {},
        "filter_stats": {},
        "excluded_samples": [],
        "noise_ratio": 0.0,
        "threshold": (filters_cfg.get("scoring", {}) or {}).get("threshold", 3),
        "top10": [],
        "validation": {"checked": 0, "failed": 0},
        "stored": {"new": 0, "updated": 0, "pruned": 0},
        "candidate_pool": {},
        "output_errors": [],
    }

    try:
        # ---- collect -------------------------------------------------------
        cspecs = enabled_collectors(reg, sources_cfg, plugins_cfg)
        active = [c for c in cspecs if c["enabled"]]
        for c in cspecs:
            if not c["enabled"]:
                report["disabled_collectors"].append(c["name"])

        _check_cancel()
        results: dict[str, dict] = {}
        if active:
            pool = ThreadPoolExecutor(max_workers=min(6, len(active)))
            futs = {pool.submit(_run_one_collector, spec, since): spec["name"] for spec in active}
            pending = set(futs)
            try:
                while pending:
                    done, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                    for fut in done:
                        name = futs[fut]
                        try:
                            results[name] = fut.result()
                        except Exception as exc:  # defensive: collector thread blew up
                            results[name] = {
                                "name": name, "ok": False, "items": [], "count": 0,
                                "duration_ms": 0, "warnings": [], "error": f"{type(exc).__name__}: {exc}",
                            }
                    if _cancel_event.is_set():
                        for fut in pending:
                            fut.cancel()
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise RunCancelled()
                pool.shutdown(wait=True)
            except RunCancelled:
                raise
            except Exception:
                for fut in pending:
                    fut.cancel()
                pool.shutdown(wait=False, cancel_futures=True)
                raise
        _check_cancel()
        raw_items: list[Item] = []
        for spec in active:
            res = results.get(spec["name"])
            if res is None:
                continue
            report["collectors"][spec["name"]] = {
                "ok": res["ok"], "source": spec["source"], "label": spec["label"],
                "items": res["count"], "duration_ms": res["duration_ms"],
                "error": res.get("error"), "warnings": res.get("warnings", []),
            }
            for it in res["items"]:
                if it.source not in SOURCES:
                    continue
                raw_items.append(it)
        report["collected"] = len(raw_items)
        for it in raw_items:
            report["items_per_source"][it.source] = report["items_per_source"].get(it.source, 0) + 1

        # ---- dedupe --------------------------------------------------------
        deduped, dup_count = dedupe_items(raw_items)
        report["duplicates_removed"] = dup_count
        report["after_dedupe"] = len(deduped)

        # ---- filters / tag -------------------------------------------------
        working: list[Item] = deduped
        excluded_records: list[dict] = []
        excluded_items: list[Item] = []
        for spec in enabled_filters(reg, filters_cfg, plugins_cfg):
            _check_cancel()
            if not spec["enabled"]:
                continue
            name = spec["name"]
            plugin = spec["plugin"]
            before = list(working)
            before_ids = {id(x) for x in before}
            try:
                kept = plugin.apply(working, spec["config"])
            except Exception as exc:
                logger.exception("filter %s failed; passing items through", name)
                report.setdefault("filter_errors", []).append(f"{name}: {type(exc).__name__}: {exc}")
                kept = before
            stats = getattr(plugin, "last_stats", None)
            if isinstance(stats, dict) and stats:
                report["filter_stats"][name] = stats
            kept = [x for x in (kept or []) if isinstance(x, Item) and id(x) in before_ids]
            kept_ids = {id(x) for x in kept}
            removed = [x for x in before if id(x) not in kept_ids]
            for it in removed:
                if not it.excluded:
                    it.mark_excluded("filtered", name)
                excluded_items.append(it)
                excluded_records.append({
                    "title": it.title[:180], "url": it.url, "source": it.source,
                    "filter": it.exclusion_filter or name, "reason": it.exclusion_reason,
                })
            report["excluded_by_filter"][name] = report["excluded_by_filter"].get(name, 0) + len(removed)
            working = kept

        # ---- URL validation ------------------------------------------------
        _check_cancel()
        val_cfg = filters_cfg.get("validation", {}) or {}
        report["validation"]["checked"] = len(working)
        passed, failed = validate_urls(working, val_cfg, cancel_event=_cancel_event)
        report["validation"]["failed"] = len(failed)
        if failed:
            report["excluded_by_filter"]["url_validation"] = len(failed)
            for it in failed:
                excluded_items.append(it)
                excluded_records.append({
                    "title": it.title[:180], "url": it.url, "source": it.source,
                    "filter": "url_validation", "reason": it.exclusion_reason,
                })
        working = passed

        # ---- final dedupe + enrich ----------------------------------------
        _check_cancel()
        final_items, dup2 = dedupe_items(working)
        if dup2:
            report["duplicates_removed"] += dup2
        for it in final_items:
            if not it.topic_tags:
                it.topic_tags = ["redteam"]
            enrich_item(it)

        # ---- store ---------------------------------------------------------
        _check_cancel()
        # items that were excluded this run but linger in the DB from an earlier
        # run (e.g. after tuning filters) are removed so the feed matches rules.
        deleted = db.delete_items_by_url_norms([x.url_norm for x in excluded_items])
        stored = db.upsert_items(final_items)
        pruned = db.prune_old(int(app.get("retention_days", 180)))
        report["stored"] = {"new": stored["new"], "updated": stored["updated"], "pruned": pruned, "deleted": deleted}
        report["kept"] = len(final_items)
        for it in final_items:
            report["kept_by_source"][it.source] = report["kept_by_source"].get(it.source, 0) + 1

        # ---- report metrics ------------------------------------------------
        report["excluded_total"] = len(excluded_records)
        denom = len(final_items) + len(excluded_records)
        report["noise_ratio"] = round(len(excluded_records) / denom, 4) if denom else 0.0
        reasons: dict[str, int] = {}
        for rec in excluded_records:
            base = _base_reason(rec["reason"])
            reasons[base] = reasons.get(base, 0) + 1
        report["exclusion_reasons"] = dict(sorted(reasons.items(), key=lambda kv: -kv[1]))
        report["excluded_samples"] = excluded_records[:200]
        report["top10"] = [
            {
                "title": it.title, "url": it.url, "source": it.source,
                "published": it.published, "priority_score": it.priority_score,
                "topic_tags": it.topic_tags, "matched_keywords": it.matched_keywords[:6],
            }
            for it in sorted(final_items, key=lambda x: (-x.priority_score, x.published), reverse=False)[:10]
        ]
        report["candidate_pool"] = pool_summary()
        report["finished_at"] = now_iso()
        report["duration_ms"] = int((time.monotonic() - t_run) * 1000)

        # ---- optional output plugins --------------------------------------
        for name, entry in reg.all("outputs").items():
            manifest = entry["manifest"]
            enabled, override = plugin_settings(plugins_cfg, "outputs", name, manifest)
            if not enabled:
                continue
            try:
                entry["plugin"].export(report, final_items, override or {})
            except Exception as exc:
                logger.exception("output plugin %s failed", name)
                report["output_errors"].append(f"{name}: {type(exc).__name__}: {exc}")

        # ---- persist report + log -----------------------------------------
        reports_dir().mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        report_file = reports_dir() / f"run-{stamp}-{run_id}.json"
        report["report_file"] = str(report_file)
        with report_file.open("w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2, default=str)
        db.finish_run(run_id, "completed", report["finished_at"], report["duration_ms"], report)

        _log_report(report)
        return report

    except RunCancelled:
        report["status"] = "cancelled"
        report["cancelled"] = True
        report["finished_at"] = now_iso()
        report["duration_ms"] = int((time.monotonic() - t_run) * 1000)
        try:
            db.finish_run(run_id, "cancelled", report["finished_at"], report["duration_ms"], report)
        except Exception:
            logger.exception("could not persist cancelled run")
        logger.info("run #%s cancelled by user request", run_id)
        return report

    except Exception as exc:
        logger.exception("collection run #%s failed", run_id)
        report["status"] = "failed"
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["finished_at"] = now_iso()
        report["duration_ms"] = int((time.monotonic() - t_run) * 1000)
        try:
            db.finish_run(run_id, "failed", report["finished_at"], report["duration_ms"], report)
        except Exception:
            logger.exception("could not persist failed run")
        return report


def _log_report(report: dict) -> None:
    logger.info(
        "run #%s %s in %dms | collected=%d deduped=%d kept=%d excluded=%d noise_ratio=%.3f",
        report["run_id"], report["status"], report["duration_ms"], report["collected"],
        report["after_dedupe"], report["kept"], report["excluded_total"], report["noise_ratio"],
    )
    logger.info("items per source (collected): %s", json.dumps(report["items_per_source"]))
    logger.info("items kept per source: %s", json.dumps(report["kept_by_source"]))
    logger.info("collectors: %s", json.dumps({
        k: {"ok": v["ok"], "items": v["items"], "error": v.get("error")} for k, v in report["collectors"].items()
    }))
    logger.info("excluded by filter: %s", json.dumps(report["excluded_by_filter"]))
    logger.info("exclusion reasons: %s", json.dumps(report["exclusion_reasons"]))
    for reason, sample in list(report.get("excluded_samples", []))[:0]:
        pass
    logger.info("top 10:")
    for i, it in enumerate(report.get("top10", []), 1):
        logger.info(
            "  %2d. [%s] %s | score=%s | %s",
            i, it["source"], it["title"][:100], it["priority_score"], ", ".join(it.get("matched_keywords", [])[:4]),
        )


def run_sync(trigger: str = "manual", from_thread: bool = False) -> dict:
    """Run a collection synchronously (CLI, tests). Returns the report."""
    if not from_thread:
        with _state_lock:
            if _state["running"]:
                raise RuntimeError("a collection run is already in progress")
            _cancel_event.clear()
            _state.update(running=True, cancel_requested=False, started_at=now_iso(), finished_at=None,
                          last_error=None, trigger=trigger, last_status="running")
    try:
        report = _execute(trigger)
        with _state_lock:
            _state["finished_at"] = now_iso()
            _state["last_run_id"] = report.get("run_id")
            _state["last_status"] = report.get("status")
            _state["last_error"] = report.get("error")
            _state["running"] = False
            _state["cancel_requested"] = False
        return report
    except Exception as exc:
        with _state_lock:
            _state["finished_at"] = now_iso()
            _state["last_error"] = f"{type(exc).__name__}: {exc}"
            _state["last_status"] = "failed"
            _state["running"] = False
            _state["cancel_requested"] = False
        raise


def start_refresh(trigger: str = "manual") -> bool:
    """Start a background collection thread. Returns False if one is running."""
    with _state_lock:
        if _state["running"]:
            return False
        _cancel_event.clear()
        _state.update(running=True, cancel_requested=False, started_at=now_iso(), finished_at=None,
                      last_error=None, trigger=trigger, last_status="running")

    def worker() -> None:
        try:
            run_sync(trigger, from_thread=True)
        except Exception:
            logger.exception("background collection crashed")

    threading.Thread(target=worker, name="redharvest-collector", daemon=True).start()
    return True
