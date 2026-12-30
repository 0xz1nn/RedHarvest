"""Directory-based plugin registry.

Layout: plugins/<type>/<name>/{manifest.yaml, plugin.py}
A plugin is discovered, imported, instantiated and registered on startup.
Drop a directory in, restart, it works. No entry points, no dynamic reload.
"""
from __future__ import annotations

import importlib.util
import inspect
import sys
import traceback
from pathlib import Path
from typing import Any

from .config import PLUGINS_DIR, ROOT, load_manifest

PLUGIN_ROOT = PLUGINS_DIR


class CollectorPlugin:
    """Collect source items published since `since`."""
    name: str = ""
    source: str = ""

    def fetch(self, config: dict, since) -> list:
        raise NotImplementedError


class FilterPlugin:
    """Transform a list of Items; excluded items are marked and dropped."""
    name: str = ""

    def apply(self, items: list, config: dict) -> list:
        raise NotImplementedError


class ThemePlugin:
    """Expose CSS variables (and optional template fragments) for the UI."""
    name: str = ""

    def css_vars(self) -> dict:
        return {}

    def templates(self) -> dict:
        return {}


class OutputPlugin:
    """Optional sink for run reports / exports."""
    name: str = ""

    def export(self, report: dict, items: list, config: dict) -> None:
        raise NotImplementedError


TYPE_BASES = {
    "collectors": CollectorPlugin,
    "filters": FilterPlugin,
    "themes": ThemePlugin,
    "outputs": OutputPlugin,
}
TYPE_SINGULAR = {"collectors": "collector", "filters": "filter", "themes": "theme", "outputs": "output"}


class Registry:
    def __init__(self, plugin_root: Path | None = None):
        self.root = plugin_root or PLUGIN_ROOT
        self.plugins: dict[str, dict[str, dict[str, Any]]] = {t: {} for t in TYPE_BASES}
        self.errors: list[dict] = []

    # -- discovery -----------------------------------------------------------
    def discover(self) -> "Registry":
        for type_dir, base_cls in TYPE_BASES.items():
            tdir = self.root / type_dir
            if not tdir.is_dir():
                continue
            for child in sorted(tdir.iterdir()):
                if not child.is_dir() or child.name.startswith(("_", ".")):
                    continue
                try:
                    self._load_plugin(type_dir, child, base_cls)
                except Exception as exc:  # one broken plugin must not kill the app
                    self.errors.append({
                        "type": type_dir,
                        "dir": child.name,
                        "error": f"{type(exc).__name__}: {exc}",
                        "traceback": traceback.format_exc(limit=4),
                    })
        return self

    def _load_plugin(self, type_dir: str, directory: Path, base_cls: type) -> None:
        manifest = load_manifest(directory / "manifest.yaml")
        name = str(manifest.get("name") or directory.name)
        entry = str(manifest.get("entry") or "plugin.py")
        plugin_file = directory / entry
        if not plugin_file.exists():
            raise FileNotFoundError(f"missing entry file {entry}")

        mod_name = f"redharvest_plugin_{type_dir}_{name}"
        spec = importlib.util.spec_from_file_location(mod_name, plugin_file)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot import {plugin_file}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        # ensure the project root is importable from plugins ("from core...")
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        spec.loader.exec_module(module)

        cls = None
        class_name = manifest.get("class")
        if class_name:
            cls = getattr(module, class_name, None)
            if cls is None or not inspect.isclass(cls) or not issubclass(cls, base_cls):
                raise TypeError(f"class {class_name} not found or not a {base_cls.__name__}")
        else:
            candidates = [
                obj for _, obj in inspect.getmembers(module, inspect.isclass)
                if issubclass(obj, base_cls) and obj is not base_cls and obj.__module__ == module.__name__
            ]
            if not candidates:
                raise TypeError(f"no {base_cls.__name__} subclass found")
            cls = candidates[0]

        instance = cls()
        if not getattr(instance, "name", ""):
            instance.name = name
        manifest = dict(manifest)
        manifest["name"] = name
        self.plugins[type_dir][name] = {
            "name": name,
            "type": type_dir,
            "plugin": instance,
            "manifest": manifest,
            "dir": str(directory),
        }

    # -- access --------------------------------------------------------------
    def all(self, type_dir: str) -> dict[str, dict[str, Any]]:
        return self.plugins.get(type_dir, {})

    def get(self, type_dir: str, name: str) -> dict[str, Any] | None:
        return self.plugins.get(type_dir, {}).get(name)

    def names(self, type_dir: str) -> list[str]:
        return list(self.plugins.get(type_dir, {}).keys())


_registry: Registry | None = None


def get_registry(reload: bool = False) -> Registry:
    global _registry
    if _registry is None or reload:
        _registry = Registry().discover()
    return _registry
