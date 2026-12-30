#!/usr/bin/env python3
"""Generate Neti's mode artwork and app icons from the two source images.

Sources (in assets/):
  hacker-source.png   red ritual candles  -> hacker mode icon + backdrop + default app icon
  vedanta-source.jpg  warm diya/candle    -> vedanta mode icon only

Writes:
  assets/neti.png / neti.ico          default app icon (hacker candles; embedded in Neti.exe)
  assets/neti-vedanta.png / .ico      vedanta icon pair
  web/icon-{hacker,vedanta}-64.png    in-app brand mark per register
  web/icon-{hacker,vedanta}-192.png, -512.png
  web/favicon-{hacker,vedanta}.ico    per-register browser favicon
  web/favicon-{hacker,vedanta}-32.png
  web/apple-touch-icon-{hacker,vedanta}.png
  web/hacker-bg.png                   backdrop image for hacker/rudra mode
  web/favicon.ico / favicon-32.png / apple-touch-icon.png / icon-64.png / icon-192.png / icon-512.png
                                      aliases of the default (hacker) set

Requires Pillow (build-time only). Run from the project root:
    python scripts/make_icons.py
"""
from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
WEB = ROOT / "web"

# (source file, crop box as fractions left/top/right/bottom)
SOURCES = {
    "hacker": ("hacker-source.png", (0.2000, 0.0300, 0.8000, 0.9309)),
    "vedanta": ("vedanta-source.jpg", (0.3229, 0.3611, 0.6771, 0.8333)),
}
RADIUS_FRACTION = 0.22
MASTER = 1024


def rounded_master(source_name: str, crop: tuple[float, float, float, float]) -> Image.Image:
    im = Image.open(ASSETS / source_name).convert("RGB")
    w, h = im.size
    box = (round(crop[0] * w), round(crop[1] * h), round(crop[2] * w), round(crop[3] * h))
    square = im.crop(box).resize((MASTER, MASTER), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (MASTER, MASTER), 0)
    radius = round(MASTER * RADIUS_FRACTION)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, MASTER - 1, MASTER - 1), radius=radius, fill=255)
    square.putalpha(mask)
    return square


def sized(master: Image.Image, size: int) -> Image.Image:
    return master.resize((size, size), Image.LANCZOS)


def write_set(master: Image.Image, mode: str) -> list[Path]:
    written: list[Path] = []
    for size in (64, 192, 512):
        p = WEB / f"icon-{mode}-{size}.png"
        sized(master, size).save(p, "PNG", optimize=True)
        written.append(p)
    p = WEB / f"favicon-{mode}-32.png"
    sized(master, 32).save(p, "PNG", optimize=True)
    written.append(p)
    p = WEB / f"apple-touch-icon-{mode}.png"
    sized(master, 180).save(p, "PNG", optimize=True)
    written.append(p)
    p = WEB / f"favicon-{mode}.ico"
    sized(master, 48).save(p, format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    written.append(p)
    return written


def main() -> int:
    for source_name, _ in SOURCES.values():
        if not (ASSETS / source_name).exists():
            raise SystemExit(f"missing source image: {ASSETS / source_name}")

    masters = {mode: rounded_master(src, crop) for mode, (src, crop) in SOURCES.items()}
    written: list[Path] = []

    # Default app icon = hacker (red candles), matching the default register.
    hacker = masters["hacker"]
    p = ASSETS / "neti.png"
    sized(hacker, 512).save(p, "PNG", optimize=True)
    written.append(p)
    p = ASSETS / "neti.ico"
    hacker.save(p, format="ICO", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    written.append(p)

    # Vedanta icon pair (used in vedanta mode; kept alongside for reference).
    vedanta = masters["vedanta"]
    p = ASSETS / "neti-vedanta.png"
    sized(vedanta, 512).save(p, "PNG", optimize=True)
    written.append(p)
    p = ASSETS / "neti-vedanta.ico"
    vedanta.save(p, format="ICO", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    written.append(p)

    for mode in ("hacker", "vedanta"):
        written.extend(write_set(masters[mode], mode))

    # Default aliases (hacker).
    for alias, target in (
        ("favicon.ico", "favicon-hacker.ico"),
        ("favicon-32.png", "favicon-hacker-32.png"),
        ("apple-touch-icon.png", "apple-touch-icon-hacker.png"),
        ("icon-64.png", "icon-hacker-64.png"),
        ("icon-192.png", "icon-hacker-192.png"),
        ("icon-512.png", "icon-hacker-512.png"),
    ):
        shutil.copyfile(WEB / target, WEB / alias)
        written.append(WEB / alias)

    # Full uncropped hacker image as the hacker-mode backdrop.
    shutil.copyfile(ASSETS / "hacker-source.png", WEB / "hacker-bg.png")
    written.append(WEB / "hacker-bg.png")

    print("icons written:")
    seen = set()
    for p in written:
        rel = p.relative_to(ROOT)
        if rel in seen:
            continue
        seen.add(rel)
        print(f"  {rel}  ({p.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
