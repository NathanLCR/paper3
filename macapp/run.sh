#!/usr/bin/env bash
# Run PaperReader as a native window without building a bundle (dev mode).
set -euo pipefail
cd "$(dirname "$0")"

PY="../.venv/bin/python"
[ -x "$PY" ] || PY="python3"

exec "$PY" app.py
