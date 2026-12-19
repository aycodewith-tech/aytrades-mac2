#!/bin/zsh
# AYTRADES - ARIA for macOS — double-click launcher
cd "$(dirname "$0")" || exit 1
PY=python3
if [ -x ".venv/bin/python" ]; then PY=".venv/bin/python"; fi
exec "$PY" app.py "$@"
