"""Watchlist hit logic: global terms + per-topic entries."""
from __future__ import annotations

from .textutil import normalize, term_in


def _haystack(item: dict) -> str:
    parts = [
        item.get("title") or "",
        item.get("summary") or "",
        item.get("description") or "",
        " ".join(item.get("matched_keywords") or []),
        " ".join(item.get("topic_tags") or []),
        item.get("author") or "",
        item.get("url") or "",
    ]
    return normalize(" ".join(parts))


def compute_hits(item: dict, entries: list[dict]) -> list[dict]:
    """Return the watchlist entries this item satisfies.

    kind == 'topic'  -> item.topic_tags contains the value (case-insensitive)
    kind == 'global' -> value appears as a term in title/summary/description/
                        matched keywords/tags/author/url.
    """
    if not entries:
        return []
    tags = {str(t).lower() for t in (item.get("topic_tags") or [])}
    hay = None
    matches: list[dict] = []
    for entry in entries:
        kind = entry.get("kind")
        value = str(entry.get("value") or "")
        if not value:
            continue
        if kind == "topic":
            if value.lower() in tags:
                matches.append({"id": entry.get("id"), "kind": kind, "value": value})
        elif kind == "global":
            if hay is None:
                hay = _haystack(item)
            if term_in(hay, value):
                matches.append({"id": entry.get("id"), "kind": kind, "value": value})
    return matches
