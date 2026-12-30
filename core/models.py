"""Shared data contracts and small URL/date helpers."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, fields
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from dateutil import parser as dateutil_parser

SOURCES = ("GITHUB", "X", "BLOG", "CVE")

# Query parameters that never change the identity of a page.
TRACKING_PARAMS = {
    "ref", "ref_src", "ref_url", "source", "fbclid", "gclid", "gbraid", "wbraid",
    "mc_cid", "mc_eid", "igshid", "_hsenc", "_hsmi", "mkt_tok", "vero_id", "oly_enc_id",
    "oly_anon_id", "spm", "sc_channel", "sc_campaign", "sc_medium", "sc_content",
}
TWITTER_HOSTS = {"twitter.com", "www.twitter.com", "mobile.twitter.com", "x.com", "www.x.com", "mobile.x.com"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return utc_now().replace(microsecond=0).isoformat()


def today_str() -> str:
    return utc_now().date().isoformat()


def to_iso_date(value: Any) -> str | None:
    """Parse assorted date shapes into YYYY-MM-DD, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).date().isoformat()
        except Exception:
            return None
    if isinstance(value, (tuple, list)) and value:
        try:
            return datetime(*value[:6]).date().isoformat()
        except Exception:
            return None
    text = str(value).strip()
    if not text:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    try:
        return dateutil_parser.parse(text, fuzzy=True).date().isoformat()
    except Exception:
        return None


def normalize_url(url: str) -> str:
    """Canonical form used for dedupe keys: strip tracking params, fragments,
    trailing slashes, default ports; lowercase scheme/host; drop www."""
    raw = (url or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    try:
        parts = urlsplit(raw)
    except Exception:
        return raw
    scheme = (parts.scheme or "https").lower()
    if scheme not in ("http", "https"):
        return raw
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host in ("twitter.com", "mobile.twitter.com", "mobile.x.com"):
        host = "x.com"
    port = parts.port
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    path = parts.path or ""
    if path.endswith("/") and len(path) > 1:
        path = path.rstrip("/")
    if host == "github.com" and path.endswith(".git"):
        path = path[:-4]
    query_pairs = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        kl = k.lower()
        if kl.startswith("utm_") or kl in TRACKING_PARAMS:
            continue
        if host == "x.com" and kl in ("s", "t"):
            continue
        query_pairs.append((k, v))
    query_pairs.sort()
    query = urlencode(query_pairs)
    return urlunsplit((scheme, netloc, path, query, ""))


def item_id(url_norm: str) -> str:
    return hashlib.sha1(url_norm.encode("utf-8")).hexdigest()[:16]


def extract_domain(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


@dataclass
class Item:
    """Unified item contract shared by collectors, filters, storage and API.

    Required by spec: title, published, url, source, topic_tags,
    matched_keywords, priority_score. The rest is enrichment used by the
    detail drawer, scoring, dedupe and source-health reporting.
    """
    title: str
    published: str
    url: str
    source: str
    topic_tags: list[str] = field(default_factory=list)
    matched_keywords: list[str] = field(default_factory=list)
    priority_score: float = 0.0

    # enrichment
    summary: str = ""
    description: str = ""
    author: str = ""
    domain: str = ""
    stars: int | None = None
    language: str | None = None
    last_updated: str | None = None
    read_time: int | None = None
    has_code_link: bool = False
    sources: list[str] = field(default_factory=list)
    origins: list[str] = field(default_factory=list)
    score_breakdown: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)

    # transient filter bookkeeping (not persisted)
    excluded: bool = False
    exclusion_reason: str = ""
    exclusion_filter: str = ""

    def __post_init__(self) -> None:
        self.title = (self.title or "").strip()
        self.url = (self.url or "").strip()
        self.published = (self.published or "").strip()
        self.source = (self.source or "").upper()
        if not self.domain:
            self.domain = extract_domain(self.url)
        if not self.sources:
            self.sources = [self.source] if self.source else []
        if not self.origins and self.author:
            self.origins = [self.author]
        self.topic_tags = list(dict.fromkeys(self.topic_tags))
        self.matched_keywords = list(dict.fromkeys(self.matched_keywords))
        self.sources = list(dict.fromkeys(self.sources))
        self.origins = list(dict.fromkeys(o for o in self.origins if o))

    @property
    def url_norm(self) -> str:
        return normalize_url(self.url)

    @property
    def id(self) -> str:
        return item_id(self.url_norm)

    def mark_excluded(self, reason: str, filter_name: str = "") -> None:
        self.excluded = True
        self.exclusion_reason = reason
        self.exclusion_filter = filter_name

    def to_dict(self) -> dict:
        out = {}
        for f in fields(self):
            if f.name in ("excluded", "exclusion_reason", "exclusion_filter"):
                continue
            out[f.name] = getattr(self, f.name)
        out["url_norm"] = self.url_norm
        out["id"] = self.id
        return out


def public_item_dict(row: dict) -> dict:
    """Shape a stored item for the API."""
    return {
        "id": row["id"],
        "title": row["title"],
        "published": row["published"],
        "url": row["url"],
        "source": row["source"],
        "sources": row.get("sources") or [row["source"]],
        "origins": row.get("origins") or [],
        "topic_tags": row.get("topic_tags") or [],
        "matched_keywords": row.get("matched_keywords") or [],
        "priority_score": row.get("priority_score", 0),
        "summary": row.get("summary") or "",
        "description": row.get("description") or "",
        "author": row.get("author") or "",
        "domain": row.get("domain") or "",
        "stars": row.get("stars"),
        "language": row.get("language"),
        "last_updated": row.get("last_updated"),
        "read_time": row.get("read_time"),
        "has_code_link": bool(row.get("has_code_link")),
        "score_breakdown": row.get("score_breakdown") or {},
        "first_seen": row.get("first_seen"),
        "last_seen": row.get("last_seen"),
        "archive_url": "https://archive.is/newest/" + row["url"],
    }
