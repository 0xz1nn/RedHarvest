"""Rule-based enrichment applied before storage (no LLM)."""
from __future__ import annotations

from .models import Item
from .textutil import strip_html, summarize


def enrich_item(item: Item) -> None:
    """Generate the 1-2 sentence auto-summary and tidy the description.

    When AI triage supplied a summary for a kept item, that summary becomes the
    lead; otherwise the rule-based summary is used."""
    desc = strip_html(item.description or "").strip()
    if desc:
        item.description = desc[:900]
    ai = item.extra.get("ai") if isinstance(item.extra, dict) else None
    if isinstance(ai, dict) and ai.get("keep") and ai.get("summary"):
        ai_summary = strip_html(str(ai["summary"])).strip()[:300]
        if ai_summary:
            item.summary = ai_summary
            return
    title = item.title.strip()
    summary = summarize(desc, max_sentences=2, max_chars=300) if desc else ""
    if not summary:
        if item.source == "GITHUB":
            lang = item.language or "source"
            stars = item.stars if item.stars is not None else 0
            summary = f"{title} is a {lang} repository with {stars} stars, last updated {item.last_updated or item.published}."
        elif item.source == "X":
            summary = title[:280]
        elif item.source == "CVE":
            summary = f"{title} — vulnerability advisory published {item.published}."
        else:
            summary = f"{title} ({item.domain or item.source}, {item.published})."
    item.summary = summary
