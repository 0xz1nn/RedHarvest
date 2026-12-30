"""CVE / vulnerability feeds collector: NVD 2.0 recent, Exploit-DB RSS, GitHub Advisories."""
from __future__ import annotations

import gzip
import json
import time
from datetime import date

import feedparser
import httpx

from core.models import Item, now_iso, to_iso_date
from core.registry import CollectorPlugin
from core.textutil import normalize, strip_html, term_in

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
BROWSER = {"User-Agent": UA, "Accept": "application/json, application/rss+xml, application/xml;q=0.9, */*;q=0.8"}


class CVEFeedCollector(CollectorPlugin):
    name = "cve_feed"
    source = "CVE"

    def __init__(self) -> None:
        self.last_errors: list[str] = []

    def fetch(self, config: dict, since: date) -> list[Item]:
        self.last_errors = []
        items: list[Item] = []
        attempted = 0
        succeeded = 0

        nvd_cfg = config.get("nvd") or {}
        if nvd_cfg.get("enabled", True):
            attempted += 1
            try:
                out = self._fetch_nvd(nvd_cfg, since)
                items.extend(out)
                succeeded += 1
            except Exception as exc:
                self.last_errors.append(f"NVD: {type(exc).__name__}: {exc}")

        edb_cfg = config.get("exploitdb") or {}
        if edb_cfg.get("enabled", True):
            attempted += 1
            try:
                out = self._fetch_exploitdb(edb_cfg, since)
                items.extend(out)
                succeeded += 1
            except Exception as exc:
                self.last_errors.append(f"Exploit-DB: {type(exc).__name__}: {exc}")

        adv_cfg = config.get("github_advisories") or {}
        if adv_cfg.get("enabled", True):
            attempted += 1
            try:
                out = self._fetch_advisories(adv_cfg, since)
                items.extend(out)
                succeeded += 1
            except Exception as exc:
                self.last_errors.append(f"GitHub Advisories: {type(exc).__name__}: {exc}")

        if attempted and succeeded == 0:
            raise RuntimeError(f"all CVE sub-feeds failed: {self.last_errors[0] if self.last_errors else 'unknown'}")
        return items

    # -------------------------------------------------------------------- NVD
    def _fetch_nvd(self, cfg: dict, since: date) -> list[Item]:
        url = cfg.get("recent_gz_url") or "https://nvd.nist.gov/feeds/json/cve/2.0/nvdcve-2.0-recent.json.gz"
        timeout = float(cfg.get("timeout", 60))
        # NVD's CDN occasionally answers 406/403 to non-browser clients; rotate
        # a few header profiles and retry before giving up on the sub-feed.
        header_sets = [
            {"User-Agent": UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"},
            {"User-Agent": "Mozilla/5.0", "Accept": "*/*"},
            {"User-Agent": "redharvest/2.0", "Accept": "application/gzip, application/json, */*"},
        ]
        raw = b""
        last_err = ""
        for attempt in range(3):
            hdrs = header_sets[attempt % len(header_sets)]
            try:
                with httpx.Client(headers=hdrs, timeout=timeout, follow_redirects=True) as client:
                    resp = client.get(url)
                if resp.status_code == 200 and resp.content:
                    raw = resp.content
                    break
                last_err = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
            time.sleep(1.5)
        if not raw:
            raise RuntimeError(f"NVD download failed ({last_err or 'empty response'})")
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8", "replace"))
        vulns = data.get("vulnerabilities") or []
        max_items = int(cfg.get("max_items", 6000))
        require_any = [str(t) for t in (cfg.get("require_any") or [])]
        since_iso = since.isoformat()
        out: list[Item] = []
        for entry in vulns[:max_items]:
            cve = entry.get("cve") if isinstance(entry, dict) else None
            if not isinstance(cve, dict):
                continue
            cid = str(cve.get("id") or "").strip()
            if not cid:
                continue
            if str(cve.get("vulnStatus") or "").lower() == "rejected":
                continue
            descs = cve.get("descriptions") or []
            desc = ""
            for d in descs:
                if isinstance(d, dict) and d.get("lang") == "en":
                    desc = str(d.get("value") or "").strip()
                    break
            if not desc and descs:
                desc = str((descs[0] or {}).get("value") or "").strip()
            if not desc:
                continue
            # Volume gate: NVD publishes ~5k recent CVEs; only let through ones
            # already flagged as exploited (CISA KEV) or explicitly carrying a
            # strong exploitation signal. The real include/exclude decision is
            # still made by the filter plugins.
            is_kev = bool(cve.get("cisaExploitAdd"))
            if require_any and not is_kev:
                hay = normalize(f"{cid} {desc}")
                if not any(term_in(hay, t) for t in require_any):
                    continue
            published = to_iso_date(cve.get("published")) or ""
            last_mod = to_iso_date(cve.get("lastModified")) or published
            if published and published < since_iso:
                continue
            score, severity = self._cvss(cve.get("metrics") or {})
            cwes: list[str] = []
            for w in cve.get("weaknesses") or []:
                for d in (w or {}).get("description") or []:
                    val = str((d or {}).get("value") or "")
                    if val and val not in cwes:
                        cwes.append(val)
            out.append(Item(
                title=cid,
                published=published,
                url=f"https://nvd.nist.gov/vuln/detail/{cid}",
                source="CVE",
                description=desc,
                author="NVD",
                domain="nvd.nist.gov",
                last_updated=last_mod or None,
                has_code_link=False,
                origins=["NVD"],
                extra={
                    "subfeed": "nvd",
                    "cve_id": cid,
                    "cvss_score": score,
                    "severity": severity,
                    "cwe": cwes,
                    "vuln_status": cve.get("vulnStatus"),
                    "kev": is_kev,
                    "kev_due": to_iso_date(cve.get("cisaActionDue")) or None,
                },
            ))
        return out

    @staticmethod
    def _cvss(metrics: dict) -> tuple[float | None, str]:
        for key in ("cvssMetricV40", "cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
            arr = metrics.get(key)
            if not arr:
                continue
            first = arr[0] or {}
            cvss_data = first.get("cvssData") or {}
            score = cvss_data.get("baseScore") or first.get("baseScore")
            severity = cvss_data.get("baseSeverity") or first.get("baseSeverity") or first.get("severity") or ""
            try:
                return float(score) if score is not None else None, str(severity)
            except Exception:
                return None, str(severity)
        return None, ""

    # -------------------------------------------------------------- Exploit-DB
    def _fetch_exploitdb(self, cfg: dict, since: date) -> list[Item]:
        url = cfg.get("url") or "https://www.exploit-db.com/rss.xml"
        timeout = float(cfg.get("timeout", 20))
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url, headers=BROWSER)
            resp.raise_for_status()
            fp = feedparser.parse(resp.content)
        if not fp.entries:
            raise RuntimeError("no entries in Exploit-DB feed")
        since_iso = since.isoformat()
        out: list[Item] = []
        for e in fp.entries[:120]:
            title = str(e.get("title") or "").strip()
            link = str(e.get("link") or "").strip()
            if not title or not link:
                continue
            published = ""
            for key in ("published", "published_parsed", "updated", "updated_parsed"):
                val = e.get(key)
                if val:
                    published = to_iso_date(val) or ""
                    if published:
                        break
            if published and published < since_iso:
                continue
            desc = strip_html(e.get("summary") or e.get("description") or "") or title
            etype = ""
            if title.startswith("["):
                etype = title[1:title.find("]")] if "]" in title else ""
            out.append(Item(
                title=title,
                published=published,
                url=link,
                source="CVE",
                description=desc,
                author="Exploit-DB",
                domain="exploit-db.com",
                last_updated=published or None,
                has_code_link=True,  # Exploit-DB entries are exploit code listings
                origins=["Exploit-DB"],
                extra={"subfeed": "exploitdb", "edb_type": etype},
            ))
        return out

    # ------------------------------------------------------- GitHub Advisories
    def _fetch_advisories(self, cfg: dict, since: date) -> list[Item]:
        url = cfg.get("url") or "https://api.github.com/advisories"
        params = {"per_page": int(cfg.get("per_page", 60)), "sort": "published", "direction": "desc"}
        headers = {"User-Agent": "redharvest/2.0", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        token = str(cfg.get("token") or "").strip()
        if token and not token.startswith("${"):
            headers["Authorization"] = f"Bearer {token}"
        timeout = float(cfg.get("timeout", 20))
        with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url, params=params)
            if resp.status_code == 403 or resp.status_code == 429:
                raise RuntimeError(f"HTTP {resp.status_code} (rate limited)")
            resp.raise_for_status()
            data = resp.json()
        if not isinstance(data, list):
            raise RuntimeError("unexpected advisory payload")
        since_iso = since.isoformat()
        out: list[Item] = []
        for adv in data:
            if not isinstance(adv, dict):
                continue
            if adv.get("withdrawn_at"):
                continue
            summary = str(adv.get("summary") or "").strip()
            html_url = str(adv.get("html_url") or "").strip()
            if not summary or not html_url:
                continue
            published = to_iso_date(adv.get("published_at")) or ""
            if published and published < since_iso:
                continue
            last_mod = to_iso_date(adv.get("updated_at")) or published
            desc = str(adv.get("description") or "").strip() or summary
            cwes = []
            for c in adv.get("cwes") or []:
                val = str(c)
                if val and val not in cwes:
                    cwes.append(val)
            cvss = adv.get("cvss") or {}
            out.append(Item(
                title=summary,
                published=published,
                url=html_url,
                source="CVE",
                description=desc,
                author="GitHub Advisories",
                domain="github.com",
                last_updated=last_mod or None,
                has_code_link=False,
                origins=["GitHub Advisories"],
                extra={
                    "subfeed": "github_advisory",
                    "ghsa_id": adv.get("ghsa_id"),
                    "cve_id": adv.get("cve_id"),
                    "severity": adv.get("severity"),
                    "cvss_score": cvss.get("score"),
                    "cwe": cwes,
                    "ecosystems": [v.get("package", {}).get("ecosystem") for v in (adv.get("vulnerabilities") or []) if isinstance(v, dict)][:5],
                },
            ))
        return out
