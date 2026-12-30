"""Provider-agnostic web-search adapters for AI discovery.

Every adapter normalizes its response to the same candidate shape:

    {"title": str, "url": str, "snippet": str, "published": "YYYY-MM-DD" | "",
     "provider": str}

Built-in adapters: langsearch (default), tavily, brave, serper, exa, and
``generic`` (any JSON endpoint configured via ``ai.search.options``).
Register a new one with ``@register_provider``; it becomes selectable
everywhere (config, env REDHARVEST_SEARCH_PROVIDER / legacy NETI_SEARCH_PROVIDER, Settings UI).
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from .models import extract_domain, to_iso_date
from .textutil import strip_html


class SearchError(RuntimeError):
    """Raised when a search provider call fails."""


def _snippet(text: Any, limit: int = 900) -> str:
    s = strip_html(str(text or ""))
    return " ".join(s.split())[:limit]


def normalize_candidate(
    *,
    title: Any,
    url: Any,
    snippet: Any = "",
    published: Any = None,
    provider: str = "",
) -> dict | None:
    link = str(url or "").strip()
    if not link.startswith(("http://", "https://")):
        return None
    try:
        host = urlsplit(link).hostname or ""
    except Exception:
        return None
    if not host:
        return None
    t = " ".join(strip_html(str(title or "")).split())[:220] or link
    return {
        "title": t,
        "url": link,
        "snippet": _snippet(snippet),
        "published": to_iso_date(published) or "",
        "provider": provider,
        "domain": extract_domain(link),
    }


def _freshness_word(days: int) -> str:
    d = max(1, int(days or 7))
    if d <= 1:
        return "oneDay"
    if d <= 7:
        return "oneWeek"
    if d <= 31:
        return "oneMonth"
    return "oneYear"


class SearchProvider:
    """Base adapter. Subclasses implement ``search``."""

    name = ""
    default_base_url = ""

    def __init__(self, api_key: str = "", base_url: str = "", timeout: float = 30, options: dict | None = None):
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or self.default_base_url).strip()
        self.timeout = float(timeout or 30)
        self.options = options if isinstance(options, dict) else {}

    def search(
        self,
        query: str,
        count: int = 8,
        freshness_days: int = 7,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[dict]:
        raise NotImplementedError

    # -- helpers --
    def _client(self, **kwargs: Any) -> httpx.Client:
        return httpx.Client(timeout=httpx.Timeout(self.timeout, connect=10.0), **kwargs)

    def _json(self, resp: Any) -> dict:
        if resp.status_code != 200:
            body = (getattr(resp, "text", "") or "")[:200]
            raise SearchError(f"{self.name} HTTP {resp.status_code}: {body}")
        try:
            data = resp.json()
        except Exception:
            raise SearchError(f"{self.name} returned invalid JSON: {(getattr(resp, 'text', '') or '')[:160]}")
        if not isinstance(data, dict):
            raise SearchError(f"{self.name} returned an unexpected payload")
        return data


PROVIDERS: dict[str, type[SearchProvider]] = {}


def register_provider(cls: type[SearchProvider]) -> type[SearchProvider]:
    if not cls.name:
        raise ValueError("search provider needs a name")
    PROVIDERS[cls.name] = cls
    return cls


def provider_names() -> list[str]:
    return sorted(PROVIDERS)


def get_search_provider(name: str, cfg: dict | None = None) -> SearchProvider:
    cfg = cfg or {}
    key = (name or "").strip().lower()
    cls = PROVIDERS.get(key)
    if cls is None:
        raise SearchError(f"unknown search provider: {key!r} (available: {', '.join(provider_names())})")
    return cls(
        api_key=cfg.get("api_key", ""),
        base_url=cfg.get("base_url", ""),
        timeout=cfg.get("timeout", 30),
        options=cfg.get("options") or {},
    )


# ---------------------------------------------------------------------------
# LangSearch
# ---------------------------------------------------------------------------
@register_provider
class LangSearchProvider(SearchProvider):
    name = "langsearch"
    default_base_url = "https://api.langsearch.com/v1/web-search"

    def __init__(self, api_key="", base_url="", timeout=30, options=None):
        super().__init__(api_key=api_key, base_url=base_url, timeout=timeout, options=options)
        # Tolerate a bare base URL in settings: LangSearch is a single endpoint
        # (/v1/web-search), so "https://api.langsearch.com/v1[/]" and the bare
        # host both resolve to the same full URL instead of 404ing.
        u = (self.base_url or "").strip().rstrip("/")
        if not u:
            u = self.default_base_url
        low = u.lower()
        if low.endswith("/v1"):
            u += "/web-search"
        elif low in ("https://api.langsearch.com", "http://api.langsearch.com"):
            u += "/v1/web-search"
        self.base_url = u

    def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
        if not self.api_key:
            raise SearchError("langsearch API key is not configured")
        body: dict[str, Any] = {"query": query, "count": max(1, min(50, int(count)))}
        # LangSearch's server-side freshness window excludes fresh pages that
        # have no datePublished metadata (common for new researcher posts), so
        # the default is noLimit: recency is enforced locally on the returned
        # dates, and undated results are left for the collector/LLM to judge.
        # Set ai.search.options.freshness ("oneDay"/"oneWeek"/...) or
        # use_date_range: true to opt back into server-side filtering.
        freshness = self.options.get("freshness") or "noLimit"
        if self.options.get("use_date_range") and date_from and date_to:
            freshness = f"{date_from}..{date_to}"
        if freshness:
            body["freshness"] = freshness
        if self.options.get("include_text", True):
            body["contents"] = {"text": {"maxCharacters": int(self.options.get("text_max_chars", 800))}}
        headers = {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        with self._client() as client:
            resp = client.post(self.base_url, headers=headers, json=body)
        data = self._json(resp)
        code = data.get("code")
        if isinstance(code, int) and code not in (0, 200):
            raise SearchError(f"langsearch error {code}: {data.get('msg') or ''}")
        pages = ((data.get("data") or {}).get("webPages") or {}).get("value") or []
        out: list[dict] = []
        for p in pages:
            if not isinstance(p, dict):
                continue
            cand = normalize_candidate(
                title=p.get("name") or p.get("title"),
                url=p.get("url"),
                snippet=p.get("text") or p.get("snippet") or p.get("summary") or "",
                published=p.get("datePublished") or p.get("dateLastCrawled"),
                provider=self.name,
            )
            if cand:
                out.append(cand)
            if len(out) >= count:
                break
        return out


# ---------------------------------------------------------------------------
# Tavily
# ---------------------------------------------------------------------------
@register_provider
class TavilyProvider(SearchProvider):
    name = "tavily"
    default_base_url = "https://api.tavily.com/search"

    def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
        if not self.api_key:
            raise SearchError("tavily API key is not configured")
        body: dict[str, Any] = {
            "query": query,
            "max_results": max(1, min(20, int(count))),
            "topic": self.options.get("topic", "general"),
            "search_depth": self.options.get("search_depth", "basic"),
            "include_answer": False,
            "include_raw_content": False,
        }
        tr = self.options.get("time_range") or _fresh_to_time_range(freshness_days)
        if tr:
            body["time_range"] = tr
        headers = {"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json", "Accept": "application/json"}
        with self._client() as client:
            resp = client.post(self.base_url, headers=headers, json=body)
        data = self._json(resp)
        out: list[dict] = []
        for r in data.get("results") or []:
            if not isinstance(r, dict):
                continue
            cand = normalize_candidate(
                title=r.get("title"),
                url=r.get("url"),
                snippet=r.get("content") or r.get("snippet") or "",
                published=r.get("published_date") or r.get("publishedDate") or r.get("date"),
                provider=self.name,
            )
            if cand:
                out.append(cand)
            if len(out) >= count:
                break
        return out


def _fresh_to_time_range(days: int) -> str:
    d = max(1, int(days or 7))
    if d <= 1:
        return "day"
    if d <= 7:
        return "week"
    if d <= 31:
        return "month"
    return "year"


# ---------------------------------------------------------------------------
# Brave Search
# ---------------------------------------------------------------------------
@register_provider
class BraveProvider(SearchProvider):
    name = "brave"
    default_base_url = "https://api.search.brave.com/res/v1/web/search"

    def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
        if not self.api_key:
            raise SearchError("brave API key is not configured")
        d = max(1, int(freshness_days or 7))
        freshness = "pd" if d <= 1 else "pw" if d <= 7 else "pm" if d <= 31 else "py"
        params = {"q": query, "count": max(1, min(20, int(count))), "freshness": self.options.get("freshness") or freshness}
        headers = {"Accept": "application/json", "X-Subscription-Token": self.api_key}
        with self._client() as client:
            resp = client.get(self.base_url, headers=headers, params=params)
        data = self._json(resp)
        out: list[dict] = []
        for r in ((data.get("web") or {}).get("results") or []):
            if not isinstance(r, dict):
                continue
            cand = normalize_candidate(
                title=r.get("title"),
                url=r.get("url"),
                snippet=r.get("description") or r.get("snippet") or "",
                published=r.get("page_age") or r.get("age"),
                provider=self.name,
            )
            if cand:
                out.append(cand)
            if len(out) >= count:
                break
        return out


# ---------------------------------------------------------------------------
# Serper (Google SERP)
# ---------------------------------------------------------------------------
@register_provider
class SerperProvider(SearchProvider):
    name = "serper"
    default_base_url = "https://google.serper.dev/search"

    def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
        if not self.api_key:
            raise SearchError("serper API key is not configured")
        d = max(1, int(freshness_days or 7))
        tbs = "qdr:d" if d <= 1 else "qdr:w" if d <= 7 else "qdr:m" if d <= 31 else "qdr:y"
        body: dict[str, Any] = {"q": query, "num": max(1, min(20, int(count))), "tbs": self.options.get("tbs") or tbs}
        headers = {"X-API-KEY": self.api_key, "Content-Type": "application/json", "Accept": "application/json"}
        with self._client() as client:
            resp = client.post(self.base_url, headers=headers, json=body)
        data = self._json(resp)
        out: list[dict] = []
        for r in data.get("organic") or []:
            if not isinstance(r, dict):
                continue
            cand = normalize_candidate(
                title=r.get("title"),
                url=r.get("link") or r.get("url"),
                snippet=r.get("snippet") or "",
                published=r.get("date"),
                provider=self.name,
            )
            if cand:
                out.append(cand)
            if len(out) >= count:
                break
        return out


# ---------------------------------------------------------------------------
# Exa
# ---------------------------------------------------------------------------
@register_provider
class ExaProvider(SearchProvider):
    name = "exa"
    default_base_url = "https://api.exa.ai/search"

    def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
        if not self.api_key:
            raise SearchError("exa API key is not configured")
        body: dict[str, Any] = {
            "query": query,
            "numResults": max(1, min(20, int(count))),
            "type": self.options.get("search_type", "auto"),
            "contents": {"text": {"maxCharacters": int(self.options.get("text_max_chars", 600))}},
        }
        if date_from:
            body["startPublishedDate"] = f"{date_from}T00:00:00.000Z"
        if date_to:
            body["endPublishedDate"] = f"{date_to}T23:59:59.000Z"
        headers = {"x-api-key": self.api_key, "Content-Type": "application/json", "Accept": "application/json"}
        with self._client() as client:
            resp = client.post(self.base_url, headers=headers, json=body)
        data = self._json(resp)
        out: list[dict] = []
        for r in data.get("results") or []:
            if not isinstance(r, dict):
                continue
            snippet = r.get("text") or r.get("summary") or ""
            if not snippet and isinstance(r.get("highlights"), list):
                snippet = " ".join(str(h) for h in r["highlights"])
            cand = normalize_candidate(
                title=r.get("title"),
                url=r.get("url"),
                snippet=snippet,
                published=r.get("publishedDate") or r.get("published_date"),
                provider=self.name,
            )
            if cand:
                out.append(cand)
            if len(out) >= count:
                break
        return out


# ---------------------------------------------------------------------------
# Generic configurable JSON search endpoint
# ---------------------------------------------------------------------------
def _fmt_template(value: Any, vars: dict[str, Any]) -> Any:
    if isinstance(value, str):
        out = value
        for k, v in vars.items():
            out = out.replace("{" + k + "}", str(v))
        return out
    if isinstance(value, list):
        return [_fmt_template(v, vars) for v in value]
    if isinstance(value, dict):
        return {k: _fmt_template(v, vars) for k, v in value.items()}
    return value


def _dot_get(data: Any, path: str) -> Any:
    cur = data
    if not path:
        return cur
    for part in str(path).split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


@register_provider
class GenericProvider(SearchProvider):
    """Any JSON search API, described by ``ai.search.options`` (or ai.json search.options).

    Options: method (POST|GET), auth_header ("Authorization"), auth_prefix ("Bearer "),
    query_param ("q"), count_param ("count"), params ({...}), body ({...}),
    results_path ("results" or "data.items"), title_field / url_field /
    snippet_field / date_field (dot paths inside each result), freshness_days_field.
    """

    name = "generic"
    default_base_url = ""

    def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
        if not self.base_url:
            raise SearchError("generic search provider requires a base_url")
        opts = self.options
        method = str(opts.get("method", "POST")).upper()
        variables = {
            "query": query,
            "count": count,
            "freshness_days": freshness_days,
            "date_from": date_from or "",
            "date_to": date_to or "",
            "api_key": self.api_key,
        }
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.api_key:
            headers[str(opts.get("auth_header", "Authorization"))] = str(opts.get("auth_prefix", "Bearer ")) + self.api_key
        if method == "GET":
            params: dict[str, Any] = {}
            for k, v in (opts.get("params") or {}).items():
                params[str(k)] = _fmt_template(v, variables)
            if opts.get("query_param", "q") and not opts.get("params_has_query"):
                params.setdefault(str(opts.get("query_param", "q")), query)
            if opts.get("count_param", "count") and not opts.get("params_has_count"):
                params.setdefault(str(opts.get("count_param", "count")), count)
            with self._client() as client:
                resp = client.get(self.base_url, headers=headers, params=params)
        else:
            body: dict[str, Any] = {}
            if isinstance(opts.get("body"), dict):
                body = _fmt_template(opts["body"], variables)
                if opts.get("query_param") and str(opts["query_param"]) not in body and not opts.get("body_has_query"):
                    body.setdefault(str(opts["query_param"]), query)
                if opts.get("count_param") and str(opts["count_param"]) not in body and not opts.get("body_has_count"):
                    body.setdefault(str(opts["count_param"]), count)
            else:
                body = {"query": query, "count": count}
            with self._client() as client:
                resp = client.post(self.base_url, headers=headers, json=body)
        data = self._json(resp)
        rows = _dot_get(data, str(opts.get("results_path", "results")))
        if not isinstance(rows, list):
            raise SearchError(f"generic provider: results_path {opts.get('results_path')!r} did not resolve to a list")
        t_field = str(opts.get("title_field", "title"))
        u_field = str(opts.get("url_field", "url"))
        s_field = str(opts.get("snippet_field", "snippet"))
        d_field = opts.get("date_field")
        out: list[dict] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            cand = normalize_candidate(
                title=_dot_get(r, t_field),
                url=_dot_get(r, u_field),
                snippet=_dot_get(r, s_field) or "",
                published=_dot_get(r, str(d_field)) if d_field else None,
                provider=self.name,
            )
            if cand:
                out.append(cand)
            if len(out) >= count:
                break
        return out


def live_search(cfg: dict, query: str, count: int = 10, freshness_days: int = 30) -> dict:
    """Run a custom live web search through the configured provider."""
    query = " ".join(str(query or "").split())
    if not query:
        raise SearchError("query is empty")
    provider = get_search_provider(cfg.get("provider", ""), cfg)
    if not cfg.get("api_key") and not cfg.get("allow_keyless") and provider.name not in ("generic",):
        raise SearchError("search provider is not configured (add an API key in Settings)")
    if provider.name == "generic" and not cfg.get("base_url"):
        raise SearchError("generic search provider requires a base URL in Settings")
    t0 = time.monotonic()
    count = max(1, min(20, int(count or 10)))
    results = provider.search(query, count=count, freshness_days=max(1, int(freshness_days or 30)))
    return {
        "ok": True,
        "query": query,
        "provider": provider.name,
        "count": len(results),
        "latency_ms": int((time.monotonic() - t0) * 1000),
        "results": results,
    }


def test_search(cfg: dict, query: str = "red team C2 framework research", count: int = 2) -> dict:
    """Run a small live query through the selected provider. Raises on failure."""
    provider = get_search_provider(cfg.get("provider", ""), cfg)
    if not cfg.get("api_key") and not cfg.get("allow_keyless") and provider.name not in ("generic",):
        raise SearchError("missing API key")
    t0 = time.monotonic()
    results = provider.search(query, count=count, freshness_days=14)
    latency_ms = int((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "provider": provider.name,
        "latency_ms": latency_ms,
        "results": len(results),
        "sample": results[0]["title"][:120] if results else "",
        "sample_url": results[0]["url"] if results else "",
    }
