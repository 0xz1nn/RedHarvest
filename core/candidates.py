"""Shared candidate pool for Layer-2 discovery.

Collectors mine references (seed repo READMEs, feed entries) into this pool.
Other collectors consume candidates: rss_feed probes candidate domains for
feeds; github_search enriches candidate repos. Persisted as JSON under
data/cache/candidates.json; access is guarded by a process-wide lock.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .config import cache_dir, ensure_dirs
from .models import now_iso

_LOCK = threading.RLock()
MAX_SITES = 4000
MAX_REPOS = 4000


def _path():
    ensure_dirs()
    return cache_dir() / "candidates.json"


def _empty() -> dict:
    return {"sites": {}, "repos": {}, "updated_at": now_iso()}


def _load() -> dict:
    p = _path()
    if not p.exists():
        return _empty()
    try:
        with p.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return _empty()
        data.setdefault("sites", {})
        data.setdefault("repos", {})
        return data
    except Exception:
        return _empty()


def _save(pool: dict) -> None:
    pool["updated_at"] = now_iso()
    for key in ("sites", "repos"):
        items = pool.get(key, {})
        if len(items) > MAX_SITES:
            ordered = sorted(items.items(), key=lambda kv: kv[1].get("last_seen", ""), reverse=True)
            pool[key] = dict(ordered[:MAX_SITES])
    p = _path()
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(pool, fh, ensure_ascii=False, indent=1)
    tmp.replace(p)


def site_key(url: str) -> str:
    """Collapse any URL to its site root: scheme://host (www stripped)."""
    try:
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return ""
        host = p.hostname.lower()
        if host.startswith("www."):
            host = host[4:]
        if "." not in host:
            return ""
        return f"{p.scheme}://{host}"
    except Exception:
        return ""


def add_sites(urls: list[str], origin: str) -> int:
    """Add site roots to the pool. Returns number of newly discovered sites."""
    added = 0
    stamp = now_iso()
    with _LOCK:
        pool = _load()
        sites = pool["sites"]
        for url in urls:
            key = site_key(url)
            if not key:
                continue
            entry = sites.get(key)
            if entry is None:
                sites[key] = {
                    "url": key,
                    "domain": key.split("://", 1)[1],
                    "origins": [origin][:5],
                    "first_seen": stamp,
                    "last_seen": stamp,
                }
                added += 1
            else:
                entry["last_seen"] = stamp
                origins = entry.setdefault("origins", [])
                if origin not in origins and len(origins) < 8:
                    origins.append(origin)
        if added:
            _save(pool)
    return added


def add_repos(full_names: list[str], origin: str) -> int:
    """Add owner/repo candidates. Returns number of new candidates."""
    added = 0
    stamp = now_iso()
    with _LOCK:
        pool = _load()
        repos = pool["repos"]
        for name in full_names:
            name = (name or "").strip().strip("/")
            parts = name.split("/")
            if len(parts) != 2 or not all(parts):
                continue
            name = f"{parts[0]}/{parts[1]}"
            entry = repos.get(name)
            if entry is None:
                repos[name] = {
                    "full_name": name,
                    "origins": [origin][:5],
                    "first_seen": stamp,
                    "last_seen": stamp,
                }
                added += 1
            else:
                entry["last_seen"] = stamp
        if added:
            _save(pool)
    return added


def pending_sites(limit: int, cache_days: int = 7) -> list[dict]:
    """Sites not yet probed, or last probed longer than cache_days ago."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=cache_days)).isoformat()
    out = []
    with _LOCK:
        pool = _load()
        entries = sorted(pool["sites"].values(), key=lambda e: e.get("first_seen", ""))
        for entry in entries:
            if not entry.get("last_probe") or entry.get("last_probe", "") < cutoff:
                out.append(dict(entry))
                if len(out) >= limit:
                    break
    return out


def mark_site(key: str, status: str, note: str = "") -> None:
    with _LOCK:
        pool = _load()
        entry = pool["sites"].get(key)
        if entry is not None:
            entry["status"] = status
            entry["last_probe"] = now_iso()
            if note:
                entry["note"] = note
            _save(pool)


def pending_repos(limit: int) -> list[dict]:
    out = []
    with _LOCK:
        pool = _load()
        entries = sorted(pool["repos"].values(), key=lambda e: e.get("first_seen", ""))
        for entry in entries:
            if not entry.get("status"):
                out.append(dict(entry))
                if len(out) >= limit:
                    break
    return out


def mark_repo(full_name: str, status: str) -> None:
    with _LOCK:
        pool = _load()
        entry = pool["repos"].get(full_name)
        if entry is not None:
            entry["status"] = status
            entry["processed_at"] = now_iso()
            _save(pool)


def pool_summary() -> dict:
    with _LOCK:
        pool = _load()
    return {
        "sites": len(pool.get("sites", {})),
        "sites_probed": sum(1 for e in pool.get("sites", {}).values() if e.get("status")),
        "repos": len(pool.get("repos", {})),
        "repos_processed": sum(1 for e in pool.get("repos", {}).values() if e.get("status")),
    }
