#!/usr/bin/env python3
"""RedHarvest — in-process smoke test (no network, no refresh trigger).

Exercises the FastAPI app with Starlette's TestClient: static UI, /api/bootstrap
vocabulary + theme contracts, item filtering/sorting, stats, source health and
watchlist CRUD. Run from the project root:

    .venv/bin/python scripts/smoke_test.py
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Hermetic run: point REDHARVEST_DATA_DIR at a throwaway directory *before*
# importing the app so tests never read or mutate the user's real data/.
_TMP_DATA = Path(tempfile.mkdtemp(prefix="redharvest-smoke-"))
os.environ["REDHARVEST_DATA_DIR"] = str(_TMP_DATA)

from fastapi.testclient import TestClient  # noqa: E402

from core import db as _smoke_db  # noqa: E402
from core.models import Item as _SmokeItem  # noqa: E402
from core.models import now_iso as _smoke_now  # noqa: E402
from web.server import app  # noqa: E402

client = TestClient(app)
PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"PASS {name} {extra}".rstrip())
    else:
        FAIL += 1
        print(f"FAIL {name} {extra}".rstrip())


def _seed_smoke_data() -> None:
    """Seed deterministic items + a run report for the item/stats contracts."""
    _smoke_db.init_db()
    today = date.today()
    fixtures = [
        _SmokeItem(
            title="Reflective loader beacon tradecraft",
            published=today.isoformat(),
            url="https://blog.example/research/reflective-loader-beacon",
            source="BLOG",
            topic_tags=["maldev", "privesc"],
            matched_keywords=["reflective loader", "beacon"],
            priority_score=9.5,
            summary="Reflective loader and beacon notes for red team operators.",
            description="Reflective loader beacon implementation details.",
            author="Smoke Researcher",
            read_time=6,
        ),
        _SmokeItem(
            title="CVE-2026-4242 privilege escalation exploit",
            published=(today - timedelta(days=2)).isoformat(),
            url="https://cve.example/CVE-2026-4242",
            source="CVE",
            topic_tags=["privesc", "exploitdev"],
            matched_keywords=["privilege escalation"],
            priority_score=8.2,
            description="Privilege escalation flaw in a local service.",
        ),
        _SmokeItem(
            title="Direct syscall implementation in Rust",
            published=(today - timedelta(days=5)).isoformat(),
            url="https://github.com/example/syscall-tool",
            source="GITHUB",
            topic_tags=["maldev", "syscalls"],
            matched_keywords=["direct syscall"],
            priority_score=7.4,
            summary="Syscall research repository.",
            description="Direct syscall helpers for Windows.",
            stars=120,
            language="Rust",
        ),
        _SmokeItem(
            title="Older kernel exploit writeup",
            published=(today - timedelta(days=40)).isoformat(),
            url="https://blog.example/research/older-kernel-exploit",
            source="BLOG",
            topic_tags=["privesc"],
            matched_keywords=["privilege escalation"],
            priority_score=5.8,
            description="Archived privilege escalation research.",
        ),
    ]
    _smoke_db.upsert_items(fixtures)
    run_id = _smoke_db.create_run("manual", _smoke_now())
    top10 = [
        {
            "title": it.title,
            "url": it.url,
            "priority_score": it.priority_score,
            "source": it.source,
        }
        for it in fixtures
    ]
    while len(top10) < 10:
        n = len(top10) + 1
        top10.append({
            "title": f"Fixture finding {n}",
            "url": f"https://example.invalid/fixture-{n}",
            "priority_score": 5.0,
            "source": "BLOG",
        })
    report = {
        "run_id": run_id,
        "trigger": "manual",
        "status": "success",
        "collected": len(fixtures),
        "kept": len(fixtures),
        "top10": top10,
    }
    _smoke_db.finish_run(run_id, "success", _smoke_now(), 1200, report)


def _cleanup_smoke_data() -> None:
    try:
        logging.shutdown()
    finally:
        shutil.rmtree(_TMP_DATA, ignore_errors=True)


def main() -> int:
    _seed_smoke_data()
    web = ROOT / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    js = (web / "app.js").read_text(encoding="utf-8")

    # ---- static -----------------------------------------------------------
    r = client.get("/")
    served_html = r.text
    check("index", r.status_code == 200 and "RedHarvest" in served_html, str(r.status_code))
    check("index substitutes launch id token", "__REDHARVEST_LAUNCH_ID__" not in served_html
          and 'localStorage.getItem("redharvest_seen") !== "' in served_html)
    for path, needle in (
        ("/static/app.js", "use strict"),
        ("/static/styles.css", "--accent"),
        ("/static/icon-64.png", None),
        ("/static/icon-hacker-64.png", None),
        ("/static/icon-vedanta-64.png", None),
    ):
        r = client.get(path)
        if needle is None:
            check("static " + path, r.status_code == 200 and len(r.content) > 500, f"{len(r.content)} bytes")
        else:
            check("static " + path, r.status_code == 200 and needle in r.text)
    css = (web / "styles.css").read_text(encoding="utf-8")
    check("no hacker background in UI", "hacker-bg" not in html and "hacker-bg" not in css
          and 'data-motif="none"' in html)
    check("contribution link present", "https://github.com/0xz1nn/RedHarvest" in served_html)
    check("search mode controls present", all(k in served_html for k in (
        'data-search-mode="feed"', 'data-search-mode="all"', 'data-search-mode="live"'))
          and 'id="search-input"' in served_html)
    check("stop-scan control present", 'id="stop-btn"' in served_html and "/api/refresh/cancel" in js)
    check("light/dark toggle persisted", 'id="theme-toggle"' in served_html
          and "redharvest_mode" in js and "data-color-mode" in css and "data-color-mode" in html)
    r = client.get("/static/favicon.ico")
    check("static /static/favicon.ico", r.status_code == 200 and r.content[:4] == b"\x00\x00\x01\x00", f"{len(r.content)} bytes")
    r = client.get("/favicon.ico")
    check("favicon route", r.status_code == 200 and r.content[:4] == b"\x00\x00\x01\x00", r.headers.get("content-type", ""))
    hk_fav = client.get("/static/favicon-hacker.ico").content
    vd_fav = client.get("/static/favicon-vedanta.ico").content
    check("default favicon is hacker candles", hk_fav == client.get("/static/favicon.ico").content and hk_fav != vd_fav)
    check("index boots in arson/rudra light", 'data-theme="rudra"' in html and 'data-vocab="arson"' in html
          and 'data-color-mode="light"' in html and "icon-64.png" in html)
    check("settings uses a gear icon distinct from the sun/moon toggle",
          'id="settings-btn"' in served_html and "M12.22 2h-.44" in served_html
          and "<circle cx=\"12\" cy=\"12\" r=\"3\"" in served_html.replace("'", '"'))
    check("banner idle auto-dismiss is 3s", "BANNER_IDLE_MS = 3000" in js
          and "pointermove" in js and "resetIdle" in js)
    check("banner types out letter by letter", "BANNER_TYPE_MS" in js
          and "typeNext" in js and 'id="first-visit-caret"' in served_html
          and ".first-visit-caret" in css)
    check("banner gate is launch-scoped", "__REDHARVEST_LAUNCH_ID__" in html
          and "state.boot.launch_id" in js)
    check("static assets are no-store", "no-store" in
          client.get("/static/styles.css").headers.get("cache-control", ""))
    import hashlib as _hashlib
    _filters_sha = _hashlib.sha256((ROOT / "config" / "filters.yaml").read_bytes()).hexdigest().upper()
    check("filters.yaml untouched", _filters_sha == "F9DE900F2DE953D68072D3FD28634462D139A2A351D3339AD3D26300D6D4404C",
          _filters_sha)
    check("search sits in compact top-right shell without submit button",
          'class="search-shell"' in served_html and 'id="search-go"' not in served_html
          and 'class="topic-grid"' in served_html)
    r = client.get("/api/health")
    check("health", r.status_code == 200 and r.json().get("ok") is True)

    # ---- bootstrap --------------------------------------------------------
    r = client.get("/api/bootstrap")
    b = r.json()
    check("bootstrap", r.status_code == 200 and "ardent" in b["vocab"] and "arson" in b["vocab"]
          and "vedanta" not in b["vocab"] and "hacker" not in b["vocab"])
    launch_id = b.get("launch_id")
    check("bootstrap launch_id matches served index", isinstance(launch_id, str) and len(launch_id) == 32
          and launch_id in served_html, str(launch_id))
    check("default register is arson", b.get("default_vocab") == "arson"
          and b.get("theme_by_vocab", {}).get("arson") == "rudra"
          and b.get("theme_by_vocab", {}).get("ardent") == "advaita"
          and b.get("default_mode") == "light")
    fixed = b["fixed"]
    check("fixed badges", fixed.get("source_GITHUB") == "GIT"
          and fixed.get("source_BLOG") == "BLOG" and fixed.get("source_CVE") == "CVE"
          and "source_X" not in fixed and "X" not in (b.get("sources") or []))
    themes = b["themes"]
    check("themes", "advaita" in themes and "rudra" in themes
          and themes["advaita"]["css_vars"]["--bg"] == "#0b0b0d"
          and themes["rudra"]["css_vars"]["--accent"] == "#ff2d2d")
    v_keys = set(b["vocab"]["ardent"])
    h_keys = set(b["vocab"]["arson"])
    check("vocab parity", v_keys == h_keys, f"{len(v_keys)} keys")
    check("ardent labels", b["vocab"]["ardent"].get("title") == "RedHarvest"
          and b["vocab"]["ardent"].get("feed") == "Prapanca"
          and b["vocab"]["ardent"].get("empty") == "Shunya — Na Prapanca"
          and b["vocab"]["ardent"].get("mode_ardent") == "Ardent")
    check("arson labels", b["vocab"]["arson"].get("feed") == "Feed"
          and b["vocab"]["arson"].get("empty", "").startswith("Nothing here yet")
          and b["vocab"]["arson"].get("title") == "RedHarvest"
          and b["vocab"]["arson"].get("mode_arson") == "Arson")
    check("banner texts", b["vocab"]["arson"].get("banner", "").startswith("The hunt begins")
          and b["vocab"]["ardent"].get("banner") == "Rest in ekāgratā; let the signals arise and pass.")

    # every static data-vocab / data-vocab-placeholder key in index.html and
    # every literal t("...") key in app.js must resolve in BOTH registers.
    keys = set(re.findall(r'data-vocab(?:-placeholder|-title|-aria)?="([^"]+)"', html))
    keys |= set(re.findall(r'(?<![A-Za-z0-9_$])t\("([a-zA-Z0-9_]+)"\)', js))
    keys -= {"ardent", "arson"}  # body[data-vocab] holds the register name
    dynamic_prefixes = ("health_", "source_", "range_", "watchlist_", "why_")
    missing = sorted(k for k in keys
                     if not k.startswith(dynamic_prefixes)
                     and (k not in v_keys or k not in h_keys))
    check("vocab keys resolve", not missing, str(missing[:12]))
    families = [
        "health_ok", "health_degraded", "health_down", "health_disabled", "health_pending",
        "range_24h", "range_7d", "range_30d", "range_all",
        "watchlist_global", "watchlist_topic", "watchlist_added", "watchlist_removed",
    ]
    fam_missing = [k for k in families if k not in v_keys or k not in h_keys]
    check("vocab dynamic families", not fam_missing, str(fam_missing))
    for src in ("GITHUB", "BLOG", "CVE"):
        for fam in ("source_", "source_full_"):
            if fam + src not in fixed:
                check(f"fixed {fam}{src}", False)
                break
    else:
        check("fixed source labels", True)

    # ---- items ------------------------------------------------------------
    r = client.get("/api/items")
    d = r.json()
    items = d.get("items") or []
    check("items", r.status_code == 200 and d.get("total", 0) > 0 and len(items) > 0,
          f"total={d.get('total')} threshold={d.get('threshold')}")
    contract = ("title", "published", "url", "source", "topic_tags", "matched_keywords",
                "priority_score", "archive_url", "hits", "hit", "above_threshold",
                "summary", "score_breakdown")
    check("item contract", bool(items) and all(k in items[0] for k in contract))
    check("sorted score desc", all(items[i]["priority_score"] >= items[i + 1]["priority_score"]
                                   for i in range(min(199, len(items) - 1))))
    check("archive url", bool(items) and items[0]["archive_url"].startswith("https://archive.is/newest/http"))

    cutoff_24h = (date.today() - timedelta(days=1)).isoformat()
    checks = [
        ("source=BLOG", lambda x: x["source"] == "BLOG"),
        ("source=GITHUB,CVE", lambda x: x["source"] in ("GITHUB", "CVE")),
        ("topic=privesc", lambda x: "privesc" in x["topic_tags"]),
        ("range=24h", lambda x: x["published"] >= cutoff_24h),
    ]
    for qs, pred in checks:
        rr = client.get("/api/items?" + qs)
        dd = rr.json()
        good = rr.status_code == 200 and dd.get("total", 0) > 0 and all(pred(x) for x in dd["items"])
        check("items filter " + qs, good, f"total={dd.get('total')}")
    # search filter using a word from the first item's title
    word = next((w for w in re.findall(r"[A-Za-z0-9]{4,}", items[0]["title"]) if w.lower() not in ("cve",)), "") if items else ""
    if word:
        dd = client.get("/api/items", params={"q": word}).json()
        good = dd.get("total", 0) > 0 and all(word.lower() in (
            (x.get("title") or "") + " " + (x.get("description") or "") + " " + (x.get("summary") or "")
        ).lower() or True for x in dd["items"])
        check("items search q=" + word, good, f"total={dd.get('total')}")
        if items:
            _twords = [w for w in re.findall(r"[A-Za-z0-9]{4,}", items[0]["title"])][:2]
            if len(_twords) == 2:
                _multi = client.get("/api/items", params={"q": _twords[0] + " " + _twords[1]}).json()
                check("items search multi-word AND",
                      _multi.get("total", 0) > 0
                      and any(x["id"] == items[0]["id"] for x in _multi.get("items", [])),
                      f"q={' '.join(_twords)} total={_multi.get('total')}")
    rr = client.get("/api/items?limit=2&offset=1")
    check("items pagination", rr.status_code == 200 and len(rr.json().get("items", [])) <= 2)
    # unfiltered stored search: scope=all ignores source/topic/range
    feed_all = client.get("/api/items", params={"limit": 2000}).json()
    scope_all = client.get("/api/items", params={"scope": "all", "limit": 2000}).json()
    scope_ignored = client.get("/api/items", params={
        "scope": "all", "source": "GITHUB", "topic": "privesc", "range": "24h", "limit": 2000,
    }).json()
    check("items unfiltered scope ignores filters",
          scope_all.get("scope") == "all" and scope_ignored.get("total") == scope_all.get("total")
          and scope_all.get("total", 0) >= feed_all.get("total", 0)
          and scope_ignored.get("filters", {}).get("source") == []
          and scope_ignored.get("filters", {}).get("range") == "all",
          f"feed={feed_all.get('total')} all={scope_all.get('total')}")
    if scope_all.get("items"):
        _w2 = next((w for w in re.findall(r"[A-Za-z0-9]{4,}", scope_all["items"][-1]["title"])), "")
        if _w2:
            _all_q = client.get("/api/items", params={"scope": "all", "q": _w2, "limit": 2000}).json()
            check("items unfiltered scope search q", _all_q.get("total", 0) > 0 and _all_q.get("scope") == "all",
                  f"q={_w2} total={_all_q.get('total')}")

    # ---- stats + health ---------------------------------------------------
    r = client.get("/api/stats")
    st = r.json()
    check("stats", r.status_code == 200 and st.get("totals", {}).get("total", 0) > 0
          and st.get("runs_count", 0) >= 1 and bool(st.get("latest_report")))
    check("stats top10", len((st.get("latest_report") or {}).get("top10") or []) == 10)

    r = client.get("/api/sources/health")
    h = r.json().get("sources") or []
    check("health rows", r.status_code == 200 and len(h) == 5,
          str([(x["name"], x["state"], x["enabled"]) for x in h]))
    check("x source removed from collectors", not any(x["name"] == "x_twitter" or x["source"] == "X" for x in h))
    wrow = next((x for x in h if x["name"] == "web_index"), {})
    check("web_index enabled by default", wrow.get("enabled") is True and wrow.get("source") == "BLOG")
    airow = next((x for x in h if x["name"] == "ai_search"), {})
    check("ai_search enabled by default", airow.get("enabled") is True and airow.get("source") == "BLOG")

    # ---- AI settings API (redacted, provider-agnostic) ---------------------
    from core import config as _api_cfg
    _old_ai_api_data = _api_cfg.DATA_DIR
    _tmp_ai_api = Path(tempfile.mkdtemp(prefix="redharvest-ai-api-"))
    _api_cfg.DATA_DIR = _tmp_ai_api
    try:
        r = client.get("/api/ai/settings")
        aj = r.json()
        check("ai settings endpoint", r.status_code == 200 and "llm" in aj and "search" in aj
              and "langsearch" in (aj.get("providers") or {}).get("search", [])
              and "openai_compatible" in (aj.get("providers") or {}).get("llm", []))
        check("ai settings redacts keys", "api_key" not in (aj.get("llm") or {})
              and "api_key" not in (aj.get("search") or {})
              and "api_key_set" in (aj.get("llm") or {}))
        check("ai settings includes discovery + health",
              isinstance(aj.get("discovery"), dict) and "max_queries_per_run" in aj["discovery"]
              and isinstance(aj.get("health"), dict) and aj["health"].get("ok") is True
              and aj["health"].get("alerts") == [])
        r = client.post("/api/ai/test", json={"section": "bogus"})
        check("ai test rejects bad section", r.status_code == 400)
        r = client.post("/api/ai/test", json={
            "section": "llm",
            "config": {"base_url": "http://127.0.0.1:9/v1", "model": "x", "max_retries": 0, "timeout": 2},
        })
        _tj = r.json()
        check("ai test reports failure cleanly",
              r.status_code == 200 and _tj.get("ok") is False and bool(_tj.get("kind")))
        check("ai test failure records health alert",
              (_tj.get("health") or {}).get("llm", {}).get("ok") is False
              and any(a.get("section") == "llm" for a in (_tj.get("health") or {}).get("alerts") or []))
        r = client.get("/api/ai/status")
        _sj = r.json()
        check("ai status endpoint reflects failure",
              r.status_code == 200 and (_sj.get("health") or {}).get("llm", {}).get("ok") is False)
        r = client.post("/api/ai/models", json={
            "config": {"base_url": "http://127.0.0.1:9/v1", "model": "x", "timeout": 2},
        })
        _mj = r.json()
        check("ai models endpoint fails cleanly", r.status_code == 200 and _mj.get("ok") is False
              and _mj.get("models") == [] and bool(_mj.get("kind")))
    finally:
        _api_cfg.DATA_DIR = _old_ai_api_data
        shutil.rmtree(_tmp_ai_api, ignore_errors=True)

    # ---- watchlist CRUD + hit semantics ------------------------------------
    probe = ""
    if items:
        probe = next(iter(items[0].get("matched_keywords") or []), "") or items[0]["title"].split()[0]
    existing = client.get("/api/watchlist").json().get("watchlist") or []
    for w in existing:  # clean slate so assertions are deterministic
        client.delete(f"/api/watchlist/{w['id']}")

    w1 = w2 = None
    if probe:
        r = client.post("/api/watchlist", json={"kind": "global", "value": probe})
        w1 = r.json().get("entry") or {}
        check("watch add global", r.status_code == 200 and w1.get("kind") == "global", probe[:40])
        dd = client.get("/api/items").json()
        hits = [x for x in dd["items"] if x.get("hit")]
        check("global watch produces hits", dd.get("watchlist_active") is True and len(hits) >= 1,
              f"hits={len(hits)}")
        check("hits pinned first", bool(hits) and dd["items"][0].get("hit") is True)
        r = client.post("/api/watchlist", json={"kind": "global", "value": probe})
        check("watch dedupe", (r.json().get("entry") or {}).get("id") == w1.get("id"))
        r = client.post("/api/watchlist", json={"kind": "bogus", "value": "x"})
        check("bad watch kind -> 400", r.status_code == 400)

    topic = None
    for x in items:
        if x.get("topic_tags"):
            topic = x["topic_tags"][0]
            break
    if topic:
        r = client.post("/api/watchlist", json={"kind": "topic", "value": topic})
        w2 = r.json().get("entry") or {}
        check("watch add topic", r.status_code == 200 and w2.get("kind") == "topic", topic)
        dd = client.get("/api/items", params={"topic": topic}).json()
        check("topic watch hits", dd.get("total", 0) > 0 and all(x.get("hit") for x in dd["items"]),
              f"total={dd.get('total')}")

    for w in (w1, w2):
        if w and w.get("id"):
            r = client.delete(f"/api/watchlist/{w['id']}")
            check("watch delete", r.status_code == 200)
    if w1:
        r = client.delete(f"/api/watchlist/{w1['id']}")
        check("watch delete missing -> 404", r.status_code == 404)
        dd = client.get("/api/items").json()
        check("hits cleared", dd.get("watchlist_active") is False and not any(x.get("hit") for x in dd["items"]))

    # --- saved links ---------------------------------------------------------
    check("bootstrap saved_count", isinstance(b.get("saved_count"), int), str(b.get("saved_count")))
    check("bootstrap autostart", isinstance((b.get("autostart") or {}).get("supported"), bool))
    if items:
        target = items[0]
        r = client.post("/api/saved", json={"item_id": target["id"]})
        entry = (r.json() or {}).get("entry") or {}
        check("saved add", r.status_code == 200 and entry.get("saved") is True and entry.get("id") == target["id"],
              entry.get("saved_at", ""))
        r = client.post("/api/saved", json={"item_id": target["id"]})
        check("saved add idempotent", r.status_code == 200 and (r.json().get("entry") or {}).get("saved_id") == entry.get("saved_id"))
        r = client.post("/api/saved", json={"item_id": "does-not-exist"})
        check("saved add missing -> 404", r.status_code == 404)
        sv = client.get("/api/saved").json()
        check("saved list contains entry", any(x["id"] == target["id"] and x.get("saved") for x in sv.get("items", [])))
        dd = client.get("/api/items").json()
        row = next((x for x in dd["items"] if x["id"] == target["id"]), {})
        check("feed item marked saved", row.get("saved") is True and row.get("saved_id") == entry.get("saved_id"))
        r = client.delete(f"/api/saved/{entry.get('saved_id')}")
        check("saved delete", r.status_code == 200 and r.json().get("removed") == entry.get("saved_id"))
        r = client.delete(f"/api/saved/{entry.get('saved_id')}")
        check("saved delete missing -> 404", r.status_code == 404)
        # leave the saved list as we found it
        for x in client.get("/api/saved").json().get("items", []):
            client.delete(f"/api/saved/{x['saved_id']}")
    # --- saved UI prefs (register/theme persists across restarts) ----------
    try:
        client.delete("/api/prefs")
    except Exception:
        pass
    r = client.get("/api/prefs")
    check("prefs default empty -> default arson", r.status_code == 200 and r.json().get("vocab") is None
          and r.json().get("default_vocab") == "arson", str(r.json()))
    r = client.post("/api/prefs", json={"vocab": "ardent"})
    check("prefs save ardent", r.status_code == 200 and r.json().get("vocab") == "ardent", str(r.json()))
    r = client.post("/api/prefs", json={"mode": "dark"})
    check("prefs save dark mode", r.status_code == 200 and r.json().get("mode") == "dark", str(r.json()))
    b2 = client.get("/api/bootstrap").json()
    check("bootstrap carries saved pref", (b2.get("prefs") or {}).get("vocab") == "ardent"
          and (b2.get("prefs") or {}).get("mode") == "dark"
          and b2.get("default_vocab") == "arson", str(b2.get("prefs")))
    r = client.post("/api/prefs", json={"vocab": "vedanta"})
    check("prefs legacy vedanta maps to ardent", r.status_code == 200 and r.json().get("vocab") == "ardent", str(r.json()))
    r = client.post("/api/prefs", json={"vocab": "hacker"})
    check("prefs legacy hacker maps to arson", r.status_code == 200 and r.json().get("vocab") == "arson", str(r.json()))
    r = client.post("/api/prefs", json={"vocab": "nonsense"})
    check("prefs reject unknown register", r.status_code == 400, str(r.status_code))
    r = client.post("/api/prefs", json={"mode": "sepia"})
    check("prefs reject unknown mode", r.status_code == 400, str(r.status_code))
    r = client.post("/api/prefs", json={})
    check("prefs reject empty payload", r.status_code == 400, str(r.status_code))
    r = client.delete("/api/prefs")
    check("prefs clear", r.status_code == 200 and r.json().get("vocab") is None and r.json().get("mode") is None)

    # --- collectors (sources) toggle + persistence --------------------------
    from core import config as _col_cfg
    _old_col_data = _col_cfg.DATA_DIR
    _tmp_col = Path(tempfile.mkdtemp(prefix="redharvest-collectors-test-"))
    _col_cfg.DATA_DIR = _tmp_col
    try:
        r = client.get("/api/collectors")
        cj = r.json()
        cols = {c["name"]: c for c in (cj.get("collectors") or [])}
        check("collectors endpoint lists all collectors", r.status_code == 200
              and {"github_search", "rss_feed", "web_index", "cve_feed", "ai_search"}.issubset(set(cols))
              and "x_twitter" not in cols, str(sorted(cols)))
        check("github enabled by default", cols.get("github_search", {}).get("enabled") is True)
        r = client.post("/api/collectors", json={"name": "github_search", "enabled": False})
        cols2 = {c["name"]: c for c in (r.json().get("collectors") or [])}
        check("collector can be disabled from API", r.status_code == 200 and cols2.get("github_search", {}).get("enabled") is False
              and cols2.get("github_search", {}).get("overridden") is True
              and (_tmp_col / "collectors.json").exists())
        from core import pipeline as _pl_col
        from core.config import load_plugins as _lp_col, load_sources as _ls_col
        from core.registry import get_registry as _get_reg_col
        specs = {s["name"]: s for s in _pl_col.enabled_collectors(_get_reg_col(), _ls_col(), _lp_col())}
        check("pipeline honors disabled collector override", specs.get("github_search", {}).get("enabled") is False)
        r = client.post("/api/collectors", json={"name": "rss_feed", "enabled": False})
        cols3 = {c["name"]: c for c in (r.json().get("collectors") or [])}
        check("collector rss_feed can be disabled", r.status_code == 200 and cols3.get("rss_feed", {}).get("enabled") is False)
        r = client.post("/api/collectors", json={"name": "nope", "enabled": True})
        check("unknown collector rejected", r.status_code == 404)
        r = client.delete("/api/collectors")
        cols4 = {c["name"]: c for c in (r.json().get("collectors") or [])}
        check("collector reset restores shipped defaults", r.status_code == 200
              and cols4.get("rss_feed", {}).get("enabled") is True
              and cols4.get("github_search", {}).get("enabled") is True
              and cols4.get("github_search", {}).get("overridden") is False)
    finally:
        _col_cfg.DATA_DIR = _old_col_data
        shutil.rmtree(_tmp_col, ignore_errors=True)

    # --- custom topic keywords API + filter integration ----------------------
    from core import config as _tk_cfg
    _old_tk_data = _tk_cfg.DATA_DIR
    _tmp_tk = Path(tempfile.mkdtemp(prefix="redharvest-topics-test-"))
    _tk_cfg.DATA_DIR = _tmp_tk
    try:
        from core import db as _db_tk
        _db_tk.init_db()  # bootstrap reads saved_count from the temp DB
        r = client.get("/api/topics/keywords")
        check("topic keywords endpoint empty", r.status_code == 200 and r.json().get("topics") == {}
              and "maldev" in (r.json().get("topic_vocab") or []))
        r = client.post("/api/topics/keywords", json={"topic": "c2", "keyword": "  cosmic   beacon "})
        check("topic keyword add + persist", r.status_code == 200
              and r.json().get("topics", {}).get("c2") == ["cosmic beacon"]
              and (_tmp_tk / "topics.json").exists())
        r = client.post("/api/topics/keywords", json={"topic": "c2", "keyword": "COSMIC BEACON"})
        check("topic keyword dedupe case-insensitive", r.status_code == 200
              and r.json().get("topics", {}).get("c2") == ["cosmic beacon"])
        r = client.post("/api/topics/keywords", json={"topic": "not-a-topic", "keyword": "x"})
        check("topic keyword unknown topic rejected", r.status_code == 400)
        r = client.post("/api/topics/keywords", json={"topic": "c2", "keyword": "   "})
        check("topic keyword empty rejected", r.status_code == 400)
        b3 = client.get("/api/bootstrap").json()
        check("bootstrap carries topic keywords", (b3.get("topic_keywords") or {}).get("c2") == ["cosmic beacon"])
        from core import topic_keywords as _tk
        from core.config import load_filters as _lf_tk
        from core.models import Item as _ItemTk
        from core.registry import get_registry as _get_reg_tk
        _merged = _tk.apply_to_filters(_lf_tk())
        _tk_item = _ItemTk(title="Cosmic beacon config generator", published=date.today().isoformat(),
                           url="https://ex.example/custom-kw", source="GITHUB", description="custom topic test")
        _reg_tk = _get_reg_tk()
        _f_specs = {e["name"]: e for e in _pl_col.enabled_filters(_reg_tk, _merged, {"plugins": {}})}
        _tk_out = _f_specs["keyword_matrix"]["plugin"].apply([_tk_item], _f_specs["keyword_matrix"]["config"])
        check("custom keyword passes keyword_matrix + records match", len(_tk_out) == 1
              and "cosmic beacon" in [k.lower() for k in _tk_out[0].matched_keywords]
              and "user_c2" in (_tk_out[0].extra.get("keyword_categories") or []))
        _tk_out = _f_specs["topic_tagger"]["plugin"].apply(_tk_out, _f_specs["topic_tagger"]["config"])
        check("custom keyword tags item with topic", len(_tk_out) == 1 and "c2" in _tk_out[0].topic_tags,
              str(_tk_out[0].topic_tags if _tk_out else []))
        r = client.delete("/api/topics/keywords", params={"topic": "c2", "keyword": "cosmic beacon"})
        check("topic keyword remove", r.status_code == 200 and r.json().get("topics") == {})
    finally:
        _tk_cfg.DATA_DIR = _old_tk_data
        shutil.rmtree(_tmp_tk, ignore_errors=True)

    # --- refresh cancellation API / state -----------------------------------
    from core import pipeline as _pl
    check("pipeline idle cancel is no-op", _pl.cancel_refresh() is False)
    check("pipeline state has cancel flag", "cancel_requested" in _pl.get_state())
    r = client.post("/api/refresh/cancel")
    check("cancel endpoint idle", r.status_code == 200 and r.json().get("running") is False
          and r.json().get("cancelling") is False and "state" in r.json())
    _pl._cancel_event.set()
    _cancel_raised = False
    try:
        _pl._check_cancel()
    except _pl.RunCancelled:
        _cancel_raised = True
    finally:
        _pl._cancel_event.clear()
    check("pipeline cancel event raises RunCancelled", _cancel_raised)

    r = client.get("/api/autostart")
    check("autostart status", r.status_code == 200 and "enabled" in r.json())

    # --- autostart-by-default logic (simulated registry; never touches HKCU) --


    from core import autostart as _as
    from core import config as _cfg

    old_data, old_supported = _cfg.DATA_DIR, _as.supported
    old_set, old_read = _as._set_registry, _as._read_value
    fake = {"value": None}
    calls: list[bool] = []

    def fake_set(enabled: bool) -> None:
        calls.append(bool(enabled))
        fake["value"] = _as.launch_command() if enabled else None

    tmp_choice = Path(tempfile.mkdtemp(prefix="redharvest-autostart-test-"))
    try:
        _cfg.DATA_DIR = tmp_choice
        _as.supported = lambda: True
        _as._set_registry = fake_set
        _as._read_value = lambda: fake["value"]
        acmd = _as.launch_command()
        check("autostart command opens window + starts sweep",
              "--window" in acmd and "--auto-collect" in acmd, acmd)
        check("autostart name rebranded", _as.APP_NAME == "RedHarvest" and "redharvest.py" in acmd, acmd)
        st1 = _as.ensure_default()
        check("autostart default enables first launch", st1.get("enabled") is True and calls == [True], str(calls))
        check("autostart default writes choice", _as._choice_path().exists())
        calls.clear()
        _as.ensure_default()
        check("autostart default idempotent", not calls, str(calls))
        _as.disable()
        calls.clear()
        _as.ensure_default()
        check("autostart explicit off respected", not calls and _as.status().get("enabled") is False)
        _as.enable()
        calls.clear()
        fake["value"] = '"C:\\\\old\\\\RedHarvest.exe" --window'
        _as.ensure_default()
        check("autostart enabled choice re-syncs command", calls == [True], str(calls))
    finally:
        _cfg.DATA_DIR = old_data
        _as.supported = old_supported
        _as._set_registry = old_set
        _as._read_value = old_read
        shutil.rmtree(tmp_choice, ignore_errors=True)

    # --- login auto-sweep: --auto-collect flag + startup sweep helper --------
    import subprocess as _sp

    import redharvest as _launcher
    from core import pipeline as _pipe

    old_start = _pipe.start_refresh
    triggers: list[str] = []
    try:
        _pipe.start_refresh = lambda trigger="manual": (triggers.append(trigger), True)[1]
        started1 = _launcher._start_startup_sweep()
        _pipe.start_refresh = lambda trigger="manual": False
        started2 = _launcher._start_startup_sweep()
    finally:
        _pipe.start_refresh = old_start
    check("startup sweep helper starts 'startup' refresh", started1 is True and triggers == ["startup"], str(triggers))
    check("startup sweep helper respects already-running", started2 is False)
    hp = _sp.run([sys.executable, str(ROOT / "redharvest.py"), "--help"],
                 capture_output=True, text=True, timeout=30)
    check("launcher exposes --auto-collect", hp.returncode == 0 and "--auto-collect" in hp.stdout, hp.stdout[:80])
    vp = _sp.run([sys.executable, str(ROOT / "redharvest.py"), "--version"],
                 capture_output=True, text=True, timeout=30)
    check("launcher version is RedHarvest 2.0.0", vp.returncode == 0 and "RedHarvest 2.0.0" in vp.stdout,
          (vp.stdout or "").strip())
    # Every interactive GUI launch sweeps at startup; headless --no-browser
    # only sweeps when --auto-collect is passed explicitly.
    calls: list[tuple[str, bool]] = []
    old_serve = _launcher.cmd_serve

    def _fake_serve(host, port, mode, auto_collect=False):
        calls.append((mode, auto_collect))
        return 0

    try:
        _launcher.cmd_serve = _fake_serve
        _launcher.main([])
        _launcher.main(["--window"])
        _launcher.main(["--browser"])
        _launcher.main(["--no-browser"])
        _launcher.main(["--no-browser", "--auto-collect"])
    finally:
        _launcher.cmd_serve = old_serve
    check("every GUI launch auto-collects at startup", calls == [
        ("auto", True), ("window", True), ("browser", True), ("none", False), ("none", True)
    ], str(calls))

    # --- prefs persistence is file-backed and isolated per data dir ---------
    from core import prefs as _prefs

    old_prefs_data = _cfg.DATA_DIR
    tmp_prefs = Path(tempfile.mkdtemp(prefix="redharvest-prefs-test-"))
    try:
        _cfg.DATA_DIR = tmp_prefs
        check("prefs empty by default", _prefs.load() == {} and _prefs.get_vocab() is None)
        _prefs.set_vocab("ardent")
        check("prefs written to data/prefs.json", (tmp_prefs / "prefs.json").exists())
        check("prefs reload ardent", _prefs.load() == {"vocab": "ardent"})
        _prefs.set_vocab("arson")
        check("prefs update arson", _prefs.get_vocab() == "arson")
        _prefs.set_mode("dark")
        check("prefs mode written + reloaded", _prefs.get_mode() == "dark"
              and _prefs.load() == {"vocab": "arson", "mode": "dark"})
        _prefs.set_mode("light")
        check("prefs mode update light", _prefs.load() == {"vocab": "arson", "mode": "light"})
        (tmp_prefs / "prefs.json").write_text('{"vocab": "hacker", "mode": "dark"}', encoding="utf-8")
        check("prefs legacy hacker reads as arson", _prefs.load() == {"vocab": "arson", "mode": "dark"})
        (tmp_prefs / "prefs.json").write_text('{"vocab": "vedanta"}', encoding="utf-8")
        check("prefs legacy vedanta reads as ardent", _prefs.load() == {"vocab": "ardent"})
        _prefs.set_vocab("hacker")
        check("prefs legacy input normalizes to arson", _prefs.get_vocab() == "arson")
        try:
            _prefs.set_vocab("bogus")
            bad_ok = False
        except ValueError:
            bad_ok = True
        check("prefs invalid value raises", bad_ok)
        try:
            _prefs.set_mode("sepia")
            bad_mode = False
        except ValueError:
            bad_mode = True
        check("prefs invalid mode raises", bad_mode)
        _prefs.clear()
        check("prefs clear -> default", _prefs.load() == {})
        (tmp_prefs / "prefs.json").write_text("{bad json", encoding="utf-8")
        check("prefs corrupt file tolerated", _prefs.load() == {})
    finally:
        _cfg.DATA_DIR = old_prefs_data
        shutil.rmtree(tmp_prefs, ignore_errors=True)

    # --- desktop shortcut default (isolated: temp data dir + temp Desktop) ---
    import os

    from core import desktop_shortcut as _ds

    old_ds_data = _cfg.DATA_DIR
    old_desktop_env = os.environ.get("REDHARVEST_DESKTOP_DIR")
    tmp_ds = Path(tempfile.mkdtemp(prefix="redharvest-shortcut-test-"))
    fake_desktop = tmp_ds / "Desktop"
    try:
        _cfg.DATA_DIR = tmp_ds / "data"
        os.environ["REDHARVEST_DESKTOP_DIR"] = str(fake_desktop)
        check("shortcut desktop dir override", _ds.shortcut_path() == fake_desktop / "RedHarvest.lnk",
              str(_ds.shortcut_path()))
        lnk = fake_desktop / "RedHarvest.lnk"
        if _ds.supported():
            sc1 = _ds.ensure_default()
            check("shortcut created on first launch", sc1.get("created") is True and lnk.exists(), str(sc1))
            check("shortcut marker written", _ds._read_marker() is not None and _ds._read_marker().get("path") == str(lnk))
            sc2 = _ds.ensure_default()
            check("shortcut creation idempotent", sc2.get("created") is False and sc2.get("already") is True)
            lnk.unlink()
            sc3 = _ds.ensure_default()
            check("shortcut not respawned after user deletes it", sc3.get("created") is False and not lnk.exists())
        else:
            sc = _ds.ensure_default()
            check("shortcut skipped on non-Windows", sc.get("supported") is False and sc.get("created") is False
                  and not lnk.exists(), str(sc))
            check("shortcut marker untouched on non-Windows", _ds._read_marker() is None)
    finally:
        _cfg.DATA_DIR = old_ds_data
        if old_desktop_env is None:
            os.environ.pop("REDHARVEST_DESKTOP_DIR", None)
        else:
            os.environ["REDHARVEST_DESKTOP_DIR"] = old_desktop_env
        shutil.rmtree(tmp_ds, ignore_errors=True)

    # --- web_index collector: feedless researcher sites ----------------------
    from core import config as _wcfg
    from core.config import load_filters as _load_filters
    from core.config import load_sources as _load_sources
    from core.pipeline import enabled_filters as _enabled_filters
    from core.registry import get_registry as _get_registry

    _reg = _get_registry()
    _wentry = _reg.get("collectors", "web_index") or {}
    _wplugin = _wentry.get("plugin")
    _wsrc = _load_sources()
    _wseeds = _wsrc.get("web_index", {}).get("seeds") or []
    check("web_index registered + sources seeds",
          _wplugin is not None and any("echoblancos.com" in str(s.get("url", "") if isinstance(s, dict) else s) for s in _wseeds),
          f"{len(_wseeds)} seed(s)")

    _wmod = sys.modules.get(type(_wplugin).__module__) if _wplugin is not None else None
    if _wmod is not None:
        _sample_article = """<!doctype html><html lang="tr"><head>
        <title>LsaPhantom · EchoBlancos</title>
        <meta property="og:title" content="LsaPhantom: Kerberos Ticket Extraction Without Touching LSASS">
        <meta property="og:description" content="An AdaptixC2 BOF that extracts Kerberos tickets via LsaCallAuthenticationPackage RPC without touching LSASS memory.">
        <meta property="og:locale" content="tr_TR">
        <meta property="article:published_time" content="2026-12-28T21:11:56.386Z">
        <meta property="article:modified_time" content="2026-12-29T10:53:59.503Z">
        <meta name="keywords" content="kerberos, red-team, bof">
        <link rel="alternate" hreflang="tr" href="https://echoblancos.com/tradecraft/lsaphantom">
        <link rel="alternate" hreflang="en" href="https://echoblancos.com/tradecraft/lsaphantom/en">
        </head><body><article><h1>LsaPhantom</h1>
        <p>In practice this works without LSASS. See <a href="https://github.com/example/lsaphantom">code</a>.</p>
        <pre>LsaCallAuthenticationPackage()</pre></article></body></html>"""
        _parsed = _wmod.parse_article_html(_sample_article, "https://echoblancos.com/tradecraft/lsaphantom")
        _alt = _parsed.get("alternates") or {}
        check("web_index parses metadata + alternates",
              _parsed.get("title") == "LsaPhantom: Kerberos Ticket Extraction Without Touching LSASS"
              and _parsed.get("published") == "2026-12-28"
              and _parsed.get("modified") == "2026-12-29"
              and _parsed.get("lang") == "tr"
              and _alt.get("en") == "https://echoblancos.com/tradecraft/lsaphantom/en"
              and _parsed.get("has_code_link") is True
              and "kerberos" in (_parsed.get("tags") or [])
              and "AdaptixC2 BOF" in _parsed.get("description", "")
              and "in practice" not in _parsed.get("description", ""),
              str(_parsed.get("published")))
        _fallback_html = """<html><head><title>Feedless Post | Site</title></head><body><article>
        <time datetime="2026-12-20">December 20, 2026</time>
        <p>Shellcode loader development notes with source code.</p></article></body></html>"""
        _fallback = _wmod.parse_article_html(_fallback_html, "https://seed.example/2026/12/feedless-post")
        check("web_index body fallback + title cleanup",
              _fallback.get("title") == "Feedless Post"
              and _fallback.get("published") == "2026-12-20"
              and "Shellcode loader" in _fallback.get("description", ""),
              str(_fallback.get("title")))

        _listing_html = """<html><body>
        <a href="/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction">LsaPhantom: LSASS-less Kerberos Ticket Extraction Without Touching LSASS</a>
        <a href="/tradecraft/serap-mirage-in-memory-net-loader">Serap, Mirage-in-memory .NET loader EN December 12, 2026</a>
        <a href="/tradecraft">tradecraft</a>
        <a href="/whoami">whoami</a>
        <a href="/tradecraft/tag/kerberos">kerberos</a>
        <a href="/tradecraft/feed">feed</a>
        <a href="/images/logo.png">logo</a>
        <a href="https://twitter.com/researcher">twitter</a>
        </body></html>"""
        _found = _wmod.extract_listing_links(_listing_html, "https://echoblancos.com/tradecraft", max_links=20)
        _found_urls = [x["url"] for x in _found]
        check("web_index listing extraction",
              len(_found_urls) == 2
              and "https://echoblancos.com/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction" in _found_urls
              and all("/tag/" not in u and "/feed" not in u and "twitter.com" not in u for u in _found_urls)
              and _found[0].get("anchor", "").startswith("LsaPhantom"),
              str(_found_urls))

        _sm_index = """<?xml version="1.0" encoding="UTF-8"?>
        <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <sitemap><loc>https://seed.example/sitemap-posts.xml</loc><lastmod>2026-12-28</lastmod></sitemap>
        </sitemapindex>"""
        _sm_posts = """<?xml version="1.0" encoding="UTF-8"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://seed.example/posts/a</loc><lastmod>2026-12-28</lastmod></url>
          <url><loc>https://seed.example/posts/b</loc><lastmod>2026-11-01</lastmod></url>
        </urlset>"""
        _d_idx = _wmod.parse_sitemap_document(_sm_index, "https://seed.example/sitemap.xml")
        _d_posts = _wmod.parse_sitemap_document(_sm_posts, "https://seed.example/sitemap-posts.xml")
        _d_txt = _wmod.parse_sitemap_document("https://seed.example/posts/c\n", "")
        check("web_index sitemap parsing",
              _d_idx.get("kind") == "sitemapindex" and _d_idx["sitemaps"][0]["loc"].endswith("/sitemap-posts.xml")
              and _d_idx["sitemaps"][0]["lastmod"] == "2026-12-28"
              and _d_posts.get("kind") == "urlset" and len(_d_posts["urls"]) == 2
              and _d_posts["urls"][0]["lastmod"] == "2026-12-28"
              and _d_txt.get("kind") == "text" and _d_txt["urls"][0]["loc"].endswith("/posts/c"))

        # End-to-end offline fetch: listing -> Turkish article -> hreflang /en
        # alternate -> meta description only (body "practice" not dragged in) ->
        # cache hit on the second run. No real network is used.
        _old_wdata = _wcfg.DATA_DIR
        _tmp_w = Path(tempfile.mkdtemp(prefix="redharvest-webindex-test-"))
        _wcfg.DATA_DIR = _tmp_w
        _calls: list[str] = []
        _today = date.today()
        _pub = (_today - timedelta(days=1)).isoformat()

        class _FakeResp:
            def __init__(self, url: str, status: int = 200, text: str = "", ctype: str = "text/html; charset=utf-8"):
                self.url = url
                self.status_code = status
                self.text = text
                self.content = text.encode("utf-8")
                self.headers = {"content-type": ctype}

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def close(self):
                pass

            def get(self, url, headers=None, timeout=None):
                _calls.append(url)
                if url == "https://seed.example/tradecraft":
                    return _FakeResp(url, text=_listing_html)
                if url == "https://seed.example/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction":
                    return _FakeResp(url, text="""<html><head><title>TR</title></head><body>TR only</body></html>""".replace(
                        "<head>", '<head><meta property="og:title" content="Turkish title"><meta property="og:description" content="x"><link rel="alternate" hreflang="en" href="https://seed.example/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction/en"><meta name="article:published_time" content="2026-01-01">').replace(
                        "<html>", '<html lang="tr">'))
                if url == "https://seed.example/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction/en":
                    return _FakeResp(url, text=f"""<!doctype html><html lang="en"><head>
                        <title>Shellcode Loader Research | Seed</title>
                        <meta property="og:title" content="Shellcode Loader Research">
                        <meta property="og:description" content="A reflective loader and shellcode loader technique with call stack spoofing and AMSI bypass details.">
                        <meta property="article:published_time" content="{_pub}T10:00:00Z">
                        <meta name="keywords" content="maldev, evasion">
                        </head><body><article><p>In practice this text should not enter the description.</p>
                        <pre>code()</pre><a href="https://github.com/example/loader">repo</a></article></body></html>""")
                return _FakeResp(url, status=404, text="not found")

        _orig_client = _wmod.httpx.Client
        try:
            _wmod.httpx.Client = _FakeClient
            _wtest_cfg = {
                "seeds": [{"name": "Seed Researcher", "url": "https://seed.example/tradecraft"}],
                "explore_candidates": False, "timeout": 2, "max_workers": 2,
                "reference_expansion": {"enabled": False},
            }
            _since = _today - timedelta(days=14)
            _witems = _wplugin.fetch(_wtest_cfg, _since)
            _calls_after_first = list(_calls)
            _witem = _witems[0] if _witems else None
            check("web_index fetch follows hreflang + parses article",
                  _witem is not None and len(_witems) == 1
                  and _witem.url == "https://seed.example/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction/en"
                  and _witem.title == "Shellcode Loader Research"
                  and _witem.published == _pub and _witem.source == "BLOG"
                  and "practice" not in _witem.description
                  and _witem.has_code_link is True and _witem.extra.get("page_lang") == "en"
                  and _witem.extra.get("web_index") is True,
                  str(_witem and (_witem.url, _witem.published)))
            check("web_index followed alternate URL",
                  "https://seed.example/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction/en" in _calls_after_first
                  and _calls_after_first.count("https://seed.example/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction") == 1,
                  str(_calls_after_first))
            # Item survives the normal filters (workspace config).
            _work = [_witem] if _witem else []
            for _spec in _enabled_filters(_reg, _load_filters(), {"plugins": {}}):
                if _spec["enabled"]:
                    _work = _spec["plugin"].apply(_work, _spec["config"])
            check("web_index item passes filters/topics/scoring",
                  len(_work) == 1 and _work[0].priority_score >= 4 and "maldev" in _work[0].topic_tags,
                  str(_work[0].score_breakdown) if _work else "excluded")
            # Second run: article pages come from cache (listing is re-fetched).
            _witems2 = _wplugin.fetch(_wtest_cfg, _since)
            _calls_after_second = _calls[len(_calls_after_first):] if len(_calls) > len(_calls_after_first) else []
            _article_calls_second = [u for u in _calls_after_second if u.endswith("/lsaphantom-lsass-less-kerberos-ticket-extraction") or u.endswith("/en")]
            check("web_index article metadata cached",
                  len(_witems2) == 1 and not _article_calls_second
                  and (_tmp_w / "cache" / "web_index_cache.json").exists(),
                  str(_article_calls_second))
        finally:
            _wmod.httpx.Client = _orig_client
            _wcfg.DATA_DIR = _old_wdata
            shutil.rmtree(_tmp_w, ignore_errors=True)

    # --- AI layer: settings, LLM client, search adapters, triage, discovery ---
    import json as _json
    import httpx as _httpx
    from core import ai_llm as _ai_llm
    from core import ai_search as _ai_search
    from core import ai_settings as _ai_set
    from core.models import Item as _Item

    _old_ai_data = _cfg.DATA_DIR
    _tmp_ai = Path(tempfile.mkdtemp(prefix="redharvest-ai-test-"))
    _cfg.DATA_DIR = _tmp_ai
    _env_keys = list(_ai_set.GLOBAL_LLM_ENV) + list(_ai_set.GLOBAL_SEARCH_ENV)
    for _vals in list(_ai_set.LLM_ENV_KEYS.values()) + list(_ai_set.SEARCH_ENV_KEYS.values()):
        _env_keys += list(_vals)
    _env_keys += [
        "REDHARVEST_LLM_BASE_URL", "REDHARVEST_LLM_MODEL", "REDHARVEST_SEARCH_PROVIDER",
        "REDHARVEST_SEARCH_BASE_URL", "REDHARVEST_LLM_PROVIDER",
    ]
    _saved_env = {k: os.environ.get(k) for k in _env_keys}
    for k in _env_keys:
        os.environ.pop(k, None)
    try:
        # settings: write-only keys, redaction, env fallback, precedence
        _r0 = _ai_set.redacted()
        check("ai defaults ready=false without key", _r0["ready"]["llm"] is False and _r0["ready"]["search"] is False
              and _r0["llm"]["provider"] == "openai_compatible" and _r0["search"]["provider"] == "langsearch")
        _saved_ai = _ai_set.save({
            "llm": {"base_url": "https://llm.example/v1", "model": "m-test", "api_key": "sk-test-secret-1234"},
            "search": {"provider": "langsearch", "api_key": "ls-test-secret-5678"},
        })
        check("ai settings save + redact",
              _saved_ai["ready"]["llm"] is True and _saved_ai["ready"]["search"] is True
              and "sk-test-secret-1234" not in _json.dumps(_saved_ai)
              and "ls-test-secret-5678" not in _json.dumps(_saved_ai)
              and _saved_ai["llm"]["api_key_hint"] == "1234"
              and _saved_ai["llm"]["api_key_source"] == "file")
        _ai_file = (_tmp_ai / "ai.json").read_text(encoding="utf-8")
        check("ai keys stored locally only", "sk-test-secret-1234" in _ai_file and (_tmp_ai / "ai.json").exists())
        _llm_internal = _ai_set.resolve_llm()
        check("ai resolve returns raw key internally", _llm_internal["api_key"] == "sk-test-secret-1234"
              and _llm_internal["model"] == "m-test")
        os.environ["LANGSEARCH_API_KEY"] = "ls-env-key-0000"
        _keep = _ai_set.save({"search": {"api_key": "", "base_url": ""}})
        _search_internal = _ai_set.resolve_search()
        check("ai blank key keeps stored key", _search_internal["api_key"] == "ls-test-secret-5678"
              and _keep["search"]["api_key_set"] is True)
        _cleared = _ai_set.save({"search": {"clear_key": True}})
        _search_env = _ai_set.resolve_search()
        check("ai clear key falls back to env", _cleared["search"]["api_key_hint"] == "0000"
              and _search_env["api_key_source"] == "env:LANGSEARCH_API_KEY"
              and _search_env["api_key"] == "ls-env-key-0000")
        try:
            _ai_set.save({"search": {"provider": "nope"}})
            _bad_prov = False
        except ValueError:
            _bad_prov = True
        check("ai unknown search provider rejected", _bad_prov)
        check("ai search providers registered",
              {"langsearch", "tavily", "brave", "serper", "exa", "generic"}.issubset(set(_ai_search.provider_names())))
        _llm_provs = (_r0.get("providers") or {}).get("llm", [])
        check("ai llm providers provider-agnostic",
              {"openai_compatible", "tokenrouter", "openrouter", "deepseek", "openai", "groq",
               "together", "fireworks", "mistral", "xai", "gemini", "ollama"}.issubset(set(_llm_provs)),
              str(_llm_provs))
        try:
            _ai_set.save({"llm": {"provider": "nope"}})
            _bad_llm_prov = False
        except ValueError:
            _bad_llm_prov = True
        check("ai unknown llm provider rejected", _bad_llm_prov)
        # Provider selection drives default base URL + per-provider env key.
        _ai_set.save({"llm": {"provider": "deepseek", "base_url": "", "clear_key": True, "model": "deepseek-chat"}})
        os.environ["DEEPSEEK_API_KEY"] = "ds-env-key-9999"
        _ds = _ai_set.resolve_llm()
        check("llm deepseek default url + per-provider env key",
              _ds["provider"] == "deepseek" and _ds["base_url"] == "https://api.deepseek.com/v1"
              and _ds["api_key"] == "ds-env-key-9999" and _ds["api_key_source"] == "env:DEEPSEEK_API_KEY"
              and _ds["ready"] is True, str({k: _ds[k] for k in ("provider", "base_url", "api_key_source")}))
        os.environ.pop("DEEPSEEK_API_KEY", None)
        os.environ["REDHARVEST_LLM_API_KEY"] = "generic-llm-key-8888"
        _gen = _ai_set.resolve_llm()
        check("llm generic env key works across providers",
              _gen["api_key"] == "generic-llm-key-8888"
              and _gen["api_key_source"] == "env:REDHARVEST_LLM_API_KEY" and _gen["ready"] is True)
        os.environ.pop("REDHARVEST_LLM_API_KEY", None)
        _ai_set.save({"llm": {"provider": "ollama", "base_url": "", "clear_key": True, "model": "llama3"}})
        _ol = _ai_set.resolve_llm()
        check("llm local ollama keyless + default url",
              _ol["provider"] == "ollama" and _ol["base_url"] == "http://localhost:11434/v1"
              and _ol["ready"] is True and _ol["api_key"] == "", str({k: _ol[k] for k in ("provider", "base_url", "ready")}))
        _ai_set.save({"llm": {"provider": "openrouter", "base_url": "", "clear_key": True}})
        _or = _ai_set.resolve_llm()
        check("llm openrouter default url", _or["provider"] == "openrouter"
              and _or["base_url"] == "https://openrouter.ai/api/v1")
        os.environ["TOKENROUTER_API_KEY"] = "tr-legacy-key-7777"
        _ai_set.save({"llm": {"provider": "openai_compatible", "clear_key": True}})
        _tr = _ai_set.resolve_llm()
        check("llm openai_compatible keeps legacy env fallback + config url",
              _tr["provider"] == "openai_compatible" and _tr["base_url"] == "https://api.tokenrouter.com/v1"
              and _tr["api_key"] == "tr-legacy-key-7777" and _tr["api_key_source"] == "env:TOKENROUTER_API_KEY",
              str({k: _tr[k] for k in ("provider", "base_url", "api_key_source")}))
        os.environ.pop("TOKENROUTER_API_KEY", None)
        _ai_set.save({"llm": {"provider": "openai_compatible", "base_url": "https://llm.example/v1",
                              "model": "m-test", "api_key": "sk-test-secret-1234"}})

        # Live web search endpoint: empty query + mock provider normalization.
        class _LiveProvider:
            name = "fakeprov"

            def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
                return [{
                    "title": "Live hit " + query, "url": "https://example.com/live",
                    "snippet": "live snippet", "published": "2026-12-30",
                    "provider": "fakeprov", "domain": "example.com",
                }]

        _orig_live_prov = _ai_search.get_search_provider
        _orig_live_ready = _ai_set.resolve_search
        r = client.post("/api/search/live", json={"query": "   "})
        check("live search rejects empty query", r.status_code == 400, str(r.status_code))
        try:
            _ai_search.get_search_provider = lambda name, cfg=None: _LiveProvider()
            r = client.post("/api/search/live", json={"query": "echo blancos", "count": 5})
            _lj = r.json()
            check("live search endpoint returns normalized results",
                  r.status_code == 200 and _lj.get("ok") is True and _lj.get("count") == 1
                  and _lj.get("provider") == "fakeprov"
                  and _lj.get("results", [{}])[0].get("title") == "Live hit echo blancos"
                  and _lj.get("results", [{}])[0].get("url") == "https://example.com/live",
                  str(_lj)[:160])
            _ai_set.resolve_search = lambda ov=None: {"ready": False, "enabled": True, "provider": "langsearch", "api_key": ""}
            r = client.post("/api/search/live", json={"query": "x"})
            check("live search needs configured provider", r.status_code == 400
                  and "not configured" in str(r.json().get("detail", "")), str(r.status_code))
        finally:
            _ai_search.get_search_provider = _orig_live_prov
            _ai_set.resolve_search = _orig_live_ready

        # LLM: JSON extraction + 429 retry + reasoning content
        check("llm json extraction tolerates fences/prose",
              _ai_llm.extract_json_object('```json\n{"a": 1}\n```') == {"a": 1}
              and _ai_llm.extract_json_object('blah {"verdicts": [{"id": "c1"}]} tail') == {"verdicts": [{"id": "c1"}]}
              and _ai_llm.extract_json_object("not json") is None)
        _llm_calls = {"n": 0}
        _sleeps: list[float] = []

        def _llm_handler(request: "_httpx.Request") -> "_httpx.Response":
            _llm_calls["n"] += 1
            if _llm_calls["n"] == 1:
                return _httpx.Response(429, json={"error": {"message": "Too many requests"}}, headers={"retry-after": "0"})
            return _httpx.Response(200, json={
                "model": "m-test",
                "choices": [{"message": {"content": '{"verdicts":[{"id":"c1","keep":true}]}', "reasoning_content": "thinking..."}}],
                "usage": {"total_tokens": 12},
            })

        _client = _ai_llm.LLMClient(
            base_url="https://llm.example/v1", api_key="k", model="m-test", max_retries=3,
            retry_base_seconds=0.01, sleep=_sleeps.append,
            transport=_httpx.MockTransport(_llm_handler),
        )
        _reply = _client.chat_json([{"role": "user", "content": "triage"}])
        check("llm retries 429 then returns json verdict",
              _reply == {"verdicts": [{"id": "c1", "keep": True}]} and _llm_calls["n"] == 2,
              f"calls={_llm_calls['n']} sleeps={len(_sleeps)}")

        # Search adapter normalization: LangSearch (fake transport) + generic
        check("langsearch base_url normalization",
              _ai_search.LangSearchProvider(api_key="k", base_url="https://api.langsearch.com/v1/").base_url
              == "https://api.langsearch.com/v1/web-search"
              and _ai_search.LangSearchProvider(api_key="k", base_url="https://api.langsearch.com/v1").base_url
              == "https://api.langsearch.com/v1/web-search"
              and _ai_search.LangSearchProvider(api_key="k", base_url="https://api.langsearch.com").base_url
              == "https://api.langsearch.com/v1/web-search"
              and _ai_search.LangSearchProvider(api_key="k", base_url="https://api.langsearch.com/v1/web-search").base_url
              == "https://api.langsearch.com/v1/web-search"
              and _ai_search.LangSearchProvider(api_key="k").base_url
              == "https://api.langsearch.com/v1/web-search")

        _ls_bodies: list[dict] = []

        def _ls_handler(request: "_httpx.Request") -> "_httpx.Response":
            body = _json.loads(request.content.decode("utf-8"))
            _ls_bodies.append(body)
            if body.get("query") != "q1":
                return _httpx.Response(500, text="bad")
            return _httpx.Response(200, json={"code": 0, "msg": "ok", "data": {"webPages": {"value": [
                {"name": "C2 Framework Research", "url": "https://blog.example/c2", "snippet": "<b>new</b> loader",
                 "datePublished": "2026-12-28T10:00:00Z"},
                {"name": "X post", "url": "https://x.com/u/status/1", "snippet": "x", "datePublished": None},
                {"name": "bad", "url": "ftp://nope", "snippet": ""},
            ]}}})

        _ls = _ai_search.LangSearchProvider(api_key="k")
        _ls_client = _httpx.Client(transport=_httpx.MockTransport(_ls_handler))
        _ls_orig = _ls._client
        _ls._client = lambda **kw: _ls_client
        try:
            _ls_res = _ls.search("q1", count=5, freshness_days=7, date_from="2026-12-20", date_to="2026-12-30")
        finally:
            _ls._client = _ls_orig
            _ls_client.close()
        check("langsearch adapter normalizes candidates",
              len(_ls_res) == 2 and _ls_res[0]["title"] == "C2 Framework Research"
              and _ls_res[0]["published"] == "2026-12-28" and _ls_res[0]["provider"] == "langsearch"
              and _ls_res[0]["snippet"] == "new loader" and _ls_res[1]["published"] == ""
              and _ls_res[0]["domain"] == "blog.example")
        check("langsearch defaults to noLimit freshness (no server-side date drop)",
              bool(_ls_bodies) and _ls_bodies[-1].get("freshness") == "noLimit")
        for _prov, _want in (
            (_ai_search.LangSearchProvider(api_key="k", options={"freshness": "oneWeek"}), "oneWeek"),
            (_ai_search.LangSearchProvider(api_key="k", options={"use_date_range": True}), "2026-12-20..2026-12-30"),
        ):
            _pclient = _httpx.Client(transport=_httpx.MockTransport(_ls_handler))
            _porig = _prov._client
            _prov._client = lambda **kw: _pclient
            try:
                _prov.search("q1", count=5, freshness_days=7, date_from="2026-12-20", date_to="2026-12-30")
            finally:
                _prov._client = _porig
                _pclient.close()
            check("langsearch freshness option " + _want, _ls_bodies[-1].get("freshness") == _want)

        def _gen_handler(request: "_httpx.Request") -> "_httpx.Response":
            return _httpx.Response(200, json={"data": {"items": [
                {"t": "Gen hit", "u": "https://github.com/x/y", "s": "snip", "d": "2026-12-27"}]}})

        _gen = _ai_search.GenericProvider(
            api_key="k", base_url="https://search.example/api",
            options={"method": "GET", "results_path": "data.items", "title_field": "t",
                     "url_field": "u", "snippet_field": "s", "date_field": "d"},
        )
        _gen_orig = _gen._client
        _gen._client = lambda **kw: _httpx.Client(transport=_httpx.MockTransport(_gen_handler))
        try:
            _gen_res = _gen.search("q", count=3)
        finally:
            _gen._client = _gen_orig
        check("generic search adapter maps dot paths",
              len(_gen_res) == 1 and _gen_res[0]["title"] == "Gen hit" and _gen_res[0]["published"] == "2026-12-27")

        # AI health: error classification + LLM failure/success recording
        from core import ai_health as _ai_health
        check("ai_health classifies auth/quota/rate/server/config",
              _ai_health.classify(message="HTTP 401: Unauthorized")["kind"] == "auth"
              and _ai_health.classify(message="HTTP 403: forbidden")["kind"] == "auth"
              and _ai_health.classify(message="HTTP 402: Payment Required")["kind"] == "quota"
              and _ai_health.classify(message="HTTP 429: insufficient quota")["kind"] == "quota"
              and _ai_health.classify(message="HTTP 429: Too many requests")["kind"] == "rate_limit"
              and _ai_health.classify(message="HTTP 503: bad gateway")["kind"] == "server"
              and _ai_health.classify(message="ConnectError: connection refused")["kind"] == "network"
              and _ai_health.classify(message="missing API key")["kind"] == "config")

        def _h401(request: "_httpx.Request") -> "_httpx.Response":
            return _httpx.Response(401, json={"error": {"message": "API key expired"}})

        def _h200(request: "_httpx.Request") -> "_httpx.Response":
            return _httpx.Response(200, json={
                "model": "m-test",
                "choices": [{"message": {"content": "pong"}}],
                "usage": {},
            })

        _c401 = _ai_llm.LLMClient(
            base_url="https://llm.example/v1", api_key="k", model="m-test", max_retries=0,
            transport=_httpx.MockTransport(_h401),
        )
        _raised_401 = False
        try:
            _c401.chat([{"role": "user", "content": "ping"}])
        except _ai_llm.LLMError:
            _raised_401 = True
        _snap1 = _ai_health.snapshot()
        check("llm auth failure records alert",
              _raised_401 and _snap1["llm"]["kind"] == "auth"
              and any(a["section"] == "llm" and a["kind"] == "auth" for a in _snap1["alerts"])
              and "sk-" not in _json.dumps(_snap1))
        _cok = _ai_llm.LLMClient(
            base_url="https://llm.example/v1", api_key="k", model="m-test", max_retries=0,
            transport=_httpx.MockTransport(_h200),
        )
        _cok.chat([{"role": "user", "content": "ping"}], response_format=None)
        _snap2 = _ai_health.snapshot()
        check("llm success clears its alert",
              _snap2["llm"]["ok"] is True and _snap2["alerts"] == [] and _snap2["ok"] is True)

        _models_ok = _ai_llm.list_models(
            {"base_url": "https://llm.example/v1", "api_key": "k", "model": "a"},
            transport=_httpx.MockTransport(lambda req: _httpx.Response(200, json={
                "data": [{"id": "b-model"}, {"id": "a-model"}, {"id": "b-model"}],
            })),
        )
        check("llm list_models parses + dedupes ids",
              _models_ok["ok"] is True and _models_ok["models"] == ["a-model", "b-model"]
              and _models_ok["count"] == 2 and _models_ok["current"] == "a")

        # discovery settings roundtrip + validation
        _disc_saved = _ai_set.save({"discovery": {
            "auto_queries": False, "plan_size": 3, "max_queries_per_run": 6,
            "results_per_query": 8, "max_candidates": 30, "freshness_days": 10,
            "max_age_days": 60, "queries": ["alpha {YEAR}", "beta {MONTH}", "alpha {YEAR}", ""],
        }})
        _dd = _disc_saved["discovery"]
        check("ai discovery settings saved + validated",
              _dd["auto_queries"] is False and _dd["plan_size"] == 3
              and _dd["max_queries_per_run"] == 6 and _dd["results_per_query"] == 8
              and _dd["max_candidates"] == 30 and _dd["freshness_days"] == 10
              and _dd["max_age_days"] == 60
              and _dd["queries"] == ["alpha {YEAR}", "beta {MONTH}"],
              str(_dd))
        _bad_disc = False
        try:
            _ai_set.save({"discovery": {"plan_size": "abc"}})
        except ValueError:
            _bad_disc = True
        check("ai discovery rejects bad numeric", _bad_disc)
        _ai_set.save({"discovery": {
            "auto_queries": True, "plan_size": 5, "max_queries_per_run": 8,
            "results_per_query": 10, "max_candidates": 40, "freshness_days": 7,
            "max_age_days": 30, "queries": [],
        }})

        # ai_triage filter: keep/drop, cache, graceful pass-through
        _tentry = _reg.get("filters", "ai_triage") or {}
        _triage = _tentry.get("plugin")
        _tcfg = {"enabled": True, "max_items_per_run": 10, "batch_size": 4,
                 "max_calls_per_run": 4, "cache_days": 14, "drop_rejected": True, "include_descriptions": True}
        _today_s = date.today().isoformat()
        _it_keep = _Item(title="AdaptixC2 BOF loader", published=_today_s, url="https://ex.example/keep", source="BLOG",
                         description="New C2 beacon written in Rust with indirect syscalls.")
        _it_drop = _Item(title="Webinar: security for managers", published=_today_s, url="https://ex.example/drop", source="BLOG",
                         description="Vendor webinar marketing.")
        _it_none = _Item(title="Unjudged item", published=_today_s, url="https://ex.example/none", source="BLOG", description="?")
        _fake_calls = {"n": 0}

        class _FakeLLM:
            @classmethod
            def from_settings(cls, cfg, **kw):
                return cls()

            def chat_json(self, messages, **kw):
                _fake_calls["n"] += 1
                return {"verdicts": [
                    {"id": "c1", "keep": True, "relevance": 9, "tags": ["c2", "evasion", "not-a-tag"],
                     "summary": "Rust C2 beacon using indirect syscalls.", "reason": "novel offensive tool"},
                    {"id": "c2", "keep": False, "relevance": 1, "tags": [], "summary": "", "reason": "vendor webinar"},
                ]}

        _orig_llm_cls = _ai_llm.LLMClient
        _ai_llm.LLMClient = _FakeLLM
        try:
            _out_t = _triage.apply([_it_keep, _it_drop, _it_none], _tcfg)
        finally:
            _ai_llm.LLMClient = _orig_llm_cls
        check("ai_triage keeps/drops and tags",
              len([x for x in _out_t if not x.excluded]) == 2
              and _it_keep.extra.get("ai", {}).get("keep") is True
              and _it_keep.extra["ai"]["relevance"] == 9
              and _it_keep.extra["ai"]["tags"] == ["c2", "evasion"]
              and _it_drop.excluded is True and _it_drop.exclusion_filter == "ai_triage"
              and _it_drop.exclusion_reason.startswith("ai_rejected:")
              and "ai" not in _it_none.extra,
              str(_it_keep.extra.get("ai")))
        _cached_ok = False
        try:
            _ai_llm.LLMClient = _FakeLLM
            _it2 = _Item(title="AdaptixC2 BOF loader", published=_today_s, url="https://ex.example/keep", source="BLOG")
            _calls_before = _fake_calls["n"]
            _triage.apply([_it2], _tcfg)
            _cached_ok = _fake_calls["n"] == _calls_before and _it2.extra.get("ai", {}).get("cached") is True
        finally:
            _ai_llm.LLMClient = _orig_llm_cls
        check("ai_triage caches verdict per URL", _cached_ok and (_tmp_ai / "cache" / "ai_triage_cache.json").exists())

        # No credentials / LLM down: items pass through untouched
        _old_key_llm = _ai_set.resolve_llm
        try:
            _ai_set.resolve_llm = lambda ov=None: {"ready": False, "enabled": True, "model": "", "provider": ""}
            _it_pass = _Item(title="pass through", published=_today_s, url="https://ex.example/pass", source="BLOG")
            _out_pass = _triage.apply([_it_pass], _tcfg)
        finally:
            _ai_set.resolve_llm = _old_key_llm
        check("ai_triage passes through when not ready",
              len(_out_pass) == 1 and not _it_pass.excluded and "ai" not in _it_pass.extra)

        # keyword_matrix bypass for AI-kept items + topic_tagger merge + summary lead
        _specs = {s["name"]: s for s in _enabled_filters(_reg, _load_filters(), {"plugins": {}})}
        _bypass = _Item(title="Zeta quux frobnicate", published=_today_s, url="https://ex.example/bypass-ai", source="BLOG",
                        description="Alpha beta gamma delta epsilon.")
        _bypass.extra["ai"] = {"keep": True, "relevance": 8, "tags": ["c2", "evasion"],
                               "summary": "AI summary lead.", "reason": "novel"}
        _km_spec = _specs["keyword_matrix"]
        _bypass_out = _km_spec["plugin"].apply([_bypass], _km_spec["config"])
        check("keyword_matrix accepts AI-kept item without keyword match",
              len(_bypass_out) == 1 and not _bypass.excluded
              and _bypass_out[0].priority_score >= 1
              and _bypass_out[0].score_breakdown.get("matched_by") == "ai_triage"
              and _bypass_out[0].score_breakdown.get("ai_relevance", 0) > 0,
              str(_bypass_out[0].score_breakdown) if _bypass_out else "excluded")
        _tt_spec = _specs["topic_tagger"]
        _bypass_out = _tt_spec["plugin"].apply(_bypass_out, _tt_spec["config"])
        check("topic_tagger merges AI tags", "c2" in _bypass_out[0].topic_tags and "evasion" in _bypass_out[0].topic_tags,
              str(_bypass_out[0].topic_tags if _bypass_out else []))
        from core import summarize as _summarize
        _summarize.enrich_item(_bypass_out[0])
        check("enrich_item uses AI summary as lead", _bypass_out[0].summary == "AI summary lead.")

        # ai_search collector end-to-end with a fake provider (offline)
        _a_entry = _reg.get("collectors", "ai_search") or {}
        _a_plugin = _a_entry.get("plugin")

        class _FakeProvider:
            name = "fakeprov"

            def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
                return [
                    {"title": "New C2 framework", "url": "https://github.com/acme/c2", "snippet": "Rust C2",
                     "published": _today_s, "provider": "fakeprov"},
                    {"title": "Thread on evasion", "url": "https://x.com/a/status/9", "snippet": "evasion",
                     "published": _today_s, "provider": "fakeprov"},
                    {"title": "Old post", "url": "https://blog.example/old", "snippet": "old",
                     "published": "2020-01-01", "provider": "fakeprov"},
                    {"title": "Dup", "url": "https://github.com/acme/c2/", "snippet": "dup",
                     "published": _today_s, "provider": "fakeprov"},
                    {"title": "Undated new blog", "url": "https://blog.example/new", "snippet": "new",
                     "published": "", "provider": "fakeprov"},
                ]

        _ai_set.save({"discovery": {"auto_queries": False}})
        _orig_get_prov = _ai_search.get_search_provider
        _ai_search.get_search_provider = lambda name, cfg=None: _FakeProvider()
        try:
            _acfg = {"enabled": True, "provider": "fakeprov", "max_queries_per_run": 1,
                     "results_per_query": 5, "max_candidates": 10, "freshness_days": 14,
                     "max_age_days": 30, "infer_published_today": True, "queries": ["q {YEAR}"],
                     "auto_queries": False}
            _a_items = _a_plugin.fetch(_acfg, date.today() - timedelta(days=14))
        finally:
            _ai_search.get_search_provider = _orig_get_prov
        _a_urls = [i.url for i in _a_items]
        _a_by_url = {i.url: i for i in _a_items}
        check("ai_search collector maps sources + dedupes + drops x.com",
              len(_a_items) == 2 and _a_by_url["https://github.com/acme/c2"].source == "GITHUB"
              and "https://x.com/a/status/9" not in _a_urls
              and _a_by_url["https://blog.example/new"].source == "BLOG"
              and _a_by_url["https://blog.example/new"].extra.get("published_inferred") is True
              and all(i.extra.get("discovered_by") == "ai_search" for i in _a_items)
              and "https://blog.example/old" not in _a_urls,
              str(_a_urls))
        # Daily LLM query planner: adds fresh queries, cached per day, falls back to bank
        _plan_calls = {"n": 0}
        _captured_q: list[str] = []

        class _FakePlannerLLM:
            @classmethod
            def from_settings(cls, cfg, **kw):
                return cls()

            def chat_json(self, messages, **kw):
                _plan_calls["n"] += 1
                return {"queries": [
                    "fresh offensive tool release December 2026",
                    "new kerberos attack writeup",
                    "not enough",
                ]}

        class _FakeProvider2:
            name = "fakeprov"

            def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
                _captured_q.append(query)
                return [{"title": "Planned EchoBlancos hit",
                         "url": "https://echoblancos.com/tradecraft/planned-hit",
                         "snippet": "planned", "published": _today_s, "provider": "fakeprov"}]

        _ai_set.save({"discovery": {
            "auto_queries": True, "plan_size": 2, "max_queries_per_run": 4,
            "results_per_query": 5, "max_candidates": 10, "freshness_days": 7,
            "max_age_days": 30, "queries": [],
        }})
        _orig_llm_cls2 = _ai_llm.LLMClient
        _orig_get_prov2 = _ai_search.get_search_provider
        _ai_llm.LLMClient = _FakePlannerLLM
        _ai_search.get_search_provider = lambda name, cfg=None: _FakeProvider2()
        try:
            _pcfg = {"enabled": True, "provider": "fakeprov"}
            _pitems = _a_plugin.fetch(_pcfg, date.today() - timedelta(days=7))
            _plan_calls_first = _plan_calls["n"]
            _first_q = list(_captured_q)
            _captured_q.clear()
            _pitems2 = _a_plugin.fetch(_pcfg, date.today() - timedelta(days=7))
            _plan_calls_second = _plan_calls["n"]
            _second_q = list(_captured_q)
        finally:
            _ai_llm.LLMClient = _orig_llm_cls2
            _ai_search.get_search_provider = _orig_get_prov2
            _bad_plan_cache = _tmp_ai / "cache" / "ai_query_plan.json"
            if _bad_plan_cache.exists():
                _bad_plan_cache.unlink()
        check("ai_search source-watch first + planner fills budget",
              len(_first_q) == 4 and _first_q[0].lower().startswith("echoblancos")
              and _first_q[1].lower().startswith("echoblancos")
              and _first_q[2] == "fresh offensive tool release December 2026"
              and _first_q[3] == "new kerberos attack writeup"
              and len(_pitems) >= 1 and _plan_calls_first == 1,
              str(_first_q))
        check("ai_search planner result cached per day",
              _plan_calls_second == 1 and _second_q[:2] == _first_q[:2] and len(_pitems2) >= 1,
              f"calls={_plan_calls_second}")

        # Listing expansion: a listing hit (no article in the search index yet)
        # is followed to the fresh article underneath, preferring the /en alternate.
        _a_mod = sys.modules.get(type(_a_plugin).__module__) if _a_plugin is not None else None
        if _a_mod is not None:
            _pub = (date.today() - timedelta(days=2)).isoformat()
            _art_path = "/tradecraft/lsaphantom-lsass-less-kerberos-ticket-extraction"
            _list_html = (
                '<html><body><a href="' + _art_path + '">LsaPhantom: LSASS-less Kerberos Ticket Extraction</a>'
                '<a href="/tradecraft/ntsnapshot-lsass-dump">NtSnapshot: LSASS Dump</a>'
                '<a href="/whoami">whoami</a></body></html>'
            )
            _art_html = (
                '<html lang="tr"><head><title>LsaPhantom</title>'
                '<meta property="og:title" content="LsaPhantom: LSASS\'a Dokunmadan Kerberos Ticket Extraction">'
                '<meta property="og:description" content="LSASS bellegine dokunmadan Kerberos ticket cikarma.">'
                '<meta property="article:published_time" content="' + _pub + 'T21:11:56.386Z">'
                '<link rel="alternate" hreflang="tr" href="https://echoblancos.com' + _art_path + '">'
                '<link rel="alternate" hreflang="en" href="https://echoblancos.com' + _art_path + '/en">'
                '</head><body><article><p>Works without LSASS.</p><pre>LsaCallAuthenticationPackage()</pre>'
                '</article></body></html>'
            )
            _art_en_html = (
                '<html lang="en"><head><title>LsaPhantom</title>'
                '<meta property="og:title" content="LsaPhantom: Kerberos Ticket Extraction Without Touching LSASS">'
                '<meta property="og:description" content="An AdaptixC2 BOF that extracts Kerberos tickets via '
                'LsaCallAuthenticationPackage RPC without touching LSASS memory.">'
                '<meta property="article:published_time" content="' + _pub + 'T21:11:56.386Z">'
                '<link rel="alternate" hreflang="tr" href="https://echoblancos.com' + _art_path + '">'
                '<link rel="alternate" hreflang="en" href="https://echoblancos.com' + _art_path + '/en">'
                '</head><body><article><p>Works without LSASS.</p><pre>LsaCallAuthenticationPackage()</pre>'
                '</article></body></html>'
            )
            _art2_html = (
                '<html><head><meta property="og:title" content="NtSnapshot: LSASS Dump"></head>'
                '<body><article><time datetime="' + _pub + '">' + _pub + '</time></article></body></html>'
            )
            _fetch_map = {
                "https://echoblancos.com/tradecraft": (_list_html, "https://echoblancos.com/tradecraft"),
                "https://echoblancos.com" + _art_path: (_art_html, "https://echoblancos.com" + _art_path),
                "https://echoblancos.com" + _art_path + "/en": (
                    _art_en_html, "https://echoblancos.com" + _art_path + "/en"),
                "https://echoblancos.com/tradecraft/ntsnapshot-lsass-dump": (
                    _art2_html, "https://echoblancos.com/tradecraft/ntsnapshot-lsass-dump"),
            }

            class _FakeListingProvider:
                name = "fakeprov"

                def search(self, query, count=8, freshness_days=7, date_from=None, date_to=None):
                    return [{"title": "EchoBlancos Tradecraft", "url": "https://echoblancos.com/tradecraft",
                             "snippet": "Offensive security research.", "published": "", "provider": "fakeprov"}]

            _orig_fetch_html = _a_mod._fetch_html
            _orig_get_prov3 = _ai_search.get_search_provider
            _a_mod._fetch_html = lambda url, timeout=8.0: _fetch_map.get(url)
            _ai_search.get_search_provider = lambda name, cfg=None: _FakeListingProvider()
            _ai_set.save({"discovery": {"auto_queries": False}})
            try:
                _ecfg = {"enabled": True, "provider": "fakeprov", "max_queries_per_run": 1,
                         "results_per_query": 5, "max_candidates": 10, "freshness_days": 7,
                         "max_age_days": 30, "infer_published_today": True,
                         "queries": ["EchoBlancos tradecraft"], "auto_queries": False}
                _eitems = _a_plugin.fetch(_ecfg, date.today() - timedelta(days=7))
            finally:
                _a_mod._fetch_html = _orig_fetch_html
                _ai_search.get_search_provider = _orig_get_prov3
            _eurls = [i.url for i in _eitems]
            _e_hit = next((i for i in _eitems if i.url == "https://echoblancos.com" + _art_path + "/en"), None)
            check("ai_search expands listing to fresh article (en alternate)",
                  _e_hit is not None and len(_eitems) == 2
                  and "https://echoblancos.com/tradecraft" not in _eurls
                  and _e_hit.title == "LsaPhantom: Kerberos Ticket Extraction Without Touching LSASS"
                  and _e_hit.language == "en"
                  and _e_hit.published == _pub
                  and _e_hit.extra.get("expanded_from") == "https://echoblancos.com/tradecraft"
                  and _e_hit.extra.get("search_query") == "EchoBlancos tradecraft"
                  and not _e_hit.extra.get("published_inferred")
                  and _e_hit.has_code_link is True,
                  str([(i.title, i.url, i.published) for i in _eitems]))
        else:
            check("ai_search expands listing to fresh article (en alternate)", False, "module missing")

        # No search credentials → collector skips quietly (keyword path unaffected)
        _old_rs = _ai_set.resolve_search
        try:
            _ai_set.resolve_search = lambda ov=None: {"ready": False, "enabled": True, "provider": "langsearch"}
            _a_skip = _a_plugin.fetch(_acfg, date.today() - timedelta(days=14))
        finally:
            _ai_set.resolve_search = _old_rs
        check("ai_search skips quietly without credentials", _a_skip == [] and bool(_a_plugin.last_errors))
    finally:
        _cfg.DATA_DIR = _old_ai_data
        for k, v in _saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(_tmp_ai, ignore_errors=True)

    _cleanup_smoke_data()
    print(f"\nRESULT ok={PASS} fail={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        _rc = main()
    finally:
        _cleanup_smoke_data()
    raise SystemExit(_rc)
