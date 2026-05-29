#!/usr/bin/env bash
# Build PaperReader.app (unsigned, for local use) with py2app.
set -euo pipefail
cd "$(dirname "$0")"

PY="../.venv/bin/python"
[ -x "$PY" ] || PY="python3"

echo "==> Cleaning previous build"
rm -rf build dist

echo "==> Building .app (this can take a minute)"
"$PY" setup.py py2app

echo
echo "==> Done. Bundle at: macapp/dist/PaperReader.app"
echo "    Open it with: open dist/PaperReader.app"
echo "    (Unsigned: first launch may need right-click → Open.)"
