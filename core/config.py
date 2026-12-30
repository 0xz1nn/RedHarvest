"""Configuration loading, environment expansion and path helpers."""
from __future__ import annotations

import copy
import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

# Path resolution, both for a source checkout and for a PyInstaller build:
#   ROOT     -> bundled/read-only resources (web/, default config/, plugins/)
#   APP_DIR  -> writable base next to the executable (source root in dev)
# In a frozen exe, redharvest.py copies config/ and plugins/ into APP_DIR on
# first run so users can edit them there; data/ always lives in APP_DIR.
if getattr(sys, "frozen", False):
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    APP_DIR = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent
    APP_DIR = ROOT


def env_get(name: str, default: str | None = None) -> str | None:
    """Read a REDHARVEST_* env var, falling back to legacy NETI_*."""
    return os.environ.get("REDHARVEST_" + name) or os.environ.get("NETI_" + name) or default


CONFIG_DIR = Path(env_get("CONFIG_DIR", str(APP_DIR / "config" if (APP_DIR / "config").is_dir() else ROOT / "config")))
DATA_DIR = Path(env_get("DATA_DIR", str(APP_DIR / "data")))
PLUGINS_DIR = Path(env_get("PLUGINS_DIR", str(APP_DIR / "plugins" if (APP_DIR / "plugins").is_dir() else ROOT / "plugins")))

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def ensure_dirs() -> None:
    for sub in ("", "logs", "reports", "exports", "cache"):
        (DATA_DIR / sub).mkdir(parents=True, exist_ok=True)


ensure_dirs()


def load_yaml(name: str) -> dict:
    path = CONFIG_DIR / name
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def expand_env(value: Any) -> Any:
    """Recursively expand ${ENV_VAR} placeholders. Missing vars become ''."""
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            return os.environ.get(m.group(1), "")
        return _ENV_RE.sub(repl, value)
    if isinstance(value, list):
        return [expand_env(v) for v in value]
    if isinstance(value, dict):
        return {k: expand_env(v) for k, v in value.items()}
    return value


def load_sources() -> dict:
    return expand_env(load_yaml("sources.yaml"))


def load_filters() -> dict:
    return expand_env(load_yaml("filters.yaml"))


def load_vocab() -> dict:
    return expand_env(load_yaml("vocab.yaml"))


def load_plugins() -> dict:
    return expand_env(load_yaml("plugins.yaml"))


def load_manifest(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def deep_merge(base: Any, override: Any) -> Any:
    """Deep merge two mappings; override wins. Lists are replaced, not merged."""
    if isinstance(base, dict) and isinstance(override, dict):
        out = copy.deepcopy(base)
        for k, v in override.items():
            if k in out and isinstance(out[k], dict) and isinstance(v, dict):
                out[k] = deep_merge(out[k], v)
            else:
                out[k] = copy.deepcopy(v)
        return out
    return copy.deepcopy(override)


def app_settings() -> dict:
    src = load_sources()
    app = src.get("app", {}) or {}
    return {
        "host": app.get("host", "127.0.0.1"),
        "port": int(app.get("port", 8787)),
        "lookback_days": int(app.get("lookback_days", 14)),
        "retention_days": int(app.get("retention_days", 180)),
    }


def db_path() -> Path:
    """RedHarvest DB path, migrating a legacy data/neti.db once if present."""
    path = DATA_DIR / "redharvest.db"
    legacy = DATA_DIR / "neti.db"
    if not path.exists() and legacy.exists():
        try:
            os.replace(legacy, path)
        except OSError:
            return legacy
        for suffix in ("-wal", "-shm"):
            src = Path(str(legacy) + suffix)
            if src.exists():
                try:
                    os.replace(src, Path(str(path) + suffix))
                except OSError:
                    pass
    return path


def logs_dir() -> Path:
    return DATA_DIR / "logs"


def reports_dir() -> Path:
    return DATA_DIR / "reports"


def exports_dir() -> Path:
    return DATA_DIR / "exports"


def cache_dir() -> Path:
    return DATA_DIR / "cache"
