#!/usr/bin/env bash
# THESIS TERMINAL - local start (bash). Read-only monitor; never touches the trading engine or NH.
set -euo pipefail
terminal="$(cd "$(dirname "$0")/.." && pwd)"; repo="$(cd "$terminal/../.." && pwd)"
py="$terminal/.venv/bin/python"; [ -x "$py" ] || py="$terminal/.venv/Scripts/python.exe"
if [ ! -x "$py" ]; then python -m venv "$terminal/.venv"; py="$terminal/.venv/bin/python"; [ -x "$py" ] || py="$terminal/.venv/Scripts/python.exe"; "$py" -m pip install -q -r "$terminal/requirements.txt"; fi
[ -d "$terminal/frontend/node_modules" ] || (cd "$terminal/frontend" && npm ci)
trap 'kill 0' EXIT
(cd "$repo" && "$py" -m week05.terminal.backend.serve) &
(cd "$terminal/frontend" && node node_modules/next/dist/bin/next dev -H 127.0.0.1 -p "${THESIS_FRONTEND_PORT:-3005}") &
echo "Terminal: http://127.0.0.1:${THESIS_FRONTEND_PORT:-3005}  (Ctrl+C stops the terminal only)"
wait
