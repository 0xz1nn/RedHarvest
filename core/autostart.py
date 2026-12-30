"""Windows login autostart helper (HKCU\\...\\Run registry entry).

Used by the web API (/api/autostart), the sidebar toggle, and the launcher.
The entry launches the desktop window and starts a background sweep at login
("RedHarvest.exe --window --auto-collect" when frozen, or the interpreter running
redharvest.py in a source checkout with the same flags).

The executable enables autostart by default on its first GUI launch
(``ensure_default``). The choice is persisted in ``data/autostart.json``:
  * no file          -> apply the default (register, then write the file)
  * mode "default"   -> keep following the exe if it moves/deleted entry
  * explicit on/off  -> set through the toggle/API/CLI; never overridden
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from core import config

APP_NAME = "RedHarvest"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CHOICE_FILE = "autostart.json"


def supported() -> bool:
    return sys.platform == "win32"


def launch_command() -> str:
    """Command stored in HKCU\\...\\Run: opens the window and sweeps at login."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return f'"{exe}" --window --auto-collect'
    script = Path(__file__).resolve().parent.parent / "redharvest.py"
    py = Path(sys.executable).resolve()
    pyw = py.with_name("pythonw.exe")
    if pyw.exists():
        py = pyw
    return f'"{py}" "{script}" --window --auto-collect'


def _choice_path() -> Path:
    return config.DATA_DIR / CHOICE_FILE


def _read_choice() -> dict | None:
    try:
        data = json.loads(_choice_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_choice(enabled: bool, mode: str) -> None:
    try:
        path = _choice_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "enabled": bool(enabled),
                    "mode": mode,
                    "command": launch_command(),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


def _read_value() -> str | None:
    if not supported():
        return None
    import winreg  # type: ignore

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            return str(value)
    except FileNotFoundError:
        return None
    except OSError:
        return None


def _set_registry(enabled: bool) -> None:
    """Low-level registry write/remove (no choice-file side effects)."""
    if not supported():
        raise RuntimeError("autostart is only supported on Windows")
    import winreg  # type: ignore

    if enabled:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, launch_command())
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, APP_NAME)
    except FileNotFoundError:
        pass


def status() -> dict:
    enabled = supported() and _read_value() is not None
    return {
        "supported": supported(),
        "enabled": enabled,
        "name": APP_NAME,
        "command": launch_command(),
        "current_value": _read_value() if enabled else None,
        "platform": sys.platform,
    }


def enable() -> dict:
    """Explicitly enable autostart (records the user's choice)."""
    _set_registry(True)
    _write_choice(True, "user")
    return status()


def disable() -> dict:
    """Explicitly disable autostart (records the choice; default won't undo)."""
    _set_registry(False)
    _write_choice(False, "user")
    return status()


def ensure_default() -> dict:
    """Apply autostart-by-default unless the user has made a choice.

    Called on GUI startup by the frozen launcher. Safe to call repeatedly.
    """
    if not supported():
        return status()
    choice = _read_choice()
    command = launch_command()
    try:
        if choice is None:
            _set_registry(True)
            _write_choice(True, "default")
        elif choice.get("enabled") and _read_value() != command:
            # Enabled by default/user, but the exe moved or the value was
            # removed: keep pointing the login entry at the current exe.
            _set_registry(True)
            _write_choice(True, str(choice.get("mode") or "user"))
    except OSError:
        pass
    return status()
