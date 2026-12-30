#!/usr/bin/env bash
# Neti — local launcher
#   ./run.sh              create .venv if missing, install deps, serve the UI + API
#   ./run.sh collect      run one collection cycle and exit (for cron / systemd)
#   ./run.sh test         run the smoke test suite (if present)
# Environment overrides: NETI_HOST, NETI_PORT, GITHUB_TOKEN, X_BEARER_TOKEN, X_RSSHUB_BASE
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
VENV=".venv"

if [ ! -x "$VENV/bin/python" ]; then
  echo "[neti] creating virtualenv in $VENV"
  "$PYTHON_BIN" -m venv "$VENV"
fi
PY="$VENV/bin/python"

# Optional local env file (GITHUB_TOKEN, X_BEARER_TOKEN, X_RSSHUB_BASE, ...)
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

if ! "$PY" -c "import fastapi, uvicorn, httpx, yaml, feedparser, bs4, dateutil" >/dev/null 2>&1; then
  echo "[neti] installing requirements"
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
    HOST="${NETI_HOST:-$HOST}"
    PORT="${NETI_PORT:-$PORT}"
    echo "[neti] serving on http://${HOST}:${PORT}"
    exec "$PY" -m uvicorn web.server:app --host "$HOST" --port "$PORT" "$@"
    ;;
  *)
    exec "$PY" "$@"
    ;;
esac
