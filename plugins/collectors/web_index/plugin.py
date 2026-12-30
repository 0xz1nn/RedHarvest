"""Web-index collector for researchers without RSS.

Many individual researchers publish on personal sites that never ship a feed.
This collector is the Layer 1/2 bridge for those sites:

  * explicit ``web_index.seeds`` in sources.yaml: listing pages, site roots or
    sitemaps (optionally with ``include`` / ``exclude`` path regexes);
  * feedless sites already in the shared candidate pool (links mined from RSS
    entries, seed repositories and other articles) are explored through
    ``robots.txt`` / sitemap discovery and their homepage link graph;
  * article pages are fetched and parsed for OpenGraph / meta / JSON-LD /
    <time> metadata, body excerpt, tags and language alternates (hreflang), so
    a Turkish default page with an ``/en`` alternate is indexed in English.

Fetched article metadata and per-site discovery state are cached under
``data/cache/web_index_cache.json`` so each sweep only pulls new pages. Every
Item carries the same contract as the RSS collector (source ``BLOG``) and then
flows through the normal filter / scoring / topic / validation pipeline.
"""
from __future__ import annotations

import gzip
import html as html_lib
import json
import posixpath
import re
import threading
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from core import candidates
from core.config import cache_dir, ensure_dirs, load_sources
from core.models import Item, extract_domain, normalize_url, now_iso, to_iso_date, today_str
from core.registry import CollectorPlugin
from core.textutil import normalize, read_time_minutes

UA_CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HTML_HEADER_SETS = [
    {
        "User-Agent": UA_CHROME,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    },
    {"User-Agent": "Mozilla/5.0"},
]
SITEMAP_HEADERS = {
    "User-Agent": UA_CHROME,
    "Accept": "application/xml,text/xml,text/plain;q=0.9,*/*;q=0.8",
}
ARTICLE_HEADERS = HTML_HEADER_SETS[0]

