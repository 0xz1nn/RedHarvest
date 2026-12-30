"""Text helpers shared by filters, collectors and summarisation."""
from __future__ import annotations

import html as html_lib
import re
from functools import lru_cache
from typing import Iterable

from bs4 import BeautifulSoup

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WS = re.compile(r"\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'\(\[])")


def normalize(text: str) -> str:
    """Lowercase, strip punctuation/underscores/hyphens, collapse whitespace.
    Used for keyword matching so 'use-after-free' == 'use after free'."""
    if not text:
        return ""
    return _NON_ALNUM.sub(" ", text.lower()).strip()


@lru_cache(maxsize=4096)
def _term_pattern(norm_term: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(norm_term) + r"(?![a-z0-9])")


def term_in(hay_norm: str, term: str) -> bool:
    nt = normalize(term)
    if not nt or not hay_norm:
        return False
    return _term_pattern(nt).search(hay_norm) is not None


def find_terms(hay_norm: str, terms: Iterable[str]) -> list[str]:
    """Return canonical terms present in the normalized haystack (order kept)."""
    hits = []
    for term in terms:
        if term_in(hay_norm, term):
            hits.append(term)
    return hits


def strip_html(text: str) -> str:
    if not text:
        return ""
    if "<" in text and ">" in text:
        try:
            soup = BeautifulSoup(text, "html.parser")
            for tag in soup(["script", "style", "noscript"]):
                tag.decompose()
            text = soup.get_text(" ", strip=True)
        except Exception:
            text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return _WS.sub(" ", text).strip()


def extract_links(content: str) -> list[str]:
    """Extract http(s) links from HTML or plain text, unique and ordered."""
    if not content:
        return []
    links: list[str] = []
    seen: set[str] = set()
    candidates: list[str] = []
    if "<a" in content.lower() or "<" in content:
        try:
            soup = BeautifulSoup(content, "html.parser")
            candidates.extend(a.get("href", "") for a in soup.find_all("a", href=True))
        except Exception:
            pass
    candidates.extend(re.findall(r"https?://[^\s<>\"'\)\]]+", content))
    for raw in candidates:
        url = html_lib.unescape(raw.strip())
        url = url.rstrip(".,;:!?)\"'")
        if not url.startswith(("http://", "https://")):
            continue
        if url in seen:
            continue
        seen.add(url)
        links.append(url)
    return links


def summarize(text: str, max_sentences: int = 2, max_chars: int = 300) -> str:
    """Rule-based 1-2 sentence summary: first sentences of cleaned text."""
    clean = strip_html(text or "")
    if not clean:
        return ""
    parts = _SENTENCE_SPLIT.split(clean)
    picked: list[str] = []
    length = 0
    for sentence in parts[:max_sentences]:
        sentence = sentence.strip()
        if not sentence:
            continue
        if length + len(sentence) > max_chars and picked:
            break
        picked.append(sentence)
        length += len(sentence) + 1
    out = " ".join(picked).strip()
    if len(out) > max_chars:
        cut = out[: max_chars - 1].rsplit(" ", 1)[0].rstrip(",;:.- ")
        out = cut + "…"
    return out


def read_time_minutes(text: str, wpm: int = 200) -> int:
    words = len(re.findall(r"\S+", strip_html(text or "")))
    if words == 0:
        return 1
    return max(1, round(words / wpm))


# --- language heuristics (non-English detection, no external deps) ----------
_NON_LATIN_RANGES = (
    (0x0400, 0x04FF),   # Cyrillic
    (0x0370, 0x03FF),   # Greek
    (0x0590, 0x05FF),   # Hebrew
    (0x0600, 0x06FF),   # Arabic
    (0x0900, 0x097F),   # Devanagari
    (0x0E00, 0x0E7F),   # Thai
    (0x3040, 0x30FF),   # Kana
    (0x4E00, 0x9FFF),   # CJK
    (0xAC00, 0xD7AF),   # Hangul
)
_LATIN_WORD = re.compile(r"[a-zA-ZÀ-ÿ]+")


def _is_non_latin(ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in _NON_LATIN_RANGES)


def detect_non_english(text: str, cfg: dict | None = None) -> tuple[bool, str]:
    """Heuristic language check. Returns (is_non_english, reason)."""
    cfg = cfg or {}
    if not text:
        return False, ""
    sample = text[:4000]
    compact = [c for c in sample if not c.isspace()]
    if not compact:
        return False, ""
    non_latin = sum(1 for c in compact if _is_non_latin(c))
    min_chars = int(cfg.get("non_latin_min_chars", 8))
    ratio_limit = float(cfg.get("non_latin_ratio", 0.15))
    if non_latin >= min_chars and (non_latin / len(compact)) >= ratio_limit:
        return True, f"non_latin_script:{non_latin}/{len(compact)}"

    words = _LATIN_WORD.findall(sample.lower())
    if len(words) < 12:
        return False, ""
    stopwords = cfg.get("stopwords", {}) or {}
    min_hits = int(cfg.get("stopword_min_hits", 2))
    min_ratio = float(cfg.get("stopword_ratio", 0.06))
    best_lang, best_hits = "", 0
    english_hits = 0
    english = {"the", "and", "of", "to", "in", "is", "for", "with", "that", "on", "by", "this", "from", "are", "as", "be", "an", "it", "or", "we"}
    english_hits = sum(1 for w in words if w in english)
    for lang, stops in stopwords.items():
        stop_set = set(stops)
        hits = sum(1 for w in words if w in stop_set)
        if hits > best_hits:
            best_lang, best_hits = lang, hits
    if best_hits >= min_hits and (best_hits / len(words)) >= min_ratio and best_hits > english_hits:
        return True, f"stopwords:{best_lang}:{best_hits}/{len(words)}"
    return False, ""
