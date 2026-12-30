"""Provider-agnostic AI settings: LLM + web-search defaults and credentials.

Resolution order for every field:
    stored data/ai.json value  >  environment variable  >  config/sources.yaml `ai`

Secrets live only in data/ai.json (local, gitignored) or environment variables;
redacted() exposes hints only, never the key itself. Nothing here is committed.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any

from . import config

_LOCK = threading.RLock()
FILE = "ai.json"

# Every provider speaks the OpenAI-compatible /chat/completions protocol; the
# name only selects a default base URL and which per-provider env key to read.
LLM_PROVIDERS = (
    "openai_compatible",
    "tokenrouter",
    "openrouter",
    "deepseek",
    "openai",
    "groq",
    "together",
    "fireworks",
    "mistral",
    "xai",
    "gemini",
    "ollama",
)
LLM_BASE_URLS: dict[str, str] = {
    "openai_compatible": "",
    "tokenrouter": "https://api.tokenrouter.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "openai": "https://api.openai.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "together": "https://api.together.xyz/v1",
    "fireworks": "https://api.fireworks.ai/inference/v1",
    "mistral": "https://api.mistral.ai/v1",
    "xai": "https://api.x.ai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "ollama": "http://localhost:11434/v1",
}
DEFAULT_LLM: dict[str, Any] = {
    "provider": "openai_compatible",
    "base_url": "https://api.tokenrouter.com/v1",
    "model": "deepseek/deepseek-v4.1-flash-1214-free",
    "timeout": 90,
    "max_tokens": 2000,
    "temperature": 0,
    "max_retries": 4,
    "retry_base_seconds": 2.5,
    "allow_keyless": False,
}
DEFAULT_SEARCH: dict[str, Any] = {
    "provider": "langsearch",
    "base_url": "",
    "timeout": 30,
    "allow_keyless": False,
}
GLOBAL_LLM_ENV = ("REDHARVEST_LLM_API_KEY", "NETI_LLM_API_KEY")
LLM_ENV_KEYS: dict[str, tuple[str, ...]] = {
    # openai_compatible keeps the legacy env fallbacks for existing installs.
    "openai_compatible": ("TOKENROUTER_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"),
    "tokenrouter": ("TOKENROUTER_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
    "groq": ("GROQ_API_KEY",),
    "together": ("TOGETHER_API_KEY",),
    "fireworks": ("FIREWORKS_API_KEY",),
    "mistral": ("MISTRAL_API_KEY",),
    "xai": ("XAI_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "ollama": (),
}
SEARCH_ENV_KEYS: dict[str, tuple[str, ...]] = {
    "langsearch": ("LANGSEARCH_API_KEY", "LANGSERCH_API_KEY"),
    "tavily": ("TAVILY_API_KEY",),
    "brave": ("BRAVE_API_KEY", "BRAVE_SEARCH_API_KEY"),
    "serper": ("SERPER_API_KEY",),
    "exa": ("EXA_API_KEY",),
    "generic": (),
}
GLOBAL_SEARCH_ENV = ("REDHARVEST_SEARCH_API_KEY", "NETI_SEARCH_API_KEY")

# Discovery defaults (merged with config/sources.yaml `ai_discovery`, plugin
# overrides, and the user's saved `discovery` block in data/ai.json).
DEFAULT_DISCOVERY: dict[str, Any] = {
    "auto_queries": True,          # let the LLM planner draft fresh queries each day
    "plan_size": 5,
    "queries": [],                 # user-defined queries (empty = built-in set + planner)
    "max_queries_per_run": 8,
    "results_per_query": 10,
    "max_candidates": 40,
    "freshness_days": 7,
    "max_age_days": 30,
    "infer_published_today": True,
}


def _path():
    return config.DATA_DIR / FILE


def _section_defaults(key: str, fallback: dict) -> dict:
    src = config.load_sources().get("ai") or {}
    out = dict(fallback)
    if isinstance(src, dict) and isinstance(src.get(key), dict):
        out.update(src[key])
    return out


def load_raw() -> dict:
    """Return the raw stored JSON, or {} when missing/corrupt."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _is_local_url(url: str) -> bool:
    low = (url or "").lower()
    return any(h in low for h in ("://localhost", "://127.0.0.1", "://[::1]"))


