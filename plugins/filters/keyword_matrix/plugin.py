"""keyword_matrix — inclusion gate + matched keywords + rule-based priority score."""
from __future__ import annotations

from datetime import date, datetime, timezone

from core.models import Item
from core.registry import FilterPlugin
from core.textutil import find_terms, normalize, term_in


def _tags_text(item: Item) -> str:
    parts = [item.title, item.description]
    for key in ("topics", "feed_tags"):
        val = item.extra.get(key) if item.extra else None
        if isinstance(val, list):
            parts.append(" ".join(str(v) for v in val))
        elif isinstance(val, str):
            parts.append(val)
    return " ".join(p for p in parts if p)


class KeywordMatrixFilter(FilterPlugin):
    name = "keyword_matrix"

    def apply(self, items: list[Item], config: dict) -> list[Item]:
        categories = config.get("categories", {}) or {}
        scoring = config.get("scoring", {}) or {}
        weights = {
            "high": int(scoring.get("high_weight", 2)),
            "normal": int(scoring.get("normal_weight", 1)),
            "low": int(scoring.get("low_weight", -2)),
        }
        keyword_cap = int(scoring.get("keyword_cap", 10))
        low_terms = list(scoring.get("low_weight_terms") or [])
        fresh_hours = int(scoring.get("fresh_hours", 48))
        threshold_days = max(1, round(fresh_hours / 24))  # date granularity: today/yesterday = within 48h
        stars_over_50 = int(scoring.get("stars_over_50", 2))
        stars_over_200 = int(scoring.get("stars_over_200", 4))
        fresh_bonus = int(scoring.get("fresh_48h", 2))
        code_bonus = int(scoring.get("code_link", 1))

        # flatten matrix: (canonical term, weight symbol, numeric weight, category)
        matrix: list[tuple[str, str, int, str]] = []
        seen_terms: set[str] = set()
        for cat, cat_cfg in categories.items():
            for kw in (cat_cfg or {}).get("keywords", []):
                if isinstance(kw, str):
                    term, symbol = kw, "normal"
                else:
                    term = str(kw.get("term") or "").strip()
                    symbol = str(kw.get("weight") or "normal").lower()
                if not term:
                    continue
                key = normalize(term)
                if key in seen_terms:
                    continue
                seen_terms.add(key)
                matrix.append((term, symbol, weights.get(symbol, 1), cat))

        today = datetime.now(timezone.utc).date()
        kept: list[Item] = []

        for it in items:
            hay = normalize(_tags_text(it))
            matched: list[tuple[int, int, str, str]] = []  # (weight, -order, term, cat)
            cats: list[str] = []
            for idx, (term, symbol, weight, cat) in enumerate(matrix):
                if weight > 0 and term_in(hay, term):
                    matched.append((weight, idx, term, cat))
                    if cat not in cats:
                        cats.append(cat)

            if not matched:
                # AI triage may pass an item without a rule keyword match
                # (e.g. newly discovered by ai_search). Score from relevance.
                ai = it.extra.get("ai") if isinstance(it.extra, dict) else None
                if isinstance(ai, dict) and ai.get("keep") is True:
                    try:
                        relevance = max(0.0, min(10.0, float(ai.get("relevance") or 0)))
                    except (TypeError, ValueError):
                        relevance = 0.0
                    ai_points = round(max(1.0, relevance / 2.0), 2)
                    stars_bonus = 0
                    if it.stars is not None:
                        if it.stars > 200:
                            stars_bonus = stars_over_200
                        elif it.stars > 50:
                            stars_bonus = stars_over_50
                    fresh = 0
                    if it.published:
                        try:
                            pub = date.fromisoformat(it.published[:10])
                            diff = (today - pub).days
                            if 0 <= diff < threshold_days:
                                fresh = fresh_bonus
                        except ValueError:
                            fresh = 0
                    code = code_bonus if it.has_code_link else 0
                    it.matched_keywords = []
                    it.extra["keyword_categories"] = []
                    it.priority_score = round(float(ai_points + stars_bonus + fresh + code), 2)
                    it.score_breakdown = {
                        "ai_relevance": ai_points,
                        "relevance": relevance,
                        "stars": stars_bonus,
                        "fresh_48h": fresh,
                        "code_link": code,
                        "total": it.priority_score,
                        "matched_by": "ai_triage",
                    }
                    it.excluded = False
                    it.exclusion_reason = ""
                    kept.append(it)
                    continue
                it.mark_excluded("no_offensive_keyword", self.name)
                continue

            # canonical keyword order: high-weight first, then matrix order
            matched_sorted = sorted(matched, key=lambda m: (-m[0], m[1]))
            it.matched_keywords = list(dict.fromkeys(m[2] for m in matched_sorted))
            it.extra["keyword_categories"] = cats

            raw_kw_score = sum(m[0] for m in matched_sorted)
            capped = min(raw_kw_score, keyword_cap)

            low_hits = find_terms(hay, low_terms)
            low_penalty = weights["low"] * len(low_hits)

            kw_score = capped + low_penalty

            stars_bonus = 0
            if it.stars is not None:
                if it.stars > 200:
                    stars_bonus = stars_over_200
                elif it.stars > 50:
                    stars_bonus = stars_over_50

            fresh = 0
            if it.published:
                try:
                    pub = date.fromisoformat(it.published[:10])
                    diff = (today - pub).days
                    if 0 <= diff < threshold_days:
                        fresh = fresh_bonus
                except ValueError:
                    fresh = 0

            code = code_bonus if it.has_code_link else 0

            it.priority_score = round(float(kw_score + stars_bonus + fresh + code), 2)
            it.score_breakdown = {
                "keywords": kw_score,
                "keywords_raw": raw_kw_score,
                "keyword_cap": keyword_cap,
                "low_weight_hits": low_hits,
                "low_weight_penalty": low_penalty,
                "stars": stars_bonus,
                "fresh_48h": fresh,
                "code_link": code,
                "total": it.priority_score,
            }
            it.excluded = False
            it.exclusion_reason = ""
            kept.append(it)

        return kept
