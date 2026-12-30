#!/usr/bin/env python3
"""Smoke test a built Neti executable.

Usage:
    python scripts/exe_smoke_test.py dist/Neti.exe

Runs the exe from a throwaway working directory on a dedicated port, checks
that it seeds config/ + plugins/ next to itself, starts serving, answers the
API and serves the UI, that the DB write path works (watchlist add/delete),
and that --version exits cleanly. No network collection is performed.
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
import time
import urllib.error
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


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python scripts/exe_smoke_test.py <path-to-exe>")
        return 2
    src_exe = Path(sys.argv[1]).resolve()
    if not src_exe.exists():
        print(f"exe not found: {src_exe}")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="neti-exe-smoke-"))
    exe = tmp / src_exe.name
    shutil.copy2(src_exe, exe)
    port = free_port()
    env = dict(os.environ)
    env["NETI_PORT"] = str(port)
    env["NETI_HOST"] = "127.0.0.1"
    # Never touch the real Desktop in this headless smoke test.
    env["NETI_DESKTOP_DIR"] = str(tmp / "Desktop")
    # Do not leak a real token into the smoke run.
    env.pop("GITHUB_TOKEN", None)

    proc = subprocess.Popen(
        [str(exe), "--no-browser"],
        cwd=str(tmp),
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

    import threading

    t = threading.Thread(target=log_reader, daemon=True)
    t.start()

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
    check("data/ created next to exe", (tmp / "data" / "neti.db").exists() or (tmp / "data").is_dir())

    st_idx = http_status(base + "/")
    check("GET / 200", st_idx == 200, str(st_idx))
    st_js = http_status(base + "/static/app.js")
    check("GET /static/app.js 200", st_js == 200, str(st_js))
    st_fav = http_status(base + "/favicon.ico")
    check("GET /favicon.ico 200", st_fav == 200, str(st_fav))
    st_icon = http_status(base + "/static/icon-64.png")
    check("GET /static/icon-64.png 200", st_icon == 200, str(st_icon))
    st_bg = http_status(base + "/static/hacker-bg.png")
    check("GET /static/hacker-bg.png 200", st_bg == 200, str(st_bg))
    st_vd = http_status(base + "/static/icon-vedanta-64.png")
    check("GET /static/icon-vedanta-64.png 200", st_vd == 200, str(st_vd))

    st, boot = http_json(base + "/api/bootstrap")
    vocab = boot.get("vocab") or {}
    vk = set((vocab.get("vedanta") or {}).keys())
    hk = set((vocab.get("hacker") or {}).keys())
    check("bootstrap vocab parity", st == 200 and vk == hk and "banner" in vk, f"{len(vk)} keys")
    check("default register hacker", boot.get("default_vocab") == "hacker"
          and boot.get("theme_by_vocab", {}).get("hacker") == "rudra")
    check("hacker ARSON labels", (vocab.get("hacker") or {}).get("feed") == "ARSON"
          and (vocab.get("hacker") or {}).get("empty") == "COLD ASHES"
          and (vocab.get("vedanta") or {}).get("feed") == "Prapanca")
    check("headless run leaves desktop alone", not (tmp / "Desktop" / "Neti.lnk").exists())
    check("bootstrap themes", set((boot.get("themes") or {}).keys()) == {"advaita", "rudra"}, str(list((boot.get("themes") or {}).keys())))
    check("bootstrap topic_vocab", len(boot.get("topic_vocab") or []) >= 18, str(len(boot.get("topic_vocab") or [])))

    st, health = http_json(base + "/api/sources/health")
    names = [s["name"] for s in (health.get("sources") or [])]
    check("collector plugins loaded from exe dir", st == 200 and set(names) >= {"github_search", "rss_feed", "web_index", "cve_feed", "x_twitter", "ai_search"}, str(names))
    x_row = next((s for s in health.get("sources") or [] if s["name"] == "x_twitter"), {})
    check("x_twitter disabled by default", x_row.get("state") == "disabled", str(x_row.get("state")))

    st, items = http_json(base + "/api/items")
    check("GET /api/items", st == 200 and isinstance(items.get("items"), list), f"total={items.get('total')}")
    st, stats = http_json(base + "/api/stats")
    check("GET /api/stats", st == 200 and "totals" in stats)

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
          and pr0.get("default_vocab") == "hacker", str(pr0))
    req = urllib.request.Request(
        base + "/api/prefs",
        data=json.dumps({"vocab": "vedanta"}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        saved = json.loads(r.read().decode("utf-8"))
    check("POST /api/prefs vedanta", saved.get("vocab") == "vedanta" and (tmp / "data" / "prefs.json").exists())
    st, pr1 = http_json(base + "/api/prefs")
    check("GET /api/prefs returns saved register", pr1.get("vocab") == "vedanta", str(pr1))
    st, sv = http_json(base + "/api/saved")
    check("GET /api/saved", st == 200 and isinstance(sv.get("items"), list))
    if sv.get("items"):
        saved_id = sv["items"][0]["saved_id"]
        st, sv2 = http_json(base + "/api/saved")  # sanity: no mutation of existing saves
        check("saved list stable", len(sv2.get("items", [])) == len(sv["items"]), str(saved_id))

    # AI settings: provider-agnostic, keys write-only + stored in data/ai.json
    st, ai0 = http_json(base + "/api/ai/settings")
    check("GET /api/ai/settings redacted",
          st == 200 and "langsearch" in (ai0.get("providers") or {}).get("search", [])
          and "api_key" not in (ai0.get("llm") or {}) and "api_key_set" in (ai0.get("llm") or {}))
    check("GET /api/ai/settings includes discovery + health",
          isinstance(ai0.get("discovery"), dict)
          and ai0["discovery"].get("max_queries_per_run") == 8
          and (ai0.get("health") or {}).get("ok") is True
          and (ai0.get("health") or {}).get("alerts") == [])
    st, ai_st = http_json(base + "/api/ai/status")
    check("GET /api/ai/status", st == 200 and (ai_st.get("health") or {}).get("ok") is True
          and isinstance(ai_st.get("ready"), dict))
    req = urllib.request.Request(
        base + "/api/ai/settings",
        data=json.dumps({
            "llm": {"base_url": "https://llm.example/v1", "model": "m-exe", "api_key": "exe-test-key-9876"},
            "search": {"provider": "generic", "base_url": "https://search.example/api"},
            "discovery": {"auto_queries": False, "max_queries_per_run": 3, "results_per_query": 5},
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        ai_saved = json.loads(r.read().decode("utf-8"))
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
    req = urllib.request.Request(base + "/api/ai/settings", method="DELETE")
    with urllib.request.urlopen(req, timeout=5) as r:
        ai_cleared = json.loads(r.read().decode())
    check("DELETE /api/ai/settings clears stored keys",
          ai_cleared.get("llm", {}).get("api_key_set") is False and not ai_file.exists())

    # --version works without booting the server (windowed exe: stdout may be empty)
    ver = subprocess.run([str(exe), "--version"], cwd=str(tmp), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    check("exe --version exits 0", ver.returncode == 0, (ver.stdout or "").strip())

    # PyInstaller onefile runs a bootloader parent + child: kill the whole tree,
    # otherwise the child keeps serving and holds the temp folder open.
    _kill_tree(proc.pid)
    try:
        proc.wait(timeout=8)
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nRESULT ok={PASS} fail={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
