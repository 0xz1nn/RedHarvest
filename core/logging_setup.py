"""Logging setup: console + data/logs/collector.log."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import logs_dir


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    root = logging.getLogger()
    if getattr(root, "_redharvest_configured", False):
        return logging.getLogger("redharvest")
    logs_dir().mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    file_handler = RotatingFileHandler(logs_dir() / "collector.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.setLevel(level)
    root.addHandler(stream)
    root.addHandler(file_handler)
    # Per-request HTTP chatter (every HEAD validation = one log line) drowns
    # the collector report; keep warnings/errors only.
    for noisy in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._redharvest_configured = True  # type: ignore[attr-defined]
    return logging.getLogger("redharvest")
