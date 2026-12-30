"""RSS/Atom collector for security blogs.

Layer 1: direct feeds from sources.yaml `rss.feeds`.
Layer 2: feed auto-discovery (probe domains from config + candidate pool),
         persisted in data/cache/discovered_feeds.json;
         reference expansion from entries into the shared candidate pool.
"""
from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from typing import Any

import feedparser
import httpx

from core import candidates
from core.config import cache_dir, ensure_dirs
from core.models import Item, extract_domain, normalize_url, now_iso, to_iso_date
from core.registry import CollectorPlugin
from core.textutil import extract_links, normalize, read_time_minutes, strip_html, term_in

UA_CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEADER_SETS = [
    {"User-Agent": UA_CHROME, "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.7", "Accept-Language": "en-US,en;q=0.9"},
    {"User-Agent": "Mozilla/5.0"},
    {"User-Agent": "redharvest/2.0 (feed reader)"},
]
PROBE_HEADERS = {"User-Agent": UA_CHROME, "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, text/html;q=0.5, */*;q=0.4"}
_CODE_LINK_RE = re.compile(r"github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_POC_RE = re.compile(r"\b(poc|proof of concept|exploit code|source code)\b")

_FILE_LOCK = threading.Lock()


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


class RSSFeedCollector(CollectorPlugin):
    name = "rss_feed"
    source = "BLOG"

    def __init__(self) -> None:
        self.last_errors: list[str] = []

    # ------------------------------------------------------------------ fetch
    def fetch(self, config: dict, since: date) -> list[Item]:
        self.last_errors = []
        ensure_dirs()
        timeout = float(config.get("timeout", 15))
        max_workers = int(config.get("max_workers", 8))
        self._max_entries = int(config.get("max_entries_per_feed", 40))
        max_feeds_total = int(config.get("max_feeds_total", 40))
        self._ref_cfg = config.get("reference_expansion") or {}
        auto_cfg = config.get("auto_discover") or {}

        seed_feeds: list[dict] = []
        for f in config.get("feeds") or []:
            if isinstance(f, dict) and f.get("url"):
                seed_feeds.append({"name": f.get("name") or extract_domain(f["url"]), "url": f["url"], "origin": "seed"})

        discovered = self._load_discovered()
        client = httpx.Client(timeout=httpx.Timeout(timeout, connect=10), follow_redirects=True)
        added_now: list[dict] = []
        probes_done = 0
        try:
            # ---- Layer 2: auto-discovery --------------------------------
            if auto_cfg.get("enabled", True):
                added_now, probes_done = self._auto_discover(client, auto_cfg, seed_feeds, discovered)

            # ---- assemble feed list --------------------------------------
            feeds: list[dict] = []
            seen_urls: set[str] = set()
            for f in seed_feeds + [{"name": d.get("name"), "url": d.get("url"), "origin": "discovered"} for d in discovered]:
                key = normalize_url(f["url"])
                if not key or key in seen_urls:
                    continue
                seen_urls.add(key)
                feeds.append(f)
                if len(feeds) >= max_feeds_total:
                    break

            # ---- fetch feeds concurrently --------------------------------
            results: dict[str, dict] = {}
            with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(feeds) or 1))) as pool:
                futs = {pool.submit(self._fetch_feed, client, feed, since): feed["url"] for feed in feeds}
                for fut in as_completed(futs):
                    url = futs[fut]
                    try:
                        results[url] = fut.result()
                    except Exception as exc:
                        results[url] = {"items": [], "error": f"{type(exc).__name__}: {exc}", "refs": 0}
        finally:
            client.close()

        items: list[Item] = []
        ok_feeds = 0
        failed_feeds = 0
        for feed in feeds:
            res = results.get(feed["url"])
            if not res:
                continue
            if res.get("error"):
                failed_feeds += 1
                self.last_errors.append(f"{feed['name']}: {res['error']}")
            else:
                ok_feeds += 1
                items.extend(res["items"])

        if feeds and ok_feeds == 0 and failed_feeds > 0:
            raise RuntimeError(f"all {failed_feeds} RSS feeds failed; first: {self.last_errors[0] if self.last_errors else 'unknown'}")
        return items

    # ------------------------------------------------------------- discovery
    def _load_discovered(self) -> list[dict]:
        data = _read_json(cache_dir() / "discovered_feeds.json", [])
        return data if isinstance(data, list) else []

    def _auto_discover(self, client: httpx.Client, auto_cfg: dict, seed_feeds: list[dict], discovered: list[dict]) -> tuple[list[dict], int]:
        probes_file = cache_dir() / "feed_probes.json"
        probes: dict[str, dict] = _read_json(probes_file, {}) or {}
        cache_days = int(auto_cfg.get("cache_days", 7))
        max_probes = int(auto_cfg.get("max_probes_per_run", 4))
        max_new = int(auto_cfg.get("max_new_feeds_per_run", 3))
        probe_timeout = float(auto_cfg.get("probe_timeout", 4))
        paths = list(auto_cfg.get("probe_paths") or ["/feed", "/rss", "/rss.xml", "/atom.xml", "/feed.xml"])
        cutoff = (datetime.now(timezone.utc) - timedelta(days=cache_days)).isoformat()

        known_hosts: set[str] = set()
        for f in seed_feeds + discovered:
            host = extract_domain(f.get("url", ""))
            if host:
                known_hosts.add(host.removeprefix("www."))

        # queue: configured domains first, then candidate-pool sites
        targets: list[str] = []
        seen: set[str] = set()
        for domain in auto_cfg.get("domains") or []:
            key = candidates.site_key("https://" + str(domain))
            if not key:
                continue
            host = key.split("://", 1)[1]
            if host in known_hosts or key in seen:
                continue
            p = probes.get(key)
            if p and p.get("probed_at", "") >= cutoff:
                continue
            targets.append(key)
            seen.add(key)
        for entry in candidates.pending_sites(max_probes * 3 + 10, cache_days):
            key = entry.get("url") or ""
            if not key or key in seen:
                continue
            host = key.split("://", 1)[1] if "://" in key else key
            if host in known_hosts:
                continue
            p = probes.get(key)
            if p and p.get("probed_at", "") >= cutoff:
                continue
            targets.append(key)
            seen.add(key)

        added: list[dict] = []
        known_feed_urls = {normalize_url(f.get("url", "")) for f in seed_feeds + discovered}
        probe_count = 0
        for site in targets:
            if probe_count >= max_probes or len(added) >= max_new:
                break
            probe_count += 1
            found_url, fp = self._probe_site(client, site, paths, probe_timeout)
            probes[site] = {
                "probed_at": now_iso(),
                "status": "discovered" if found_url else "no_feed",
                "feed_url": found_url,
            }
            if found_url and normalize_url(found_url) not in known_feed_urls:
                title = ""
                try:
                    title = (fp.feed.get("title") or "").strip()
                except Exception:
                    title = ""
                name = title[:60] if title else site.split("://", 1)[1]
                entry = {"name": name, "url": found_url, "domain": site.split("://", 1)[1], "discovered_at": now_iso(), "discovered_from": site}
                with _FILE_LOCK:
                    current = self._load_discovered()
                    if normalize_url(found_url) not in {normalize_url(x.get("url", "")) for x in current}:
                        current.append(entry)
                        _write_json(cache_dir() / "discovered_feeds.json", current)
                        added.append(entry)
                        known_feed_urls.add(normalize_url(found_url))
        with _FILE_LOCK:
            _write_json(probes_file, probes)
        return added, probe_count

    def _probe_site(self, client: httpx.Client, site: str, paths: list[str], timeout: float):
        for path in paths:
            url = site.rstrip("/") + path
            try:
                r = client.get(url, headers=PROBE_HEADERS, timeout=timeout)
            except Exception:
                continue
            if r.status_code != 200 or not r.content:
                continue
            ctype = r.headers.get("content-type", "").lower()
            head = r.content[:400].lstrip().lower()
            looks_feed = ("xml" in ctype) or head.startswith(b"<?xml") or b"<rss" in head or b"<feed" in head
            if not looks_feed:
                continue
            try:
                fp = feedparser.parse(r.content)
            except Exception:
                continue
            if getattr(fp, "version", "") and (fp.entries or (fp.feed and fp.feed.get("title"))):
                return url, fp
        return None, None

    # ---------------------------------------------------------------- parsing
    def _fetch_feed(self, client: httpx.Client, feed: dict, since: date) -> dict:
        url = feed["url"]
        last_err = ""
        parsed = None
        for headers in HEADER_SETS:
            try:
                r = client.get(url, headers=headers)
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {str(exc)[:90]}"
                continue
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}"
                continue
            if not r.content:
                last_err = "empty response"
                continue
            try:
                fp = feedparser.parse(r.content)
            except Exception as exc:
                last_err = f"parse error: {type(exc).__name__}"
                continue
            if fp.entries:
                parsed = fp
                break
            # valid but empty feed (rare) vs HTML error page
            if getattr(fp, "version", "") and not fp.bozo:
                parsed = fp
                break
            last_err = f"no entries (bozo={getattr(fp, 'bozo', '?')})"
        if parsed is None:
            return {"items": [], "error": last_err or "unavailable", "refs": 0}

        feed_title = ""
        try:
            feed_title = (parsed.feed.get("title") or "").strip()
        except Exception:
            pass
        feed_name = feed.get("name") or feed_title or extract_domain(url)
        feed_domain = extract_domain(url)
        items: list[Item] = []
        ref_urls: list[str] = []
        ref_limit = int(self._ref_cfg.get("max_candidates_per_run", 80)) if self._ref_cfg.get("enabled", True) else 0
        per_entry_links = int(self._ref_cfg.get("max_links_per_entry", 4))
        ignore_hosts = set(self._ref_cfg.get("ignore_domains") or [])
        max_refs_local = ref_limit
        total_refs = 0

        for e in parsed.entries[: self._max_entries]:
            link = (e.get("link") or "").strip()
            title = (e.get("title") or "").strip()
            if not link or not title:
                continue
            published = ""
            for key in ("published", "updated", "created", "pubDate"):
                val = e.get(key)
                if val:
                    published = to_iso_date(val) or ""
                    if published:
                        break
            if not published:
                for key in ("published_parsed", "updated_parsed", "created_parsed"):
                    val = e.get(key)
                    if val:
                        published = to_iso_date(val) or ""
                        if published:
                            break
            updated = published
            for key in ("updated", "updated_parsed"):
                val = e.get(key)
                if val:
                    updated = to_iso_date(val) or updated
                    break
            if not published and updated:
                published = updated
            if published and published < since.isoformat():
                continue

            raw_content = ""
            content_list = e.get("content") or []
            if content_list and isinstance(content_list, list):
                raw_content = content_list[0].get("value") or ""
            summary_html = e.get("summary") or ""
            full_html = raw_content or summary_html
            clean_text = strip_html(full_html) or strip_html(summary_html)
            desc = clean_text[:1200]
            html_lower = full_html.lower()
            text_norm = normalize(clean_text[:5000])
            has_code = bool(
                _CODE_LINK_RE.search(clean_text)
                or "<pre" in html_lower
                or "<code" in html_lower
                or _POC_RE.search(text_norm)
            )
            tags = []
            for t in e.get("tags") or []:
                term = t.get("term") if isinstance(t, dict) else str(t)
                if term:
                    tags.append(str(term))
            author = ""
            try:
                author = (e.get("author") or "").strip()
            except Exception:
                author = ""
            it = Item(
                title=title,
                published=published,
                url=link,
                source="BLOG",
                description=desc,
                author=author or feed_name,
                domain=extract_domain(link) or feed_domain,
                last_updated=updated or None,
                read_time=read_time_minutes(clean_text),
                has_code_link=has_code,
                origins=[feed_name],
                extra={"feed": feed_name, "feed_url": url, "feed_tags": tags},
            )
            items.append(it)

            # reference expansion from article body
            if ref_limit > 0 and total_refs < max_refs_local:
                for ref in extract_links(full_html)[: per_entry_links * 2]:
                    host = extract_domain(ref)
                    bare = host.removeprefix("www.")
                    if not bare or bare == feed_domain.removeprefix("www."):
                        continue
                    if any(bare == h or bare.endswith("." + h) for h in ignore_hosts):
                        continue
                    if ref not in ref_urls:
                        ref_urls.append(ref)
                        total_refs += 1
                    if total_refs >= max_refs_local:
                        break
        if ref_urls:
            candidates.add_sites(ref_urls, origin=f"rss:{feed_name}")
        return {"items": items, "error": "", "refs": len(ref_urls)}
