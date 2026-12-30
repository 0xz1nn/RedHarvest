"""User-managed topic keywords stored in ``data/topics.json``.

Shape: ``{"topics": {"<topic>": ["keyword", ...]}}``.

Custom keywords never modify ``config/filters.yaml``. ``apply_to_filters()``
merges them at scan time into ``keyword_matrix.categories`` (so items matching
them pass the inclusion gate and score) and into ``topic_tagger`` rules (so a
matching item receives the chosen topic tag).
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from typing import Any

from core import config

FILE = "topics.json"
MAX_KEYWORDS_PER_TOPIC = 80
MAX_KEYWORD_LEN = 80


def _path():
    return config.DATA_DIR / FILE


def _topic_vocab() -> list[str]:
    return [str(t) for t in (config.load_vocab().get("topic_vocab") or [])]


def _validate_topic(topic: Any) -> str:
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("topic is required")
    name = topic.strip().lower()
    allowed = _topic_vocab()
    if allowed and name not in allowed:
        raise ValueError(f"unknown topic: {name!r}")
    return name


def clean_keyword(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    kw = " ".join(value.split())
    return kw[:MAX_KEYWORD_LEN].strip()


def _read_raw() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load() -> dict[str, list[str]]:
    """Return validated custom keywords per topic."""
    raw = _read_raw().get("topics")
    if not isinstance(raw, dict):
        return {}
    allowed = set(_topic_vocab())
    out: dict[str, list[str]] = {}
    for topic, keywords in raw.items():
        if not isinstance(topic, str) or not isinstance(keywords, list):
            continue
        name = topic.strip().lower()
        if allowed and name not in allowed:
            continue
        seen: set[str] = set()
        clean: list[str] = []
        for item in keywords:
            kw = clean_keyword(item)
            if not kw or kw.lower() in seen:
                continue
            seen.add(kw.lower())
            clean.append(kw)
            if len(clean) >= MAX_KEYWORDS_PER_TOPIC:
                break
        if clean:
            out[name] = clean
    return out


def _write(topics: dict[str, list[str]]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "topics": {k: v for k, v in topics.items() if v},
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def add_keyword(topic: str, keyword: str) -> dict[str, list[str]]:
    """Add one keyword to a topic (deduped case-insensitively). Returns all topics."""
    name = _validate_topic(topic)
    kw = clean_keyword(keyword)
    if not kw:
        raise ValueError("keyword is required")
    cur = load()
    existing = cur.get(name, [])
    if any(x.lower() == kw.lower() for x in existing):
        return cur
    if len(existing) >= MAX_KEYWORDS_PER_TOPIC:
        raise ValueError(f"too many keywords for topic {name!r} (max {MAX_KEYWORDS_PER_TOPIC})")
    existing.append(kw)
    cur[name] = existing
    _write(cur)
    return cur


def remove_keyword(topic: str, keyword: str) -> dict[str, list[str]]:
    """Remove one keyword from a topic. Returns all topics."""
    name = _validate_topic(topic)
    kw = clean_keyword(keyword)
    cur = load()
    prev = cur.get(name, [])
    nxt = [x for x in prev if x.lower() != kw.lower()]
    if len(nxt) == len(prev):
        return cur
    if nxt:
        cur[name] = nxt
    else:
        cur.pop(name, None)
    _write(cur)
    return cur


def clear() -> dict:
    try:
        _path().unlink()
    except OSError:
        pass
    return {"topics": {}}


def apply_to_filters(filters_cfg: dict, topics: dict[str, list[str]] | None = None) -> dict:
    """Return a copy of a filters config with custom topic keywords merged in.

    Each topic gets its own ``user_<topic>`` category (so matching items pass
    the keyword_matrix inclusion gate) plus a topic_tagger tag rule (so they
    receive the topic even if the term duplicates a built-in category term,
    which keyword_matrix dedupes globally).
    """
    custom = load() if topics is None else topics
    if not custom or not isinstance(filters_cfg, dict):
        return filters_cfg
    out = copy.deepcopy(filters_cfg)

    km = out.get("keyword_matrix")
    if not isinstance(km, dict):
        km = {}
        out["keyword_matrix"] = km
    cats = km.get("categories")
    if not isinstance(cats, dict):
        cats = {}
        km["categories"] = cats

    tt = out.get("topic_tagger")
    if not isinstance(tt, dict):
        tt = {}
        out["topic_tagger"] = tt
    cat_topics = tt.get("category_topics")
    if not isinstance(cat_topics, dict):
        cat_topics = {}
        tt["category_topics"] = cat_topics
    rules = tt.get("tag_rules")
    if not isinstance(rules, list):
        rules = []
        tt["tag_rules"] = rules

    for topic, keywords in custom.items():
        words = [clean_keyword(k) for k in (keywords or [])]
        words = [w for w in words if w]
        if not words:
            continue
        cat = f"user_{topic}"
        cats[cat] = {"keywords": [{"term": w, "weight": "normal"} for w in words]}
        cat_topics[cat] = [topic]
        rule = next(
            (r for r in rules if isinstance(r, dict) and r.get("tag") == topic),
            None,
        )
        if rule is None:
            rules.append({"tag": topic, "terms": list(words)})
        else:
            terms = rule.get("terms")
            if not isinstance(terms, list):
                terms = []
                rule["terms"] = terms
            existing = {str(t).lower() for t in terms}
            for w in words:
                if w.lower() not in existing:
                    terms.append(w)
                    existing.add(w.lower())
    return out
