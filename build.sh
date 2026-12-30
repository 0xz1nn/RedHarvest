#!/usr/bin/env bash
# RedHarvest - build a single-file executable with PyInstaller (Linux/macOS).
# Windows: use build.ps1. Output: dist/RedHarvest (or RedHarvest.exe on Windows).
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ ! -x ".venv/bin/python" ]; then
  "$PYTHON_BIN" -m venv .venv
fi
PY=".venv/bin/python"

"$PY" -m pip install --quiet --disable-pip-version-check -r requirements.txt -r requirements-build.txt

if [ "${1:-}" = "--clean" ]; then
  rm -rf build dist
fi

"$PY" -m PyInstaller redharvest.spec --noconfirm --clean
ls -lh dist/
