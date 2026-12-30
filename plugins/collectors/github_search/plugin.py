"""GitHub collector.

Layer 1: crawl seed repo READMEs for embedded references -> candidate pool.
Layer 2: repository search templates with {DATE}; split date windows when a
query returns >1000 results; mine candidate repos from the pool (bounded).
Respects GitHub search rate limits (10/min unauth, 30/min with PAT).
"""
from __future__ import annotations

import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from core import candidates
from core.models import Item, to_iso_date
from core.registry import CollectorPlugin
from core.textutil import extract_links

API = "https://api.github.com"
SEARCH_CAP = 1000

SKIP_LINK_HOSTS = {
    "twitter.com", "x.com", "youtube.com", "youtu.be", "linkedin.com", "facebook.com",
    "discord.gg", "discord.com", "reddit.com", "t.me", "telegram.me", "instagram.com",
    "img.shields.io", "shields.io", "badge.fury.io", "badgen.net", "travis-ci.org",
    "travis-ci.com", "github.com", "raw.githubusercontent.com", "gist.github.com",
    "paypal.me", "patreon.com", "opencollective.com", "buymeacoffee.com", "ko-fi.com",
    "archive.org", "web.archive.org", "creativecommons.org", "opensource.org",
    "choosealicense.com", "git-scm.com", "docs.github.com", "help.github.com",
    "github.blog", "github.io", "google.com", "forms.gle", "amazon.com", "aws.amazon.com",
    "azure.microsoft.com", "learn.microsoft.com", "docs.microsoft.com", "developer.mozilla.org",
    "wikipedia.org", "en.wikipedia.org", "medium.com", "dev.to", "hashnode.com",
}
GITHUB_NON_REPO = {
    "blob", "tree", "raw", "issues", "pull", "pulls", "releases", "releases/tag", "sponsors",
    "topics", "search", "orgs", "settings", "marketplace", "login", "join", "features",
    "about", "pricing", "collections", "events", "explore", "apps", "codespaces", "security",
    "customer-stories", "readme", "trending", "site", "contact", "enterprise", "team",
    "solutions", "resources", "github", "notifications", "new", "organizations", "users",
}


