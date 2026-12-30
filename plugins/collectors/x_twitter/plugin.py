"""X/Twitter collector — optional, disable-able, not a hard dependency.

Providers (config `x.provider`):
  api          official X API v2 (needs X_BEARER_TOKEN)
  rsshub       RSSHub instance (needs X_RSSHUB_BASE, e.g. https://rsshub.app)
  syndication  public timeline syndication endpoint (best effort, often 429)
  auto         api if bearer token set, else rsshub if base set, else syndication
"""
from __future__ import annotations

import json
import re
import time
from datetime import date

import feedparser
import httpx

from core.models import Item, extract_domain, to_iso_date
from core.registry import CollectorPlugin
from core.textutil import strip_html

BROWSER = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
_NEXT_RE = re.compile(r'id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


class XTwitterCollector(CollectorPlugin):
    name = "x_twitter"
    source = "X"

    def __init__(self) -> None:
        self.last_errors: list[str] = []
        self._user_ids: dict[str, str] = {}

    def fetch(self, config: dict, since: date) -> list[Item]:
        self.last_errors = []
        accounts = [str(a).lstrip("@").strip() for a in (config.get("accounts") or []) if str(a).strip()]
        if not accounts:
            raise RuntimeError("no X accounts configured")
        provider = str(config.get("provider") or "auto").lower()
        token = str(config.get("bearer_token") or "").strip()
        rsshub = str(config.get("rsshub_base") or "").strip().rstrip("/")
        if provider == "auto":
            provider = "api" if token else ("rsshub" if rsshub else "syndication")
        if provider == "api" and not token:
            raise RuntimeError("x.provider=api requires X_BEARER_TOKEN")
        if provider == "rsshub" and not rsshub:
            raise RuntimeError("x.provider=rsshub requires X_RSSHUB_BASE")

        timeout = float(config.get("timeout", 15))
        delay = float(config.get("request_delay_seconds", 1.2))
        max_results = int(config.get("max_results_per_account", 10))
        items: list[Item] = []
        succeeded = 0
        errors: list[str] = []
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            for idx, handle in enumerate(accounts):
                if idx and delay > 0:
                    time.sleep(delay)
                try:
                    if provider == "api":
                        got = self._fetch_api(client, handle, token, since, max_results)
                    elif provider == "rsshub":
                        got = self._fetch_rsshub(client, handle, rsshub, since, max_results)
                    else:
                        got = self._fetch_syndication(client, handle, since, max_results)
                    succeeded += 1
                    items.extend(got)
                except Exception as exc:
                    msg = f"@{handle}: {type(exc).__name__}: {exc}"
                    errors.append(msg)
                    self.last_errors.append(msg)
        if succeeded == 0:
            raise RuntimeError(f"all X accounts failed via {provider}: {errors[0] if errors else 'unknown'}")
        return items

    # ---------------------------------------------------------------- helpers
    def _tweet_item(self, handle: str, tweet_id: str, text: str, published: str, urls: list[str], extra: dict | None = None) -> Item | None:
        text = re.sub(r"\s+", " ", (text or "")).strip()
        if not text or not tweet_id:
            return None
        if text.startswith("RT @"):
            return None
        desc = text
        if urls:
            desc = f"{text} {' '.join(urls)}"
        has_code = any("github.com/" in u or "gitlab.com/" in u for u in urls) or bool(re.search(r"github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", text))
        url = f"https://x.com/{handle}/status/{tweet_id}"
        extra = dict(extra or {})
        extra.update({"tweet_id": tweet_id, "urls": urls[:5], "subfeed": "x"})
        return Item(
            title=text,
            published=published,
            url=url,
            source="X",
            description=desc,
            author=f"@{handle}",
            domain="x.com",
            last_updated=published or None,
            has_code_link=has_code,
            origins=[f"X @{handle}"],
            extra=extra,
        )

    @staticmethod
    def _expand_urls(entities: dict) -> list[str]:
        out = []
        for u in ((entities or {}).get("urls") or []):
            if isinstance(u, dict):
                val = u.get("expanded_url") or u.get("unwound_url") or u.get("url")
                if val:
                    out.append(str(val))
        return out

    # ------------------------------------------------------------- API v2
    def _fetch_api(self, client: httpx.Client, handle: str, token: str, since: date, max_results: int) -> list[Item]:
        headers = {"Authorization": f"Bearer {token}", "User-Agent": "neti/1.0"}
        uid = self._user_ids.get(handle)
        if not uid:
            r = client.get(f"https://api.x.com/2/users/by/username/{handle}", headers=headers)
            if r.status_code != 200:
                raise RuntimeError(f"lookup HTTP {r.status_code}: {r.text[:100]}")
            uid = str(((r.json() or {}).get("data") or {}).get("id") or "")
            if not uid:
                raise RuntimeError("user id not found")
            self._user_ids[handle] = uid
        params = {
            "max_results": max(5, min(100, max_results)),
            "tweet.fields": "created_at,public_metrics,entities,lang",
            "exclude": "retweets,replies",
        }
        r = client.get(f"https://api.x.com/2/users/{uid}/tweets", params=params, headers=headers)
        if r.status_code == 429:
            raise RuntimeError("HTTP 429 rate limited")
        if r.status_code != 200:
            raise RuntimeError(f"timeline HTTP {r.status_code}: {r.text[:100]}")
        out: list[Item] = []
        for tw in ((r.json() or {}).get("data") or []):
            published = to_iso_date(tw.get("created_at")) or ""
            if published and published < since.isoformat():
                continue
            urls = self._expand_urls(tw.get("entities") or {})
            it = self._tweet_item(handle, str(tw.get("id") or ""), tw.get("text") or "", published, urls,
                                  {"metrics": tw.get("public_metrics"), "lang": tw.get("lang")})
            if it:
                out.append(it)
        return out

    # ------------------------------------------------------------- RSSHub
    def _fetch_rsshub(self, client: httpx.Client, handle: str, base: str, since: date, max_results: int) -> list[Item]:
        url = f"{base}/twitter/user/{handle}"
        r = client.get(url, headers=BROWSER)
        if r.status_code != 200:
            raise RuntimeError(f"RSSHub HTTP {r.status_code}")
        fp = feedparser.parse(r.content)
        if not fp.entries:
            raise RuntimeError("RSSHub returned no entries")
        out: list[Item] = []
        for e in fp.entries[:max_results]:
            published = ""
            for key in ("published", "published_parsed", "updated", "updated_parsed"):
                val = e.get(key)
                if val:
                    published = to_iso_date(val) or ""
                    if published:
                        break
            if published and published < since.isoformat():
                continue
            content = ""
            if e.get("content"):
                content = e["content"][0].get("value") or ""
            text = strip_html(content or e.get("summary") or e.get("title") or "")
            link = str(e.get("link") or "")
            m = re.search(r"/status/(\d+)", link)
            tweet_id = m.group(1) if m else ""
            urls = re.findall(r"https?://[^\s<>\"']+", content or "")
            it = self._tweet_item(handle, tweet_id, text, published, urls)
            if it:
                out.append(it)
        return out

    # -------------------------------------------------------- Syndication
    def _fetch_syndication(self, client: httpx.Client, handle: str, since: date, max_results: int) -> list[Item]:
        url = f"https://syndication.twitter.com/srv/timeline-profile/screen-name/{handle}"
        r = client.get(url, headers=BROWSER)
        if r.status_code == 429:
            raise RuntimeError("syndication rate limited (HTTP 429); set X_BEARER_TOKEN or X_RSSHUB_BASE")
        if r.status_code != 200:
            raise RuntimeError(f"syndication HTTP {r.status_code}")
        m = _NEXT_RE.search(r.text)
        if not m:
            raise RuntimeError("syndication payload missing __NEXT_DATA__")
        try:
            payload = json.loads(m.group(1))
        except Exception as exc:
            raise RuntimeError(f"syndication JSON parse error: {exc}")
        tweets: list[dict] = []
        self._walk_tweets(payload, tweets)
        out: list[Item] = []
        seen: set[str] = set()
        for tw in tweets:
            tid = str(tw.get("id_str") or tw.get("id") or "")
            if not tid or tid in seen:
                continue
            seen.add(tid)
            published = to_iso_date(tw.get("created_at")) or ""
            if published and published < since.isoformat():
                continue
            urls = self._expand_urls(tw.get("entities") or {})
            user = tw.get("user") or {}
            author_handle = str(user.get("screen_name") or handle)
            it = self._tweet_item(author_handle, tid, tw.get("full_text") or tw.get("text") or "", published, urls,
                                  {"metrics": {"likes": tw.get("favorite_count"), "retweets": tw.get("retweet_count")}, "lang": tw.get("lang")})
            if it:
                out.append(it)
            if len(out) >= max_results:
                break
        if not out and not tweets:
            raise RuntimeError("no tweets parsed from syndication payload")
        return out

    def _walk_tweets(self, obj, found: list[dict]) -> None:
        if isinstance(obj, dict):
            if "full_text" in obj and "created_at" in obj and ("id_str" in obj or "id" in obj):
                found.append(obj)
            for v in obj.values():
                self._walk_tweets(v, found)
        elif isinstance(obj, list):
            for v in obj:
                self._walk_tweets(v, found)
