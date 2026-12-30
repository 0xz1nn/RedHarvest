"""SQLite persistence — single file, zero config."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Any, Iterator

from .config import db_path, ensure_dirs
from .models import Item, item_id, now_iso, public_item_dict

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    url_norm TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    published TEXT NOT NULL,
    url TEXT NOT NULL,
    source TEXT NOT NULL,
    sources TEXT NOT NULL DEFAULT '[]',
    origins TEXT NOT NULL DEFAULT '[]',
    topic_tags TEXT NOT NULL DEFAULT '[]',
    matched_keywords TEXT NOT NULL DEFAULT '[]',
    priority_score REAL NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT '',
    stars INTEGER,
    language TEXT,
    last_updated TEXT,
    read_time INTEGER,
    has_code_link INTEGER NOT NULL DEFAULT 0,
    score_breakdown TEXT NOT NULL DEFAULT '{}',
    extra TEXT NOT NULL DEFAULT '{}',
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_published ON items(published);
CREATE INDEX IF NOT EXISTS idx_items_score ON items(priority_score);
CREATE INDEX IF NOT EXISTS idx_items_source ON items(source);

CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('global', 'topic')),
    value TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(kind, value)
);

CREATE TABLE IF NOT EXISTS saved (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url_norm TEXT NOT NULL UNIQUE,
    item_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    saved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_saved_saved_at ON saved(saved_at);

CREATE TABLE IF NOT EXISTS source_health (
    name TEXT PRIMARY KEY,
    source_type TEXT,
    label TEXT,
    last_success TEXT,
    last_attempt TEXT,
    last_error TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_items INTEGER NOT NULL DEFAULT 0,
    last_duration_ms INTEGER,
    detail TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER,
    status TEXT NOT NULL DEFAULT 'running',
    trigger TEXT NOT NULL DEFAULT 'manual',
    report_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    conn = sqlite3.connect(str(db_path()), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)


def _json_load(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def row_to_item(row: sqlite3.Row) -> dict:
    d = dict(row)
    for key in ("sources", "origins", "topic_tags", "matched_keywords", "score_breakdown", "extra"):
        d[key] = _json_load(d.get(key), [] if key in ("sources", "origins", "topic_tags", "matched_keywords") else {})
    d["has_code_link"] = bool(d.get("has_code_link"))
    return d


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------
def upsert_items(items: list[Item]) -> dict:
    """Insert new items, update existing ones. first_seen is preserved and
    source lists are merged so duplicates from multiple sources are recorded."""
    stamp = now_iso()
    new_count = 0
    updated_count = 0
    with connect() as conn:
        for it in items:
            url_norm = it.url_norm
            if not url_norm or not it.title or not it.published:
                continue
            iid = item_id(url_norm)
            existing = conn.execute(
                "SELECT id, sources, origins, first_seen FROM items WHERE url_norm = ?", (url_norm,)
            ).fetchone()
            if existing:
                sources = list(dict.fromkeys(_json_load(existing["sources"], []) + list(it.sources or [it.source])))
                origins = list(dict.fromkeys(_json_load(existing["origins"], []) + list(it.origins or [])))
                first_seen = existing["first_seen"]
                updated_count += 1
            else:
                sources = list(dict.fromkeys(it.sources or [it.source]))
                origins = list(dict.fromkeys(it.origins or []))
                first_seen = stamp
                new_count += 1
            conn.execute(
                """
                INSERT INTO items (
                    id, url_norm, title, published, url, source, sources, origins, topic_tags,
                    matched_keywords, priority_score, summary, description, author, domain,
                    stars, language, last_updated, read_time, has_code_link, score_breakdown,
                    extra, first_seen, last_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url_norm) DO UPDATE SET
                    title=excluded.title,
                    published=excluded.published,
                    url=excluded.url,
                    source=excluded.source,
                    sources=excluded.sources,
                    origins=excluded.origins,
                    topic_tags=excluded.topic_tags,
                    matched_keywords=excluded.matched_keywords,
                    priority_score=excluded.priority_score,
                    summary=excluded.summary,
                    description=excluded.description,
                    author=excluded.author,
                    domain=excluded.domain,
                    stars=excluded.stars,
                    language=excluded.language,
                    last_updated=excluded.last_updated,
                    read_time=excluded.read_time,
                    has_code_link=excluded.has_code_link,
                    score_breakdown=excluded.score_breakdown,
                    extra=excluded.extra,
                    last_seen=excluded.last_seen
                """,
                (
                    iid, url_norm, it.title, it.published, it.url, it.source,
                    json.dumps(sources, ensure_ascii=False),
                    json.dumps(origins, ensure_ascii=False),
                    json.dumps(it.topic_tags, ensure_ascii=False),
                    json.dumps(it.matched_keywords, ensure_ascii=False),
                    float(it.priority_score), it.summary, it.description, it.author, it.domain,
                    it.stars, it.language, it.last_updated, it.read_time, 1 if it.has_code_link else 0,
                    json.dumps(it.score_breakdown, ensure_ascii=False),
                    json.dumps(it.extra or {}, ensure_ascii=False, default=str),
                    first_seen, stamp,
                ),
            )
    return {"new": new_count, "updated": updated_count}


def get_all_items() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM items ORDER BY priority_score DESC, published DESC").fetchall()
    return [row_to_item(r) for r in rows]


def delete_items_by_url_norms(url_norms: list[str]) -> int:
    """Remove stored items that were excluded again in the latest run (e.g. the
    exclusion rules were tuned). Keeps the feed consistent with current filters."""
    norms = [n for n in dict.fromkeys(url_norms or []) if n]
    if not norms:
        return 0
    removed = 0
    with connect() as conn:
        for i in range(0, len(norms), 500):
            chunk = norms[i:i + 500]
            placeholders = ",".join("?" for _ in chunk)
            cur = conn.execute(f"DELETE FROM items WHERE url_norm IN ({placeholders})", chunk)
            removed += cur.rowcount
    return removed


def prune_old(days: int) -> int:
    if days <= 0:
        return 0
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    with connect() as conn:
        cur = conn.execute("DELETE FROM items WHERE published < ?", (cutoff,))
        return cur.rowcount


def item_totals() -> dict:
    today = date.today().isoformat()
    with connect() as conn:
        total = conn.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"]
        fresh = conn.execute("SELECT COUNT(*) AS c FROM items WHERE substr(first_seen, 1, 10) = ?", (today,)).fetchone()["c"]
        by_source_rows = conn.execute("SELECT source, COUNT(*) AS c FROM items GROUP BY source").fetchall()
        by_source = {r["source"]: r["c"] for r in by_source_rows}
        topic_rows = conn.execute("SELECT topic_tags FROM items").fetchall()
    by_topic: dict[str, int] = {}
    for r in topic_rows:
        for tag in _json_load(r["topic_tags"], []):
            by_topic[tag] = by_topic.get(tag, 0) + 1
    return {"total": total, "fresh_today": fresh, "by_source": by_source, "by_topic": by_topic}


# ---------------------------------------------------------------------------
# Watchlist
# ---------------------------------------------------------------------------
def list_watchlist() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT id, kind, value, created_at FROM watchlist ORDER BY id ASC").fetchall()
    return [dict(r) for r in rows]


def add_watchlist(kind: str, value: str) -> dict:
    kind = (kind or "").strip().lower()
    value = (value or "").strip()
    if kind not in ("global", "topic"):
        raise ValueError("kind must be 'global' or 'topic'")
    if not value:
        raise ValueError("value is required")
    with connect() as conn:
        existing = conn.execute("SELECT id, kind, value, created_at FROM watchlist WHERE kind = ? AND lower(value) = lower(?)", (kind, value)).fetchone()
        if existing:
            return dict(existing)
        cur = conn.execute("INSERT INTO watchlist (kind, value, created_at) VALUES (?, ?, ?)", (kind, value, now_iso()))
        row = conn.execute("SELECT id, kind, value, created_at FROM watchlist WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def remove_watchlist(entry_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM watchlist WHERE id = ?", (entry_id,))
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Saved links (user bookmarks; snapshot survives filter/retention purges)
# ---------------------------------------------------------------------------
def _saved_row_to_item(row: sqlite3.Row) -> dict:
    item = _json_load(row["payload"], {})
    if not isinstance(item, dict):
        item = {}
    item["saved"] = True
    item["saved_id"] = row["id"]
    item["saved_at"] = row["saved_at"]
    return item


def list_saved() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT id, payload, saved_at FROM saved ORDER BY saved_at DESC, id DESC").fetchall()
    return [_saved_row_to_item(r) for r in rows]


def saved_item_ids() -> set[str]:
    return set(saved_id_map())


def saved_id_map() -> dict[str, int]:
    """items.id -> saved.id for every saved link."""
    with connect() as conn:
        rows = conn.execute("SELECT id, item_id FROM saved").fetchall()
    return {r["item_id"]: r["id"] for r in rows}


def save_item(item_ref: str) -> dict | None:
    """Snapshot a feed item by items.id (or url_norm). Idempotent per url_norm."""
    ref = (item_ref or "").strip()
    if not ref:
        return None
    with connect() as conn:
        row = conn.execute("SELECT * FROM items WHERE id = ? OR url_norm = ?", (ref, ref)).fetchone()
        if not row:
            return None
        d = row_to_item(row)
        url_norm = d["url_norm"]
        existing = conn.execute("SELECT id, payload, saved_at FROM saved WHERE url_norm = ?", (url_norm,)).fetchone()
        if existing:
            return _saved_row_to_item(existing)
        payload = public_item_dict(d)
        payload["extra"] = d.get("extra") or {}
        cur = conn.execute(
            "INSERT INTO saved (url_norm, item_id, payload, saved_at) VALUES (?, ?, ?, ?)",
            (url_norm, d["id"], json.dumps(payload, ensure_ascii=False, default=str), now_iso()),
        )
        saved_row = conn.execute("SELECT id, payload, saved_at FROM saved WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _saved_row_to_item(saved_row)


def remove_saved(saved_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM saved WHERE id = ?", (saved_id,))
        return cur.rowcount > 0


def saved_count() -> int:
    with connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS c FROM saved").fetchone()["c"])


# ---------------------------------------------------------------------------
# Source health
# ---------------------------------------------------------------------------
def record_health_success(name: str, source_type: str, label: str, items: int, duration_ms: int, warnings: list[str] | None = None) -> None:
    stamp = now_iso()
    detail = json.dumps(warnings or [], ensure_ascii=False)
    with connect() as conn:
        existing = conn.execute("SELECT name FROM source_health WHERE name = ?", (name,)).fetchone()
        if existing:
            conn.execute(
                """UPDATE source_health SET source_type=?, label=?, last_success=?, last_attempt=?, last_error='',
                   consecutive_failures=0, last_items=?, last_duration_ms=?, detail=?, updated_at=? WHERE name=?""",
                (source_type, label, stamp, stamp, items, duration_ms, detail, stamp, name),
            )
        else:
            conn.execute(
                """INSERT INTO source_health (name, source_type, label, last_success, last_attempt, last_error,
                   consecutive_failures, last_items, last_duration_ms, detail, updated_at)
                   VALUES (?, ?, ?, ?, ?, '', 0, ?, ?, ?, ?)""",
                (name, source_type, label, stamp, stamp, items, duration_ms, detail, stamp),
            )


def record_health_failure(name: str, source_type: str, label: str, error: str, duration_ms: int) -> None:
    stamp = now_iso()
    with connect() as conn:
        existing = conn.execute("SELECT consecutive_failures FROM source_health WHERE name = ?", (name,)).fetchone()
        if existing:
            conn.execute(
                """UPDATE source_health SET source_type=?, label=?, last_attempt=?, last_error=?,
                   consecutive_failures = consecutive_failures + 1, last_duration_ms=?, updated_at=? WHERE name=?""",
                (source_type, label, stamp, error[:500], duration_ms, stamp, name),
            )
        else:
            conn.execute(
                """INSERT INTO source_health (name, source_type, label, last_success, last_attempt, last_error,
                   consecutive_failures, last_items, last_duration_ms, detail, updated_at)
                   VALUES (?, ?, ?, NULL, ?, ?, 1, 0, ?, '[]', ?)""",
                (name, source_type, label, stamp, error[:500], duration_ms, stamp),
            )


def get_health_rows() -> dict[str, dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM source_health").fetchall()
    out = {}
    for r in rows:
        d = dict(r)
        d["detail"] = _json_load(d.get("detail"), [])
        out[d["name"]] = d
    return out


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------
def create_run(trigger: str, started_at: str) -> int:
    with connect() as conn:
        cur = conn.execute("INSERT INTO runs (started_at, status, trigger) VALUES (?, 'running', ?)", (started_at, trigger))
        return int(cur.lastrowid)


def finish_run(run_id: int, status: str, finished_at: str, duration_ms: int, report: dict) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE runs SET finished_at=?, duration_ms=?, status=?, report_json=? WHERE id=?",
            (finished_at, duration_ms, status, json.dumps(report, ensure_ascii=False, default=str), run_id),
        )


def latest_run(with_report: bool = True) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return None
    d = dict(row)
    report = _json_load(d.pop("report_json", "{}"), {})
    if with_report:
        d["report"] = report
    else:
        d["summary"] = {
            k: report.get(k) for k in (
                "collected", "duplicates_removed", "kept", "excluded_total", "noise_ratio",
                "top10", "items_per_source", "excluded_by_filter", "exclusion_reasons",
                "collectors", "duration_ms",
            )
        } | {"run_id": d.get("id")}
    return d


def runs_count() -> int:
    with connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS c FROM runs").fetchone()["c"])


def mark_stale_runs() -> None:
    """Runs left 'running' from a previous process crash are marked failed."""
    with connect() as conn:
        conn.execute("UPDATE runs SET status='failed', finished_at=? WHERE status='running'", (now_iso(),))