class GitHubSearchCollector(CollectorPlugin):
    name = "github_search"
    source = "GITHUB"

    def __init__(self) -> None:
        self.last_errors: list[str] = []
        self._client: httpx.Client | None = None
        self._config: dict = {}
        self._wait_on_limit = True
        self._max_wait = 75.0

    # ------------------------------------------------------------------ fetch
    def fetch(self, config: dict, since: date) -> list[Item]:
        self.last_errors = []
        self._config = config
        self._wait_on_limit = bool(config.get("wait_on_rate_limit", True))
        self._max_wait = float(config.get("max_rate_limit_wait", 75))
        token = str(config.get("token") or "").strip()
        headers = {
            "User-Agent": "redharvest/2.0 (+local security research collector)",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token and not token.startswith("${"):
            headers["Authorization"] = f"Bearer {token}"
        timeout = float(config.get("request_timeout", 20))
        items: list[Item] = []
        with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
            self._client = client
            # Layer 1 — seed repos: mine embedded links/references only
            for repo in config.get("seed_repos") or []:
                try:
                    items.extend(self._mine_seed_repo(str(repo), int(config.get("seed_reference_limit_per_repo", 150))))
                except Exception as exc:
                    self.last_errors.append(f"seed {repo}: {type(exc).__name__}: {exc}")
            # Layer 2 — candidate repos mined from seeds (bounded, fresh only)
            try:
                items.extend(self._fetch_candidate_repos(config, since))
            except Exception as exc:
                self.last_errors.append(f"candidate repos: {type(exc).__name__}: {exc}")
            # Layer 2 — search queries
            queries = [str(q) for q in (config.get("query_templates") or []) if str(q).strip()]
            successes = 0
            failures = 0
            last_exc: Exception | None = None
            until = date.today()
            for template in queries:
                try:
                    repos = self._search_template(template, since, until)
                    successes += 1
                    for repo in repos:
                        if repo.get("fork") and not config.get("include_forks", False):
                            continue
                        if repo.get("archived"):
                            continue
                        # GitHub's OR-merge of multiple pushed: qualifiers can leak
                        # old repos; enforce the window client-side.
                        pushed = to_iso_date(repo.get("pushed_at")) or ""
                        if pushed and pushed < since.isoformat():
                            continue
                        it = self._repo_to_item(repo, origin="GitHub search", query=template)
                        if it is not None:
                            items.append(it)
                except Exception as exc:
                    failures += 1
                    last_exc = exc
                    self.last_errors.append(f"search '{template[:60]}': {exc}")
            if queries and successes == 0 and failures > 0:
                raise RuntimeError(f"all GitHub search queries failed: {last_exc}")
            # Optional authenticated code search
            code_cfg = config.get("code_search") or {}
            if code_cfg.get("enabled") and token:
                items.extend(self._code_search(code_cfg, config, since))
        self._client = None
        return items

    # ------------------------------------------------------------ HTTP helper
    def _get_json(self, url: str, params: dict | None = None, headers: dict | None = None) -> dict:
        client = self._client
        assert client is not None
        last_error = ""
        for attempt in range(3):
            resp = client.get(url, params=params, headers=headers)
            if resp.status_code in (403, 429):
                remaining = resp.headers.get("x-ratelimit-remaining")
                body = resp.text[:300].lower()
                if remaining == "0" or "rate limit" in body or resp.status_code == 429:
                    reset = resp.headers.get("x-ratelimit-reset")
                    try:
                        wait = max(1, int(reset) - int(time.time()) + 1)
                    except Exception:
                        wait = 60
                    if self._wait_on_limit and wait <= self._max_wait:
                        time.sleep(wait)
                        last_error = f"rate limited (waited {wait}s)"
                        continue
                    raise RuntimeError(f"rate limited; reset in {wait}s")
            if resp.status_code == 401:
                raise RuntimeError("GitHub token rejected (401)")
            if resp.status_code in (422, 451):
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:120]}")
            if resp.status_code >= 500:
                last_error = f"HTTP {resp.status_code}"
                time.sleep(2)
                continue
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(last_error or "GitHub request failed")

    # ------------------------------------------------------------- seed repos
    def _fetch_readme(self, repo: str) -> str:
        client = self._client
        assert client is not None
        resp = client.get(f"{API}/repos/{repo}/readme", headers={"Accept": "application/vnd.github.raw+json"})
        if resp.status_code == 200 and resp.text.strip():
            return resp.text
        # fallback to raw.githubusercontent (does not consume API quota)
        for branch in ("main", "master"):
            rr = client.get(f"https://raw.githubusercontent.com/{repo}/{branch}/README.md")
            if rr.status_code == 200 and rr.text.strip():
                return rr.text
        raise RuntimeError(f"README unavailable (HTTP {resp.status_code})")

    def _mine_seed_repo(self, repo: str, limit: int) -> list[Item]:
        readme = self._fetch_readme(repo)
        links = extract_links(readme)[:limit]
        site_urls: list[str] = []
        repo_names: list[str] = []
        for link in links:
            try:
                parts = urlsplit(link)
            except Exception:
                continue
            host = (parts.hostname or "").lower()
            bare = host[4:] if host.startswith("www.") else host
            if bare == "github.com":
                segs = [s for s in parts.path.strip("/").split("/") if s]
                if len(segs) >= 2 and segs[0].lower() not in GITHUB_NON_REPO:
                    if segs[1] not in ("blob", "tree", "issues", "pulls", "releases", "raw"):
                        full = f"{segs[0]}/{segs[1]}"
                        if full.lower() != repo.lower():
                            repo_names.append(full)
                continue
            if bare in SKIP_LINK_HOSTS or any(bare.endswith("." + h) for h in SKIP_LINK_HOSTS):
                continue
            if not bare or "." not in bare:
                continue
            site_urls.append(link)
        if site_urls:
            candidates.add_sites(site_urls, origin=f"seed:{repo}")
        if repo_names:
            candidates.add_repos(repo_names, origin=f"seed:{repo}")
        # seed repos themselves are not emitted (mostly awesome-lists / not news)
        return []

    def _fetch_candidate_repos(self, config: dict, since: date) -> list[Item]:
        ccfg = config.get("candidate_repos") or {}
        if not ccfg.get("enabled", True):
            return []
        max_n = int(ccfg.get("max_per_run", 6))
        out: list[Item] = []
        for cand in candidates.pending_repos(max_n):
            full_name = cand.get("full_name") or ""
            if not full_name:
                continue
            try:
                repo = self._get_json(f"{API}/repos/{full_name}")
            except RuntimeError as exc:
                msg = str(exc)
                if "rate limited" in msg:
                    self.last_errors.append(f"candidate repos paused: {msg}")
                    break
                candidates.mark_repo(full_name, "error")
                self.last_errors.append(f"candidate {full_name}: {msg}")
                continue
            except Exception as exc:
                candidates.mark_repo(full_name, "error")
                self.last_errors.append(f"candidate {full_name}: {type(exc).__name__}: {exc}")
                continue
            candidates.mark_repo(full_name, "fetched")
            it = self._repo_to_item(repo, origin="Seed reference")
            if it is None:
                continue
            # reference-expansion repos are only interesting if freshly pushed
            if not it.published or it.published < since.isoformat():
                continue
            out.append(it)
        return out

    # ---------------------------------------------------------------- search
    def _search_template(self, template: str, since: date, until: date) -> list[dict]:
        return self._search_window(template, since, until, depth=0)

    def _search_window(self, template: str, since: date, until: date, depth: int) -> list[dict]:
        cfg = self._config
        per_page = max(1, min(100, int(cfg.get("per_page", 100))))
        # NOTE: GitHub merges multiple `pushed:` qualifiers with OR, which leaks
        # old repos. Use a single inclusive range instead: pushed:FROM..TO.
        has_pushed = "pushed:" in template
        q = template.replace("{DATE}", since.isoformat())
        if has_pushed:
            q = re.sub(r"\s*pushed:\S+", "", q).strip()
            q = f"{q} pushed:{since.isoformat()}..{until.isoformat()}"
        params = {"q": q, "sort": "updated", "order": "desc", "per_page": per_page, "page": 1}
        data = self._get_json(f"{API}/search/repositories", params=params)
        total = int(data.get("total_count") or 0)
        if total > SEARCH_CAP and has_pushed and depth < 3 and since < until:
            span = until - since
            mid = since + span // 2
            if mid >= since and mid < until:
                left = self._search_window(template, since, mid, depth + 1)
                right = self._search_window(template, mid + timedelta(days=1), until, depth + 1)
                return left + right
        results = list(data.get("items") or [])
        max_pages = max(1, int(cfg.get("max_pages_per_query", 1)))
        pages = min(max_pages, math.ceil(min(total, SEARCH_CAP) / per_page))
        for page in range(2, pages + 1):
            params["page"] = page
            data = self._get_json(f"{API}/search/repositories", params=params)
            results.extend(data.get("items") or [])
        return results

    def _code_search(self, code_cfg: dict, config: dict, since: date) -> list[Item]:
        out: list[Item] = []
        seen: set[str] = set()
        for query in code_cfg.get("queries") or []:
            try:
                q = f"{query} pushed:>{since.isoformat()}"
                data = self._get_json(f"{API}/search/code", params={"q": q, "per_page": 30})
                for result in data.get("items") or []:
                    repo = result.get("repository") or {}
                    html_url = repo.get("html_url")
                    if not html_url or html_url in seen:
                        continue
                    seen.add(html_url)
                    it = self._repo_to_item(repo, origin="GitHub code search", query=str(query))
                    if it is not None:
                        out.append(it)
            except Exception as exc:
                self.last_errors.append(f"code search '{str(query)[:40]}': {exc}")
        return out

    # ------------------------------------------------------------- conversion
    def _repo_to_item(self, repo: dict, origin: str, query: str = "") -> Item | None:
        if not repo:
            return None
        if repo.get("fork") and not self._config.get("include_forks", False):
            return None
        full_name = (repo.get("full_name") or repo.get("name") or "").strip()
        html_url = (repo.get("html_url") or "").strip()
        if not full_name or not html_url:
            return None
        pushed = to_iso_date(repo.get("pushed_at") or repo.get("updated_at")) or ""
        created = to_iso_date(repo.get("created_at")) or ""
        published = pushed or created
        topics = [str(t) for t in (repo.get("topics") or [])]
        description = (repo.get("description") or "").strip()
        tags_text = " ".join(topics)
        desc_combined = f"{description} {tags_text}".strip()
        owner = (repo.get("owner") or {}).get("login") or full_name.split("/")[0]
        it = Item(
            title=full_name,
            published=published,
            url=html_url,
            source="GITHUB",
            description=desc_combined,
            author=owner,
            domain="github.com",
            stars=int(repo.get("stargazers_count") or 0),
            language=repo.get("language"),
            last_updated=pushed or created or None,
            has_code_link=True,
            origins=[origin],
            extra={
                "topics": topics,
                "forks": repo.get("forks_count"),
                "created_at": created or None,
                "archived": bool(repo.get("archived")),
                "size_kb": repo.get("size"),
                "search_query": query or None,
                "repo_full_name": full_name,
            },
        )
        return it