def _clean_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _num(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


def resolve_llm(overrides: dict | None = None) -> dict:
    """Resolve effective LLM settings (including the raw api_key for internal use)."""
    base = _section_defaults("llm", DEFAULT_LLM)
    stored = load_raw().get("llm") if isinstance(load_raw().get("llm"), dict) else {}
    stored = stored or {}
    ov = overrides if isinstance(overrides, dict) else {}

    def pick(*names: str, default: Any = "") -> Any:
        for src in (ov, stored, base):
            for n in names:
                if n in src and src[n] is not None and (not isinstance(src[n], str) or src[n].strip()):
                    return src[n]
        return default

    out: dict[str, Any] = {}
    out["provider"] = str(ov.get("provider") or stored.get("provider")
                          or os.environ.get("REDHARVEST_LLM_PROVIDER") or os.environ.get("NETI_LLM_PROVIDER")
                          or base.get("provider") or "openai_compatible").strip().lower()
    base_provider = str(base.get("provider") or "openai_compatible").strip().lower()
    explicit_url = str(ov.get("base_url") or stored.get("base_url")
                       or os.environ.get("REDHARVEST_LLM_BASE_URL") or os.environ.get("NETI_LLM_BASE_URL")
                       or "").strip()
    if not explicit_url:
        if out["provider"] == base_provider and base.get("base_url"):
            explicit_url = str(base.get("base_url")).strip()
        else:
            explicit_url = LLM_BASE_URLS.get(out["provider"], "")
    out["base_url"] = explicit_url
    out["model"] = str(ov.get("model") or stored.get("model")
                       or os.environ.get("REDHARVEST_LLM_MODEL") or os.environ.get("NETI_LLM_MODEL")
                       or base.get("model") or "").strip()
    out["timeout"] = _num(pick("timeout", default=base.get("timeout", 90)), 90.0, 2.0, 600.0)
    out["max_tokens"] = int(_num(pick("max_tokens", default=base.get("max_tokens", 2000)), 2000.0, 16.0, 64000.0))
    out["temperature"] = _num(pick("temperature", default=base.get("temperature", 0)), 0.0, 0.0, 2.0)
    out["max_retries"] = int(_num(pick("max_retries", default=base.get("max_retries", 4)), 4.0, 0.0, 12.0))
    out["retry_base_seconds"] = _num(pick("retry_base_seconds", default=base.get("retry_base_seconds", 2.5)), 2.5, 0.0, 60.0)
    out["allow_keyless"] = bool(pick("allow_keyless", default=base.get("allow_keyless", False)))
    if "enabled" in ov and isinstance(ov["enabled"], bool):
        out["enabled"] = ov["enabled"]
    elif isinstance(stored.get("enabled"), bool):
        out["enabled"] = stored["enabled"]
    else:
        out["enabled"] = bool(base.get("enabled", True))

    key = ""
    source = ""
    for src, label in ((ov, "request"), (stored, "file")):
        k = _clean_str(src.get("api_key"))
        if k:
            key, source = k, label
            break
    if not key:
        for name in GLOBAL_LLM_ENV + LLM_ENV_KEYS.get(out["provider"], ()):
            v = _clean_str(os.environ.get(name))
            if v:
                key, source = v, f"env:{name}"
                break
    if not key:
        k = _clean_str(base.get("api_key"))
        if k:
            key, source = k, "config"
    out["api_key"] = key
    out["api_key_source"] = source
    out["ready"] = bool(
        out["enabled"]
        and (key or out.get("allow_keyless") or _is_local_url(out["base_url"]))
        and out["base_url"]
        and out["model"]
    )
    return out


def resolve_search(overrides: dict | None = None) -> dict:
    """Resolve effective web-search provider settings."""
    base = _section_defaults("search", DEFAULT_SEARCH)
    raw = load_raw()
    stored = raw.get("search") if isinstance(raw.get("search"), dict) else {}
    stored = stored or {}
    ov = overrides if isinstance(overrides, dict) else {}

    out: dict[str, Any] = {}
    out["provider"] = str(ov.get("provider") or stored.get("provider")
                          or os.environ.get("REDHARVEST_SEARCH_PROVIDER") or os.environ.get("NETI_SEARCH_PROVIDER")
                          or base.get("provider") or "langsearch").strip().lower()
    out["base_url"] = str(ov.get("base_url") if isinstance(ov.get("base_url"), str) else stored.get("base_url")
                          or os.environ.get("REDHARVEST_SEARCH_BASE_URL") or os.environ.get("NETI_SEARCH_BASE_URL")
                          or base.get("base_url") or "").strip()
    out["timeout"] = _num((ov.get("timeout") if ov.get("timeout") is not None else stored.get("timeout", base.get("timeout", 30))), 30.0, 2.0, 300.0)
    out["allow_keyless"] = bool(stored.get("allow_keyless", base.get("allow_keyless", False)))
    # Provider-specific generic options (power users editing ai.json / sources.yaml).
    opts: dict[str, Any] = {}
    if isinstance(base.get("options"), dict):
        opts.update(base["options"])
    if isinstance(stored.get("options"), dict):
        opts.update(stored["options"])
    if isinstance(ov.get("options"), dict):
        opts.update(ov["options"])
    out["options"] = opts
    if "enabled" in ov and isinstance(ov["enabled"], bool):
        out["enabled"] = ov["enabled"]
    elif isinstance(stored.get("enabled"), bool):
        out["enabled"] = stored["enabled"]
    else:
        out["enabled"] = bool(base.get("enabled", True))

    key = ""
    source = ""
    for src, label in ((ov, "request"), (stored, "file")):
        k = _clean_str(src.get("api_key"))
        if k:
            key, source = k, label
            break
    if not key:
        for name in GLOBAL_SEARCH_ENV + SEARCH_ENV_KEYS.get(out["provider"], ()):
            v = _clean_str(os.environ.get(name))
            if v:
                key, source = v, f"env:{name}"
                break
    if not key:
        k = _clean_str(base.get("api_key"))
        if k:
            key, source = k, "config"
    out["api_key"] = key
    out["api_key_source"] = source
    out["ready"] = bool(out["enabled"] and (key or out.get("allow_keyless")))
    return out


def _int_in(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(float(value))))
    except (TypeError, ValueError):
        return default


