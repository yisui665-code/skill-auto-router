#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY_BIN="python3"
if ! command -v "$PY_BIN" >/dev/null 2>&1; then
  PY_BIN="python"
fi

if [ "$#" -eq 0 ]; then
  exec "$PY_BIN" -X utf8 "$SCRIPT_DIR/install.py" --auto
else
  exec "$PY_BIN" -X utf8 "$SCRIPT_DIR/install.py" "$@"
fi
