"""ai_triage — LLM keep/drop triage, enrichment and per-URL verdict cache.

Runs before ``keyword_matrix`` (order 5). Provider-agnostic via
``core.ai_llm`` (any OpenAI-compatible chat completion endpoint). Verdicts are
cached in ``data/cache/ai_triage_cache.json`` per normalized URL so repeated
sweeps cost nothing. Items marked ``extra.ai.keep == true`` may pass
``keyword_matrix`` without a rule keyword match; items rejected by the LLM are
excluded (``ai_rejected:<reason>``) when ``drop_rejected`` is enabled.

Graceful degradation: when the LLM is disabled / has no credentials / errors
out, items pass through untouched and the keyword path handles the sweep.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from core import ai_llm, ai_settings
from core.config import cache_dir, ensure_dirs, load_vocab
from core.models import Item, now_iso
from core.registry import FilterPlugin
from core.textutil import strip_html

CACHE_FILE = "ai_triage_cache.json"
_LOCK = threading.RLock()

SYSTEM_PROMPT = """You are the triage analyst for RedHarvest, a curated security research intelligence feed.

The feed tracks newly published, practitioner-grade offensive security material:
malware development, EDR/AV evasion, C2 frameworks, privilege escalation, Active Directory
attacks, credential access, exploit development, shellcode, process injection, red team
tradecraft, OPSEC, persistence, lateral movement, initial access, AMSI/ETW bypass, syscalls.

Reject: beginner tutorials, courses, CTF writeups, awesome-lists, vendor marketing/webinars,
defensive/blue-team detection content, news roundups without technical depth, job posts,
generic IT/DevOps material, and anything not actionable for offensive practitioners.

Allowed topics: __TOPICS__

Return STRICT JSON only, no prose, matching this shape:
{"verdicts":[{"id":"c1","keep":true,"relevance":8,"tags":["c2","evasion"],"summary":"<=240 chars","reason":"<=140 chars"}]}

