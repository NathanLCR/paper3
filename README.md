# paper3

A local-first reader for sitting with one academic paper at a time — read it, highlight it, cite it, and copy it into an LLM. Everything lives in plain files on your disk: no database, no cloud, no accounts.

> Inspired by [Andrej Karpathy's **reader3**](https://github.com/karpathy/reader3). reader3 is a tiny, two-script EPUB reader where the "copy to clipboard" button *is* the LLM integration. paper3 keeps that whole philosophy — two scripts, flat human-readable files, Flask + Jinja2 + vanilla JS, localhost only, no build step — and points it at academic PDFs to help me read and organize the papers for my MSc AI dissertation.

## Why

Elicit, SciSpace, and Semantic Scholar are discovery tools — built to search across millions of papers, not to sit with one for 45 minutes. Zotero is closer, but its PDF reader is a bolt-on and its library is opaque SQLite plus random 8-char folders. paper3 reads one paper at a time, keeps your highlights, generates citations, exports BibTeX, and produces a review matrix — all locally, all in files you can open with `cat`.

## Features

- **Import** from arXiv ID, DOI, or a paper URL (arXiv / OpenReview / ACL Anthology / PMLR), or drop a PDF with manual metadata.
- **Section reader** — sidebar of top-level sections, lazy-rendered PDF pages (via PDF.js + IntersectionObserver) so large papers open instantly.
- **Highlights** with inline notes, stored in a `highlights.json` sidecar and re-anchored on re-parse.
- **Ask an LLM** — select any text, pick one of 10 editable prompt templates, and copy it wrapped and ready to paste. The copy button is the integration; no API keys, no embedded model calls.
- **Corpus search** — full-text search across every paper's title, abstract, sections, highlights, and notes. No index, no DB — it reads the filesystem.
- **Review matrix** — a comparison table of each paper's summary-card fields (contributions, method, datasets, results, relevance), exportable to Markdown or CSV.
- **Citations & export** — per-paper BibTeX and APA 7th, plus whole-library `references.bib` / APA / CSV manifest exports.

## Architecture

The filesystem *is* the database. The server holds no state beyond reading files on each request.

```
paper3/
├── paper3.py        # ingestion CLI
├── server.py        # Flask app, all routes
├── parse.py         # PDF → sections (pymupdf4llm)
├── citations.py     # BibTeX / APA
├── importers.py     # arXiv / DOI / URL import
├── templates/       # Jinja2 (library, reader, import, metadata, matrix)
├── static/          # style.css + bundled PDF.js
├── library/         # one human-readable folder per paper
│   └── {AuthorYear_ShortTitle}/
│       ├── paper.pdf
│       ├── metadata.json    # metadata + parsed sections + summary card
│       └── highlights.json
├── exports/         # generated BibTeX / APA / CSV
├── prompts.json     # the 10 prompt templates (edit freely)
└── macapp/          # optional native macOS wrapper (see below)
```

## Setup

Requires Python 3.12+. This repo uses [uv](https://github.com/astral-sh/uv) for the environment.

```bash
uv venv
uv pip install -e .
uv run python setup_pdfjs.py   # vendors PDF.js into static/
```

## Run

**Web app** (any browser):

```bash
uv run python server.py        # → http://localhost:8123
```

**Import a paper** from the CLI:

```bash
uv run python paper3.py --arxiv 1706.03762
uv run python paper3.py --doi 10.18653/v1/2021.acl-long.1
uv run python paper3.py path/to/paper.pdf
```

…or use the **+ Import** button in the library view for URL/identifier import.

## macOS app

`macapp/` wraps the exact same Flask app in a native window (pywebview / WKWebView) — no browser tab, double-clickable. It reuses 100% of the code; the web app above is unchanged. User data lives in `~/Documents/PaperReader`.

```bash
uv pip install -r macapp/requirements.txt
./macapp/run.sh                       # dev: native window, no build
# or build a double-clickable bundle:
cd macapp && ./build.sh && open dist/PaperReader.app
```

The built `.app` is unsigned (local use) — on first launch, right-click → **Open** to clear Gatekeeper. See [macapp/README.md](macapp/README.md) for details.

## Credit

Built on the ideas in [karpathy/reader3](https://github.com/karpathy/reader3). What changes here: PDFs instead of EPUB (font-size heuristics via pymupdf4llm), a JSON metadata sidecar per paper, an import pipeline, and a richer copy/cite/export/search/matrix layer. What stays: two scripts, flat files, no SQLite, no frontend framework, no build step.
