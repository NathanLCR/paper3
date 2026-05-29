#!/usr/bin/env python3
"""PaperReader macOS launcher.

Boots the existing paper3 Flask app in a background thread and shows it in a
native WKWebView window via pywebview. No code is duplicated — this is a thin
wrapper around server.py.

Data (papers, exports, prompts) lives in ~/Documents/PaperReader so it survives
app rebuilds and stays out of the bundle. On first run we seed it from the
shipped defaults.
"""

import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

import webview

# ── Locate the bundled code ────────────────────────────────────────────────
# py2app sets RESOURCEPATH to Contents/Resources, where server.py and friends
# are copied. In dev (running from the repo) we fall back to the parent dir.
_res = os.environ.get("RESOURCEPATH")
CODE_DIR = Path(_res) if _res else Path(__file__).resolve().parent.parent

# ── User data dir (persistent, outside the bundle) ─────────────────────────
DATA_DIR = Path.home() / "Documents" / "PaperReader"


def seed_data_dir() -> None:
    """Create the data dir and copy shipped defaults on first run."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    dst_lib = DATA_DIR / "library"
    src_lib = CODE_DIR / "library"
    if not dst_lib.exists() and src_lib.exists():
        shutil.copytree(src_lib, dst_lib)

    dst_prompts = DATA_DIR / "prompts.json"
    src_prompts = CODE_DIR / "prompts.json"
    if not dst_prompts.exists() and src_prompts.exists():
        shutil.copy2(src_prompts, dst_prompts)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_until_up(url: str, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1):
                return True
        except Exception:
            time.sleep(0.15)
    return False


def main() -> None:
    seed_data_dir()

    # server.py reads PAPER3_DATA at import time — set it before importing.
    os.environ["PAPER3_DATA"] = str(DATA_DIR)

    # Let `import server` resolve when running from the repo.
    if str(CODE_DIR) not in sys.path:
        sys.path.insert(0, str(CODE_DIR))

    from server import app  # noqa: E402

    port = free_port()
    url = f"http://127.0.0.1:{port}/"

    def serve() -> None:
        app.run(host="127.0.0.1", port=port,
                threaded=True, use_reloader=False, debug=False)

    threading.Thread(target=serve, daemon=True).start()

    if not wait_until_up(url):
        sys.stderr.write("PaperReader: Flask server failed to start.\n")
        sys.exit(1)

    webview.create_window("PaperReader", url, width=1280, height=860)
    webview.start()  # blocks on the main thread (required on macOS)


if __name__ == "__main__":
    main()
