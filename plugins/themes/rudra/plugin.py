"""Rudra theme — Hacker register. Terminal monospace, red accent, scanline motif."""
from __future__ import annotations

from core.registry import ThemePlugin


class RudraTheme(ThemePlugin):
    name = "rudra"

    def css_vars(self) -> dict:
        return {
            "--bg": "#0a0a0a",
            "--panel": "#111111",
            "--border": "#1f1f1f",
            "--text": "#e5e5e5",
            "--text-muted": "#888888",
            "--accent": "#ff2d2d",
            "--accent-soft": "#7a1717",
            "--accent-glow": "rgba(255,45,45,0.2)",
            "--hit": "#ff2d2d",
            "--dim": "#3a3a3a",
            "--hit-glow": "rgba(255,45,45,0.14)",
            "--ok": "#ff2d2d",
            "--warn": "#ff2d2d",
            "--down": "#ff2d2d",
            "--font-display": "'JetBrains Mono', 'Fira Code', ui-monospace, 'Cascadia Mono', Consolas, monospace",
            "--font-ui": "'JetBrains Mono', 'Fira Code', ui-monospace, 'Cascadia Mono', Consolas, monospace",
            "--font-mono": "'JetBrains Mono', 'Fira Code', ui-monospace, 'Cascadia Mono', Consolas, monospace",
            "--radius": "0px",
            "--motion": "140ms",
            "--motion-slow": "240ms",
            "--label-transform": "uppercase",
            "--label-spacing": "0.08em",
            "--badge-transform": "uppercase",
            "--row-hover": "rgba(255,45,45,0.05)",
            "--panel-2": "#0d0d0d",
            "--shadow": "none",
            "--motif-opacity": "0.05",
            "--title-weight": "700",
            "--row-title-font": "var(--font-mono)",
        }

    def templates(self) -> dict:
        return {"motif": "scanlines", "name": "Rudra", "register": "hacker"}
