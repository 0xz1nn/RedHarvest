"""RedHarvest — FastAPI backend + static frontend server.

Run:
    uvicorn web.server:app --host 127.0.0.1 --port 8787
or:
    python -m web.server
"""
from __future__ import annotations

import sys
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core import (
    ai_health,
    ai_llm,
    ai_search,
    ai_settings,
    autostart,
    collector_prefs,
    db,
    pipeline,
    prefs,
    topic_keywords,
)
from core.config import (
    app_settings,
    ensure_dirs,
    load_filters,
    load_plugins,
    load_sources,
    load_vocab,
)
from core.logging_setup import setup_logging
from core.models import SOURCES, public_item_dict, utc_now
from core.registry import get_registry
from core.watchlist import compute_hits

# Static assets: next to this file in a source checkout, in the bundle when
# frozen (PyInstaller maps __file__ into _MEIPASS, with ROOT as a fallback).
WEB_DIR = Path(__file__).resolve().parent
if not (WEB_DIR / "index.html").exists():
    from core.config import ROOT as _BUNDLE_ROOT

    WEB_DIR = _BUNDLE_ROOT / "web"

ensure_dirs()
setup_logging()
db.init_db()
db.mark_stale_runs()

class _NoCacheStaticFiles(StaticFiles):
    """Static assets that never go stale in WebView/browser caches.

    The app updates in place on disk, so a cached old styles.css/app.js must
    never be paired with a newer index.html.
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response


app = FastAPI(title="RedHarvest", version="2.0.0", docs_url="/api/docs", redoc_url=None)
app.mount("/static", _NoCacheStaticFiles(directory=str(WEB_DIR)), name="static")

# Unique per server process: the first-visit banner is scoped to a launch, so
# every app start (manual open or login auto-run) shows it again, while a
# reload inside the same running instance does not.
LAUNCH_ID = uuid.uuid4().hex
_BANNER_TOKEN = "__REDHARVEST_LAUNCH_ID__"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _threshold() -> float:
    filters = load_filters()
    return float((filters.get("scoring") or {}).get("threshold", 4))


def _no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _sources_health() -> list[dict[str, Any]]:
    reg = get_registry()
    sources_cfg = load_sources()
    plugins_cfg = load_plugins()
    specs = pipeline.enabled_collectors(reg, sources_cfg, plugins_cfg)
    rows = db.get_health_rows()
    out: list[dict[str, Any]] = []
    for spec in specs:
        name = spec["name"]
        row = rows.get(name) or {}
        enabled = bool(spec["enabled"])
        failures = int(row.get("consecutive_failures") or 0)
        if not enabled:
            state = "disabled"
        elif not row:
            state = "pending"
        elif failures <= 0:
            state = "ok"
        elif failures >= 3:
            state = "down"
        else:
            state = "degraded"
        out.append({
            "name": name,
            "source": spec["source"],
            "label": spec["label"],
            "enabled": enabled,
            "state": state,
            "last_success": row.get("last_success"),
            "last_attempt": row.get("last_attempt"),
            "last_error": row.get("last_error") or "",
            "consecutive_failures": failures,
            "last_items": row.get("last_items"),
            "last_duration_ms": row.get("last_duration_ms"),
            "warnings": row.get("detail") or [],
        })
    return out


def _collectors_payload() -> list[dict[str, Any]]:
    """Every registered collector with effective + shipped-default state."""
    reg = get_registry()
    sources_cfg = load_sources()
    plugins_cfg = load_plugins()
    specs = pipeline.enabled_collectors(reg, sources_cfg, plugins_cfg)
    user_overrides = collector_prefs.load()
    out: list[dict[str, Any]] = []
    for spec in specs:
        manifest = spec["manifest"]
        default_enabled, _ = pipeline.plugin_settings(
            plugins_cfg, "collectors", spec["name"], manifest
        )
        out.append({
            "name": spec["name"],
            "label": spec["label"],
            "source": spec["source"],
            "enabled": bool(spec["enabled"]),
            "default_enabled": bool(default_enabled),
            "overridden": spec["name"] in user_overrides,
            "config_section": manifest.get("config_section") or spec["name"],
            "description": manifest.get("description") or "",
        })
    return out


def _themes() -> dict[str, dict]:
    reg = get_registry()
    out: dict[str, dict] = {}
    for name, entry in reg.all("themes").items():
        plugin = entry["plugin"]
        try:
            css = plugin.css_vars() or {}
        except Exception:
            css = {}
        try:
            tpl = plugin.templates() or {}
        except Exception:
            tpl = {}
        out[name] = {
            "name": name,
            "display": tpl.get("name") or name.title(),
            "css_vars": css,
            "templates": tpl,
            "description": entry["manifest"].get("description") or "",
        }
    return out


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
class WatchlistIn(BaseModel):
    kind: str = "global"
    value: str


class SavedIn(BaseModel):
    item_id: str


class AutostartIn(BaseModel):
    enabled: bool = True


class PrefsIn(BaseModel):
    vocab: str | None = None
    mode: str | None = None


class CollectorToggleIn(BaseModel):
    name: str
    enabled: bool


class TopicKeywordIn(BaseModel):
    topic: str
    keyword: str


class LiveSearchIn(BaseModel):
    query: str
    count: int = 10
    freshness_days: int = 30


class AISettingsIn(BaseModel):
    llm: dict[str, Any] | None = None
    search: dict[str, Any] | None = None
    discovery: dict[str, Any] | None = None


class AITestIn(BaseModel):
    section: str = "llm"          # llm | search
    config: dict[str, Any] | None = None   # unsaved form overrides (api_key etc.)


class AIModelsIn(BaseModel):
    config: dict[str, Any] | None = None   # unsaved llm form overrides (base_url/api_key/model)


def _ai_payload() -> dict[str, Any]:
    """Redacted AI settings + credential health (never contains raw keys)."""
    payload = ai_settings.redacted()
    payload["health"] = ai_health.snapshot()
    return payload


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def index():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace(_BANNER_TOKEN, LAUNCH_ID)
    return _no_cache(HTMLResponse(html))


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    p = WEB_DIR / "favicon.ico"
    if p.exists():
        return FileResponse(p, media_type="image/x-icon")
    raise HTTPException(status_code=404)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health():
    return {"ok": True, "time": utc_now().isoformat()}


@app.get("/api/bootstrap")
def bootstrap():
    vocab = load_vocab()
    filters = load_filters()
    app_cfg = app_settings()
    return {
        "vocab": vocab.get("vocab") or {},
        "fixed": vocab.get("fixed") or {},
        "topic_vocab": vocab.get("topic_vocab") or [],
        "theme_follows_vocab": bool(vocab.get("theme_follows_vocab", True)),
        "theme_by_vocab": vocab.get("theme_by_vocab") or {"ardent": "advaita", "arson": "rudra"},
        "default_range": vocab.get("default_range", "30d"),
        "default_vocab": vocab.get("default_vocab", "arson"),
        "default_mode": vocab.get("default_mode") or prefs.DEFAULT_MODE,
        "themes": _themes(),
        "sources": SOURCES,
        "collectors": _collectors_payload(),
        "topic_keywords": topic_keywords.load(),
        "threshold": _threshold(),
        "lookback_days": app_cfg.get("lookback_days", 14),
        "scoring": filters.get("scoring") or {},
        "saved_count": db.saved_count(),
        "autostart": autostart.status(),
        "prefs": prefs.load(),
        "ai": _ai_payload(),
        "launch_id": LAUNCH_ID,
    }


# ---------------------------------------------------------------------------
# UI preferences (selected register/theme survives restarts)
# ---------------------------------------------------------------------------
@app.get("/api/prefs")
def prefs_get():
    return {
        "vocab": prefs.get_vocab(),
        "mode": prefs.get_mode(),
        "default_vocab": load_vocab().get("default_vocab", "arson"),
        "default_mode": prefs.DEFAULT_MODE,
    }


@app.post("/api/prefs")
def prefs_set(body: PrefsIn):
    if body.vocab is None and body.mode is None:
        raise HTTPException(status_code=400, detail="nothing to save (provide vocab and/or mode)")
    try:
        if body.vocab is not None:
            prefs.set_vocab(body.vocab)
        if body.mode is not None:
            prefs.set_mode(body.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    cur = prefs.load()
    return {"vocab": cur.get("vocab"), "mode": cur.get("mode"), "saved": True}


@app.delete("/api/prefs")
def prefs_clear():
    return prefs.clear()


# ---------------------------------------------------------------------------
# Collectors (sources): enable/disable persisted in data/collectors.json
# ---------------------------------------------------------------------------
@app.get("/api/collectors")
def collectors_get():
    return {"collectors": _collectors_payload()}


@app.post("/api/collectors")
def collectors_set(body: CollectorToggleIn):
    valid = {c["name"] for c in _collectors_payload()}
    if body.name not in valid:
        raise HTTPException(status_code=404, detail=f"unknown collector: {body.name}")
    try:
        collector_prefs.set_enabled(body.name, bool(body.enabled))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "collectors": _collectors_payload(),
        "updated": body.name,
        "enabled": bool(body.enabled),
    }


@app.delete("/api/collectors")
def collectors_reset():
    collector_prefs.clear()
    return {"collectors": _collectors_payload()}


# ---------------------------------------------------------------------------
# Topic keywords: custom user keywords persisted in data/topics.json
# ---------------------------------------------------------------------------
@app.get("/api/topics/keywords")
def topic_keywords_get():
    return {
        "topics": topic_keywords.load(),
        "topic_vocab": load_vocab().get("topic_vocab") or [],
    }


@app.post("/api/topics/keywords")
def topic_keywords_add(body: TopicKeywordIn):
    try:
        topics = topic_keywords.add_keyword(body.topic, body.keyword)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"topics": topics, "topic_vocab": load_vocab().get("topic_vocab") or []}


@app.delete("/api/topics/keywords")
def topic_keywords_remove(topic: str = Query(...), keyword: str = Query(...)):
    try:
        topics = topic_keywords.remove_keyword(topic, keyword)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"topics": topics, "topic_vocab": load_vocab().get("topic_vocab") or []}


# ---------------------------------------------------------------------------
# AI settings (provider-agnostic LLM + web search). Keys are write-only:
# stored locally in data/ai.json or read from env; API responses only carry
# redacted hints (api_key_set / api_key_hint), never the raw key.
# ---------------------------------------------------------------------------
@app.get("/api/ai/settings")
def ai_settings_get():
    return _no_cache(JSONResponse(_ai_payload()))


@app.post("/api/ai/settings")
def ai_settings_set(body: AISettingsIn):
    payload: dict[str, Any] = {}
    if body.llm is not None:
        payload["llm"] = body.llm
    if body.search is not None:
        payload["search"] = body.search
    if body.discovery is not None:
        payload["discovery"] = body.discovery
    before_llm = ai_settings.resolve_llm()
    before_search = ai_settings.resolve_search()
    try:
        ai_settings.save(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    after_llm = ai_settings.resolve_llm()
    after_search = ai_settings.resolve_search()
    # Credential/endpoint changes invalidate the old health verdict so a stale
    # "key expired" alert doesn't linger after the user fixes the key.
    if any(before_llm.get(k) != after_llm.get(k) for k in ("api_key", "base_url", "model", "provider")) \
            or (body.llm or {}).get("clear_key") is True:
        ai_health.clear("llm")
    if any(before_search.get(k) != after_search.get(k) for k in ("api_key", "base_url", "provider")) \
            or (body.search or {}).get("clear_key") is True:
        ai_health.clear("search")
    return _ai_payload()


@app.delete("/api/ai/settings")
def ai_settings_clear():
    ai_settings.clear()
    ai_health.clear()
    return _ai_payload()


@app.get("/api/ai/status")
def ai_status():
    return _no_cache(JSONResponse({
        "health": ai_health.snapshot(),
        "ready": {
            "llm": bool(ai_settings.resolve_llm().get("ready")),
            "search": bool(ai_settings.resolve_search().get("ready")),
        },
    }))


@app.post("/api/ai/models")
def ai_models(body: AIModelsIn):
    """List models served by the configured OpenAI-compatible endpoint."""
    cfg_in = body.config if isinstance(body.config, dict) else {}
    cfg = ai_settings.resolve_llm(cfg_in)
    try:
        result = ai_llm.list_models(cfg)
    except Exception as exc:
        info = ai_health.classify(exc)
        return JSONResponse({
            "ok": False,
            "error": (str(exc) or type(exc).__name__)[:300],
            "kind": info["kind"],
            "status": info["status"],
            "models": [],
        }, status_code=200)
    return result


@app.post("/api/ai/test")
def ai_test(body: AITestIn):
    """Live connection check for one section. Never echoes the submitted key."""
    section = (body.section or "llm").strip().lower()
    cfg_in = body.config if isinstance(body.config, dict) else {}
    try:
        if section == "llm":
            cfg = ai_settings.resolve_llm(cfg_in)
            result = ai_llm.test_llm(cfg)
        elif section == "search":
            cfg = ai_settings.resolve_search(cfg_in)
            result = ai_search.test_search(cfg)
        else:
            raise HTTPException(status_code=400, detail="section must be 'llm' or 'search'")
    except HTTPException:
        raise
    except Exception as exc:
        detail = str(exc) or type(exc).__name__
        entry = ai_health.record_failure(section, exc)
        return JSONResponse({
            "ok": False,
            "section": section,
            "error": detail[:300],
            "kind": entry.get("kind"),
            "status": entry.get("status"),
            "health": ai_health.snapshot(),
        }, status_code=200)
    try:
        ai_health.record_success(section, latency_ms=result.get("latency_ms"),
                                 detail=result.get("provider") or result.get("model") or "")
    except Exception:
        pass
    result["section"] = section
    result["health"] = ai_health.snapshot()
    return result


@app.get("/api/items")
def items(
    request: Request,
    source: str | None = Query(default=None, description="GITHUB|BLOG|CVE (comma separated)"),
    topic: str | None = Query(default=None, description="topic tag(s), comma separated"),
    range: str = Query(default="30d", alias="range", description="24h|7d|30d|all"),
    q: str | None = Query(default=None, description="free text search"),
    scope: str = Query(default="feed", description="feed (filtered) | all (unfiltered stored search)"),
    limit: int = Query(default=500, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
):
    threshold = _threshold()
    rows = db.get_all_items()
    watch = db.list_watchlist()
    saved_map = db.saved_id_map()

    scope_norm = "all" if (scope or "").strip().lower() in ("all", "unfiltered", "everywhere") else "feed"
    sources = [s.strip().upper() for s in (source or "").split(",") if s.strip()]
    topics = [t.strip().lower() for t in (topic or "").split(",") if t.strip()]
    today = date.today()
    cutoff: str | None = None
    rng = (range or "30d").lower()
    if scope_norm == "all":
        # Unfiltered search: ignore source/topic/date window, search every stored row.
        sources = []
        topics = []
        rng = "all"
    elif rng == "24h":
        cutoff = (today - timedelta(days=1)).isoformat()
    elif rng == "7d":
        cutoff = (today - timedelta(days=7)).isoformat()
    elif rng == "30d":
        cutoff = (today - timedelta(days=30)).isoformat()
    query = (q or "").strip().lower()
    tokens = [tok for tok in query.split() if tok]
    compact_query = "".join(tokens)

    out: list[dict[str, Any]] = []
    for row in rows:
        if sources and str(row.get("source") or "").upper() not in sources:
            continue
        if topics:
            row_topics = {str(t).lower() for t in (row.get("topic_tags") or [])}
            if not row_topics.intersection(topics):
                continue
        if cutoff and (row.get("published") or "") < cutoff:
            continue
        if tokens:
            hay = " ".join(str(row.get(k) or "") for k in (
                "title", "summary", "description", "author", "domain", "url", "language",
            )).lower()
            hay += " " + " ".join(str(x) for x in (row.get("matched_keywords") or [])).lower()
            hay += " " + " ".join(str(x) for x in (row.get("topic_tags") or [])).lower()
            # All words must match (any order), or the spaceless form matches
            # ("echo blancos" -> echoblancos). Single-word queries are unchanged.
            if not all(tok in hay for tok in tokens):
                if not (len(tokens) > 1 and compact_query in hay.replace(" ", "")):
                    continue
        item = public_item_dict(row)
        item["extra"] = row.get("extra") or {}
        hits = compute_hits(row, watch)
        item["hits"] = hits
        item["hit"] = bool(hits)
        item["above_threshold"] = float(item.get("priority_score") or 0) >= threshold
        item["saved"] = row["id"] in saved_map
        item["saved_id"] = saved_map.get(row["id"])
        out.append(item)

    # Sort: watchlist hits pinned first (most hits, then score), then score desc, then newest.
    out.sort(key=lambda it: (
        1 if it["hit"] else 0,
        len(it.get("hits") or []),
        float(it.get("priority_score") or 0),
        it.get("published") or "",
    ), reverse=True)

    total = len(out)
    page = out[offset: offset + limit]
    return {
        "items": page,
        "total": total,
        "offset": offset,
        "limit": limit,
        "threshold": threshold,
        "watchlist_active": bool(watch),
        "watchlist_count": len(watch),
        "hits_in_view": sum(1 for it in page if it["hit"]),
        "scope": scope_norm,
        "filters": {
            "source": sources,
            "topic": topics,
            "range": rng,
            "q": q or "",
        },
        "generated_at": utc_now().isoformat(),
    }


@app.post("/api/search/live")
def search_live(body: LiveSearchIn):
    """Custom/live web search through the configured search provider."""
    query = (body.query or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="query is required")
    cfg = ai_settings.resolve_search()
    if not cfg.get("ready"):
        raise HTTPException(status_code=400, detail="search provider is not configured (add an API key in Settings)")
    try:
        return ai_search.live_search(cfg, query, count=body.count, freshness_days=body.freshness_days)
    except ai_search.SearchError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"live search failed: {type(exc).__name__}: {exc}")


@app.get("/api/stats")
def stats():
    totals = db.item_totals()
    latest = db.latest_run(with_report=True)
    report = (latest or {}).get("report") or {}
    threshold = _threshold()
    health = _sources_health()
    keep_keys = (
        "run_id", "trigger", "status", "started_at", "finished_at", "duration_ms",
        "window", "items_per_source", "collected", "duplicates_removed", "after_dedupe",
        "kept", "kept_by_source", "excluded_total", "excluded_by_filter", "exclusion_reasons",
        "noise_ratio", "threshold", "top10", "validation", "stored", "candidate_pool",
        "disabled_collectors", "collectors", "filter_stats", "filter_errors",
        "report_file", "error",
    )
    latest_report = {k: report.get(k) for k in keep_keys if k in report} if report else None
    return {
        "totals": totals,
        "runs_count": db.runs_count(),
        "watchlist_count": len(db.list_watchlist()),
        "saved_count": db.saved_count(),
        "threshold": threshold,
        "latest_run": {
            "id": (latest or {}).get("id"),
            "status": (latest or {}).get("status"),
            "trigger": (latest or {}).get("trigger"),
            "started_at": (latest or {}).get("started_at"),
            "finished_at": (latest or {}).get("finished_at"),
            "duration_ms": (latest or {}).get("duration_ms"),
        } if latest else None,
        "latest_report": latest_report,
        "health": [
            {
                "name": h["name"], "source": h["source"], "label": h["label"],
                "enabled": h["enabled"], "state": h["state"],
                "last_success": h["last_success"], "consecutive_failures": h["consecutive_failures"],
                "last_error": h["last_error"],
            }
            for h in health
        ],
        "generated_at": utc_now().isoformat(),
    }


@app.get("/api/sources/health")
def sources_health():
    return {"sources": _sources_health(), "generated_at": utc_now().isoformat()}


@app.post("/api/refresh")
def refresh():
    if pipeline.is_running():
        return JSONResponse({"started": False, "running": True, "state": pipeline.get_state()}, status_code=200)
    started = pipeline.start_refresh("manual")
    return JSONResponse({"started": bool(started), "running": True, "state": pipeline.get_state()}, status_code=202 if started else 200)


@app.post("/api/refresh/cancel")
def refresh_cancel():
    cancelling = pipeline.cancel_refresh()
    return {"cancelling": bool(cancelling), "running": pipeline.is_running(), "state": pipeline.get_state()}


@app.get("/api/refresh/status")
def refresh_status():
    state = pipeline.get_state()
    latest = db.latest_run(with_report=False)
    summary = None
    if latest:
        s = latest.get("summary") or {}
        summary = {
            "id": latest.get("id"),
            "status": latest.get("status"),
            "started_at": latest.get("started_at"),
            "finished_at": latest.get("finished_at"),
            "duration_ms": latest.get("duration_ms"),
            "kept": s.get("kept"),
            "collected": s.get("collected"),
            "excluded_total": s.get("excluded_total"),
            "noise_ratio": s.get("noise_ratio"),
        }
    return {"state": state, "running": bool(state.get("running")), "latest": summary}


@app.get("/api/watchlist")
def watchlist_get():
    return {"watchlist": db.list_watchlist()}


@app.post("/api/watchlist")
def watchlist_add(body: WatchlistIn):
    try:
        entry = db.add_watchlist(body.kind, body.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"entry": entry, "watchlist": db.list_watchlist()}


@app.delete("/api/watchlist/{entry_id}")
def watchlist_remove(entry_id: int):
    removed = db.remove_watchlist(entry_id)
    if not removed:
        raise HTTPException(status_code=404, detail="watchlist entry not found")
    return {"removed": entry_id, "watchlist": db.list_watchlist()}


# ---------------------------------------------------------------------------
# Saved links
# ---------------------------------------------------------------------------
@app.get("/api/saved")
def saved_list():
    threshold = _threshold()
    watch = db.list_watchlist()
    rows = db.list_saved()
    items: list[dict[str, Any]] = []
    for row in rows:
        hits = compute_hits(row, watch)
        row["hits"] = hits
        row["hit"] = bool(hits)
        row["above_threshold"] = float(row.get("priority_score") or 0) >= threshold
        items.append(row)
    return {
        "items": items,
        "total": len(items),
        "threshold": threshold,
        "watchlist_active": bool(watch),
        "watchlist_count": len(watch),
        "hits_in_view": sum(1 for it in items if it["hit"]),
        "generated_at": utc_now().isoformat(),
    }


@app.post("/api/saved")
def saved_add(body: SavedIn):
    entry = db.save_item(body.item_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="item not found")
    return {"entry": entry, "saved": True, "saved_count": db.saved_count()}


@app.delete("/api/saved/{saved_id}")
def saved_remove(saved_id: int):
    removed = db.remove_saved(saved_id)
    if not removed:
        raise HTTPException(status_code=404, detail="saved entry not found")
    return {"removed": saved_id, "saved_count": db.saved_count()}


# ---------------------------------------------------------------------------
# Autostart (Windows login launch)
# ---------------------------------------------------------------------------
@app.get("/api/autostart")
def autostart_get():
    return autostart.status()


@app.post("/api/autostart")
def autostart_set(body: AutostartIn):
    if not autostart.supported():
        raise HTTPException(status_code=400, detail="autostart is only supported on Windows")
    try:
        return autostart.enable() if body.enabled else autostart.disable()
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"registry error: {exc}")


if __name__ == "__main__":
    import uvicorn

    cfg = app_settings()
    uvicorn.run(
        "web.server:app",
        host=cfg.get("host", "127.0.0.1"),
        port=int(cfg.get("port", 8787)),
        reload=False,
    )
