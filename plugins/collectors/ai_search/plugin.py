"""AI search discovery collector.

Runs a rotating bank of offensive-security queries (plus an optional once-a-day
LLM query plan) through the configured search provider (provider-agnostic:
LangSearch, Tavily, Brave, Serper, Exa or any generic JSON endpoint) and emits
newly found URLs as Items. Recency is enforced locally on the returned dates
(undated fresh results are kept and flagged ``published_inferred``) because
server-side freshness filters drop new pages that lack date metadata. The LLM
triage filter (``ai_triage``) then decides keep/drop, while the keyword path
stays the fallback whenever no search credentials are configured or the API is
down.

Discovery tuning (max queries, results/query, planner size, custom queries)
resolves through ``ai_settings.resolve_discovery``: sources.yaml < plugin
overrides < data/ai.json (Settings UI).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx

from core import ai_health, ai_llm, ai_search, ai_settings, candidates
from core.config import cache_dir, ensure_dirs, load_sources
from core.models import Item, extract_domain, normalize_url, to_iso_date
from core.registry import CollectorPlugin, get_registry

# Broad rotating bank: the collector shows up to max_queries_per_run of these
# per sweep, offset by day-of-year so consecutive days probe different angles.
DEFAULT_QUERIES = [
    "new offensive security tool release {MONTH} {YEAR}",
    "red team tool open source release {MONTH} {YEAR}",
    "offensive security research new technique {MONTH} {YEAR}",
    "malware development technique writeup {YEAR}",
    "malware development EDR evasion technique {YEAR}",
    "EDR bypass evasion technique research {YEAR}",
    "AV bypass shellcode loader {YEAR}",
    "C2 framework release beacon {YEAR}",
    "BOF beacon object file release {YEAR}",
    "process injection technique research {YEAR}",
    "Windows persistence technique blog {YEAR}",
    "privilege escalation research writeup {YEAR}",
    "Active Directory attack research {YEAR}",
    "Kerberos ticket extraction technique {YEAR}",
    "credential access LSASS dump bypass {YEAR}",
    "exploit development PoC vulnerability {MONTH} {YEAR}",
    "vulnerability PoC writeup {MONTH} {YEAR}",
    "red team tradecraft writeup {YEAR}",
    "initial access phishing evasion {YEAR}",
    "lateral movement NTLM relay research {YEAR}",
    "AMSI ETW bypass technique {YEAR}",
    "syscall direct indirect evasion {YEAR}",
    "Linux rootkit eBPF persistence research {YEAR}",
    "cloud red team AWS Azure attack {YEAR}",
    "Kubernetes container escape research {YEAR}",
    "credential stealer browser token theft research {YEAR}",
    "OPSEC red team infrastructure {YEAR}",
    "UAC bypass technique writeup {YEAR}",
    "DLL sideloading hijacking research {YEAR}",
    "Windows kernel exploitation research {YEAR}",
    "macOS offensive security research {YEAR}",
    "security research offensive tool {MONTH} {YEAR}",
    "new offensive security tools released {MONTH} {YEAR}",
    "new red team tool release blog {MONTH} {YEAR}",
    "new kerberos ticket extraction tool {YEAR}",
    "LSASS-less credential dumping technique {YEAR}",
    "offensive security tradecraft blog {MONTH} {YEAR}",
    "new malware loader research {MONTH} {YEAR}",
]

PLAN_FILE = "ai_query_plan.json"
HISTORY_FILE = "ai_search_history.json"
PLAN_RETRY_SECONDS = 1800

# Hosts that are never worth listing-expanding or adding to the site pool.
IGNORE_HOSTS = {
    "twitter.com", "x.com", "youtube.com", "youtu.be", "linkedin.com", "facebook.com",
    "discord.gg", "discord.com", "reddit.com", "medium.com", "github.com",
    "githubusercontent.com", "google.com", "apple.com", "amazon.com", "w3.org",
    "schema.org", "creativecommons.org", "archive.org", "archive.is", "instagram.com",
    "tiktok.com", "pinterest.com", "wikipedia.org", "microsoft.com", "learn.microsoft.com",
}
# Path segments that are almost always a listing/section page rather than a post.
LISTING_SEGMENTS = {
    "blog", "blogs", "research", "tradecraft", "posts", "post", "articles", "article",
    "writeups", "write-ups", "news", "insights", "publications", "advisories",
    "archive", "archives", "latest", "index", "home", "en", "blog-posts",
}
NAV_SEGMENTS = {
    "about", "contact", "whoami", "privacy", "terms", "legal", "login", "signin",
    "signup", "register", "search", "tag", "tags", "category", "categories", "author",
    "authors", "feed", "rss", "atom", "sitemap", "robots.txt", "subscribe",
    "newsletter", "cookie", "cookies", "impressum", "advertise", "account",
    "profile", "share", "comments", "wp-login.php", "wp-admin", "wp-json",
}
_RELEVANT_RE = re.compile(
    r"offensive|red[\s-]?team|malware|exploit|kerberos|lsass|credential|privilege|"
    r"escalat|persistence|payload|shellcode|\bc2\b|command and control|evasion|"
    r"bypass|hacking|pentest|penetration|security\s+research|vulnerability|cyber|"
    r"adversar|attack|threat|rootkit|ransomware|reverse[\s-]?engineer|\bamsi\b|"
    r"\betw\b|\bbof\b|post[\s-]?exploit|lateral\s+movement|initial\s+access|"
    r"phishing|beacon|syscall|process\s+injection|tradecraft|tool\s+release|"
    r"hack|infosec|security\s+(?:tool|blog|research|engineer)",
    re.I,
)
MAX_EXPAND_LISTINGS = 4
MAX_LINKS_PER_LISTING = 8
MAX_EXPANDED_ITEMS = 16
FETCH_TIMEOUT = 8.0
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HTML_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

PLANNER_SYSTEM = """You are the discovery planner for Neti, a curated offensive-security intelligence feed.

