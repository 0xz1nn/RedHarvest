"""Windows desktop shortcut helper ("RedHarvest.lnk" on the user's Desktop).

The executable creates a desktop shortcut by default on its first GUI launch
(``ensure_default``). Creation runs through WScript.Shell in a hidden
PowerShell process, so no extra Python dependency is needed. The marker in
``data/desktop_shortcut.json`` records that the shortcut was created; deleting
it later is respected (re-launching the exe does not respawn it), while moving
the exe to a new folder (new data dir) creates a fresh shortcut there.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from core import config

APP_NAME = "RedHarvest"
SHORTCUT_NAME = "RedHarvest.lnk"
MARKER_FILE = "desktop_shortcut.json"
CREATE_NO_WINDOW = 0x08000000


def supported() -> bool:
    return sys.platform == "win32"


def desktop_dir() -> Path:
    """Resolve the user's Desktop (honours OneDrive/folder redirection)."""
    override = os.environ.get("REDHARVEST_DESKTOP_DIR") or os.environ.get("NETI_DESKTOP_DIR")
    if override:
        return Path(override).expanduser()
    if supported():
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_DESKTOPDIRECTORY = 0x0010
            hr = ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf)
            if hr == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Desktop"


def shortcut_path() -> Path:
    return desktop_dir() / SHORTCUT_NAME


def _target() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return Path(__file__).resolve().parent.parent / "redharvest.py"


def _marker_path() -> Path:
    return config.DATA_DIR / MARKER_FILE


def _read_marker() -> dict | None:
    try:
        data = json.loads(_marker_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_marker(path: Path) -> None:
    try:
        mp = _marker_path()
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(
            json.dumps(
                {
                    "created": True,
                    "path": str(path),
                    "target": str(_target()),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


def create_shortcut(dest: Path | None = None) -> Path:
    """Create/overwrite RedHarvest.lnk on the Desktop pointing at the running app."""
    if not supported():
        raise RuntimeError("desktop shortcuts are only supported on Windows")
    target = _target()
    dest = Path(dest) if dest else shortcut_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    args = "--window" if getattr(sys, "frozen", False) else f'"{target}" --window'
    env = os.environ.copy()
    env.update(
        {
            "REDHARVEST_LNK_PATH": str(dest),
            "REDHARVEST_LNK_TARGET": str(target),
            "REDHARVEST_LNK_ARGS": args,
            "REDHARVEST_LNK_WORKDIR": str(target.parent),
        }
    )
    script = (
        "$ErrorActionPreference='Stop';"
        "$ws = New-Object -ComObject WScript.Shell;"
        "$s = $ws.CreateShortcut($env:REDHARVEST_LNK_PATH);"
        "$s.TargetPath = $env:REDHARVEST_LNK_TARGET;"
        "$s.Arguments = $env:REDHARVEST_LNK_ARGS;"
        "$s.WorkingDirectory = $env:REDHARVEST_LNK_WORKDIR;"
        "$s.IconLocation = ($env:REDHARVEST_LNK_TARGET + ',0');"
        "$s.Description = 'RedHarvest - security research intelligence';"
        "$s.WindowStyle = 1;"
        "$s.Save();"
    )
    proc = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=CREATE_NO_WINDOW,
    )
    if proc.returncode != 0 or not dest.exists():
        detail = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"shortcut creation failed (exit {proc.returncode}): {detail}")
    return dest


def ensure_default() -> dict:
    """Create the desktop shortcut once, unless already done for this install."""
    if not supported():
        return {"supported": False, "created": False, "path": None}
    marker = _read_marker()
    if marker is not None:
        return {
            "supported": True,
            "created": False,
            "already": True,
            "path": marker.get("path") or str(shortcut_path()),
        }
    try:
        path = create_shortcut()
    except Exception as exc:
        return {"supported": True, "created": False, "path": None, "error": str(exc)}
    _write_marker(path)
    return {"supported": True, "created": True, "path": str(path)}
