#!/usr/bin/env python3
"""Smoke test a built RedHarvest executable.

Usage:
    python scripts/exe_smoke_test.py dist/RedHarvest.exe

Runs the exe from a throwaway working directory on a dedicated port, checks
that it seeds config/ + plugins/ next to itself, starts serving, answers the
API and serves the UI, that the DB write path works (watchlist add/delete),
that AI keys persist across a restart, and that --version exits cleanly.
No network collection is performed.
Exits 0 on success, 1 on failure.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PASS = 0
FAIL = 0


def check(name: str, ok: bool, extra: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {name} {extra}".rstrip())
    else:
        FAIL += 1
        print(f"FAIL {name} {extra}".rstrip())


def _kill_tree(pid: int) -> None:
    """Kill a PyInstaller onefile process and its bootloader child."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True, text=True, timeout=15,
            )
        else:
            os.kill(pid, 9)
    except Exception:
        pass


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def http_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def http_status(url: str, timeout: float = 5.0) -> int:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code


def http_text(url: str, timeout: float = 5.0) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def http_post_json(url: str, payload: dict, timeout: float = 5.0):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"detail": raw}
        return exc.code, body


def launch(exe: Path, cwd: Path, env: dict, port: int):
    proc = subprocess.Popen(
        [str(exe), "--no-browser"],
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    out_lines: list[str] = []

    def log_reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            out_lines.append(line.rstrip())

    threading.Thread(target=log_reader, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 60
    healthy = False
    while time.time() < deadline and proc.poll() is None:
        try:
            st, data = http_json(base + "/api/health", timeout=2)
            if st == 200 and data.get("ok"):
                healthy = True
                break
        except Exception:
            time.sleep(0.4)
    return proc, base, out_lines, healthy


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python scripts/exe_smoke_test.py <path-to-exe>")
        return 2
    src_exe = Path(sys.argv[1]).resolve()
    if not src_exe.exists():
        print(f"exe not found: {src_exe}")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="redharvest-exe-smoke-"))
    exe = tmp / src_exe.name
    shutil.copy2(src_exe, exe)
    port = free_port()
    env = dict(os.environ)
    env["REDHARVEST_PORT"] = str(port)
    env["REDHARVEST_HOST"] = "127.0.0.1"
    # Never touch the real Desktop in this headless smoke test.
    env["REDHARVEST_DESKTOP_DIR"] = str(tmp / "Desktop")
    # Do not leak real credentials into the smoke run.
    for k in ("GITHUB_TOKEN", "REDHARVEST_LLM_API_KEY", "NETI_LLM_API_KEY",
              "REDHARVEST_SEARCH_API_KEY", "NETI_SEARCH_API_KEY", "TOKENROUTER_API_KEY",
              "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LANGSEARCH_API_KEY", "TAVILY_API_KEY",
              "BRAVE_API_KEY", "BRAVE_SEARCH_API_KEY", "SERPER_API_KEY", "EXA_API_KEY"):
        env.pop(k, None)

    proc, base, out_lines, healthy = launch(exe, tmp, env, port)
    if not healthy:
        print("server did not become healthy; output:")
        print("\n".join(out_lines[-40:]))
        _kill_tree(proc.pid)
        return 1

    check("exe serves /api/health", True, base)

    # first-run seeding next to the exe
    check("config/ seeded next to exe", (tmp / "config" / "vocab.yaml").exists())
    check("plugins/ seeded next to exe", (tmp / "plugins" / "collectors" / "github_search" / "plugin.py").exists()
          and (tmp / "plugins" / "collectors" / "web_index" / "plugin.py").exists()
          and (tmp / "plugins" / "collectors" / "ai_search" / "plugin.py").exists()
          and (tmp / "plugins" / "filters" / "ai_triage" / "plugin.py").exists())
    check("data/ created next to exe", (tmp / "data" / "redharvest.db").exists() or (tmp / "data").is_dir())

    st_idx = http_status(base + "/")
    check("GET / 200", st_idx == 200, str(st_idx))
    idx_html = http_text(base + "/")
    check("UI is RedHarvest + contribution link + no bg",
          "RedHarvest" in idx_html
          and "https://github.com/0xz1nn/RedHarvest" in idx_html
          and "https://github.com/0xz1nn/neti" not in idx_html
          and "hacker-bg" not in idx_html)
    check("UI exposes stop scan + search modes",
          'id="stop-btn"' in idx_html
          and all(f'data-search-mode="{m}"' in idx_html for m in ("feed", "all", "live")))
    check("UI exposes settings gear, collectors + topic keyword controls",
          'data-vocab="arson"' in idx_html
          and 'data-mode="ardent"' in idx_html and 'data-mode="arson"' in idx_html
          and 'id="collector-toggles"' in idx_html and 'id="tk-keyword"' in idx_html
          and "M12.22 2h-.44" in idx_html)
    st_js = http_status(base + "/static/app.js")
    check("GET /static/app.js 200", st_js == 200, str(st_js))
    st_fav = http_status(base + "/favicon.ico")
    check("GET /favicon.ico 200", st_fav == 200, str(st_fav))
    st_icon = http_status(base + "/static/icon-64.png")
    check("GET /static/icon-64.png 200", st_icon == 200, str(st_icon))
    st_vd = http_status(base + "/static/icon-vedanta-64.png")
    check("GET /static/icon-vedanta-64.png 200", st_vd == 200, str(st_vd))

    st, boot = http_json(base + "/api/bootstrap")
    vocab = boot.get("vocab") or {}
    vk = set((vocab.get("ardent") or {}).keys())
    hk = set((vocab.get("arson") or {}).keys())
    check("bootstrap vocab parity", st == 200 and vk == hk and "banner" in vk
          and "vedanta" not in vocab and "hacker" not in vocab, f"{len(vk)} keys")
    check("default register arson + light mode", boot.get("default_vocab") == "arson"
          and boot.get("default_mode") == "light"
          and boot.get("theme_by_vocab", {}).get("arson") == "rudra"
          and boot.get("theme_by_vocab", {}).get("ardent") == "advaita")
    check("RedHarvest labels", (vocab.get("arson") or {}).get("title") == "RedHarvest"
          and (vocab.get("ardent") or {}).get("title") == "RedHarvest"
          and (vocab.get("arson") or {}).get("feed") == "Feed"
          and (vocab.get("ardent") or {}).get("feed") == "Prapanca")
    check("headless run leaves desktop alone", not (tmp / "Desktop" / "RedHarvest.lnk").exists())
    check("bootstrap themes", set((boot.get("themes") or {}).keys()) == {"advaita", "rudra"}, str(list((boot.get("themes") or {}).keys())))
    check("bootstrap topic_vocab", len(boot.get("topic_vocab") or []) >= 18, str(len(boot.get("topic_vocab") or [])))

    st, health = http_json(base + "/api/sources/health")
    names = [s["name"] for s in (health.get("sources") or [])]
    check("collector plugins loaded from exe dir", st == 200 and set(names) == {"github_search", "rss_feed", "web_index", "cve_feed", "ai_search"}, str(names))
    check("x source absent from health", not any(s.get("name") == "x_twitter" or s.get("source") == "X" for s in (health.get("sources") or [])))

    st, items = http_json(base + "/api/items")
    check("GET /api/items", st == 200 and isinstance(items.get("items"), list), f"total={items.get('total')}")
    st, items_all = http_json(base + "/api/items?scope=all")
    check("GET /api/items scope=all", st == 200 and items_all.get("scope") == "all"
          and isinstance(items_all.get("items"), list), f"total={items_all.get('total')}")
    st, stats = http_json(base + "/api/stats")
    check("GET /api/stats", st == 200 and "totals" in stats)
    st, live_empty = http_post_json(base + "/api/search/live", {"query": "  "})
    check("POST /api/search/live validates empty query", st == 400, str(st))
    st, cancel = http_post_json(base + "/api/refresh/cancel", {})
    check("POST /api/refresh/cancel idle ok", st == 200 and cancel.get("running") is False
          and cancel.get("cancelling") is False, str(cancel))

    # create + delete a watchlist entry (write path through SQLite)
    req = urllib.request.Request(
        base + "/api/watchlist",
        data=json.dumps({"kind": "global", "value": "exe smoke test"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        wl = json.loads(r.read().decode())
    entry_id = wl["entry"]["id"]
    req = urllib.request.Request(base + f"/api/watchlist/{entry_id}", method="DELETE")
    with urllib.request.urlopen(req, timeout=5) as r:
        rm = json.loads(r.read().decode())
    check("watchlist add/delete", rm.get("removed") == entry_id)

    # saved links round-trip + autostart status (read-only: never flips the registry)
    st, boot2 = http_json(base + "/api/bootstrap")
    check("bootstrap saved_count + autostart", isinstance(boot2.get("saved_count"), int) and isinstance((boot2.get("autostart") or {}).get("supported"), bool))
    st, st_auto = http_json(base + "/api/autostart")
    check("GET /api/autostart", st == 200 and "enabled" in st_auto)
    acmd = str(st_auto.get("command") or "")
    check("autostart command launches window + auto sweep",
          "--window" in acmd and "--auto-collect" in acmd, acmd)
    # theme/register preference persists server-side (data/prefs.json)
    st, pr0 = http_json(base + "/api/prefs")
    check("GET /api/prefs empty on fresh exe", st == 200 and pr0.get("vocab") is None
          and pr0.get("default_vocab") == "arson", str(pr0))
    st, saved = http_post_json(base + "/api/prefs", {"vocab": "ardent", "mode": "dark"})
    check("POST /api/prefs register + mode", saved.get("vocab") == "ardent"
          and saved.get("mode") == "dark" and (tmp / "data" / "prefs.json").exists())
    st, pr1 = http_json(base + "/api/prefs")
    check("GET /api/prefs returns saved register + mode",
          pr1.get("vocab") == "ardent" and pr1.get("mode") == "dark", str(pr1))
    st, legacy = http_post_json(base + "/api/prefs", {"vocab": "vedanta"})
    check("POST /api/prefs maps legacy register names", legacy.get("vocab") == "ardent", str(legacy))
    http_post_json(base + "/api/prefs", {"vocab": "ardent"})

    # collectors toggle (disable rss_feed persists) + topic keywords
    st, col0 = http_json(base + "/api/collectors")
    cols0 = {c["name"]: c for c in (col0.get("collectors") or [])}
    check("GET /api/collectors defaults",
          st == 200 and "x_twitter" not in cols0 and len(cols0) == 5
          and all(c.get("enabled") is True for c in cols0.values()), str(list(cols0)))
    st, col1 = http_post_json(base + "/api/collectors", {"name": "rss_feed", "enabled": False})
    cols1 = {c["name"]: c for c in (col1.get("collectors") or [])}
    check("POST /api/collectors disables rss_feed", st == 200 and cols1.get("rss_feed", {}).get("enabled") is False
          and (tmp / "data" / "collectors.json").exists())
    st, tk0 = http_json(base + "/api/topics/keywords")
    check("GET /api/topics/keywords empty on fresh exe",
          st == 200 and tk0.get("topics") == {} and "c2" in (tk0.get("topic_vocab") or []), str(tk0))
    st, tk1 = http_post_json(base + "/api/topics/keywords", {"topic": "c2", "keyword": "exe custom beacon"})
    check("POST /api/topics/keywords persists", st == 200
          and (tk1.get("topics") or {}).get("c2") == ["exe custom beacon"]
          and (tmp / "data" / "topics.json").exists(), str(tk1))
    st, sv = http_json(base + "/api/saved")
    check("GET /api/saved", st == 200 and isinstance(sv.get("items"), list))
    if sv.get("items"):
        saved_id = sv["items"][0]["saved_id"]
        st, sv2 = http_json(base + "/api/saved")  # sanity: no mutation of existing saves
        check("saved list stable", len(sv2.get("items", [])) == len(sv["items"]), str(saved_id))

    # AI settings: provider-agnostic, keys write-only + stored in data/ai.json
    st, ai0 = http_json(base + "/api/ai/settings")
    llm_provs = (ai0.get("providers") or {}).get("llm", [])
    check("GET /api/ai/settings redacted",
          st == 200 and "langsearch" in (ai0.get("providers") or {}).get("search", [])
          and {"openai_compatible", "deepseek", "openai", "openrouter", "groq", "ollama"}.issubset(set(llm_provs))
          and "api_key" not in (ai0.get("llm") or {}) and "api_key_set" in (ai0.get("llm") or {}),
          str(llm_provs))
    check("GET /api/ai/settings includes discovery + health",
          isinstance(ai0.get("discovery"), dict)
          and ai0["discovery"].get("max_queries_per_run") == 8
          and (ai0.get("health") or {}).get("ok") is True
          and (ai0.get("health") or {}).get("alerts") == [])
    st, ai_st = http_json(base + "/api/ai/status")
    check("GET /api/ai/status", st == 200 and (ai_st.get("health") or {}).get("ok") is True
          and isinstance(ai_st.get("ready"), dict))
    st, ai_saved = http_post_json(base + "/api/ai/settings", {
        "llm": {"base_url": "https://llm.example/v1", "model": "m-exe", "api_key": "exe-test-key-9876"},
        "search": {"provider": "generic", "base_url": "https://search.example/api"},
        "discovery": {"auto_queries": False, "max_queries_per_run": 3, "results_per_query": 5},
    })
    ai_file = tmp / "data" / "ai.json"
    check("POST /api/ai/settings stores key locally, redacts response",
          ai_saved.get("llm", {}).get("api_key_set") is True
          and ai_saved.get("search", {}).get("provider") == "generic"
          and (ai_saved.get("discovery") or {}).get("auto_queries") is False
          and (ai_saved.get("discovery") or {}).get("max_queries_per_run") == 3
          and "exe-test-key-9876" not in json.dumps(ai_saved)
          and ai_file.exists() and "exe-test-key-9876" in ai_file.read_text(encoding="utf-8"))
    st, boot3 = http_json(base + "/api/bootstrap")
    check("bootstrap ai status ready after save",
          (boot3.get("ai") or {}).get("ready", {}).get("llm") is True
          and isinstance((boot3.get("ai") or {}).get("health"), dict)
          and "exe-test-key-9876" not in json.dumps(boot3))

    # Restart the exe against the same data/ dir: saved key must survive.
    _kill_tree(proc.pid)
    try:
        proc.wait(timeout=8)
    except Exception:
        pass
    time.sleep(0.5)
    port2 = free_port()
    env["REDHARVEST_PORT"] = str(port2)
    proc2, base2, out2, healthy2 = launch(exe, tmp, env, port2)
    if not healthy2:
        print("server did not become healthy after restart; output:")
        print("\n".join(out2[-40:]))
        _kill_tree(proc2.pid)
        return 1
    st, ai_restart = http_json(base2 + "/api/ai/settings")
    check("API key persists across exe restart",
          st == 200
          and (ai_restart.get("llm") or {}).get("api_key_set") is True
          and (ai_restart.get("llm") or {}).get("base_url") == "https://llm.example/v1"
          and (ai_restart.get("discovery") or {}).get("max_queries_per_run") == 3
          and "exe-test-key-9876" not in json.dumps(ai_restart),
          str((ai_restart.get("llm") or {}).get("api_key_hint")))
    st, pr2 = http_json(base2 + "/api/prefs")
    check("prefs survive exe restart", pr2.get("vocab") == "ardent" and pr2.get("mode") == "dark",
          str(pr2))
    st, col2 = http_json(base2 + "/api/collectors")
    cols2 = {c["name"]: c for c in (col2.get("collectors") or [])}
    check("collector toggle survives exe restart", st == 200
          and cols2.get("rss_feed", {}).get("enabled") is False, str(cols2.get("rss_feed")))
    st, tk2 = http_json(base2 + "/api/topics/keywords")
    check("topic keywords survive exe restart", st == 200
          and (tk2.get("topics") or {}).get("c2") == ["exe custom beacon"], str(tk2))
    # re-enable rss_feed before any (skipped) sweep; verify toggle back works
    st, col3 = http_post_json(base2 + "/api/collectors", {"name": "rss_feed", "enabled": True})
    cols3 = {c["name"]: c for c in (col3.get("collectors") or [])}
    check("collector toggle re-enables rss_feed", st == 200 and cols3.get("rss_feed", {}).get("enabled") is True)
    req = urllib.request.Request(base2 + "/api/topics/keywords?topic=c2&keyword=" + urllib.parse.quote("exe custom beacon"),
                                 method="DELETE")
    with urllib.request.urlopen(req, timeout=5) as r:
        tkrm = json.loads(r.read().decode())
    check("DELETE /api/topics/keywords removes", tkrm.get("topics") == {}, str(tkrm))
    st, ai_partial = http_post_json(base2 + "/api/ai/settings", {"llm": {"clear_key": True}})
    check("POST /api/ai/settings section clear_key clears only llm",
          st == 200
          and (ai_partial.get("llm") or {}).get("api_key_set") is False
          and (ai_partial.get("search") or {}).get("provider") == "generic",
          str((ai_partial.get("llm") or {}).get("api_key_set")))
    req = urllib.request.Request(base2 + "/api/ai/settings", method="DELETE")
    with urllib.request.urlopen(req, timeout=5) as r:
        ai_cleared = json.loads(r.read().decode())
    check("DELETE /api/ai/settings clears stored keys",
          ai_cleared.get("llm", {}).get("api_key_set") is False and not ai_file.exists())

    # --version works without booting the server (windowed exe: stdout may be empty)
    ver = subprocess.run([str(exe), "--version"], cwd=str(tmp), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    check("exe --version exits 0", ver.returncode == 0, (ver.stdout or "").strip())

    # PyInstaller onefile runs a bootloader parent + child: kill the whole tree,
    # otherwise the child keeps serving and holds the temp folder open.
    _kill_tree(proc2.pid)
    try:
        proc2.wait(timeout=8)
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nRESULT ok={PASS} fail={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
