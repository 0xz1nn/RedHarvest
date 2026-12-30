#!/usr/bin/env python3
"""RedHarvest — launcher entrypoint (also the PyInstaller entrypoint).

    python redharvest.py                    # native desktop window + startup sweep (falls back to browser)
    python redharvest.py --window           # force the native desktop window + startup sweep
    python redharvest.py --browser          # open the default browser + startup sweep
    python redharvest.py --no-browser       # headless: serve the API/UI only (no startup sweep)
    python redharvest.py --auto-collect     # start one background sweep alongside the UI
    python redharvest.py --collect          # one collection cycle, then exit
    python redharvest.py --collect --quiet  # same, summary only (Task Scheduler)
    python redharvest.py --install-autostart / --remove-autostart   # Windows login launch

Every interactive GUI launch (double-click, desktop shortcut, --window, --browser)
starts one background sweep at startup. The Windows login autostart entry runs
``RedHarvest.exe --window --auto-collect`` so the app opens and a sweep runs at login too.
Closing the desktop window exits immediately, even mid-sweep.


When frozen (RedHarvest.exe):
  * bundled read-only resources (web/, default config/, plugins/) live in the
    PyInstaller bundle; on first run config/ and plugins/ are copied next to
    the executable so they can be edited there
  * data/ (SQLite DB, reports, exports, logs, cache) is created next to the exe
  * REDHARVEST_HOST / REDHARVEST_PORT / REDHARVEST_DATA_DIR / REDHARVEST_CONFIG_DIR / GITHUB_TOKEN
    still apply (legacy NETI_* names are also accepted)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

VERSION = "2.0.0"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _bundle_dir() -> Path:
    if _frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def _app_dir() -> Path:
    if _frozen():
        return Path(sys.executable).resolve().parent
    return _bundle_dir()


def bootstrap_external() -> None:
    """Frozen only: seed editable config/ and plugins/ next to the exe."""
    if not _frozen():
        return
    bundle, app = _bundle_dir(), _app_dir()
    for name in ("config", "plugins"):
        src, dst = bundle / name, app / name
        if src.is_dir() and not dst.exists():
            try:
                shutil.copytree(src, dst)
            except Exception as exc:  # read-only location: fall back to bundle
                print(f"[redharvest] note: could not copy {name}/ next to the exe ({exc}); using bundled copy")


def _summary(report: dict) -> None:
    print("\n=== RedHarvest collection report ===")
    print(f"run #{report.get('run_id')} status={report.get('status')} duration={report.get('duration_ms')}ms")
    print(
        f"collected={report.get('collected')}  duplicates_removed={report.get('duplicates_removed')}  "
        f"after_dedupe={report.get('after_dedupe')}  kept={report.get('kept')}  "
        f"excluded={report.get('excluded_total')}  noise_ratio={report.get('noise_ratio')}"
    )
    print("items per source:", report.get("items_per_source", {}))
    print("kept per source: ", report.get("kept_by_source", {}))
    for name, c in (report.get("collectors") or {}).items():
        status = "ok" if c.get("ok") else f"FAILED ({c.get('error')})"
        print(f"  collector {name}: items={c.get('items')} {status}")
        for w in c.get("warnings") or []:
            print(f"      warning: {w}")
    print("exclusion reasons: ", report.get("exclusion_reasons", {}))
    print("top 10:")
    for i, it in enumerate(report.get("top10") or [], 1):
        print(f"  {i:2d}. [{it['source']}] {it['title'][:90]} | {it['priority_score']}")
    if report.get("report_file"):
        print("report file:", report["report_file"])
    if report.get("status") != "completed":
        print("error:", report.get("error"))


def cmd_collect(quiet: bool = False) -> int:
    from core.config import ensure_dirs
    from core.db import init_db, mark_stale_runs
    from core.logging_setup import setup_logging
    from core.pipeline import run_sync

    ensure_dirs()
    init_db()
    mark_stale_runs()
    setup_logging()
    report = run_sync(trigger="cli")
    if not quiet:
        _summary(report)
    else:
        print(
            f"redharvest run #{report.get('run_id')} status={report.get('status')} "
            f"kept={report.get('kept')} excluded={report.get('excluded_total')} "
            f"noise_ratio={report.get('noise_ratio')}"
        )
    return 0 if report.get("status") == "completed" else 1


def _wait_until_ready(url: str, timeout: float = 20.0, server=None) -> bool:
    deadline = time.time() + timeout
    health = url.rstrip("/") + "/api/health"
    while time.time() < deadline:
        # Only trust the health response once our own uvicorn server is up.
        # Without this, an older app already listening on the same port (for
        # example the legacy Neti.exe on 8787) would answer /api/health and
        # the desktop window would show that stale UI instead of RedHarvest.
        if server is not None and not getattr(server, "started", False):
            time.sleep(0.1)
            continue
        try:
            with urllib.request.urlopen(health, timeout=1.5) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def _port_available(host: str, port: int) -> bool:
    """True when nothing is listening on host:port.

    A bind probe is not reliable on Windows (SO_REUSEADDR lets a second
    socket bind an occupied port), so probe by connecting instead. This
    detects a stale legacy Neti server still holding the default port.
    """
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "") else ("::1" if host == "::" else host)
    try:
        with socket.create_connection((probe_host, port), timeout=0.35):
            return False
    except OSError:
        return True


def _find_free_port(host: str, start: int, tries: int = 30) -> int | None:
    for p in range(start, start + tries):
        if _port_available(host, p):
            return p
    return None


def _open_desktop_window(url: str) -> bool:
    """Try to show the native desktop window (pywebview). Returns True when the
    window was opened and later closed by the user, False when unavailable."""
    try:
        import webview  # type: ignore
    except Exception as exc:
        print(f"[redharvest] desktop window unavailable ({type(exc).__name__}: {exc}); falling back to browser")
        return False
    try:
        webview.create_window(
            "RedHarvest",
            url,
            width=1440,
            height=900,
            min_size=(1024, 640),
            background_color="#f6f5f2",
        )
        icon = _bundle_dir() / "web" / "favicon.ico"
        start_kwargs = {}
        if icon.exists():
            start_kwargs["icon"] = str(icon)
        # Persistent WebView2 storage so banner-dismissal / UI prefs survive
        # restarts (pywebview defaults to private_mode=True, which wipes it).
        try:
            from core.config import DATA_DIR

            storage = DATA_DIR / "webview"
            storage.mkdir(parents=True, exist_ok=True)
            start_kwargs["private_mode"] = False
            start_kwargs["storage_path"] = str(storage)
        except Exception:
            pass
        webview.start(**start_kwargs)
        return True
    except Exception as exc:
        print(f"[redharvest] desktop window failed ({type(exc).__name__}: {exc}); falling back to browser")
        return False


def _start_startup_sweep() -> bool:
    """Start one background collection sweep (used with --auto-collect).

    Returns True when a sweep was started, False when one is already running.
    """
    from core import pipeline

    return bool(pipeline.start_refresh("startup"))


def cmd_serve(
    host_override: str | None,
    port_override: int | None,
    mode: str,
    auto_collect: bool = False,
) -> int:
    """mode: 'auto' (window if available, else browser) | 'window' | 'browser' | 'none'."""
    import uvicorn

    from core.config import DATA_DIR, app_settings

    cfg = app_settings()
    host = host_override or (os.environ.get("REDHARVEST_HOST") or os.environ.get("NETI_HOST")) or cfg.get("host", "127.0.0.1")
    explicit_port = bool(
        port_override
        or os.environ.get("REDHARVEST_PORT")
        or os.environ.get("NETI_PORT")
    )
    port = int(port_override or (os.environ.get("REDHARVEST_PORT") or os.environ.get("NETI_PORT")) or cfg.get("port", 8787))

    # If the default port is taken (another RedHarvest, or a still-running
    # legacy Neti.exe on 8787), move to the next free port instead of letting
    # the desktop window connect to that other server and display its old UI.
    if not _port_available(host, port):
        alt = _find_free_port(host, port + 1) if not explicit_port else None
        if alt is None:
            msg = (
                f"port {port} on {host} is already in use. "
                "Close the other RedHarvest/Neti window or pass --port <free-port>."
            )
            print(f"[redharvest] {msg}", file=sys.stderr)
            if _frozen():
                _frozen_error_dialog(msg)
            return 1
        print(f"[redharvest] port {port} is already in use; using {alt} instead", file=sys.stderr)
        port = alt

    from web.server import app as fastapi_app

    config = uvicorn.Config(fastapi_app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=server.run, name="redharvest-uvicorn", daemon=True)
    srv_thread.start()

    display_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{display_host}:{port}"
    local = host in LOOPBACK
    print(f"[redharvest] RedHarvest {VERSION} — {url}")
    print(f"[redharvest] data dir: {DATA_DIR}")

    if not _wait_until_ready(url, server=server):
        print("[redharvest] server did not become ready in time")
        server.should_exit = True
        return 1

    def shutdown() -> None:
        server.should_exit = True
        srv_thread.join(timeout=5)

    if auto_collect:
        # Every GUI launch (double-click, desktop shortcut, login autostart) and
        # explicit --auto-collect / --no-browser --auto-collect: sweep
        # concurrently with UI startup. Runs in a background thread, never blocks.
        try:
            import logging

            if _start_startup_sweep():
                logging.getLogger("redharvest").info("startup sweep started")
                print("[redharvest] startup sweep started")
            else:
                logging.getLogger("redharvest").info("startup sweep skipped: a collection run is already in progress")
                print("[redharvest] startup sweep skipped: collection already running")
        except Exception as exc:
            import logging

            logging.getLogger("redharvest").warning("startup sweep failed: %s", exc)
            print(f"[redharvest] startup sweep failed ({type(exc).__name__}: {exc})")

    if not local:
        # bound to a LAN interface: nothing local to open
        try:
            srv_thread.join()
        except KeyboardInterrupt:
            shutdown()
        return 0

    if mode == "auto":
        try:
            import webview  # noqa: F401
            mode = "window"
        except Exception:
            mode = "browser"

    if _frozen() and mode in ("window", "browser"):
        # The executable autoruns by default: first GUI launch registers the
        # login entry; an explicit toggle-off/CLI removal is remembered.
        try:
            import logging

            from core import autostart

            st = autostart.ensure_default()
            if st.get("enabled"):
                logging.getLogger("redharvest").info("autostart enabled: %s", st.get("current_value") or st.get("command"))
                print(f"[redharvest] autostart enabled: {st.get('current_value') or st.get('command')}")
        except Exception as exc:
            print(f"[redharvest] autostart default skipped ({type(exc).__name__}: {exc})")
        try:
            import logging

            from core import desktop_shortcut

            sc = desktop_shortcut.ensure_default()
            if sc.get("created"):
                logging.getLogger("redharvest").info("desktop shortcut created: %s", sc.get("path"))
                print(f"[redharvest] desktop shortcut created: {sc.get('path')}")
            elif sc.get("error"):
                logging.getLogger("redharvest").warning("desktop shortcut skipped: %s", sc.get("error"))
        except Exception as exc:
            print(f"[redharvest] desktop shortcut skipped ({type(exc).__name__}: {exc})")

    if mode == "window":
        if _open_desktop_window(url):
            shutdown()
            # Closing the window must exit now even if a background sweep is
            # mid-flight: Python's atexit would otherwise wait on the
            # ThreadPoolExecutor network calls (and fail them on interpreter
            # shutdown), leaving a hung RedHarvest.exe. The stale running row is
            # marked failed by db.mark_stale_runs() on the next start.
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            os._exit(0)
        mode = "browser"  # pywebview missing/failed: reveal in the default browser

    if mode == "browser":
        webbrowser.open(url)

    try:
        # keep the server alive until Ctrl+C (browser/headless mode)
        while srv_thread.is_alive():
            srv_thread.join(timeout=1.0)
    except KeyboardInterrupt:
        pass
    shutdown()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="redharvest", description="RedHarvest — local security research intelligence collector")
    parser.add_argument("--collect", action="store_true", help="run one collection cycle and exit")
    parser.add_argument("--quiet", action="store_true", help="with --collect: print a one-line summary only")
    parser.add_argument("--window", action="store_true", help="open the native desktop window (pywebview)")
    parser.add_argument("--browser", action="store_true", help="open the default browser instead of a desktop window")
    parser.add_argument("--no-browser", action="store_true", help="serve API/UI only; do not open a window or browser")
    parser.add_argument("--auto-collect", action="store_true", help="start one background collection sweep when the UI starts (already the default for GUI launches; required with --no-browser)")
    parser.add_argument("--install-autostart", action="store_true", help="(Windows) launch the desktop app at login")
    parser.add_argument("--remove-autostart", action="store_true", help="(Windows) remove the login autostart entry")
    parser.add_argument("--host", default=None, help="bind host (default: config/sources.yaml app.host)")
    parser.add_argument("--port", type=int, default=None, help="bind port (default: config/sources.yaml app.port)")
    parser.add_argument("--version", action="version", version=f"RedHarvest {VERSION}")
    args = parser.parse_args(argv)

    bootstrap_external()
    root = str(_bundle_dir())
    if root not in sys.path:
        sys.path.insert(0, root)

    from core.logging_setup import setup_logging

    setup_logging()

    if args.install_autostart or args.remove_autostart:
        from core import autostart

        if args.install_autostart:
            try:
                st = autostart.enable()
                print(f"[redharvest] autostart enabled: {st['command']}")
                return 0
            except Exception as exc:
                print(f"[redharvest] autostart failed: {exc}")
                return 1
        try:
            autostart.disable()
            print("[redharvest] autostart disabled")
            return 0
        except Exception as exc:
            print(f"[redharvest] autostart removal failed: {exc}")
            return 1

    if args.collect:
        return cmd_collect(quiet=args.quiet)
    if args.window:
        mode = "window"
    elif args.browser:
        mode = "browser"
    elif args.no_browser:
        mode = "none"
    else:
        mode = "auto"
    # Every interactive GUI launch starts one background sweep at startup:
    # double-click (mode auto), desktop shortcut (--window), --browser, and the
    # login autostart (--window --auto-collect). Headless --no-browser stays
    # quiet unless --auto-collect is passed explicitly.
    gui_mode = mode in ("auto", "window", "browser")
    return cmd_serve(
        args.host,
        args.port,
        mode=mode,
        auto_collect=bool(args.auto_collect or gui_mode),
    )


def _frozen_error_dialog(message: str) -> None:
    """Windowed exe has no console: show fatal startup errors in a MessageBox."""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "RedHarvest", 0x10)
    except Exception:
        pass


if __name__ == "__main__":
    if _frozen():
        import multiprocessing

        multiprocessing.freeze_support()
        # Windowed builds have no console streams; give argparse/print a sink.
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
    try:
        code = main()
    except SystemExit:
        raise
    except Exception:  # keep a double-clicked exe from vanishing on failure
        import traceback

        traceback.print_exc()
        code = 1
        if _frozen():
            _frozen_error_dialog("RedHarvest failed to start:\n\n" + traceback.format_exc()[-1500:])
    raise SystemExit(code)
