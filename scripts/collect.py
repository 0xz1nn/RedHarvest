#!/usr/bin/env python3
"""RedHarvest — standalone collection run (CLI / systemd oneshot / cron).

Usage:
    python scripts/collect.py [--quiet] [--report PATH]

Runs collect -> dedupe -> filter -> tag -> validate -> store and writes a
report to data/reports/. Also logs the per-run summary to stdout and
data/logs/collector.log. Exit code 0 on completed run, 1 on failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import ensure_dirs  # noqa: E402
from core.db import init_db, mark_stale_runs  # noqa: E402
from core.logging_setup import setup_logging  # noqa: E402
from core.pipeline import run_sync  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one RedHarvest collection cycle")
    parser.add_argument("--quiet", action="store_true", help="only print the final summary")
    parser.add_argument("--json", action="store_true", help="print the full report JSON to stdout")
    args = parser.parse_args()

    ensure_dirs()
    init_db()
    mark_stale_runs()
    setup_logging()
    report = run_sync(trigger="cli")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print("\n=== RedHarvest collection report ===")
        print(f"run #{report.get('run_id')} status={report.get('status')} duration={report.get('duration_ms')}ms")
        print(f"collected={report.get('collected')}  duplicates_removed={report.get('duplicates_removed')}  "
              f"after_dedupe={report.get('after_dedupe')}  kept={report.get('kept')}  "
              f"excluded={report.get('excluded_total')}  noise_ratio={report.get('noise_ratio')}")
        print("items per source:", json.dumps(report.get("items_per_source", {})))
        print("kept per source: ", json.dumps(report.get("kept_by_source", {})))
        for name, c in (report.get("collectors") or {}).items():
            status = "ok" if c.get("ok") else f"FAILED ({c.get('error')})"
            print(f"  collector {name}: items={c.get('items')} {status}")
            for w in c.get("warnings") or []:
                print(f"      warning: {w}")
        print("disabled collectors:", ", ".join(report.get("disabled_collectors") or []) or "none")
        print("excluded by filter:", json.dumps(report.get("excluded_by_filter", {})))
        print("exclusion reasons:  ", json.dumps(report.get("exclusion_reasons", {})))
        print("top 10:")
        for i, it in enumerate(report.get("top10") or [], 1):
            print(f"  {i:2d}. [{it['source']}] {it['title'][:95]} | {it['priority_score']} | {','.join(it.get('matched_keywords', [])[:4])}")
        if report.get("report_file"):
            print("report file:", report["report_file"])
        if report.get("status") != "completed":
            print("error:", report.get("error"))
    return 0 if report.get("status") == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
