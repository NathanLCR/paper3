"""py2app build config for PaperReader.

Build a double-clickable .app:

    cd macapp
    ./build.sh

The bundle ships the existing paper3 code (server.py, templates, static, the
seed library and prompts.json). User data lives in ~/Documents/PaperReader at
runtime, not inside the bundle.
"""

from pathlib import Path

from setuptools import setup

HERE = Path(__file__).resolve().parent
CODE_DIR = HERE.parent

APP = ["app.py"]

# Ship the code + its data templates relative to Contents/Resources, so that
# RESOURCEPATH/server.py, RESOURCEPATH/templates, etc. resolve at runtime.
DATA_FILES = [
    ("", [
        str(CODE_DIR / "server.py"),
        str(CODE_DIR / "parse.py"),
        str(CODE_DIR / "citations.py"),
        str(CODE_DIR / "importers.py"),
        str(CODE_DIR / "rc.py"),
        str(CODE_DIR / "prompts.json"),
    ]),
    ("templates", [str(p) for p in (CODE_DIR / "templates").glob("*.html")]),
]

# static/ and library/ are nested trees — copy them wholesale.
def tree(rel: str):
    root = CODE_DIR / rel
    out = []
    for path in root.rglob("*"):
        if path.is_file():
            dest = str(path.parent.relative_to(CODE_DIR))
            out.append((dest, [str(path)]))
    return out


DATA_FILES += tree("static")
if (CODE_DIR / "library").exists():
    DATA_FILES += tree("library")

OPTIONS = {
    "argv_emulation": False,
    "packages": [
        "flask", "jinja2", "werkzeug", "click", "markupsafe", "itsdangerous",
        "webview", "fitz", "pymupdf4llm", "arxiv", "httpx", "bibtexparser",
    ],
    "includes": ["server", "parse", "citations", "importers", "rc"],
    "plist": {
        "CFBundleName": "PaperReader",
        "CFBundleDisplayName": "PaperReader",
        "CFBundleIdentifier": "local.paper3.paperreader",
        "CFBundleShortVersionString": "1.0.0",
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
    },
}

setup(
    app=APP,
    name="PaperReader",
    data_files=DATA_FILES,
    options={"py2app": OPTIONS},
    setup_requires=["py2app"],
)
