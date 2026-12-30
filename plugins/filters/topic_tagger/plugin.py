"""topic_tagger — controlled-vocabulary topic assignment."""
from __future__ import annotations

from core.config import load_vocab
from core.models import Item
from core.registry import FilterPlugin
from core.textutil import normalize, term_in


def _haystack(item: Item) -> str:
    parts = [item.title, item.description]
    for key in ("topics", "feed_tags"):
        val = item.extra.get(key) if item.extra else None
        if isinstance(val, list):
            parts.append(" ".join(str(v) for v in val))
        elif isinstance(val, str):
            parts.append(val)
    return normalize(" ".join(p for p in parts if p))


class TopicTaggerFilter(FilterPlugin):
    name = "topic_tagger"

    def apply(self, items: list[Item], config: dict) -> list[Item]:
        vocab_yaml = load_vocab()
        allowed = set(vocab_yaml.get("topic_vocab") or [])
        category_topics = config.get("category_topics") or {}
        tag_rules = config.get("tag_rules") or []
        fallback = config.get("fallback_topic", "redteam")

        for it in items:
            hay = _haystack(it)
            tags: list[str] = []

            # 1) base topics from keyword categories detected in keyword_matrix
            cats = it.extra.get("keyword_categories") or []
            for cat in cats:
                for topic in category_topics.get(cat, []) or []:
                    if topic not in tags:
                        tags.append(topic)

            # 2) fine-grained rules
            for rule in tag_rules:
                tag = rule.get("tag")
                if not tag or tag in tags:
                    continue
                for term in rule.get("terms") or []:
                    if term_in(hay, term):
                        tags.append(tag)
                        break

            # 3) enforce controlled vocabulary
            tags = [t for t in dict.fromkeys(tags) if t in allowed]

            # 3b) merge AI triage tags (already validated against topic_vocab)
            ai = it.extra.get("ai") if isinstance(it.extra, dict) else None
            if isinstance(ai, dict) and ai.get("keep") is True:
                for t in (ai.get("tags") or []):
                    if t in allowed and t not in tags:
                        tags.append(t)

            # 4) fallback: derive from categories, then configured fallback
            if not tags:
                for cat in cats:
                    for topic in category_topics.get(cat, []) or []:
                        if topic in allowed and topic not in tags:
                            tags.append(topic)
            if not tags and fallback in allowed:
                tags = [fallback]
            it.topic_tags = tags
        return items
