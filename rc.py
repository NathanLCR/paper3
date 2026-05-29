"""Shared ~/.paper3rc reader/writer used by both paper3.py and server.py."""

import json
import sys
from pathlib import Path

RC_PATH = Path.home() / ".paper3rc"
_DEFAULTS = {"email": ""}


def load() -> dict:
    if RC_PATH.exists():
        try:
            return {**_DEFAULTS, **json.loads(RC_PATH.read_text())}
        except (json.JSONDecodeError, OSError):
            pass
    return dict(_DEFAULTS)


def save(data: dict) -> None:
    RC_PATH.write_text(json.dumps(data, indent=2))


def require_email() -> str:
    """Return the stored email, prompting once if absent."""
    cfg = load()
    if cfg.get("email"):
        return cfg["email"]
    print("paper3 uses Unpaywall to find open-access PDFs.")
    print("Unpaywall requires an email address (see https://unpaywall.org/faq).")
    try:
        email = input("Enter your email address: ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nNo email provided — Unpaywall lookups will be skipped.")
        return ""
    if email:
        cfg["email"] = email
        save(cfg)
        print(f"Saved to {RC_PATH}")
    return email
