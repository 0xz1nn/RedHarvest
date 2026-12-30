"""Persisted UI preferences (currently the selected register/theme).

Stored server-side in ``data/prefs.json`` so the last chosen mode survives
closing and reopening the desktop app even when browser storage is wiped
(pywebview WebView2 used to run in private mode). When the file is absent the
UI falls back to ``default_vocab`` from ``config/vocab.yaml`` (hacker/rudra).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from core import config

FILE = "prefs.json"


def _path():
    return config.DATA_DIR / FILE


def load() -> dict:
    """Return the stored prefs, or {} when missing/invalid."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    vocab = data.get("vocab")
    if not isinstance(vocab, str) or vocab not in _registers():
        return {}
    return {"vocab": vocab}


def _registers() -> dict:
    return (config.load_vocab().get("vocab") or {})


def get_vocab() -> str | None:
    return load().get("vocab")


def set_vocab(vocab: str) -> dict:
    """Persist the selected register. Raises ValueError for unknown names."""
    if not isinstance(vocab, str) or vocab not in _registers():
        raise ValueError(f"unknown vocab register: {vocab!r}")
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "vocab": vocab,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return {"vocab": vocab}


def clear() -> dict:
    """Forget the stored preference (next launch uses default_vocab)."""
    try:
        _path().unlink()
    except OSError:
        pass
    return {"vocab": None}
