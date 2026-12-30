"""json_export — writes the latest run report and kept items to data/exports."""
from __future__ import annotations

import json
from pathlib import Path

from core.config import APP_DIR, ensure_dirs
from core.registry import OutputPlugin


class JSONExportOutput(OutputPlugin):
    name = "json_export"

    def export(self, report: dict, items: list, config: dict) -> None:
        raw_path = config.get("path") or "data/exports"
        out_dir = Path(raw_path)
        if not out_dir.is_absolute():
            out_dir = APP_DIR / out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        ensure_dirs()
        with (out_dir / "latest_report.json").open("w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2, default=str)
        payload = {
            "generated_at": report.get("finished_at"),
            "run_id": report.get("run_id"),
            "threshold": report.get("threshold"),
            "count": len(items),
            "items": [it.to_dict() for it in items],
        }
        with (out_dir / "latest_items.json").open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, default=str)
