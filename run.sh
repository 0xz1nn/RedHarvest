#!/usr/bin/env bash
# RedHarvest — local launcher
#   ./run.sh              create .venv if missing, install deps, serve the UI + API
#   ./run.sh collect      run one collection cycle and exit (for cron / systemd)
#   ./run.sh test         run the smoke test suite (if present)
# Environment overrides: REDHARVEST_HOST, REDHARVEST_PORT, GITHUB_TOKEN, REDHARVEST_LLM_API_KEY
# (legacy NETI_HOST / NETI_PORT are still accepted)
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
VENV=".venv"

if [ ! -x "$VENV/bin/python" ]; then
  echo "[redharvest] creating virtualenv in $VENV"
  "$PYTHON_BIN" -m venv "$VENV"
fi
PY="$VENV/bin/python"

# Optional local env file (GITHUB_TOKEN, REDHARVEST_LLM_API_KEY, ...)
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

if ! "$PY" -c "import fastapi, uvicorn, httpx, yaml, feedparser, bs4, dateutil" >/dev/null 2>&1; then
  echo "[redharvest] installing requirements"
  "$PY" -m pip install --quiet --disable-pip-version-check -r requirements.txt
fi

cmd="${1:-serve}"
case "$cmd" in
  collect)
    shift || true
    exec "$PY" scripts/collect.py "$@"
    ;;
  test)
    shift || true
    exec "$PY" scripts/smoke_test.py "$@"
    ;;
  serve|web)
    shift || true
    read -r HOST PORT < <("$PY" -c "from core.config import app_settings; s=app_settings(); print(s['host'], s['port'])")
    HOST="${REDHARVEST_HOST:-${NETI_HOST:-$HOST}}"
    PORT="${REDHARVEST_PORT:-${NETI_PORT:-$PORT}}"
    echo "[redharvest] serving on http://${HOST}:${PORT}"
    exec "$PY" -m uvicorn web.server:app --host "$HOST" --port "$PORT" "$@"
    ;;
  *)
    exec "$PY" "$@"
    ;;
esac
