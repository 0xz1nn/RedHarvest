"""noise_excluder — hard exclusion rules (spec section 7)."""
from __future__ import annotations

from datetime import date, datetime, timezone

from core.models import Item
from core.registry import FilterPlugin
from core.textutil import detect_non_english, find_terms, normalize, term_in


class NoiseExcluderFilter(FilterPlugin):
    name = "noise_excluder"

    def apply(self, items: list[Item], config: dict) -> list[Item]:
        zero = "0"
        low_signal_terms = list(config.get("low_signal_terms") or [])
        off_topic_terms = list(config.get("off_topic_terms") or [])
        allow_phrases = list(config.get("allow_phrases") or [])
        awesome_cfg = config.get("awesome_list") or {}
        awesome_term = awesome_cfg.get("title_term", "awesome")
        list_markers = list(awesome_cfg.get("list_markers") or [])
        repo_min_stars = int(config.get("repo_min_stars", 10))
        repo_stale_days = int(config.get("repo_stale_days", 30))
        ctf_terms = list(config.get("ctf_terms") or [])
        ctf_novel_terms = list(config.get("ctf_novel_terms") or [])
        marketing_terms = list(config.get("marketing_terms") or [])
        strong_marketing_terms = list(config.get("strong_marketing_terms") or [])
        technical_markers = list(config.get("technical_markers") or [])
        non_english_cfg = config.get("non_english") or {}
        today = datetime.now(timezone.utc).date()

        kept: list[Item] = []
        for it in items:
            reason = self._check(
                it, zero, low_signal_terms, off_topic_terms, allow_phrases, awesome_term, list_markers,
                repo_min_stars, repo_stale_days, ctf_terms, ctf_novel_terms,
                marketing_terms, strong_marketing_terms, technical_markers,
                non_english_cfg, today,
            )
            if reason:
                it.mark_excluded(reason, self.name)
                continue
            kept.append(it)
        return kept

    @staticmethod
    def _check(it: Item, zero, low_signal_terms, off_topic_terms, allow_phrases, awesome_term, list_markers,
               repo_min_stars, repo_stale_days, ctf_terms, ctf_novel_terms,
               marketing_terms, strong_marketing_terms, technical_markers,
               non_english_cfg, today) -> str:
        # Rule 0: no publish date and no last-updated -> exclude
        if not it.published:
            return "missing_date"

        raw_title = it.title or ""
        raw_desc = it.description or ""
        title_norm = normalize(raw_title)
        hay = normalize(" ".join([raw_title, raw_desc]))
        for phrase in allow_phrases:
            np = normalize(phrase)
            if np:
                hay = hay.replace(np, " ")
                title_norm = title_norm.replace(np, " ")

        # Rule 1: low-signal beginner/tutorial terms anywhere in title/description
        low_hits = find_terms(hay, low_signal_terms)
        if low_hits:
            return f"low_signal_term:{low_hits[0]}"

        # Rule 1b: defensive / out-of-scope content (SOC labs, detections, LLM prompts)
        off_hits = find_terms(hay, off_topic_terms)
        if off_hits:
            return f"off_topic:{off_hits[0]}"

        # Rule 1c: GitHub profile repos (owner/owner) and GitHub Pages sites
        # (user.github.io) are personal/company pages, not tooling.
        if it.source == "GITHUB":
            full = str((it.extra or {}).get("repo_full_name") or it.title or "")
            parts = full.split("/")
            if len(parts) >= 2:
                owner, name = parts[0].strip().lower(), parts[1].strip().lower()
                if owner and owner == name:
                    return "profile_repo"
                if name.endswith(".github.io"):
                    return "github_pages_site"

        # Rule 2: pure awesome-list (title contains 'awesome' and no original content)
        title_has_awesome = term_in(title_norm, awesome_term)
        markers = find_terms(hay, list_markers)
        if it.source == "GITHUB":
            # repo name/description marks it as a curated list
            if title_has_awesome or markers:
                return "awesome_list"
        else:
            if title_has_awesome and (markers or "awesome list" in hay):
                return "awesome_list"

        # Rule 3: GitHub repo with stars < N AND pushed older than D days
        if it.source == "GITHUB" and it.stars is not None and it.stars < repo_min_stars:
            stamp = it.last_updated or it.published
            try:
                pushed = date.fromisoformat(stamp[:10])
                if (today - pushed).days > repo_stale_days:
                    return "stale_low_star_repo"
            except Exception:
                pass

        # Rule 4: pure CTF writeup unless it demonstrates a novel technique
        ctf_hits = find_terms(hay, ctf_terms)
        if ctf_hits and not find_terms(hay, ctf_novel_terms):
            return "ctf_writeup"

        # Rule 5: vendor marketing (no PoC, no technical detail, no code link)
        strong_hits = find_terms(hay, strong_marketing_terms) if strong_marketing_terms else []
        if strong_hits and not it.has_code_link:
            return "vendor_marketing"
        marketing_hits = find_terms(hay, marketing_terms)
        if marketing_hits and not it.has_code_link and not find_terms(hay, technical_markers):
            return "vendor_marketing"

        # Rule 6: non-English content unless it carries a code PoC link
        if not it.has_code_link:
            non_english, detail = detect_non_english(f"{raw_title}. {raw_desc}", non_english_cfg)
            if non_english:
                return f"non_english:{detail}"

        return ""
