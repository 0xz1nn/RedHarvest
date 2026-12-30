"""Persisted collector (source) enable/disable overrides.

Stored in ``data/collectors.json`` as ``{"collectors": {"rss_feed": false}}``.
Overrides layer on top of ``config/plugins.yaml`` so the shipped defaults
stay untouched and editable from the Settings UI.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from core import config

FILE = "collectors.json"


def _path():
    return config.DATA_DIR / FILE


def _read_raw() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load() -> dict[str, bool]:
    """Return validated collector overrides (name -> enabled)."""
    raw = _read_raw().get("collectors")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, bool] = {}
    for name, enabled in raw.items():
        if isinstance(name, str) and name.strip() and isinstance(enabled, bool):
            out[name.strip()] = enabled
    return out


def _write(overrides: dict[str, bool]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "collectors": overrides,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)


def set_enabled(name: str, enabled: bool) -> dict[str, bool]:
    """Persist one collector toggle. Raises ValueError on bad input."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("collector name is required")
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    cur = load()
    cur[name.strip()] = enabled
    _write(cur)
    return cur


def clear() -> dict:
    """Drop all overrides (next read falls back to plugins.yaml defaults)."""
    try:
        _path().unlink()
    except OSError:
        pass
    return {"collectors": {}}