_CODE_LINK_RE = re.compile(r"github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_POC_RE = re.compile(r"\b(poc|proof of concept|exploit code|source code)\b")
_MONTHS = (
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)
_TEXT_DATE_RE = re.compile(
    r"\b(?:(?:" + _MONTHS + r")\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+(?:" + _MONTHS + r")\.?\s+\d{4}|\d{4}-\d{2}-\d{2})\b",
    re.I,
)

ASSET_EXTS = {
    ".css", ".js", ".mjs", ".map", ".json", ".xml", ".txt", ".png", ".jpg", ".jpeg",
    ".gif", ".svg", ".ico", ".webp", ".avif", ".bmp", ".woff", ".woff2", ".ttf",
    ".eot", ".otf", ".mp4", ".webm", ".mp3", ".wav", ".ogg", ".zip", ".tar", ".gz",
    ".7z", ".rar", ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".exe",
    ".dll", ".msi", ".bin", ".iso", ".apk", ".dmg", ".rss", ".atom",
}
NAV_SEGMENTS = {
    "tag", "tags", "category", "categories", "author", "authors", "page", "feed",
    "rss", "atom", "about", "contact", "privacy", "terms", "legal", "login",
    "signin", "signup", "register", "search", "wp-admin", "wp-json", "wp-content",
    "wp-includes", "cdn-cgi", "share", "print", "comments", "account", "profile",
    "cookie", "cookies", "subscribe", "newsletter", "advertise", "impressum",
    "sitemap", "robots.txt", "index", "home",
}
NAV_ANCHORS = {
    "home", "about", "contact", "whoami", "ctf", "ctfs", "tradecraft", "research",
    "blog", "posts", "articles", "writeups", "write-ups", "read more",
    "continue reading", "older posts", "newer posts", "next", "previous", "prev",
    "rss", "subscribe", "login", "archive", "archives", "tags", "categories",
    "more", "view all", "all posts",
}
DEFAULT_IGNORE_HOSTS = [
    "twitter.com", "x.com", "youtube.com", "youtu.be", "linkedin.com", "facebook.com",
    "discord.gg", "discord.com", "reddit.com", "medium.com", "github.com",
    "githubusercontent.com", "google.com", "apple.com", "amazon.com", "w3.org",
    "schema.org", "creativecommons.org", "archive.org", "archive.is",
    "feedburner.com", "doubleclick.net", "gstatic.com", "instagram.com",
    "mastodon.social", "t.me", "tiktok.com", "pinterest.com",
]
DEFAULT_SITEMAP_PATHS = [
    "/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml", "/wp-sitemap.xml",
    "/sitemap1.xml", "/sitemap.xml.gz",
]

_FILE_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Small JSON / text helpers
# ---------------------------------------------------------------------------
def _read_json(path, default):
    try:
        if path.exists():
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data
    except Exception:
        pass
    return default


def _write_json(path, data) -> None:
    ensure_dirs()
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    tmp.replace(path)


def _collapse(text: str) -> str:
    return " ".join((text or "").split())


def _date_from_url(url: str) -> str:
    path = urlsplit(url).path
    m = re.search(r"/(20\d{2})/(\d{1,2})/(\d{1,2})(?:/|$|-)", path)
    if not m:
        m = re.search(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)", path)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return ""
    return ""


def _date_from_text(text: str) -> str:
    if not text:
        return ""
    m = _TEXT_DATE_RE.search(text)
    if not m:
        return ""
    return to_iso_date(m.group(0)) or ""


def _localname(tag: str) -> str:
    return str(tag or "").rsplit("}", 1)[-1].lower()


def _iter_jsonld_objects(data: Any):
    if isinstance(data, list):
        for item in data:
            yield from _iter_jsonld_objects(item)
    elif isinstance(data, dict):
        if "@graph" in data:
            yield from _iter_jsonld_objects(data.get("@graph"))
        yield data


def _jsonld_fields(soup: BeautifulSoup) -> dict:
    """Pull article fields out of the first useful JSON-LD object."""
    article_types = {
        "article", "blogposting", "newsarticle", "techarticle", "report",
        "scholarlyarticle", "socialmediaposting", "reviewnewsarticle",
    }
    best: dict | None = None
    best_score = -1
    for script in soup.find_all("script"):
        if "ld+json" not in (script.get("type") or "").lower():
            continue
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except Exception:
            continue
        for obj in _iter_jsonld_objects(parsed):
            if not isinstance(obj, dict):
                continue
            types = obj.get("@type") or ""
            if isinstance(types, list):
                types = " ".join(str(t) for t in types)
            types_l = str(types).lower()
            is_article = any(t in types_l for t in article_types)
            has_signal = any(k in obj for k in ("headline", "datePublished", "articleBody"))
            if not (is_article or has_signal):
                continue
            score = (2 if is_article else 0) + sum(
                1 for k in ("headline", "datePublished", "author", "description") if obj.get(k)
            )
            if score > best_score:
                best, best_score = obj, score
    if not best:
        return {}
    out: dict[str, Any] = {}

    def _text(val: Any) -> str:
        if isinstance(val, list):
            for v in val:
                t = _text(v)
                if t:
                    return t
            return ""
        if isinstance(val, dict):
            return _text(val.get("name") or val.get("@id") or val.get("url") or "")
        return _collapse(str(val)) if val is not None else ""

    if best.get("headline") or best.get("name"):
        out["title"] = _text(best.get("headline") or best.get("name"))
    if best.get("description"):
        out["description"] = _text(best.get("description"))
    if best.get("datePublished"):
        d = to_iso_date(best.get("datePublished"))
        if d:
            out["published"] = d
    if best.get("dateModified"):
        d = to_iso_date(best.get("dateModified"))
        if d:
            out["modified"] = d
    author = best.get("author")
    if isinstance(author, list) and author:
        author = author[0]
    if isinstance(author, dict):
        author = author.get("name") or author.get("@id") or ""
    if author:
        out["author"] = _collapse(str(author))
    kw = best.get("keywords")
    if isinstance(kw, str):
        out["tags"] = [x.strip() for x in kw.split(",") if x.strip()]
    elif isinstance(kw, list):
        out["tags"] = [str(x).strip() for x in kw if str(x).strip()]
    return out


def _clean_title(raw: str) -> str:
    text = _collapse(raw)
    if not text:
        return ""
    # Strip common "Post title · Site name" / "Post title | Site" suffixes.
    parts = re.split(r"\s+(?:\||[·–—])\s+|\s+-\s+", text, maxsplit=1)
    if len(parts) == 2 and len(parts[0]) >= 12:
        return parts[0].strip()
    return text


def _meta_description(soup: BeautifulSoup, meta_map: dict[str, str]) -> str:
    for key in ("og:description", "description", "twitter:description"):
        value = _collapse(meta_map.get(key, ""))
        if value:
            return value
    return ""


def _extract_body_text(soup: BeautifulSoup, container: Any = None) -> str:
    node = container
    if node is None:
        node = soup.find(
            lambda tag: tag.name in ("article", "main")
            or str(tag.get("role") or "").lower() == "main"
            or any(
                cls in (tag.get("class") or [])
                for cls in ("post-content", "entry-content", "article-content", "post-body", "article-body")
            )
        )
    if node is None:
        node = soup.body or soup
    # Mutating the selected node after metadata/links have been read is safe.
    for tag in node.find_all(
        ["script", "style", "noscript", "svg", "canvas", "nav", "header", "footer",
         "aside", "form", "button", "select", "textarea", "iframe"]
    ):
        tag.decompose()
    text = node.get_text(" ", strip=True)
    return _collapse(html_lib.unescape(text))


def _extract_tags(soup: BeautifulSoup, meta_map: dict[str, str], jsonld: dict) -> list[str]:
    tags: list[str] = []

    def add(val: Any) -> None:
        if not val:
            return
        text = _collapse(str(val))
        if text and len(text) <= 80:
            tags.append(text)

    for val in jsonld.get("tags") or []:
        add(val)
    for key in ("keywords", "news_keywords"):
        for part in re.split(r"[,;]", meta_map.get(key, "")):
            add(part)
    for tag in soup.find_all("meta"):
        if (tag.get("property") or tag.get("name") or "").lower() in ("article:tag", "parsely-tags"):
            add(tag.get("content") or "")
    for a in soup.find_all("a", rel=lambda v: v and "tag" in [str(x).lower() for x in (v if isinstance(v, list) else [v])]):
        add(a.get_text(" ", strip=True))
    seen: set[str] = set()
    out: list[str] = []
    for tag in tags:
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            out.append(tag)
    return out[:25]


def parse_article_html(html_text: str, url: str) -> dict:
    """Extract article metadata from one HTML page (pure, no network)."""
    soup = BeautifulSoup(html_text or "", "html.parser")
    meta_map: dict[str, str] = {}
    for tag in soup.find_all("meta"):
        key = (tag.get("property") or tag.get("name") or "").strip().lower()
        content = tag.get("content")
        if key and content is not None and key not in meta_map:
            meta_map[key] = str(content)
    jsonld = _jsonld_fields(soup)

    # ---- language + hreflang alternates ---------------------------------
    lang = ""
    if soup.html and soup.html.get("lang"):
        lang = str(soup.html.get("lang")).strip().lower().split("-")[0]
    if not lang and meta_map.get("og:locale"):
        lang = meta_map["og:locale"].strip().lower().split("_")[0].split("-")[0]
    alternates: dict[str, str] = {}
    for link in soup.find_all("link", href=True):
        rel = [str(x).lower() for x in (link.get("rel") or [])]
        hreflang = (link.get("hreflang") or "").strip().lower()
        if "alternate" in rel and hreflang:
            alternates[hreflang] = urljoin(url, link["href"])
    for a in soup.find_all("a", href=True):
        hreflang = (a.get("hreflang") or "").strip().lower()
        if hreflang and hreflang not in alternates:
            alternates[hreflang] = urljoin(url, a["href"])

    # ---- title ----------------------------------------------------------
    h1 = soup.find("h1")
    title = ""
    for candidate in (
        meta_map.get("og:title", ""),
        jsonld.get("title", ""),
        meta_map.get("twitter:title", ""),
        h1.get_text(" ", strip=True) if h1 else "",
        soup.title.get_text(" ", strip=True) if soup.title else "",
    ):
        cleaned = _collapse(candidate)
        if cleaned:
            title = _clean_title(cleaned)
            if title:
                break

    # ---- description ----------------------------------------------------
    meta_desc = _meta_description(soup, meta_map)
    if not meta_desc and jsonld.get("description"):
        meta_desc = _collapse(jsonld["description"])

    # ---- dates ----------------------------------------------------------
    published = ""
    for key in (
        "article:published_time", "og:article:published_time", "datepublished",
        "article:published", "publish-date", "pubdate", "date", "dc.date.issued",
        "citation_publication_date", "sailthru.date",
    ):
        if meta_map.get(key):
            published = to_iso_date(meta_map[key]) or ""
            if published:
                break
    if not published and jsonld.get("published"):
        published = str(jsonld["published"])
    if not published:
        for time_tag in soup.find_all("time"):
            dt_attr = time_tag.get("datetime") or time_tag.get_text(" ", strip=True)
            if dt_attr:
                d = to_iso_date(dt_attr)
                if d:
                    published = d
                    break
    if not published:
        published = _date_from_url(url)

    modified = ""
    for key in ("article:modified_time", "og:updated_time", "datemodified", "last-modified"):
        if meta_map.get(key):
            modified = to_iso_date(meta_map[key]) or ""
            if modified:
                break
    if not modified and jsonld.get("modified"):
        modified = str(jsonld["modified"])
    if not modified:
        modified = published

    # ---- author ---------------------------------------------------------
    author = ""
    for key in ("author", "article:author", "parsely-author", "sailthru.author", "twitter:creator"):
        val = _collapse(meta_map.get(key, ""))
        if val and not val.startswith(("http://", "https://")):
            author = val.lstrip("@")
            break
    if not author and jsonld.get("author"):
        author = str(jsonld["author"])
    if not author:
        rel_author = soup.find("a", rel=lambda v: v and "author" in [str(x).lower() for x in (v if isinstance(v, list) else [v])])
        if rel_author:
            author = _collapse(rel_author.get_text(" ", strip=True))

    # ---- body / links / code markers -----------------------------------
    container = soup.find("article")
    if container is None:
        container = soup.find(
            lambda tag: tag.name == "main"
            or str(tag.get("role") or "").lower() == "main"
            or any(
                cls in (tag.get("class") or [])
                for cls in ("post-content", "entry-content", "article-content", "post-body", "article-body")
            )
        )
    links: list[str] = []
    seen_links: set[str] = set()
    for a in soup.find_all("a", href=True):
        raw = a.get("href", "").strip()
        if not raw or raw.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urljoin(url, raw)
        if not full.startswith(("http://", "https://")):
            continue
        if full not in seen_links:
            seen_links.add(full)
            links.append(full)
    has_pre = bool(soup.find(["pre", "code"]))
    has_code = bool(
        has_pre
        or any(_CODE_LINK_RE.search(link) for link in links)
    )
    tags = _extract_tags(soup, meta_map, jsonld)
    canonical = ""
    for link_tag in soup.find_all("link", href=True):
        rel = [str(x).lower() for x in (link_tag.get("rel") or [])]
        if "canonical" in rel:
            canonical = urljoin(url, link_tag["href"])
            break
    if not canonical:
        canonical = meta_map.get("og:url", "")

    body_text = _extract_body_text(soup, container)
    body_excerpt = body_text[:1800]
    # Prefer the author's own summary/meta description: it is concise and
    # accurate, and avoids dragging whole article prose (which often contains
    # words like "practice" or "notes") into the noise filters. Fall back to
    # the opening article text only when the meta description is missing/thin.
    if len(meta_desc) >= 60:
        description = meta_desc[:600]
    elif meta_desc:
        description = (meta_desc + " - " + body_excerpt[:600]).strip()[:700]
    else:
        description = body_excerpt[:800]
    if not has_code:
        hay = normalize(description)
        has_code = bool(_CODE_LINK_RE.search(description) or _POC_RE.search(hay))

    return {
        "title": title,
        "description": description,
        "meta_description": meta_desc,
        "published": published,
        "modified": modified or published,
        "author": author,
        "tags": tags,
        "lang": lang,
        "alternates": alternates,
        "canonical": canonical,
        "has_code_link": has_code,
        "read_time": read_time_minutes(body_text),
        "body_excerpt": body_excerpt[:600],
        "links": links[:60],
    }


# ---------------------------------------------------------------------------
# Listing / sitemap parsing (pure)
# ---------------------------------------------------------------------------
def _scope_prefix_for(base_url: str, has_include: bool) -> str:
    """Listing URL /tradecraft means articles live under /tradecraft/... ."""
    if has_include:
        return ""
    path = urlsplit(base_url).path or ""
    path = path.strip()
    if path in ("", "/"):
        return ""
    if not path.startswith("/"):
        path = "/" + path
    # A listing URL with a file extension is not a section prefix.
    if posixpath.splitext(path)[1]:
        return ""
    return path.rstrip("/") + "/"


def _regex_list(values: Any) -> list[re.Pattern]:
    out: list[re.Pattern] = []
    for val in values or []:
        try:
            out.append(re.compile(str(val), re.I))
        except re.error:
            continue
    return out


def _path_allowed(path: str, include: list[re.Pattern], exclude: list[re.Pattern]) -> bool:
    if include and not any(rx.search(path) for rx in include):
        return False
    if exclude and any(rx.search(path) for rx in exclude):
        return False
    return True


def _is_nav_or_asset(path: str, url: str) -> bool:
    path_l = (path or "/").lower()
    ext = posixpath.splitext(path_l.rstrip("/"))[1]
    if ext in ASSET_EXTS:
        return True
    segments = [seg for seg in path_l.split("/") if seg]
    for seg in segments:
        if seg in NAV_SEGMENTS:
            return True
    return False


def extract_listing_links(
    html_text: str,
    base_url: str,
    include: list | None = None,
    exclude: list | None = None,
    max_links: int = 40,
) -> list[dict]:
    """Extract likely article links from a listing/index page."""
    soup = BeautifulSoup(html_text or "", "html.parser")
    base_host = extract_domain(base_url)
    include_rx = _regex_list(include)
    exclude_rx = _regex_list(exclude)
    scope = _scope_prefix_for(base_url, bool(include_rx))
    base_path = (urlsplit(base_url).path or "/").rstrip("/") or "/"
    out: list[dict] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        raw = a.get("href", "").strip()
        if not raw or raw.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        full = urljoin(base_url, raw)
        try:
            parts = urlsplit(full)
        except Exception:
            continue
        if parts.scheme not in ("http", "https"):
            continue
        if extract_domain(full) != base_host:
            continue
        path = parts.path or "/"
        path_l = path.lower()
        if path_l.rstrip("/") in ("", base_path.lower()):
            continue
        if scope and not path_l.startswith(scope.lower()):
            continue
        if _is_nav_or_asset(path, full):
            continue
        if not _path_allowed(path, include_rx, exclude_rx):
            continue
        norm = normalize_url(full)
        if not norm or norm in seen:
            continue
        anchor = _collapse(a.get_text(" ", strip=True))
        if not scope and not include_rx:
            if anchor.lower() in NAV_ANCHORS:
                continue
        parent = a.find_parent(["article", "li"]) or a.parent
        context = _collapse(parent.get_text(" ", strip=True))[:300] if parent else anchor[:300]
        seen.add(norm)
        out.append({"url": norm, "anchor": anchor[:200], "context": context})
        if len(out) >= max_links:
            break
    return out


def parse_sitemap_document(content: Any, base_url: str = "") -> dict:
    """Parse a sitemap urlset / sitemapindex / plain-text sitemap.

    Returns ``{"kind": "urlset"|"sitemapindex"|"text"|"unknown",
               "urls": [{"loc", "lastmod"}], "sitemaps": [{"loc", "lastmod"}]}``.
    """
    result: dict[str, Any] = {"kind": "unknown", "urls": [], "sitemaps": []}
    if isinstance(content, bytes):
        if content[:2] == b"\x1f\x8b":
            try:
                content = gzip.decompress(content)
            except Exception:
                return result
        text = content.decode("utf-8", errors="replace")
    else:
        text = str(content or "")
    text = text.lstrip("\ufeff").strip()
    if not text:
        return result

    # ---- XML sitemap ----------------------------------------------------
    if text.startswith("<") or "<urlset" in text[:600].lower() or "<sitemapindex" in text[:600].lower():
        root = None
        try:
            root = ET.fromstring(text)
        except Exception:
            root = None
        if root is not None:
            root_name = _localname(root.tag)
            if root_name == "sitemapindex":
                result["kind"] = "sitemapindex"
                for child in root:
                    if _localname(child.tag) != "sitemap":
                        continue
                    loc = lastmod = ""
                    for sub in child:
                        nm = _localname(sub.tag)
                        if nm == "loc" and sub.text:
                            loc = html_lib.unescape(sub.text.strip())
                        elif nm == "lastmod" and sub.text:
                            lastmod = to_iso_date(sub.text.strip()) or ""
                    if loc.startswith(("http://", "https://")):
                        result["sitemaps"].append({"loc": loc, "lastmod": lastmod})
                return result
            if root_name in ("urlset", "url"):
                result["kind"] = "urlset"
                nodes = list(root) if root_name == "urlset" else [root]
                for child in nodes:
                    if _localname(child.tag) != "url":
                        continue
                    loc = lastmod = ""
                    for sub in child:
                        nm = _localname(sub.tag)
                        if nm == "loc" and sub.text:
                            loc = html_lib.unescape(sub.text.strip())
                        elif nm == "lastmod" and sub.text:
                            lastmod = to_iso_date(sub.text.strip()) or ""
                    if loc.startswith(("http://", "https://")):
                        result["urls"].append({"loc": loc, "lastmod": lastmod})
                return result
        # Regex fallback for slightly malformed or namespaced XML.
        low = text[:1000].lower()
        blocks = re.findall(r"<(?:[a-z0-9]+:)?sitemap\b[^>]*>(.*?)</(?:[a-z0-9]+:)?sitemap>", text, re.I | re.S)
        if "<sitemapindex" in low or blocks:
            result["kind"] = "sitemapindex"
            for block in blocks:
                m = re.search(r"<(?:[a-z0-9]+:)?loc[^>]*>\s*([^<]+?)\s*</", block, re.I)
                lm = re.search(r"<(?:[a-z0-9]+:)?lastmod[^>]*>\s*([^<]+?)\s*</", block, re.I)
                if m:
                    loc = html_lib.unescape(m.group(1).strip())
                    if loc.startswith(("http://", "https://")):
                        result["sitemaps"].append({"loc": loc, "lastmod": to_iso_date(lm.group(1)) if lm else ""})
            return result
        if "<urlset" in low or "<loc" in text.lower():
            result["kind"] = "urlset"
            blocks = re.findall(r"<(?:[a-z0-9]+:)?url\b[^>]*>(.*?)</(?:[a-z0-9]+:)?url>", text, re.I | re.S)
            if not blocks:
                blocks = [text]
            for block in blocks:
                m = re.search(r"<(?:[a-z0-9]+:)?loc[^>]*>\s*([^<]+?)\s*</", block, re.I)
                lm = re.search(r"<(?:[a-z0-9]+:)?lastmod[^>]*>\s*([^<]+?)\s*</", block, re.I)
                if m:
                    loc = html_lib.unescape(m.group(1).strip())
                    if loc.startswith(("http://", "https://")):
                        result["urls"].append({"loc": loc, "lastmod": to_iso_date(lm.group(1)) if lm else ""})
            return result

    # ---- plain-text sitemap --------------------------------------------
    lines = [ln.strip() for ln in text.splitlines() if ln.strip().startswith(("http://", "https://"))]
    if lines:
        result["kind"] = "text"
        result["urls"] = [{"loc": ln, "lastmod": ""} for ln in lines]
        return result
    return result


# ---------------------------------------------------------------------------
# Collector
# ---------------------------------------------------------------------------
class WebIndexCollector(CollectorPlugin):
    name = "web_index"
    source = "BLOG"

    def __init__(self) -> None:
        self.last_errors: list[str] = []

    # ------------------------------------------------------------------ fetch
    def fetch(self, config: dict, since: date) -> list[Item]:
        self.last_errors = []
        ensure_dirs()
        timeout = float(config.get("timeout", 15))
        max_workers = max(1, int(config.get("max_workers", 6)))
        max_sites = max(1, int(config.get("max_sites_per_run", 32)))
        max_articles_total = max(1, int(config.get("max_articles_total", 80)))
        max_fetch_pages = max(1, int(config.get("max_fetch_pages_per_run", 90)))
        article_cache_days = int(config.get("article_cache_days", 7))
        site_cache_days = int(config.get("site_cache_days", 3))
        candidate_cache_days = int(config.get("candidate_cache_days", 14))
        prefer_lang = str(config.get("prefer_lang", "en") or "").strip().lower()
        max_child_sitemaps = max(1, int(config.get("max_child_sitemaps", 6)))
        max_sitemap_urls = max(1, int(config.get("max_sitemap_urls", 400)))
        sitemap_paths = list(config.get("sitemap_paths") or DEFAULT_SITEMAP_PATHS)
        sitemap_probe_timeout = float(config.get("sitemap_probe_timeout", 6))
        ref_cfg = config.get("reference_expansion") or {}
        if not isinstance(ref_cfg, dict):
            ref_cfg = {}

        cache_path = cache_dir() / "web_index_cache.json"
        with _FILE_LOCK:
            cache = _read_json(cache_path, {})
        if not isinstance(cache, dict):
            cache = {}
        articles_cache: dict = cache.get("articles") if isinstance(cache.get("articles"), dict) else {}
        sites_state: dict = cache.get("sites") if isinstance(cache.get("sites"), dict) else {}
        candidates_state: dict = cache.get("candidates") if isinstance(cache.get("candidates"), dict) else {}

        seed_targets = self._build_seed_targets(config)
        candidate_targets = self._build_candidate_targets(
            config, sites_state, candidates_state, candidate_cache_days, limit=max_sites
        )
        targets = (seed_targets + candidate_targets)[:max_sites]

        if not targets:
            return []

        errors: list[str] = []
        discovered: list[dict] = []
        site_stats = {"seed_ok": 0, "seed_failed": 0, "candidate_ok": 0, "candidate_failed": 0}
        now_stamp = now_iso()

        with httpx.Client(
            timeout=httpx.Timeout(timeout, connect=10),
            follow_redirects=True,
            headers=ARTICLE_HEADERS,
        ) as client:
            # ---- Stage A: discovery (listing pages + sitemaps) -----------
            def _discover(target: dict) -> dict:
                return self._discover_target(
                    client, target, since, config,
                    sitemap_paths, sitemap_probe_timeout, max_child_sitemaps,
                    max_sitemap_urls, sites_state, site_cache_days,
                )

            discovery_results: dict[int, dict] = {}
            with ThreadPoolExecutor(max_workers=min(max_workers, len(targets))) as pool:
                futs = {pool.submit(_discover, idx_target[1]): idx_target[0] for idx_target in enumerate(targets)}
                for fut in as_completed(futs):
                    idx = futs[fut]
                    target = targets[idx]
                    try:
                        res = fut.result()
                    except Exception as exc:
                        res = {
                            "links": [], "ok": False, "error": f"{type(exc).__name__}: {str(exc)[:100]}",
                            "warnings": [], "sitemaps": [],
                        }
                    discovery_results[idx] = res
                    if target.get("kind") == "candidate":
                        key = target["site_key"]
                        entry = candidates_state.get(key) if isinstance(candidates_state.get(key), dict) else {}
                        entry["crawled_at"] = now_stamp
                        entry["status"] = "ok" if res.get("ok") else "error"
                        entry["note"] = (res.get("error") or "")[:120]
                        candidates_state[key] = entry
                    if res.get("ok"):
                        site_stats["seed_ok" if target["kind"] == "seed" else "candidate_ok"] += 1
                    else:
                        site_stats["seed_failed" if target["kind"] == "seed" else "candidate_failed"] += 1
                        if res.get("error"):
                            errors.append(f"{target['name']}: {res['error']}")
                    errors.extend(res.get("warnings") or [])

            # Preserve deterministic order (seed order, then discovery link order).
            for idx in range(len(targets)):
                res = discovery_results.get(idx) or {}
                links = res.get("links") or []
                for link in links:
                    link["site"] = targets[idx]
                    discovered.append(link)

        if site_stats["seed_failed"] and not site_stats["seed_ok"] and not site_stats["candidate_ok"]:
            first = errors[0] if errors else "unknown"
            self.last_errors = errors[:12]
            raise RuntimeError(f"all {site_stats['seed_failed']} web-index seed sites failed; first: {first}")

        # Dedupe discovered article URLs (first occurrence wins).
        seen_urls: set[str] = set()
        candidate_links: list[dict] = []
        for link in discovered:
            key = normalize_url(link.get("url", ""))
            if not key or key in seen_urls:
                continue
            seen_urls.add(key)
            link["url"] = key
            candidate_links.append(link)
            if len(candidate_links) >= max_articles_total:
                break

        if not candidate_links:
            self._save_cache(cache_path, articles_cache, sites_state, candidates_state, article_cache_days)
            self.last_errors = errors[:12]
            return []

        # ---- Stage B: article metadata (cache first, then concurrent fetch)
        now_dt = datetime.now(timezone.utc)
        article_fresh_cutoff = now_dt - timedelta(days=article_cache_days)
        cached_meta: dict[str, dict] = {}
        fetch_queue: list[dict] = []
        for link in candidate_links:
            key = link["url"]
            entry = articles_cache.get(key)
            fresh = False
            if isinstance(entry, dict) and isinstance(entry.get("meta"), dict):
                try:
                    fetched = datetime.fromisoformat(str(entry.get("fetched_at", "")).replace("Z", "+00:00"))
                    if fetched.tzinfo is None:
                        fetched = fetched.replace(tzinfo=timezone.utc)
                    fresh = fetched >= article_fresh_cutoff
                except Exception:
                    fresh = False
            if fresh:
                cached_meta[key] = entry["meta"]
            elif len(fetch_queue) < max_fetch_pages:
                fetch_queue.append(link)

        fetched_results: dict[str, dict] = {}
        network_errors: dict[str, str] = {}
        fetched_links: dict[str, list[str]] = {}
        if fetch_queue:
            with httpx.Client(
                timeout=httpx.Timeout(timeout, connect=10),
                follow_redirects=True,
                headers=ARTICLE_HEADERS,
            ) as client:
                def _fetch(link: dict) -> dict:
                    return self._fetch_article(client, link, prefer_lang, timeout)

                with ThreadPoolExecutor(max_workers=min(max_workers, len(fetch_queue))) as pool:
                    futs = {pool.submit(_fetch, link): link for link in fetch_queue}
                    for fut in as_completed(futs):
                        link = futs[fut]
                        key = link["url"]
                        try:
                            res = fut.result()
                        except Exception as exc:
                            res = {"error": f"{type(exc).__name__}: {str(exc)[:100]}"}
                        if res.get("meta"):
                            meta = res["meta"]
                            fetched_links[key] = meta.pop("links", []) or []
                            fetched_results[key] = meta
                            articles_cache[key] = {"fetched_at": now_stamp, "meta": meta}
                        else:
                            network_errors[key] = res.get("error") or "unavailable"

        # Merge cached + freshly fetched metadata.
        all_meta: dict[str, dict] = {}
        all_meta.update(cached_meta)
        all_meta.update(fetched_results)

        # ---- Build Items ---------------------------------------------------
        since_iso = since.isoformat()
        today_iso = today_str()
        items: list[Item] = []
        seen_final: set[str] = set()
        for link in candidate_links:
            key = link["url"]
            meta = all_meta.get(key)
            if not meta:
                err = network_errors.get(key)
                if err:
                    errors.append(f"{link['site']['name']}: {key} ({err})")
                continue
            final_url = normalize_url(meta.get("final_url") or key)
            if not final_url or final_url in seen_final:
                continue
            title = _collapse(meta.get("title") or "")
            if not title:
                continue
            published = str(meta.get("published") or "")
            inferred = ""
            if not published:
                published = (
                    str(link.get("lastmod") or "")
                    or _date_from_text(link.get("anchor") or "")
                    or _date_from_text(link.get("context") or "")
                    or _date_from_url(final_url)
                    or today_iso
                )
                inferred = "date_inferred"
            if published < since_iso:
                continue
            site = link["site"]
            description = str(meta.get("description") or "")[:1500]
            tags = [str(t) for t in (meta.get("tags") or []) if str(t).strip()]
            extra: dict[str, Any] = {
                "feed": site["name"],
                "feed_url": site.get("url", ""),
                "feed_tags": tags,
                "web_index": True,
                "page_lang": meta.get("lang", ""),
                "discovered_from": site.get("kind", "seed"),
            }
            if inferred:
                extra["date_inferred"] = "crawl_date"
            if link.get("context"):
                extra["index_context"] = link["context"][:300]
            item = Item(
                title=title,
                published=published[:10],
                url=final_url,
                source="BLOG",
                description=description,
                author=str(meta.get("author") or site["name"]),
                last_updated=str(meta.get("modified") or published)[:10] or None,
                read_time=int(meta.get("read_time") or 0) or None,
                has_code_link=bool(meta.get("has_code_link")),
                origins=[site["name"]],
                extra=extra,
            )
            seen_final.add(final_url)
            items.append(item)

        # ---- Reference expansion: article links -> candidate pool ----------
        if ref_cfg.get("enabled", True) and fetched_links:
            ignore_hosts = [str(h).lower() for h in (ref_cfg.get("ignore_domains") or DEFAULT_IGNORE_HOSTS)]
            source_hosts = {
                extract_domain(str(link.get("site", {}).get("url") or ""))
                for link in candidate_links
            }
            source_hosts |= self._known_feed_hosts()
            per_article = int(ref_cfg.get("max_links_per_article", ref_cfg.get("max_links_per_entry", 4)))
            max_refs = int(ref_cfg.get("max_candidates_per_run", 40))
            refs: list[str] = []
            for links in fetched_links.values():
                local = 0
                for ref in links:
                    if not ref.startswith(("http://", "https://")):
                        continue
                    host = extract_domain(ref)
                    if not host or host in source_hosts:
                        continue
                    if any(host == h or host.endswith("." + h) for h in ignore_hosts):
                        continue
                    ext = posixpath.splitext(urlsplit(ref).path.lower())[1]
                    if ext in ASSET_EXTS:
                        continue
                    if ref not in refs:
                        refs.append(ref)
                        local += 1
                    if local >= per_article or len(refs) >= max_refs:
                        break
                if len(refs) >= max_refs:
                    break
            if refs:
                try:
                    candidates.add_sites(refs, origin="web_index")
                except Exception:
                    pass

        # ---- Persist caches -------------------------------------------------
        self._save_cache(cache_path, articles_cache, sites_state, candidates_state, article_cache_days)
        self.last_errors = list(dict.fromkeys(errors))[:12]
        return items

    # -------------------------------------------------------------- targets
    def _build_seed_targets(self, config: dict) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        for idx, raw in enumerate(config.get("seeds") or []):
            if isinstance(raw, str):
                entry = {"url": raw}
            elif isinstance(raw, dict):
                entry = dict(raw)
            else:
                continue
            url = str(entry.get("url") or "").strip()
            sitemap = entry.get("sitemap")
            if not url and isinstance(sitemap, str):
                url = sitemap.strip()
                sitemap = False
            if not url or not url.startswith(("http://", "https://")):
                continue
            key = normalize_url(url)
            if not key or key in seen:
                continue
            seen.add(key)
            name = str(entry.get("name") or extract_domain(url) or f"site-{idx + 1}").strip()
            target = {
                "kind": "seed",
                "name": name,
                "url": url,
                "site_key": candidates.site_key(url) or url,
                "include": list(entry.get("include") or []),
                "exclude": list(entry.get("exclude") or []),
                "sitemap": sitemap,
                "max_links": int(entry.get("max_links") or config.get("max_articles_per_site", 30)),
                "probe_sitemap": bool(entry.get("probe_sitemap", False)),
            }
            out.append(target)
        return out

    def _build_candidate_targets(self, config: dict, sites_state: dict, candidates_state: dict,
                                 candidate_cache_days: int, limit: int) -> list[dict]:
        if not config.get("explore_candidates", True):
            return []
        max_candidates = min(
            int(config.get("max_candidates_per_run", 6)),
            max(0, limit - len(self._build_seed_targets(config))),
        )
        if max_candidates <= 0:
            return []
        known_feed_hosts = self._known_feed_hosts()
        seed_hosts = {extract_domain(str(s.get("url") or "")) for s in self._build_seed_targets(config)}
        cutoff = (datetime.now(timezone.utc) - timedelta(days=candidate_cache_days)).isoformat()
        out: list[dict] = []
        try:
            pool = candidates.pending_sites(500, 3650)
        except Exception:
            pool = []
        for entry in pool:
            if len(out) >= max_candidates:
                break
            key = str(entry.get("url") or "")
            host = extract_domain(key)
            if not host or host in seed_hosts or host in known_feed_hosts:
                continue
            state = candidates_state.get(key)
            if isinstance(state, dict):
                crawled = str(state.get("crawled_at") or "")
                if state.get("status") in ("ok", "error") and crawled >= cutoff:
                    continue
            out.append({
                "kind": "candidate",
                "name": host,
                "url": key,
                "site_key": key,
                "include": [],
                "exclude": [],
                "sitemap": None,
                "max_links": int(config.get("max_articles_per_candidate_site", 10)),
                "probe_sitemap": True,
            })
        return out

    def _known_feed_hosts(self) -> set[str]:
        hosts: set[str] = set()
        try:
            rss_cfg = load_sources().get("rss", {}) or {}
            for feed in rss_cfg.get("feeds") or []:
                if isinstance(feed, dict) and feed.get("url"):
                    host = extract_domain(str(feed["url"]))
                    if host:
                        hosts.add(host.removeprefix("www."))
        except Exception:
            pass
        try:
            discovered = _read_json(cache_dir() / "discovered_feeds.json", [])
            if isinstance(discovered, list):
                for entry in discovered:
                    if isinstance(entry, dict) and entry.get("url"):
                        host = extract_domain(str(entry["url"]))
                        if host:
                            hosts.add(host.removeprefix("www."))
        except Exception:
            pass
        return hosts

    # ------------------------------------------------------------ discovery
    def _discover_target(self, client: httpx.Client, target: dict, since: date, config: dict,
                         sitemap_paths: list[str], sitemap_probe_timeout: float,
                         max_child_sitemaps: int, max_sitemap_urls: int,
                         sites_state: dict, site_cache_days: int) -> dict:
        """Discover article links for one seed/site (listing + optional sitemap)."""
        warnings: list[str] = []
        links: list[dict] = []
        listing_ok = False
        sitemap_ok = False
        sitemap_urls: list[str] = []
        seed_url = target["url"]
        entry = target
        sitemap_cfg = entry.get("sitemap")
        path = (urlsplit(seed_url).path or "/").strip()
        is_listing_url = not path.lower().endswith((".xml", ".xml.gz", ".txt"))
        explicit_sitemap = isinstance(sitemap_cfg, str) and sitemap_cfg.startswith(("http://", "https://"))
        want_sitemap = explicit_sitemap or sitemap_cfg is True or bool(
            entry.get("probe_sitemap") and sitemap_cfg is not False
        ) or (entry.get("kind") == "candidate" and sitemap_cfg is not False)

        # ---- listing page --------------------------------------------------
        if is_listing_url and not explicit_sitemap:
            res = self._fetch_html(client, seed_url)
            if res.get("text"):
                listing_ok = True
                found = extract_listing_links(
                    res["text"], res.get("url") or seed_url, entry.get("include"),
                    entry.get("exclude"), entry.get("max_links", 30),
                )
                for link in found:
                    link["site"] = target
                links.extend(found)
            else:
                warnings.append(f"{target['name']} listing: {res.get('error') or 'unavailable'}")

        # ---- sitemap discovery --------------------------------------------
        site_key = target.get("site_key") or candidates.site_key(seed_url) or seed_url
        state = sites_state.get(site_key)
        if not isinstance(state, dict):
            state = {}
        state_cutoff = (datetime.now(timezone.utc) - timedelta(days=site_cache_days)).isoformat()
        if want_sitemap and not explicit_sitemap:
            cached_sitemaps = state.get("sitemaps") if isinstance(state.get("sitemaps"), list) else None
            checked_at = str(state.get("sitemaps_checked_at") or "")
            if cached_sitemaps is not None and checked_at >= state_cutoff:
                sitemap_urls = [str(u) for u in cached_sitemaps if u]
            else:
                root = f"{urlsplit(seed_url).scheme}://{urlsplit(seed_url).netloc}"
                sitemap_urls = self._discover_sitemaps(client, root, sitemap_paths, sitemap_probe_timeout)
                state["sitemaps"] = sitemap_urls
                state["sitemaps_checked_at"] = now_iso()
                sites_state[site_key] = state
        if explicit_sitemap:
            sitemap_urls = [str(sitemap_cfg)]

        if sitemap_urls:
            sm_links, sm_ok, sm_warnings = self._crawl_sitemaps(
                client, sitemap_urls, since, max_child_sitemaps, max_sitemap_urls,
                target, sitemap_probe_timeout,
            )
            sitemap_ok = bool(sm_ok)
            warnings.extend(sm_warnings)
            links.extend(sm_links)
        elif want_sitemap and not explicit_sitemap and not listing_ok:
            warnings.append(f"{target['name']}: no sitemap found")
        elif explicit_sitemap and not sitemap_urls:
            warnings.append(f"{target['name']}: empty sitemap URL")

        ok = listing_ok or sitemap_ok

        # Apply the per-site cap.
        max_links = int(entry.get("max_links") or 30)
        links = links[:max_links]
        # Dedupe within the site.
        deduped: list[dict] = []
        seen: set[str] = set()
        for link in links:
            u = normalize_url(link.get("url", ""))
            if u and u not in seen:
                seen.add(u)
                link["url"] = u
                deduped.append(link)
        prev_state = sites_state.get(site_key)
        if isinstance(prev_state, dict):
            state = {**prev_state, **state}
        state["last_crawl"] = now_iso()
        state["last_links"] = len(deduped)
        sites_state[site_key] = state
        return {
            "links": deduped,
            "ok": ok,
            "error": "" if ok else (warnings[0] if warnings else "no content"),
            "warnings": warnings,
            "sitemaps": sitemap_urls,
        }

    def _fetch_html(self, client: httpx.Client, url: str) -> dict:
        last_err = ""
        for headers in HTML_HEADER_SETS:
            try:
                r = client.get(url, headers=headers)
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {str(exc)[:80]}"
                continue
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}"
                continue
            if not r.content:
                last_err = "empty response"
                continue
            ctype = (r.headers.get("content-type") or "").lower()
            if ctype and not any(x in ctype for x in ("html", "xml", "text/plain")):
                last_err = f"content-type {ctype.split(';')[0]}"
                continue
            return {"url": str(r.url), "text": r.text, "error": ""}
        return {"url": url, "text": "", "error": last_err or "unavailable"}

    def _discover_sitemaps(self, client: httpx.Client, root_url: str, sitemap_paths: list[str],
                           timeout: float) -> list[str]:
        """Find sitemap URLs via robots.txt Sitemap lines, then common probes."""
        found: list[str] = []
        try:
            r = client.get(root_url.rstrip("/") + "/robots.txt", headers=SITEMAP_HEADERS,
                           timeout=httpx.Timeout(timeout, connect=6))
            if r.status_code == 200 and r.content:
                for m in re.finditer(r"(?im)^\s*sitemap:\s*(\S+)", r.text):
                    loc = m.group(1).strip().rstrip(";,")
                    if loc.startswith(("http://", "https://")) and loc not in found:
                        found.append(loc)
        except Exception:
            pass
        if found:
            return found[:3]
        for path in sitemap_paths:
            url = root_url.rstrip("/") + (path if str(path).startswith("/") else "/" + str(path))
            try:
                r = client.get(url, headers=SITEMAP_HEADERS, timeout=httpx.Timeout(timeout, connect=6))
            except Exception:
                continue
            if r.status_code != 200 or not r.content:
                continue
            doc = parse_sitemap_document(r.content, url)
            if doc.get("kind") in ("urlset", "sitemapindex", "text"):
                found.append(url)
                break
        return found

    def _crawl_sitemaps(self, client: httpx.Client, sitemap_urls: list[str], since: date,
                        max_child_sitemaps: int, max_urls: int, target: dict,
                        timeout: float) -> tuple[list[dict], bool, list[str]]:
        warnings: list[str] = []
        entries: list[dict] = []
        seen_urls: set[str] = set()
        include_rx = _regex_list(target.get("include"))
        exclude_rx = _regex_list(target.get("exclude"))
        scope = _scope_prefix_for(target.get("url", ""), bool(include_rx)) if target.get("kind") == "seed" else ""
        since_iso = since.isoformat()
        fetched_any = False

        def _fetch_doc(url: str) -> dict | None:
            try:
                r = client.get(url, headers=SITEMAP_HEADERS, timeout=httpx.Timeout(timeout, connect=6))
            except Exception as exc:
                warnings.append(f"{target['name']} sitemap: {type(exc).__name__}: {str(exc)[:60]}")
                return None
            if r.status_code != 200 or not r.content:
                warnings.append(f"{target['name']} sitemap: HTTP {r.status_code}")
                return None
            doc = parse_sitemap_document(r.content, url)
            if doc.get("kind") == "unknown":
                warnings.append(f"{target['name']} sitemap: not a sitemap")
                return None
            return doc

        pending = list(sitemap_urls)
        visited: set[str] = set()
        child_count = 0
        while pending and len(entries) < max_urls:
            sm_url = pending.pop(0)
            if sm_url in visited:
                continue
            visited.add(sm_url)
            doc = _fetch_doc(sm_url)
            if not doc:
                continue
            fetched_any = True
            if doc["kind"] == "sitemapindex":
                children = list(doc.get("sitemaps") or [])
                if any(c.get("lastmod") for c in children):
                    children.sort(key=lambda c: c.get("lastmod") or "", reverse=True)
                for child in children:
                    if child_count >= max_child_sitemaps:
                        break
                    loc = child.get("loc")
                    if loc and loc not in visited:
                        pending.append(loc)
                        child_count += 1
                continue
            for entry in doc.get("urls") or []:
                loc = str(entry.get("loc") or "").strip()
                lastmod = str(entry.get("lastmod") or "")
                if not loc.startswith(("http://", "https://")):
                    continue
                if lastmod and lastmod < since_iso:
                    continue
                try:
                    parts = urlsplit(loc)
                except Exception:
                    continue
                if extract_domain(loc) != extract_domain(target.get("url", "")):
                    continue
                if scope and not parts.path.lower().startswith(scope.lower()):
                    continue
                if _is_nav_or_asset(parts.path or "/", loc):
                    continue
                if not _path_allowed(parts.path or "/", include_rx, exclude_rx):
                    continue
                norm = normalize_url(loc)
                if not norm or norm in seen_urls:
                    continue
                seen_urls.add(norm)
                entries.append({
                    "url": norm, "lastmod": lastmod, "anchor": "", "context": "",
                    "site": target,
                })
                if len(entries) >= max_urls:
                    break
        return entries, fetched_any, warnings

    # -------------------------------------------------------------- article
    def _fetch_article(self, client: httpx.Client, link: dict, prefer_lang: str,
                       timeout: float) -> dict:
        url = link["url"]
        res = self._fetch_html(client, url)
        if not res.get("text"):
            return {"error": res.get("error") or "unavailable"}
        final_url = res.get("url") or url
        meta = parse_article_html(res["text"], final_url)
        if not meta.get("title"):
            return {"error": "no title"}

        # Follow a same-site hreflang alternate when this variant is not in the
        # preferred language (e.g. Turkish default -> /en alternate).
        lang = str(meta.get("lang") or "").lower()
        if prefer_lang and lang and not lang.startswith(prefer_lang):
            alternates = meta.get("alternates") or {}
            alt_url = alternates.get(prefer_lang, "")
            if not alt_url:
                for code, href in alternates.items():
                    if str(code).lower().startswith(prefer_lang):
                        alt_url = href
                        break
            if alt_url and normalize_url(alt_url) != normalize_url(final_url):
                if extract_domain(alt_url) == extract_domain(final_url):
                    alt_res = self._fetch_html(client, alt_url)
                    if alt_res.get("text"):
                        alt_meta = parse_article_html(alt_res["text"], alt_res.get("url") or alt_url)
                        if alt_meta.get("title"):
                            meta = alt_meta
                            final_url = alt_res.get("url") or alt_url

        meta["final_url"] = normalize_url(final_url) or final_url
        return {"meta": meta}

    # ----------------------------------------------------------------- cache
    def _save_cache(self, path, articles_cache: dict, sites_state: dict, candidates_state: dict,
                    article_cache_days: int) -> None:
        now_dt = datetime.now(timezone.utc)
        cutoff = now_dt - timedelta(days=max(article_cache_days, 1) * 3)
        # Prune stale article metadata and hard-cap cache size.
        fresh_articles: dict[str, dict] = {}
        for key, entry in articles_cache.items():
            if not isinstance(entry, dict):
                continue
            try:
                fetched = datetime.fromisoformat(str(entry.get("fetched_at", "")).replace("Z", "+00:00"))
                if fetched.tzinfo is None:
                    fetched = fetched.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            if fetched >= cutoff:
                fresh_articles[key] = entry
        if len(fresh_articles) > 2000:
            ordered = sorted(fresh_articles.items(), key=lambda kv: str(kv[1].get("fetched_at", "")), reverse=True)
            fresh_articles = dict(ordered[:2000])
        # Cap per-site / candidate state maps to avoid unbounded growth.
        for state_map, cap in ((sites_state, 300), (candidates_state, 800)):
            if len(state_map) > cap:
                keep = sorted(state_map.items(), key=lambda kv: str(kv[1].get("last_crawl") or kv[1].get("crawled_at") or ""), reverse=True)
                state_map.clear()
                state_map.update(dict(keep[:cap]))
        payload = {
            "updated_at": now_iso(),
            "articles": fresh_articles,
            "sites": sites_state,
            "candidates": candidates_state,
        }
        with _FILE_LOCK:
            _write_json(path, payload)