def _clean_queries(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        q = " ".join(str(item or "").split())[:160]
        if not q or q.lower() in seen:
            continue
        seen.add(q.lower())
        out.append(q)
        if len(out) >= 40:
            break
    return out


def resolve_discovery(base_cfg: dict | None = None) -> dict:
    """Resolve AI discovery tuning: sources.yaml < plugin overrides < data/ai.json.

    ``queries`` are the user's custom query templates (Settings UI / data/ai.json,
    or a per-plugin config override for tests). Empty means the collector's
    built-in rotating query bank is used.
    """
    src = config.load_sources().get("ai_discovery")
    merged: dict[str, Any] = dict(DEFAULT_DISCOVERY)
    if isinstance(src, dict):
        merged.update(src)
    if isinstance(base_cfg, dict):
        merged.update(base_cfg)
    stored_all = load_raw()
    stored = stored_all.get("discovery")
    if isinstance(stored, dict):
        merged.update(stored)
    out = dict(merged)
    out["auto_queries"] = bool(merged.get("auto_queries", True))
    out["infer_published_today"] = bool(merged.get("infer_published_today", True))
    stored_queries = _clean_queries((stored or {}).get("queries") if isinstance(stored, dict) else None)
    cfg_queries = _clean_queries((base_cfg or {}).get("queries") if isinstance(base_cfg, dict) else None)
    src_queries = _clean_queries((src or {}).get("queries") if isinstance(src, dict) else None)
    out["queries"] = stored_queries or cfg_queries or src_queries
    out["plan_size"] = _int_in(merged.get("plan_size"), 5, 0, 10)
    out["max_queries_per_run"] = _int_in(merged.get("max_queries_per_run"), 8, 1, 20)
    out["results_per_query"] = _int_in(merged.get("results_per_query"), 10, 1, 20)
    out["max_candidates"] = _int_in(merged.get("max_candidates"), 40, 1, 100)
    out["freshness_days"] = _int_in(merged.get("freshness_days"), 7, 1, 90)
    out["max_age_days"] = max(
        out["freshness_days"], _int_in(merged.get("max_age_days"), 30, 1, 365)
    )
    return out


def _hint(key: str) -> str:
    if not key:
        return ""
    return key[-4:] if len(key) >= 8 else "••••"


def redacted(overrides: dict | None = None) -> dict:
    """Public representation: never includes raw api keys."""
    ov = overrides or {}

    def _one(d: dict) -> dict:
        out = {k: v for k, v in d.items() if k != "api_key"}
        out["api_key_set"] = bool(d.get("api_key"))
        out["api_key_hint"] = _hint(d.get("api_key", ""))
        return out

    llm = _one(resolve_llm(ov.get("llm") if isinstance(ov, dict) else None))
    search = _one(resolve_search(ov.get("search") if isinstance(ov, dict) else None))
    return {
        "llm": llm,
        "search": search,
        "discovery": resolve_discovery(),
        "providers": {"llm": list(LLM_PROVIDERS), "search": _search_provider_names()},
        "ready": {"llm": bool(llm.get("ready")), "search": bool(search.get("ready"))},
    }


def _search_provider_names() -> list[str]:
    try:
        from . import ai_search

        return ai_search.provider_names()
    except Exception:
        return ["langsearch", "tavily", "brave", "serper", "exa", "generic"]


def _validate_search_provider(name: str) -> str:
    name = (name or "").strip().lower()
    if name not in _search_provider_names():
        raise ValueError(f"unknown search provider: {name!r}")
    return name


def save(payload: dict) -> dict:
    """Merge a settings update into data/ai.json. Returns the redacted result.

    api_key rules per section: a non-empty string replaces the stored key;
    an empty/missing value keeps the existing key; ``clear_key: true`` removes it.
    """
    if not isinstance(payload, dict):
        raise ValueError("settings payload must be an object")
    with _LOCK:
        raw = load_raw()
        llm_new = payload.get("llm")
        if isinstance(llm_new, dict):
            cur = dict(raw.get("llm") or {}) if isinstance(raw.get("llm"), dict) else {}
            prev_prov = str(cur.get("provider") or "").strip().lower()
            prov_changed = False
            if "provider" in llm_new:
                prov = str(llm_new.get("provider") or "").strip().lower()
                if prov and prov not in LLM_PROVIDERS:
                    raise ValueError(f"unknown LLM provider: {prov!r}")
                if prov:
                    prov_changed = bool(prev_prov and prev_prov != prov)
                    cur["provider"] = prov
            if "base_url" not in llm_new and prov_changed:
                # Switching provider retargets the default endpoint for the
                # new provider unless the caller supplies its own base_url.
                default_url = LLM_BASE_URLS.get(cur.get("provider", ""), "")
                if default_url:
                    cur["base_url"] = default_url
                else:
                    cur.pop("base_url", None)
            for k in ("base_url", "model"):
                if k in llm_new and isinstance(llm_new[k], str):
                    cur[k] = llm_new[k].strip()
            if "enabled" in llm_new:
                cur["enabled"] = bool(llm_new["enabled"])
            for k in ("timeout", "max_tokens", "temperature", "max_retries", "retry_base_seconds"):
                if k in llm_new and llm_new[k] is not None and llm_new[k] != "":
                    try:
                        cur[k] = float(llm_new[k]) if k in ("timeout", "temperature", "retry_base_seconds") else int(float(llm_new[k]))
                    except (TypeError, ValueError):
                        raise ValueError(f"invalid numeric value for {k}")
            if llm_new.get("clear_key") is True:
                cur.pop("api_key", None)
            else:
                key = _clean_str(llm_new.get("api_key"))
                if key:
                    cur["api_key"] = key
            raw["llm"] = cur
        search_new = payload.get("search")
        if isinstance(search_new, dict):
            cur = dict(raw.get("search") or {}) if isinstance(raw.get("search"), dict) else {}
            if "provider" in search_new and str(search_new.get("provider") or "").strip():
                cur["provider"] = _validate_search_provider(str(search_new["provider"]))
            if "base_url" in search_new and isinstance(search_new["base_url"], str):
                cur["base_url"] = search_new["base_url"].strip()
            if "enabled" in search_new:
                cur["enabled"] = bool(search_new["enabled"])
            if "timeout" in search_new and search_new["timeout"] not in (None, ""):
                try:
                    cur["timeout"] = float(search_new["timeout"])
                except (TypeError, ValueError):
                    raise ValueError("invalid numeric value for timeout")
            if isinstance(search_new.get("options"), dict):
                cur["options"] = dict(search_new["options"])
            if search_new.get("clear_key") is True:
                cur.pop("api_key", None)
            else:
                key = _clean_str(search_new.get("api_key"))
                if key:
                    cur["api_key"] = key
            raw["search"] = cur
        discovery_new = payload.get("discovery")
        if isinstance(discovery_new, dict):
            cur = dict(raw.get("discovery") or {}) if isinstance(raw.get("discovery"), dict) else {}
            # Validate numeric values before touching anything on disk.
            bounds = {
                "plan_size": (0, 10),
                "max_queries_per_run": (1, 20),
                "results_per_query": (1, 20),
                "max_candidates": (1, 100),
                "freshness_days": (1, 90),
                "max_age_days": (1, 365),
            }
            for k, (lo, hi) in bounds.items():
                if k in discovery_new and discovery_new[k] not in (None, ""):
                    try:
                        float(discovery_new[k])
                    except (TypeError, ValueError):
                        raise ValueError(f"invalid numeric value for {k}")
            if "queries" in discovery_new:
                cur["queries"] = _clean_queries(discovery_new.get("queries"))
            if "auto_queries" in discovery_new:
                cur["auto_queries"] = bool(discovery_new["auto_queries"])
            if "infer_published_today" in discovery_new:
                cur["infer_published_today"] = bool(discovery_new["infer_published_today"])
            for k, (lo, hi) in bounds.items():
                if k in discovery_new and discovery_new[k] not in (None, ""):
                    try:
                        cur[k] = max(lo, min(hi, int(float(discovery_new[k]))))
                    except (TypeError, ValueError):
                        raise ValueError(f"invalid numeric value for {k}")
            raw["discovery"] = cur
        path = _path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except OSError as exc:
            raise ValueError(f"could not save settings to {path.name}: {exc}") from exc
    return redacted()


def clear() -> dict:
    """Delete data/ai.json (falls back to env / config defaults)."""
    with _LOCK:
        try:
            _path().unlink()
        except OSError:
            pass
    return redacted()