The feed tracks newly published, practitioner-grade offensive security material:
malware development, EDR/AV evasion, C2 frameworks, BOFs, privilege escalation,
Active Directory/Kerberos attacks, credential access, exploit development, shellcode,
process injection, red team tradecraft, OPSEC, persistence, lateral movement,
initial access, AMSI/ETW bypass, syscalls, Linux/cloud offensive research.

Write web-search queries that surface NEWLY published (last 7 days) content:
new tool releases, fresh technique writeups, new PoC repos, researcher blog posts.

Rules:
- Plain natural-language queries, 4-10 words, exactly how a person types into a search box.
- No site: operator, no quotes, no boolean operators, no URLs.
- Mix broad discovery queries (mentioning the current month/year) with specific technical queries.
- Do not repeat recently used queries or recent titles.
- Every query must be about offensive security / red team / malware development. Never defensive-only or generic IT.

Return STRICT JSON only, no prose:
{"queries": ["query one", "query two"]}"""


def _source_for_url(url: str) -> str:
    try:
        parts = urlsplit(url)
    except Exception:
        return "BLOG"
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path_bits = [b for b in (parts.path or "").split("/") if b]
    if host == "github.com" and len(path_bits) >= 2:
        return "GITHUB"
    if host in ("x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com"):
        return "X"
    return "BLOG"


def _fmt_query(template: str, since: date, today: date) -> str:
    return (
        " ".join(str(template or "").split())
        .replace("{DATE}", since.isoformat())
        .replace("{TODAY}", today.isoformat())
        .replace("{MONTH}", today.strftime("%B"))
        .replace("{YEAR}", str(today.year))
        .strip()
    )


def _rotate(seq: list, offset: int) -> list:
    if not seq:
        return []
    k = offset % len(seq)
    return list(seq[k:]) + list(seq[:k])


def _read_json(path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, data: dict) -> None:
    try:
        ensure_dirs()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _cache_path(name: str):
    return cache_dir() / name


def _clean_plan(raw: Any, limit: int) -> list[str]:
    rows: Any = []
    if isinstance(raw, dict):
        rows = raw.get("queries") or raw.get("search_queries") or raw.get("items") or []
    elif isinstance(raw, list):
        rows = raw
    out: list[str] = []
    seen: set[str] = set()
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict):
            row = row.get("query") or row.get("q") or ""
        q = " ".join(str(row or "").split())[:160]
        low = q.lower()
        if len(q) < 4 or "site:" in low or low in seen:
            continue
        seen.add(low)
        out.append(q)
        if len(out) >= limit:
            break
    return out


def _looks_like_listing(url: str) -> bool:
    """True for site roots / section pages (e.g. /tradecraft, /blog, /)."""
    try:
        parts = urlsplit(url)
    except Exception:
        return False
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or host in IGNORE_HOSTS:
        return False
    segs = [s for s in (parts.path or "").split("/") if s]
    if not segs:
        return True
    if len(segs) == 1:
        return segs[0].lower() in LISTING_SEGMENTS
    return False


def _is_nav_url(url: str) -> bool:
    try:
        segs = [s.lower() for s in (urlsplit(url).path or "").split("/") if s]
    except Exception:
        return False
    return any(s in NAV_SEGMENTS for s in segs)


DROP_HOSTS = {
    "youtube.com", "youtu.be", "linkedin.com", "facebook.com", "pinterest.com",
    "tiktok.com", "instagram.com", "google.com", "amazon.com", "apple.com",
    "wikipedia.org", "reddit.com",
}


def _listing_relevant(url: str, title: str, snippet: str, query: str, watch_queries: set[str]) -> bool:
    """Keep listing expansions focused: brand-matched for watch queries,
    offensive-security keyword matched for general discovery queries."""
    host = extract_domain(url)
    q = (query or "").strip().lower()
    if q in watch_queries:
        brand = q.split()[0] if q.split() else ""
        hay = f"{host} {title} {snippet}".lower()
        return bool(brand) and brand in hay
    return bool(_RELEVANT_RE.search(f"{title} {snippet} {url}"))


def _result_relevant(url: str, title: str, snippet: str, query: str, watch_queries: set[str]) -> bool:
    """Watch-brand queries sometimes surface unrelated homonyms ('echo'), so
    require the brand word in host/title/snippet. General discovery queries
    rely on ai_triage + keyword filters downstream."""
    q = (query or "").strip().lower()
    if q in watch_queries:
        brand = q.split()[0] if q.split() else ""
        hay = f"{extract_domain(url)} {title} {snippet}".lower()
        return bool(brand) and brand in hay
    return True


def _page_helpers():
    """Borrow the web_index HTML parsers (listing extraction + article metadata)."""
    try:
        entry = get_registry().get("collectors", "web_index")
        inst = entry.get("plugin") if entry else None
        mod = sys.modules.get(type(inst).__module__) if inst is not None else None
        if mod is None:
            return None
        extract = getattr(mod, "extract_listing_links", None)
        parse = getattr(mod, "parse_article_html", None)
        if callable(extract) and callable(parse):
            return extract, parse
    except Exception:
        pass
    return None


def _fetch_html(url: str, timeout: float = FETCH_TIMEOUT) -> tuple[str, str] | None:
    """Fetch a page for listing expansion. Returns (html, final_url) or None."""
    try:
        with httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            follow_redirects=True,
            headers=HTML_HEADERS,
        ) as client:
            resp = client.get(url)
        if resp.status_code != 200:
            return None
        text = resp.text or ""
        if not text:
            return None
        ctype = (resp.headers.get("content-type") or "").lower()
        if "html" not in ctype and "xml" not in ctype and "<html" not in text[:600].lower():
            return None
        return text[:2_000_000], str(resp.url)
    except Exception:
        return None


def _watch_queries(today: date, limit: int) -> list[str]:
    """Rotating brand queries for curated web_index seed sites.

    Search engines often rank established pages above a small researcher blog
    for generic queries; asking for the source brand itself surfaces its
    listing page, and ``_expand_listings`` then finds the fresh posts on it.
    """
    if limit <= 0:
        return []
    try:
        seeds = (load_sources().get("web_index") or {}).get("seeds") or []
    except Exception:
        seeds = []
    pool: list[str] = []
    seen: set[str] = set()
    for seed in seeds:
        if isinstance(seed, dict):
            name = str(seed.get("name") or "").strip()
            url = str(seed.get("url") or "").strip()
        else:
            name, url = "", str(seed or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        brand = name.split("(")[0].strip() or extract_domain(url).split(".")[0]
        try:
            segs = [s for s in urlsplit(url).path.split("/") if s]
        except Exception:
            segs = []
        section = segs[0].replace("-", " ") if segs else ""
        if section.lower() in ("index.html", "index.htm", "blog", "posts", "articles", "feed", "rss", "en"):
            section = ""
        q = " ".join(f"{brand} {section}".split())
        low = q.lower()
        if q and low not in seen:
            seen.add(low)
            pool.append(q)
    if not pool:
        return []
    return _rotate(pool, today.toordinal())[:limit]


def _expand_listings(
    listing_hits: list[dict],
    *,
    provider_name: str,
    oldest: str,
    today: date,
    infer_today: bool,
    prefer_lang: str,
) -> list[dict]:
    """Fetch listing hits, extract fresh article links, enrich them.

    Returns raw article dictionaries with parsed metadata. Network failures are
    swallowed: a broken listing never breaks the collector and other paths
    (RSS / keyword / web_index) stay unaffected.
    """
    helpers = _page_helpers()
    if not helpers or not listing_hits:
        return []
    extract_links, parse_article = helpers

    queue: list[dict] = []
    seen_listing: set[str] = set()
    for hit in listing_hits:
        url = str(hit.get("url") or "").strip()
        norm = normalize_url(url)
        if not norm or norm in seen_listing:
            continue
        seen_listing.add(norm)
        queue.append(hit)
        if len(queue) >= MAX_EXPAND_LISTINGS:
            break

    link_jobs: list[dict] = []
    seen_links: set[str] = set()
    for hit in queue:
        fetched = _fetch_html(str(hit.get("url") or ""))
        if not fetched:
            continue
        html_text, final_url = fetched
        if extract_domain(final_url) in IGNORE_HOSTS:
            continue
        try:
            links = extract_links(html_text, final_url, [], [], MAX_LINKS_PER_LISTING)
        except Exception:
            links = []
        for link in links or []:
            link_url = str(link.get("url") or "").strip()
            norm = normalize_url(link_url)
            if not norm or norm in seen_links:
                continue
            host = extract_domain(norm)
            if not host or host in IGNORE_HOSTS:
                continue
            seen_links.add(norm)
            link_jobs.append({
                "url": link_url,
                "anchor": str(link.get("anchor") or ""),
                "context": str(link.get("context") or ""),
                "query": str(hit.get("query") or ""),
                "parent": final_url,
            })
            if len(link_jobs) >= MAX_EXPANDED_ITEMS:
                break
        if len(link_jobs) >= MAX_EXPANDED_ITEMS:
            break

    if not link_jobs:
        return []

    def _fetch_one(job: dict) -> tuple[dict, str | None, str]:
        fetched = _fetch_html(job["url"], timeout=min(FETCH_TIMEOUT, 7.0))
        if not fetched:
            return job, None, ""
        html_text, final_url = fetched
        try:
            parsed = parse_article(html_text, final_url) or {}
        except Exception:
            parsed = {}
        # The fetched page may be the site's default language with an
        # alternate (e.g. Turkish page + hreflang=en). Refetch the preferred
        # language alternate so title/description/language match the URL we
        # actually emit instead of leaking the default-language metadata.
        if prefer_lang and parsed:
            alternates = parsed.get("alternates") if isinstance(parsed.get("alternates"), dict) else {}
            alt_url = str(alternates.get(prefer_lang) or "").strip()
            page_lang = str(parsed.get("lang") or "").strip().lower()
            if alt_url.startswith(("http://", "https://")) and normalize_url(alt_url) != normalize_url(final_url) \
                    and page_lang.split("-")[0] != prefer_lang.split("-")[0]:
                alt_fetched = _fetch_html(alt_url, timeout=min(FETCH_TIMEOUT, 7.0))
                if alt_fetched:
                    alt_html, alt_final = alt_fetched
                    try:
                        alt_parsed = parse_article(alt_html, alt_final) or {}
                    except Exception:
                        alt_parsed = {}
                    if isinstance(alt_parsed, dict) and alt_parsed:
                        merged = dict(alt_parsed)
                        if not merged.get("alternates") and alternates:
                            merged["alternates"] = alternates
                        for key in ("published", "has_code_link", "read_time", "tags", "author"):
                            if not merged.get(key) and parsed.get(key):
                                merged[key] = parsed.get(key)
                        parsed = merged
                        html_text, final_url = alt_html, alt_final
        job["final_url"] = final_url
        return job, parsed, html_text

    enriched: list[dict] = []
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_fetch_one, link_jobs))
    except Exception:
        results = [_fetch_one(job) for job in link_jobs]

    for job, parsed, _raw in results:
        parsed = parsed if isinstance(parsed, dict) else {}
        final_url = str(job.get("final_url") or job["url"])
        alternates = parsed.get("alternates") if isinstance(parsed.get("alternates"), dict) else {}
        target_url = str(alternates.get(prefer_lang) or "").strip() if prefer_lang else ""
        if not target_url.startswith(("http://", "https://")):
            target_url = final_url
        norm = normalize_url(target_url)
        if not norm:
            continue
        published = to_iso_date(parsed.get("published")) or ""
        inferred = False
        if published:
            if published < oldest:
                continue
        else:
            if not infer_today:
                continue
            published = today.isoformat()
            inferred = True
        enriched.append({
            "url": target_url,
            "norm": norm,
            "title": (str(parsed.get("title") or "").strip() or job.get("anchor") or target_url)[:220],
            "description": (str(parsed.get("description") or "").strip() or job.get("context") or "")[:900],
            "published": published,
            "inferred": inferred,
            "query": job.get("query") or "",
            "parent": job.get("parent") or "",
            "author": str(parsed.get("author") or ""),
            "language": (str(parsed.get("lang") or "") or None),
            "has_code_link": bool(parsed.get("has_code_link")),
            "read_time": parsed.get("read_time"),
            "tags": parsed.get("tags") or [],
            "fetch_url": final_url,
        })
    return enriched


def _plan_queries(llm_cfg: dict, today: date, plan_size: int, recent_queries: list[str],
                  recent_titles: list[str]) -> tuple[list[str], str]:
    """Return (queries, error). Uses a per-day cache so the planner costs <= 1 call/day."""
    path = _cache_path(PLAN_FILE)
    cache = _read_json(path)
    today_s = today.isoformat()
    if cache.get("date") == today_s:
        cached = _clean_plan(cache, plan_size)
        if cached:
            return cached, ""
        if cache.get("failed") and (time.time() - float(cache.get("failed_ts") or 0)) < PLAN_RETRY_SECONDS:
            return [], ""
    try:
        client = ai_llm.LLMClient.from_settings(llm_cfg)
        system = PLANNER_SYSTEM
        user_parts = [
            f"Today is {today_s} ({today.strftime('%A')}, {today.strftime('%B %Y')}).",
            f"Draft {plan_size} fresh search queries for today's sweep.",
        ]
        if recent_queries:
            user_parts.append("Recently used queries (avoid repeating): " + "; ".join(recent_queries[:20]))
        if recent_titles:
            user_parts.append("Recently discovered titles (seek new angles, do not repeat): " + "; ".join(recent_titles[:30]))
        user = "\n".join(user_parts)
        data = client.chat_json(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=700,
            temperature=0.4,
        )
        queries = _clean_plan(data, plan_size)
        if not queries:
            raise ai_llm.LLMError("query planner returned no usable queries")
        _write_json(path, {
            "date": today_s,
            "queries": queries,
            "model": str(llm_cfg.get("model") or ""),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        return queries, ""
    except Exception as exc:
        detail = ai_health._clean_message(str(exc) or type(exc).__name__, 200)
        _write_json(path, {
            "date": today_s,
            "failed": True,
            "failed_ts": time.time(),
            "error": detail,
        })
        return [], detail


class AISearchCollector(CollectorPlugin):
    name = "ai_search"
    source = "BLOG"

    def __init__(self) -> None:
        self.last_errors: list[str] = []

    def fetch(self, config: dict, since: date) -> list[Item]:
        self.last_errors = []
        cfg = config or {}
        disc = ai_settings.resolve_discovery(cfg)
        if not disc.get("enabled", True):
            self.last_errors.append("AI search skipped: disabled in config")
            return []

        search_cfg = ai_settings.resolve_search()
        override_provider = str(cfg.get("provider") or "").strip().lower()
        if override_provider:
            search_cfg["provider"] = override_provider
        if not search_cfg.get("ready"):
            self.last_errors.append(
                "AI search skipped: no search provider credentials (set them in Settings or env)"
            )
            return []

        try:
            provider = ai_search.get_search_provider(search_cfg["provider"], search_cfg)
        except Exception as exc:
            self.last_errors.append(f"AI search skipped: {type(exc).__name__}: {exc}")
            return []

        today = date.today()
        freshness_days = max(1, int(disc.get("freshness_days", 7)))
        max_age_days = max(freshness_days, int(disc.get("max_age_days", 30)))
        results_per_query = max(1, min(20, int(disc.get("results_per_query", 10))))
        budget = max(1, min(20, int(disc.get("max_queries_per_run", 8))))
        plan_size = max(0, min(10, int(disc.get("plan_size", 5)))) if disc.get("auto_queries", True) else 0
        max_candidates = max(1, min(100, int(disc.get("max_candidates", 40))))
        infer_today = bool(disc.get("infer_published_today", True))
        custom = [str(t) for t in (disc.get("queries") or []) if str(t).strip()]
        date_from = (today - timedelta(days=freshness_days)).isoformat()
        date_to = today.isoformat()
        oldest = min(since, today - timedelta(days=max_age_days)).isoformat()

        history = _read_json(_cache_path(HISTORY_FILE))
        recent_queries = [str(q) for q in (history.get("queries") or []) if q][-20:]
        recent_titles = [str(t) for t in (history.get("titles") or []) if t][-30:]

        # ---- query plan: optional LLM planner + rotating bank/custom queries ----
        planned: list[str] = []
        if plan_size > 0:
            llm_cfg = ai_settings.resolve_llm()
            if llm_cfg.get("ready"):
                planned, plan_err = _plan_queries(llm_cfg, today, plan_size, recent_queries, recent_titles)
                if plan_err:
                    self.last_errors.append(f"query planner: {plan_err}")

        watch_fmt = [] if custom else [_fmt_query(q, since, today) for q in _watch_queries(today, 2)]
        watch_lower = {q.lower() for q in watch_fmt}
        expand_enabled = bool(cfg.get("expand_listings", True))
        prefer_lang = str(cfg.get("prefer_lang") or "en").strip().lower()

        if custom:
            base = _rotate(custom, today.toordinal())
            queries = [_fmt_query(t, since, today) for t in base[:budget]]
            for q in planned:
                if len(queries) >= budget:
                    break
                queries.append(_fmt_query(q, since, today))
        else:
            bank = _rotate(DEFAULT_QUERIES, today.toordinal())
            # Source-watch queries run first so a busy general query can never
            # crowd curated sources out of the per-sweep candidate budget.
            queries = list(watch_fmt[:budget])
            for q in planned:
                if len(queries) >= budget:
                    break
                queries.append(_fmt_query(q, since, today))
            for t in bank:
                if len(queries) >= budget:
                    break
                queries.append(_fmt_query(t, since, today))
        # dedupe (case-insensitive), preserve order, enforce budget
        deduped: list[str] = []
        seen_q: set[str] = set()
        for q in queries:
            low = q.lower()
            if not q or low in seen_q:
                continue
            seen_q.add(low)
            deduped.append(q)
            if len(deduped) >= budget:
                break
        queries = deduped

        seen: set[str] = set()
        items: list[Item] = []
        listing_hits: list[dict] = []
        site_urls: list[str] = []
        attempted = 0
        succeeded = 0
        last_exc: Exception | None = None
        started = time.monotonic()
        for query in queries:
            if len(items) >= max_candidates:
                break
            attempted += 1
            try:
                results = provider.search(
                    query,
                    count=results_per_query,
                    freshness_days=freshness_days,
                    date_from=date_from,
                    date_to=date_to,
                )
                succeeded += 1
            except Exception as exc:
                last_exc = exc
                self.last_errors.append(f"{provider.name}: {type(exc).__name__}: {exc}"[:220])
                if ai_health.classify(exc)["kind"] in ("auth", "quota"):
                    break  # key expired / quota gone: stop burning queries
                continue
            for cand in results or []:
                url = str(cand.get("url") or "").strip()
                norm = normalize_url(url)
                if not norm or norm in seen:
                    continue
                host = extract_domain(url)
                if host in DROP_HOSTS or _is_nav_url(url):
                    continue
                c_title = str(cand.get("title") or "")
                c_snippet = str(cand.get("snippet") or "")
                if not _result_relevant(url, c_title, c_snippet, query, watch_lower):
                    continue
                # Listing/section hits (homepage, /tradecraft, /blog ...) are
                # expanded into their fresh article links instead of being
                # emitted as feed items: search engines frequently index the
                # listing but not yet a brand-new post underneath it.
                if expand_enabled and _looks_like_listing(url):
                    seen.add(norm)
                    if _listing_relevant(url, c_title, c_snippet, query, watch_lower):
                        if host and host not in IGNORE_HOSTS:
                            site_urls.append(url)
                        listing_hits.append({"url": url, "query": query})
                    continue
                if host and host not in IGNORE_HOSTS:
                    site_urls.append(url)
                published = to_iso_date(cand.get("published")) or ""
                inferred = False
                if published:
                    if published < oldest:
                        continue
                else:
                    if not infer_today:
                        continue
                    published = today.isoformat()
                    inferred = True
                seen.add(norm)
                extra = {
                    "discovered_by": "ai_search",
                    "search_provider": provider.name,
                    "search_query": query,
                    "ai_candidate": True,
                }
                if inferred:
                    extra["published_inferred"] = True
                items.append(Item(
                    title=str(cand.get("title") or url)[:220],
                    published=published,
                    url=url,
                    source=_source_for_url(url),
                    description=str(cand.get("snippet") or "")[:900],
                    domain=str(cand.get("domain") or ""),
                    origins=[f"ai_search:{provider.name}"],
                    extra=extra,
                ))
                if len(items) >= max_candidates:
                    break

        # ---- listing expansion: listing hit -> fresh article links ----------
        if expand_enabled and listing_hits:
            try:
                expanded = _expand_listings(
                    listing_hits,
                    provider_name=provider.name,
                    oldest=oldest,
                    today=today,
                    infer_today=infer_today,
                    prefer_lang=prefer_lang,
                )
            except Exception as exc:
                expanded = []
                self.last_errors.append(f"listing expansion: {type(exc).__name__}: {exc}"[:220])
            expanded_items: list[Item] = []
            for rec in expanded:
                norm = str(rec.get("norm") or "")
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                url = str(rec.get("url") or "")
                host = extract_domain(url)
                if host:
                    site_urls.append(url)
                extra = {
                    "discovered_by": "ai_search",
                    "search_provider": provider.name,
                    "search_query": rec.get("query") or "",
                    "ai_candidate": True,
                    "expanded_from": rec.get("parent") or "",
                }
                if rec.get("inferred"):
                    extra["published_inferred"] = True
                if rec.get("tags"):
                    extra["tags"] = list(rec["tags"])[:12]
                expanded_items.append(Item(
                    title=str(rec.get("title") or url)[:220],
                    published=str(rec.get("published") or ""),
                    url=url,
                    source=_source_for_url(url),
                    description=str(rec.get("description") or "")[:900],
                    domain=host,
                    author=str(rec.get("author") or ""),
                    language=rec.get("language"),
                    read_time=rec.get("read_time") if isinstance(rec.get("read_time"), int) else None,
                    has_code_link=bool(rec.get("has_code_link")),
                    origins=[f"ai_search:{provider.name}"],
                    extra=extra,
                ))
                if len(expanded_items) >= max_candidates:
                    break
            if expanded_items:
                # Expanded articles come first; trim tail of plain search hits
                # so the max_candidates budget is never exceeded.
                room = max(0, max_candidates - len(expanded_items))
                items = expanded_items[:max_candidates] + items[:room]

        # Feed every discovered domain into the shared candidate pool so
        # web_index / rss can keep watching sources that surfaced via search.
        if site_urls:
            try:
                candidates.add_sites(site_urls[: max_candidates * 2], origin="ai_search")
            except Exception:
                pass

        if attempted:
            new_queries = (recent_queries + queries)[-80:]
            new_titles = (recent_titles + [it.title for it in items])[-120:]
            _write_json(_cache_path(HISTORY_FILE), {"queries": new_queries, "titles": new_titles})

        if attempted and succeeded == 0:
            detail = self.last_errors[0] if self.last_errors else "unknown error"
            if last_exc is not None:
                try:
                    ai_health.record_failure("search", last_exc)
                except Exception:
                    pass
            raise RuntimeError(f"AI search failed: {detail}")
        if succeeded > 0:
            try:
                ai_health.record_success(
                    "search",
                    latency_ms=int((time.monotonic() - started) * 1000),
                    detail=f"{succeeded}/{attempted} queries · {len(items)} candidates",
                )
            except Exception:
                pass
        return items
