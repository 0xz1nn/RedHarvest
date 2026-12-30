"""Persistent AI credential / quota health for UI notifications.

The AI features are optional and fail open (the keyword pipeline keeps
working), but silent degradation hides expired keys and exhausted quotas.
This module records the last outcome per section ("llm" / "search") in
``data/ai_health.json`` (never any secret) and derives a small alert list that
the API exposes in ``/api/bootstrap`` and ``/api/ai/settings``; the frontend
renders it as a banner, a gear warning dot, and inline settings notices.

Error classes ("kind"):
    auth       - key rejected / expired / revoked (HTTP 401/403 or message)
    quota      - balance, credits or token quota exhausted (402 / quota 429)
    rate_limit - plain rate limiting (retryable)
    network    - timeout / connection failure
    server     - upstream 5xx
    config     - missing key / base_url / model (not shown as an alert)
    error      - anything else
"""
from __future__ import annotations

import json
import os
import re
import threading
from typing import Any

from . import config
from .models import now_iso

FILE = "ai_health.json"
SECTIONS = ("llm", "search")
KINDS = ("auth", "quota", "rate_limit", "network", "server", "config", "error")
_LOCK = threading.RLock()

_AUTH_TERMS = (
    "invalid api key", "invalid api-key", "incorrect api key", "api key expired",
    "expired api key", "expired key", "token expired", "expired token",
    "invalid token", "token is expired", "unauthorized", "authentication failed",
    "authentication error", "invalid authentication", "invalid_api_key",
    "revoked", "not authorized",
)
_QUOTA_TERMS = (
    "insufficient quota", "quota exceeded", "quota", "insufficient balance",
    "insufficient credit", "insufficient funds", "exceeded your current quota",
    "out of credits", "no credits", "balance", "billing", "payment required",
    "usage limit", "daily limit", "monthly limit", "limit reached",
    "limit exceeded", "token limit", "out of tokens", "max tokens exceeded",
    "credits exhausted", "insufficient_quota",
)
_NETWORK_TERMS = (
    "timed out", "timeout", "connecterror", "connection error",
    "connection refused", "name or service not known", "getaddrinfo",
    "all connection attempts failed", "network is unreachable",
    "server disconnected", "remotely closed",
)
_CONFIG_TERMS = (
    "missing api key", "api key is not configured", "missing base_url",
    "missing model", "unknown search provider", "base_url is not configured",
    "requires a base_url", "search provider credentials",
)
_SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_\-]{6,}|Bearer\s+[A-Za-z0-9._\-]{6,})")


def _path():
    return config.DATA_DIR / FILE


def _clean_message(text: Any, limit: int = 300) -> str:
    s = " ".join(str(text or "").split())
    s = _SECRET_RE.sub(lambda m: "sk-***" if m.group(1).startswith("sk-") else "Bearer ***", s)
    return s[:limit]


def _extract_status(exc: Any, message: str, status: int | None) -> int | None:
    if isinstance(status, int):
        return status
    st = getattr(exc, "status", None)
    if isinstance(st, int):
        return st
    m = re.search(r"\bHTTP\s+(\d{3})\b", message)
    if not m:
        m = re.search(r"\berror\s+(\d{3})\b", message)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


def classify(exc: Any = None, *, message: str = "", status: int | None = None,
             kind: str | None = None) -> dict:
    """Return ``{kind, status, message}`` for an exception / error text."""
    raw = message or (str(exc) if exc is not None else "")
    clean = _clean_message(raw)
    low = clean.lower()
    code = _extract_status(exc, clean, status)
    if kind in KINDS:
        return {"kind": kind, "status": code, "message": clean}
    if code in (401, 403):
        return {"kind": "auth", "status": code, "message": clean}
    if code == 402:
        return {"kind": "quota", "status": code, "message": clean}
    if code == 429:
        k = "quota" if any(t in low for t in _QUOTA_TERMS) else "rate_limit"
        return {"kind": k, "status": code, "message": clean}
    if code == 408 or any(t in low for t in _NETWORK_TERMS):
        return {"kind": "network", "status": code, "message": clean}
    if code is not None and 500 <= code < 600:
        return {"kind": "server", "status": code, "message": clean}
    if any(t in low for t in _AUTH_TERMS):
        return {"kind": "auth", "status": code, "message": clean}
    if any(t in low for t in _QUOTA_TERMS):
        return {"kind": "quota", "status": code, "message": clean}
    if any(t in low for t in _CONFIG_TERMS):
        return {"kind": "config", "status": code, "message": clean}
    if any(t in low for t in _NETWORK_TERMS):
        return {"kind": "network", "status": code, "message": clean}
    return {"kind": "error", "status": code, "message": clean}


def _load() -> dict:
    path = _path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    try:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def record_success(section: str, *, latency_ms: int | None = None, detail: str = "") -> dict:
    """Mark a section as healthy (clears any active alert for it)."""
    sec = section if section in SECTIONS else "llm"
    entry = {
        "ok": True,
        "kind": "ok",
        "status": None,
        "message": "",
        "at": now_iso(),
        "latency_ms": int(latency_ms) if isinstance(latency_ms, (int, float)) else None,
        "detail": _clean_message(detail, 120),
    }
    with _LOCK:
        data = _load()
        data[sec] = entry
        data["updated_at"] = now_iso()
        _save(data)
    return entry


def record_failure(section: str, exc: Any = None, *, message: str | None = None,
                   status: int | None = None, kind: str | None = None) -> dict:
    """Record a failed call for a section; returns the stored entry."""
    sec = section if section in SECTIONS else "llm"
    info = classify(exc, message=message or "", status=status, kind=kind)
    entry = {
        "ok": False,
        "kind": info["kind"],
        "status": info["status"],
        "message": info["message"],
        "at": now_iso(),
        "latency_ms": None,
        "detail": "",
    }
    with _LOCK:
        data = _load()
        data[sec] = entry
        data["updated_at"] = now_iso()
        _save(data)
    return entry


def clear(section: str | None = None) -> None:
    """Remove stored health for one section, or everything."""
    with _LOCK:
        if section is None:
            try:
                _path().unlink()
            except OSError:
                pass
            return
        data = _load()
        if section in data:
            data.pop(section, None)
            data["updated_at"] = now_iso()
            _save(data)


def snapshot() -> dict:
    """Public health snapshot: per-section entries + an alerts list."""
    data = _load()
    out: dict[str, Any] = {"llm": None, "search": None, "alerts": [], "ok": True}
    for sec in SECTIONS:
        entry = data.get(sec)
        if not isinstance(entry, dict):
            continue
        out[sec] = entry
        if entry.get("ok") is False and entry.get("kind") != "config":
            out["alerts"].append({
                "section": sec,
                "kind": entry.get("kind") or "error",
                "status": entry.get("status"),
                "message": entry.get("message") or "",
                "at": entry.get("at") or "",
            })
    out["ok"] = not out["alerts"]
    return out
