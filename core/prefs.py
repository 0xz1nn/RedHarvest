"""Persisted UI preferences: register (vocab) and light/dark mode.

Stored server-side in ``data/prefs.json`` so the last chosen look survives
closing and reopening the desktop app even when browser storage is wiped
(pywebview WebView2 used to run in private mode). When the file is absent the
UI falls back to ``default_vocab`` from ``config/vocab.yaml`` and light mode.

Legacy register names (``hacker`` / ``vedanta``) in older prefs.json files
are mapped to the current names (``arson`` / ``ardent``) on load and on save.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from core import config

FILE = "prefs.json"
MODES = ("light", "dark")
DEFAULT_MODE = "light"
LEGACY_VOCAB = {"hacker": "arson", "vedanta": "ardent"}


def _path():
    return config.DATA_DIR / FILE


def _read_raw() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def normalize_vocab(vocab) -> str | None:
    """Return the canonical register name, accepting legacy aliases."""
    if not isinstance(vocab, str) or not vocab.strip():
        return None
    name = vocab.strip().lower()
    name = LEGACY_VOCAB.get(name, name)
    return name if name in _registers() else None


def load() -> dict:
    """Return valid stored prefs (keys present only), or {} when missing/invalid."""
    data = _read_raw()
    out: dict = {}
    vocab = normalize_vocab(data.get("vocab"))
    if vocab:
        out["vocab"] = vocab
    mode = data.get("mode")
    if isinstance(mode, str) and mode in MODES:
        out["mode"] = mode
    return out


def _registers() -> dict:
    return (config.load_vocab().get("vocab") or {})


def _write(updates: dict) -> dict:
    current = load()
    current.update(updates)
    current["updated_at"] = datetime.now(timezone.utc).isoformat()
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(current, indent=2), encoding="utf-8")
    tmp.replace(path)
    return {k: v for k, v in current.items() if k != "updated_at"}


def get_vocab() -> str | None:
    return load().get("vocab")


def get_mode() -> str | None:
    return load().get("mode")


def set_vocab(vocab: str) -> dict:
    """Persist the selected register. Raises ValueError for unknown names."""
    name = normalize_vocab(vocab)
    if not name:
        raise ValueError(f"unknown vocab register: {vocab!r}")
    return _write({"vocab": name})


def set_mode(mode: str) -> dict:
    """Persist the selected light/dark mode. Raises ValueError for unknown names."""
    if not isinstance(mode, str) or mode not in MODES:
        raise ValueError(f"unknown UI mode: {mode!r}")
    return _write({"mode": mode})


def clear() -> dict:
    """Forget stored preferences (next launch uses defaults)."""
    try:
        _path().unlink()
    except OSError:
        pass
    return {"vocab": None, "mode": None}
