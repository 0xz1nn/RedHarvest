"""Advaita theme — Vedanta register. Saffron/gold accent, humanist type, bindu motif."""
from __future__ import annotations

from core.registry import ThemePlugin


class AdvaitaTheme(ThemePlugin):
    name = "advaita"

    def css_vars(self) -> dict:
        return {
            "--bg": "#0b0b0d",
            "--panel": "#121216",
            "--border": "#1e1e24",
            "--text": "#e8e4dc",
            "--text-muted": "#8a8578",
            "--accent": "#d4a24c",
            "--accent-soft": "#8a6a2f",
            "--accent-glow": "rgba(212,162,76,0.15)",
            "--hit": "#e05a3a",
            "--dim": "#4a4740",
            "--hit-glow": "rgba(224,90,58,0.12)",
            "--ok": "#c9a95e",
            "--warn": "#d4a24c",
            "--down": "#e05a3a",
            "--font-display": "'Cormorant Garamond', 'Palatino Linotype', 'Book Antiqua', Palatino, Georgia, serif",
            "--font-ui": "'Candara', 'Optima', 'Segoe UI', 'Gill Sans', system-ui, sans-serif",
            "--font-mono": "'JetBrains Mono', 'Cascadia Mono', 'SFMono-Regular', Consolas, monospace",
            "--radius": "0px",
            "--motion": "230ms",
            "--motion-slow": "420ms",
            "--label-transform": "uppercase",
            "--label-spacing": "0.16em",
            "--badge-transform": "uppercase",
            "--row-hover": "rgba(212,162,76,0.045)",
            "--panel-2": "#0f0f12",
            "--shadow": "none",
            "--motif-opacity": "0.045",
            "--title-weight": "500",
            "--row-title-font": "var(--font-display)",
        }

    def templates(self) -> dict:
        return {"motif": "bindu", "name": "Advaita", "register": "vedanta"}
