# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec — builds a single-file dist/RedHarvest.exe (Windows) or
# dist/RedHarvest (Linux/macOS).
# Build:  .\build.ps1      (or: python -m PyInstaller redharvest.spec --noconfirm --clean)
from pathlib import Path
import sys

ROOT = Path(SPECPATH).resolve()


def _icon_path():
    """Return a platform-appropriate icon path, or None when unavailable."""
    if sys.platform == "win32":
        return str(ROOT / "assets" / "redharvest.ico")
    if sys.platform == "darwin":
        icns = ROOT / "assets" / "redharvest.icns"
        return str(icns) if icns.exists() else None
    return None


def _data_files():
    """Bundle web/, config/ and plugins/ as data (the frozen launcher copies
    config/ + plugins/ next to the exe on first run so they stay editable)."""
    out = []
    for folder in ("web", "config", "plugins"):
        base = ROOT / folder
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            if "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
                continue
            out.append((str(p), str(Path(folder) / p.relative_to(base).parent)))
    return out


hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "anyio._backends._asyncio",
    "h11",
    # Modules imported only from plugin files (plugins are loaded from data
    # files at runtime, so PyInstaller's static analysis misses them). This
    # includes stdlib modules like xml.etree.ElementTree that are not pulled in
    # by the app itself and would otherwise fail plugin loading when frozen
    # (for example web_index on Linux).
    "feedparser",
    "sgmllib3k",
    "bs4",
    "soupsieve",
    "dateutil",
    "dateutil.parser",
    "xml.etree.ElementTree",
]

a = Analysis(
    [str(ROOT / "redharvest.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=_data_files(),
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "pip", "setuptools", "wheel", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe_kwargs = dict(
    name="RedHarvest",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    # Windowed on Windows; keep console I/O on Linux/macOS for CLI flags
    # (--version, --collect, --no-browser) and smoke-test diagnostics.
    console=(sys.platform != "win32"),
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
_icon = _icon_path()
if _icon:
    exe_kwargs["icon"] = _icon

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    **exe_kwargs,
)
