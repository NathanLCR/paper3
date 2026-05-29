# PaperReader (macOS app)

A native macOS wrapper around the paper3 Flask reader. It launches the exact
same web app in a native window (WKWebView via pywebview) — no code is
duplicated, no browser tab required.

The plain web app (`python ../server.py`) is unchanged; this is purely an
additional way to run it.

## How it works

- `app.py` starts the Flask app from `server.py` on a free localhost port in a
  background thread, waits for it to come up, then opens a native window
  pointing at it.
- User data (papers, exports, prompts) lives in `~/Documents/PaperReader`, not
  inside the app. It is seeded from the shipped defaults on first run via the
  `PAPER3_DATA` env var that `server.py` already honours.

## Run in dev (no bundle)

From the repo root, install the wrapper deps into the project venv:

```bash
.venv/bin/pip install -r macapp/requirements.txt
```

Then:

```bash
./macapp/run.sh
```

A native PaperReader window opens. Data goes to `~/Documents/PaperReader`.

## Build a double-clickable .app

```bash
cd macapp
./build.sh
open dist/PaperReader.app
```

The bundle is **unsigned** (local use). On first launch macOS Gatekeeper may
block it — right-click the app → **Open**, then confirm.

## Notes

- Bundling pulls in `pymupdf`/`fitz`, which has native libraries; if py2app
  misses a dylib, add the package to `packages` in `setup.py`.
- To reset the app to a clean state, delete `~/Documents/PaperReader`.