Rules:
- Return exactly one verdict per candidate id, using the id given.
- keep: true only for high-signal offensive-security items.
- relevance: integer 0-10 (10 = must-read novel technique or tool).
- tags: 1-4 tags, ONLY from the allowed topics list, lowercase exact.
- summary: <= 240 characters, factual English: what it is and why it matters.
- reason: <= 140 characters explaining keep or drop."""


def _short_reason(reason: str) -> str:
    text = " ".join(str(reason or "not_relevant").split())
    return (text or "not_relevant")[:80]


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes", "1", "keep", "kept"):
            return True
        if low in ("false", "no", "0", "drop", "dropped", "reject", "rejected"):
            return False
    return None


def _normalize_verdict(raw: dict, allowed: list[str]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    keep = _as_bool(raw.get("keep", raw.get("verdict")))
    if keep is None:
        return None
    try:
        relevance = int(round(float(raw.get("relevance", raw.get("score", 0)))))
    except (TypeError, ValueError):
        relevance = 0
    relevance = max(0, min(10, relevance))
    tags_raw = raw.get("tags", raw.get("topics", []))
    if isinstance(tags_raw, str):
        tags_raw = [t.strip() for t in tags_raw.split(",")]
    if not isinstance(tags_raw, list):
        tags_raw = []
    allowed_set = set(allowed)
    tags: list[str] = []
    for t in tags_raw:
        ts = str(t).strip().lower()
        if ts in allowed_set and ts not in tags:
            tags.append(ts)
    summary = " ".join(str(raw.get("summary") or "").split())[:280]
    reason = " ".join(str(raw.get("reason") or raw.get("rationale") or "").split())[:180]
    return {"keep": keep, "relevance": relevance, "tags": tags[:4], "summary": summary, "reason": reason}


def _entry_ts(entry: dict) -> float:
    try:
        ts = float(entry.get("checked_ts"))
        if ts > 0:
            return ts
    except (TypeError, ValueError):
        pass
    raw = str(entry.get("checked_at") or "")
    if raw:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
    return 0.0


def _cache_path():
    return cache_dir() / CACHE_FILE


def _load_cache() -> dict:
    path = _cache_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict) and isinstance(data.get("entries"), dict):
        entries = data["entries"]
    elif isinstance(data, dict):
        entries = data
    else:
        return {}
    return {str(k): v for k, v in entries.items() if isinstance(v, dict) and "keep" in v}


def _save_cache(cache: dict, cache_days: int) -> None:
    now = time.time()
    cutoff = now - max(cache_days * 3, 21) * 86400
    keep: dict[str, dict] = {}
    for key, entry in cache.items():
        if not isinstance(entry, dict):
            continue
        ts = _entry_ts(entry)
        if ts and ts >= cutoff:
            keep[str(key)] = entry
    if len(keep) > 5000:
        ordered = sorted(keep.items(), key=lambda kv: _entry_ts(kv[1]), reverse=True)[:5000]
        keep = dict(ordered)
    ensure_dirs()
    path = _cache_path()
    tmp = path.with_suffix(".tmp")
    with _LOCK:
        tmp.write_text(
            json.dumps({"updated_at": now_iso(), "entries": keep}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, path)


class AITriageFilter(FilterPlugin):
    name = "ai_triage"

    def __init__(self) -> None:
        self.last_stats: dict[str, Any] = {}

    def apply(self, items: list[Item], config: dict) -> list[Item]:
        cfg = config or {}
        stats: dict[str, Any] = {
            "ready": False, "candidates": 0, "cached": 0, "llm_calls": 0,
            "kept": 0, "dropped": 0, "failed": 0, "skipped": 0, "errors": [],
            "model": "", "provider": "",
        }
        self.last_stats = stats
        if not cfg.get("enabled", True):
            stats["note"] = "disabled"
            return items

        llm_cfg = ai_settings.resolve_llm()
        stats["model"] = str(llm_cfg.get("model") or "")
        stats["provider"] = str(llm_cfg.get("provider") or "")
        if not llm_cfg.get("ready"):
            stats["note"] = "no_llm_credentials_or_disabled"
            return items
        stats["ready"] = True

        max_items = max(0, int(cfg.get("max_items_per_run", 24)))
        batch_size = max(1, int(cfg.get("batch_size", 4)))
        max_calls = max(1, int(cfg.get("max_calls_per_run", 8)))
        cache_days = max(1, int(cfg.get("cache_days", 14)))
        drop_rejected = bool(cfg.get("drop_rejected", True))
        include_desc = bool(cfg.get("include_descriptions", True))

        allowed = [str(t) for t in (load_vocab().get("topic_vocab") or [])]
        cache = _load_cache()
        now = time.time()

        def _priority(it: Item) -> tuple:
            discovered = 1 if ((it.extra or {}).get("discovered_by") == "ai_search" or (it.extra or {}).get("ai_candidate")) else 0
            return (discovered, it.published or "")

        candidates: list[Item] = []
        for it in sorted(items, key=_priority, reverse=True):
            key = it.url_norm
            entry = cache.get(key) if key else None
            if entry and _entry_ts(entry) and (now - _entry_ts(entry)) <= cache_days * 86400:
                self._apply_verdict(it, entry, allowed, drop_rejected, stats, cached=True)
                continue
            if len(candidates) < max_items:
                candidates.append(it)
            else:
                stats["skipped"] += 1
        stats["candidates"] = len(candidates)

        if candidates:
            client = ai_llm.LLMClient.from_settings(llm_cfg)
            index = 0
            while index < len(candidates):
                if stats["llm_calls"] >= max_calls:
                    stats["skipped"] += len(candidates) - index
                    break
                batch = candidates[index:index + batch_size]
                index += len(batch)
                try:
                    verdicts = self._call_batch(client, batch, allowed, include_desc)
                except Exception as exc:
                    stats["failed"] += len(batch)
                    stats["errors"].append(f"{type(exc).__name__}: {exc}"[:220])
                    break  # fail fast: leave the rest unverdicted for the keyword path
                stats["llm_calls"] += 1
                if not verdicts:
                    stats["failed"] += len(batch)
                    stats["errors"].append("LLM returned no usable verdicts")
                    break
                for it in batch:
                    verdict = verdicts.get(id(it))
                    if verdict is None:
                        stats["failed"] += 1
                        continue
                    entry = dict(verdict)
                    entry.update({
                        "model": stats["model"],
                        "provider": stats["provider"] or "openai_compatible",
                        "checked_at": now_iso(),
                        "checked_ts": time.time(),
                    })
                    key = it.url_norm
                    if key:
                        cache[key] = entry
                    self._apply_verdict(it, entry, allowed, drop_rejected, stats, cached=False)
            if stats["llm_calls"] > 0:
                _save_cache(cache, cache_days)

        return [it for it in items if not (it.excluded and it.exclusion_filter == self.name)]

    def _apply_verdict(self, it: Item, entry: dict, allowed: list[str], drop_rejected: bool,
                       stats: dict, cached: bool) -> None:
        if cached:
            stats["cached"] += 1
        keep = bool(entry.get("keep"))
        ai = {
            "keep": keep,
            "relevance": int(entry.get("relevance") or 0),
            "tags": [t for t in (entry.get("tags") or []) if t in allowed][:4],
            "summary": str(entry.get("summary") or "")[:280],
            "reason": str(entry.get("reason") or "")[:180],
            "model": str(entry.get("model") or ""),
            "provider": str(entry.get("provider") or "openai_compatible"),
            "checked_at": str(entry.get("checked_at") or now_iso()),
            "cached": bool(cached),
        }
        it.extra["ai"] = ai
        if keep:
            stats["kept"] += 1
        else:
            stats["dropped"] += 1
            if drop_rejected:
                it.mark_excluded("ai_rejected:" + _short_reason(ai["reason"]), self.name)

    def _call_batch(self, client: ai_llm.LLMClient, batch: list[Item], allowed: list[str],
                    include_desc: bool) -> dict[int, dict]:
        id_map: dict[str, Item] = {}
        blocks: list[str] = []
        for i, it in enumerate(batch, 1):
            cid = f"c{i}"
            id_map[cid] = it
            lines = [
                f"id: {cid}",
                f"source: {it.source}",
                f"published: {it.published or 'unknown'}",
                f"title: {it.title}",
            ]
            if it.domain:
                lines.append(f"domain: {it.domain}")
            if include_desc:
                desc = strip_html(it.description or it.summary or "")
                desc = " ".join(desc.split())[:600]
                if desc:
                    lines.append(f"description: {desc}")
            blocks.append("\n".join(lines))
        system = SYSTEM_PROMPT.replace("__TOPICS__", ", ".join(allowed))
        user = "Triage each candidate below. Return one verdict per id.\n\n" + "\n\n".join(blocks)
        data = client.chat_json([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ])
        raw = data.get("verdicts")
        if raw is None:
            raw = data.get("items")
        if raw is None:
            raw = data.get("results")
        pairs: list[tuple[str, dict]] = []
        if isinstance(raw, list):
            for v in raw:
                if isinstance(v, dict):
                    cid = str(v.get("id") or v.get("candidate") or "").strip().lower()
                    pairs.append((cid, v))
        elif isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(v, dict):
                    pairs.append((str(k).strip().lower(), v))
        out: dict[int, dict] = {}
        for cid, raw_verdict in pairs:
            if cid not in id_map:
                digits = cid.lstrip("c")
                if f"c{digits}" in id_map:
                    cid = f"c{digits}"
            it = id_map.get(cid)
            if it is None:
                continue
            verdict = _normalize_verdict(raw_verdict, allowed)
            if verdict is not None:
                out[id(it)] = verdict
        return out
