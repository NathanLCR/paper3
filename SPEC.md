# paper3 — spec (v2)

## Problem statement

I'm in the dissertation phase of an MSc AI programme, reading 30–50 papers for corpus selection. Elicit, SciSpace, and Semantic Scholar are all discovery tools — they're designed to search across millions of papers, not to sit with one paper for 45 minutes. Zotero is the closest thing to what I need: local storage, citation management, annotations. But Zotero's PDF reader is a bolt-on, its library structure is opaque SQLite + random 8-char folders, and it doesn't make copy-for-LLM a first-class action. I already have a `corpus-manifest.csv`. I need a tool that reads one paper at a time, keeps highlights, generates citations, exports BibTeX, and produces a manifest row — all locally, all in files I can read with `cat`. paper3 is that tool.

---

## v0 feature list

1. **Import from arXiv ID or DOI** — `paper3.py --arxiv 2308.13418` or `paper3.py --doi 10.18653/v1/2021.acl-long.1`; fetches metadata and PDF automatically.
2. **Import from URL (bookmarklet)** — a one-line browser bookmarklet posts the current page URL to `localhost:8123/import`; paper3 detects whether it's an arXiv page/PDF, a DOI URL, or an OpenReview / ACL Anthology / PMLR page and handles it. Unrecognised URLs fall back to the manual metadata form.
3. **Drop PDF with manual metadata** — `paper3.py path/to/paper.pdf`; ingests and opens a metadata form to fill in what can't be auto-detected.
4. **Library view** — `server.py` at `localhost:8123`; lists all papers with title, authors, year, venue. Sortable by year and title.
5. **Section reader** — paper → sidebar with top-level sections → click section → text in main pane. H1 sections only (Abstract, Introduction, Methods, Results, Discussion, Conclusion, References).
6. **Text highlights** — select text in the reader, press H or click Highlight; stored in `highlights.json` sidecar with section reference and optional inline note.
7. **10 prompt templates** — a dropdown above the Copy button with 10 preset prompts; selected prompt prepends the copied section text. Last selection is remembered per session.
8. **Summary card** — form with all corpus-manifest fields plus four reading-notes fields; saves into `metadata.json` sidecar.
9. **Citation generation** — per-paper BibTeX and APA 7th citation, displayed in a modal, click to copy.
10. **Reference list export** — from the library view, export the full library (or a selection) as `exports/references.bib` and `exports/references_apa.txt`.
11. **CSV export** — one button per paper writes a corpus-manifest-compatible CSV row to `exports/`.
12. **View original PDF** — an "Open PDF" link in the reader and library serves the stored `paper.pdf` to the browser's native viewer. This is the only way to see the figures, tables, and equations the parser drops (where `main_results` and `datasets_used` actually live), and the fallback whenever section detection fails.
13. **Copy all highlights** — a per-paper action that renders every highlight (with its note and section) as a Markdown list to the clipboard, for pasting into an LLM or the summary card.

---

## Architecture: what to take from reader3, what to change

reader3: two scripts, flat-file library, no database, no state server-side, Jinja2 + vanilla JS, Flask. The copy button is the LLM integration. Every one of these decisions is right. paper3 keeps all of them.

**What changes:**
- reader3 parses EPUB (clean XML chapters). PDFs need font-size heuristics. `paper3.py` uses pymupdf4llm instead of ebooklib.
- reader3 has no metadata beyond title/author. paper3 adds a JSON sidecar per paper carrying metadata, parsed sections, highlights, and summary card.
- reader3 has no import pipeline. paper3 adds an `/import` route that accepts URLs and identifiers and calls out to arXiv, CrossRef, OpenReview, and ACL Anthology.
- reader3 has one "copy" action. paper3 has a prompt-selector + copy, plus citation copy, plus export.

The server still holds no state beyond reading the filesystem on each request. The filesystem is the database.

**What does NOT change from reader3:**
- Two-script structure (`paper3.py` = ingestion CLI, `server.py` = Flask app)
- Flat files, human-readable folders, no SQLite
- localhost only
- Jinja2 templates + vanilla JS
- No build step, no npm, no bundler

---

## File and folder structure

```
paper3/
├── paper3.py                   # ingestion CLI
├── server.py                   # Flask app, all routes
├── templates/
│   ├── library.html            # paper grid/list
│   ├── reader.html             # section reader + highlights + prompts
│   ├── import.html             # URL/identifier import form
│   └── metadata.html           # manual metadata form
├── static/
│   └── style.css
├── library/                    # one subdirectory per paper
│   └── {AuthorYear_ShortTitle}/   # e.g. Vaswani2017_Attention
│       ├── paper.pdf
│       ├── metadata.json       # title, authors, year, venue, doi, arxiv_id, volume/issue/pages/publisher, source_url, sections, summary_card
│       └── highlights.json     # user-created highlights
├── exports/                    # generated outputs land here
│   ├── references.bib
│   ├── references_apa.txt
│   └── {slug}_manifest_row.csv
├── prompts.json                # the 10 prompt templates (user-editable)
└── pyproject.toml
```

**Slug format:** `{FirstAuthorLastname}{Year}_{FirstNonStopwordOfTitle}` — e.g. `Vaswani2017_Attention`, `Brown2020_Language`. If arXiv ID is present it's stored in metadata but not used as the folder name (arXiv IDs are opaque; author-year is scannable in Finder).

Author last names are ASCII-folded for the slug (`Kaiser`, `Muller`, transliterated CJK) while the full Unicode form is kept in `metadata.json` for display and citations. Titles beginning with a number or symbol (`3D Gaussian Splatting`, `β-VAE`) fall through stopwords to the first alphabetic word. **Collisions** (two `Wang2023_Learning`) are disambiguated by appending a lowercase letter (`Wang2023_Learning_b`); because the slug is also the BibTeX citation key, this keeps exported keys unique and avoids duplicate-key compile errors.

---

## PDF parsing: pymupdf4llm

**Use `pymupdf4llm 0.3.4`.** The decision is unchanged from v1 of this spec.

Section splitting strategy: parse the full document to Markdown with `page_chunks=True`, then split on `^#\s` (H1 headings only — Abstract, Introduction, etc.). H2 subsections stay as body text within their parent section. This gives 6–10 sections per paper, which is the right granularity for the copy-for-LLM use case.

Any paper where section detection fails (fewer than 3 detected sections, or a single "body" section) gets flagged in the library view with a warning badge. The user can still read the paper as one block, open the original PDF (feature 12), or manually split by editing the JSON sidecar.

**Re-parsing is non-destructive.** Re-ingesting a PDF regenerates only `sections` and `parse_warnings`. Manually-entered or corrected fields (`title`, `authors`, `year`, `venue`, DOI/arXiv IDs, and the entire `summary_card`) are preserved, and highlights are re-anchored rather than dropped (see Highlights). Never rewrite the whole `metadata.json` on re-parse — merge.

Math: Unicode approximations and verbatim LaTeX strings. Not rendered. Acceptable.

---

## Import pipeline

### arXiv import
`arxiv.py` — `Search(id_list=["2308.13418"])`. Returns `Result` with title, authors, summary (abstract), DOI, published date, `entry_id` (arXiv URL). Downloads PDF via `result.download_pdf(dirpath=...)`. No auth required.

**ID normalisation before lookup:** strip a trailing version (`2308.13418v3` → look up `2308.13418`, record `arxiv_version` separately), strip a `.pdf` suffix, and accept both new-style (`2308.13418`) and old-style category IDs (`cs/0303024`, `hep-th/9901001`, `math.GT/0309136`). Importing two versions of the same ID resolves to the same paper (see Deduplication), not a second folder.

### DOI import
**arXiv DOIs are not in CrossRef.** A DOI matching `10.48550/arXiv.*` is DataCite-registered, so `api.crossref.org/works/{DOI}` returns 404 — these are re-routed to the arXiv importer (extract the arXiv ID from the DOI suffix). This includes the canonical `10.48550/arXiv.1706.03762` used as the example below.

All other DOIs use the CrossRef public API — `GET https://api.crossref.org/works/{DOI}` — no auth, returns JSON. CrossRef returns most fields as arrays, so take `title[0]` and `container-title[0]`. Fields mapped: `title`, `author[].family + given`, `published.date-parts`, `container-title` (venue), `DOI`, plus **`volume`, `issue`, `page`, `publisher`** (required for complete `@article` and APA citations). PDF is NOT automatically available for DOI-only imports — paper3 attempts Unpaywall (`https://api.unpaywall.org/v2/{DOI}?email={user_email}`), **validates that the `best_oa_location` URL actually returns a PDF** (`Content-Type: application/pdf`, following redirects, not an HTML landing page or a 403), and otherwise falls back to prompting the user to supply the PDF manually.

### Bookmarklet
```javascript
javascript:(function(){window.open('http://localhost:8123/import?url='+encodeURIComponent(location.href),'_blank','width=600,height=400');})();
```
The `/import` route normalises the URL (strip scheme, trailing slash, query, and `#fragment`) then pattern-matches:
- `arxiv.org/abs/{id}`, `arxiv.org/pdf/{id}`, `{id}.pdf`, versioned and old-style IDs → arXiv import
- `doi.org/{doi}`, `dx.doi.org/{doi}` → DOI import (which itself re-routes arXiv DOIs to the arXiv importer)
- `openreview.net/forum?id={id}` or `/pdf?id={id}` → OpenReview import
- `aclanthology.org/{id}` → ACL Anthology import
- `proceedings.mlr.press/...` → PMLR import
- Anything else → opens manual metadata form with the URL pre-filled in notes

### OpenReview / ACL Anthology / PMLR
These host a large share of AI/ML papers and often lack a usable CrossRef DOI at submission time.
- **OpenReview**: `GET https://api2.openreview.net/notes?id={id}` returns title, authors, abstract, and the PDF path (`/pdf?id={id}`); venue comes from the `venueid`/`venue` field. (Where ICLR / NeurIPS / COLM papers live.)
- **ACL Anthology**: each page exposes a BibTeX file at `aclanthology.org/{id}.bib` — parse it for all citation fields — and the PDF at `aclanthology.org/{id}.pdf`.
- **PMLR**: scrape the proceedings page for the Highwire `<meta>` tags (`citation_title`, `citation_author`, `citation_pdf_url`).

### Deduplication
Before creating a folder, paper3 scans existing `metadata.json` files for a matching `arxiv_id` or `doi` (case-insensitive, version-stripped). A match opens the existing paper instead of creating a duplicate — this covers importing the same paper once by arXiv ID and again by its DOI (arXiv papers carry both).

### Manual PDF drop
`paper3.py path/to/paper.pdf` runs ingestion and opens `localhost:8123/metadata/{slug}` in the browser for the user to fill in title, authors, year, venue, DOI/arXiv ID. Fields that can't be auto-detected are never guessed — they stay blank until the user fills them.

---

## Highlights

Highlights are stored in `highlights.json` alongside `metadata.json`. They anchor to a section by its stable `section_id` (headings are neither unique nor stable across re-parse — see the section `id` in the data model) and to a character range (`start`/`end`) within that section's content. The range — not the raw text — positions the inline `<mark>`, so a phrase appearing twice in a section highlights the correct occurrence, and overlapping or adjacent highlights can be ordered and merged.

```json
{
  "schema_version": 1,
  "highlights": [
    {
      "id": "h-001",
      "section_id": "sec-03",
      "section_heading": "Methods",
      "start": 412,
      "end": 489,
      "text": "We use a transformer with 12 attention heads...",
      "color": "yellow",
      "note": "Check if this matches our baseline config",
      "created_at": "2026-05-28T14:30:00"
    }
  ]
}
```

Three colors: yellow (default), green (important), red (disagree/flag). Color picker is three buttons, not a palette. Selected text + H key = yellow highlight immediately. No lasso, no free-draw, no margin annotations — highlights are text selections only.

The reader renders highlights inline as `<mark class="hl-yellow">` spans, positioned by `start`/`end`. On re-parse (if the PDF is re-ingested), each highlight is re-anchored by `difflib.SequenceMatcher` against the new section content: matches at ratio ≥ 0.85 get updated offsets; anything below threshold is listed as orphaned in a warnings panel rather than silently dropped.

A **Copy all highlights** button renders every highlight for the paper as a Markdown list (text + note + section heading) to the clipboard — the bridge from highlighting to filling the summary card or prompting an LLM.

---

## 10 prompt templates

Stored in `prompts.json`, user-editable. These are the defaults:

```json
[
  {
    "id": "summarize",
    "label": "Summarize",
    "template": "Summarize this section in 3–5 sentences. Focus on the central claim and how it is supported.\n\n---\n\n{section}"
  },
  {
    "id": "contributions",
    "label": "Key contributions",
    "template": "List the key contributions or novel claims made in this section as bullet points.\n\n---\n\n{section}"
  },
  {
    "id": "method",
    "label": "Method breakdown",
    "template": "Describe the method or experimental design in this section. What are the key design choices and why were they made?\n\n---\n\n{section}"
  },
  {
    "id": "critique",
    "label": "Critique",
    "template": "What are the limitations or weaknesses of the argument or method described here? What assumptions does it rely on?\n\n---\n\n{section}"
  },
  {
    "id": "related",
    "label": "Relate to prior work",
    "template": "How does the approach in this section compare to prior work? What specific gap does it address, and what does it leave unsolved?\n\n---\n\n{section}"
  },
  {
    "id": "explain",
    "label": "Explain it simply",
    "template": "Explain the main idea in this section to a first-year PhD student who knows ML fundamentals but is new to this subfield.\n\n---\n\n{section}"
  },
  {
    "id": "results",
    "label": "Results & baselines",
    "template": "Extract the key quantitative results from this section. What baselines are used? What does this method outperform, and by how much?\n\n---\n\n{section}"
  },
  {
    "id": "implications",
    "label": "Implications",
    "template": "What are the broader implications of this section for future research or real-world applications?\n\n---\n\n{section}"
  },
  {
    "id": "reviewer",
    "label": "Reviewer questions",
    "template": "What questions does this section leave unanswered? List what a skeptical peer reviewer would ask.\n\n---\n\n{section}"
  },
  {
    "id": "custom",
    "label": "My prompt",
    "template": "{section}"
  }
]
```

`{section}` is the placeholder replaced with the section text at copy time. The tenth template ("My prompt") is blank — just the section text — so the user can type their own prompt above it in their LLM window. `prompts.json` is a plain text file; editing it directly is the intended customization path, not a UI.

---

## Data model

### metadata.json

```json
{
  "schema_version": 1,
  "id": "Vaswani2017_Attention",
  "title": "Attention Is All You Need",
  "authors": ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"],
  "year": 2017,
  "venue": "NeurIPS",
  "doi": "10.48550/arXiv.1706.03762",
  "arxiv_id": "1706.03762",
  "arxiv_version": "v7",
  "volume": null,
  "issue": null,
  "pages": null,
  "publisher": null,
  "abstract": "The dominant sequence transduction models are based on...",
  "source_url": "https://arxiv.org/abs/1706.03762",
  "added_at": "2026-05-28T14:00:00",
  "parse_warnings": [],
  "sections": [
    {
      "id": "sec-01",
      "heading": "Abstract",
      "level": 1,
      "content": "The dominant sequence transduction models...",
      "page_start": 1
    },
    {
      "id": "sec-02",
      "heading": "Introduction",
      "level": 1,
      "content": "Recurrent neural networks, long short-term memory...",
      "page_start": 1
    }
  ],
  "summary_card": {
    "key_contributions": "",
    "method_summary": "",
    "datasets_used": "",
    "main_results": "",
    "relevance_score": null,
    "notes": ""
  }
}
```

### highlights.json

```json
{
  "highlights": []
}
```

Starts empty; populated entirely by the reader UI.

`volume`/`issue`/`pages`/`publisher` are `null` for arXiv/preprint imports and filled from CrossRef (or the ACL `.bib`) for published papers — they exist so journal-article citations are complete. `source_url` records where the paper came from, for provenance and re-fetch. `schema_version` lets later migrations detect old sidecars. Re-parse rewrites only `sections`/`parse_warnings` (see PDF parsing); every other key is preserved.

---

## Summary card and corpus-manifest mapping

`corpus-manifest.csv` columns: `title, authors, year, venue, doi, relevance_score, notes`

| Field in summary_card   | corpus-manifest column | Source              |
|------------------------|------------------------|---------------------|
| `title`                 | `title`                | auto                |
| `authors`               | `authors`              | auto (joined string)|
| `year`                  | `year`                 | auto                |
| `venue`                 | `venue`                | auto / manual       |
| `doi`                   | `doi`                  | auto                |
| `relevance_score`       | `relevance_score`      | manual (1–5 int)    |
| `notes`                 | `notes`                | manual              |
| `key_contributions`     | —                      | manual              |
| `method_summary`        | —                      | manual              |
| `datasets_used`         | —                      | manual              |
| `main_results`          | —                      | manual              |

CSV export writes only the seven `corpus-manifest` columns in the correct order. The four extra fields are reading notes — they live in `metadata.json` and never touch the manifest. Use Python's `csv` module (not manual string joins): `authors` is joined with `; ` and `notes`/`authors` routinely contain commas, so fields must be quote-escaped. The row is also offered as a clipboard copy so it can be pasted straight onto the existing `corpus-manifest.csv` without merging 30–50 single-row files.

---

## Citations

### BibTeX

Generated from metadata fields at request time (no library needed — string formatting):

```bibtex
@inproceedings{Vaswani2017_Attention,
  title     = {Attention Is All You Need},
  author    = {Vaswani, Ashish and Shazeer, Noam and Parmar, Niki},
  year      = {2017},
  booktitle = {Advances in Neural Information Processing Systems (NeurIPS)},
  doi       = {10.48550/arXiv.1706.03762},
  eprint    = {1706.03762},
  archivePrefix = {arXiv}
}
```

Citation key format: `{FirstAuthorLastname}{Year}_{FirstTitleWord}` — same as the folder slug, so the collision-disambiguation rule guarantees keys are unique across the exported `.bib`.

Entry type logic — **the field name depends on the type, so emit the matching one:**
- `arxiv_id` present and `venue` empty → `@misc` with `eprint` + `archivePrefix = {arXiv}`.
- `venue` contains "Proceedings" or a known conference name (NeurIPS, ICML, ICLR, ACL, …) → `@inproceedings` with `booktitle = {venue}`.
- Otherwise → `@article` with `journal = {venue}` (not `booktitle` — BibTeX silently drops `booktitle` from an `@article`), plus `volume`, `number` (issue), and `pages` when present.

### APA 7th

```
Vaswani, A., Shazeer, N., & Parmar, N. (2017). Attention is all you need.
  NeurIPS. https://doi.org/10.48550/arXiv.1706.03762
```

APA 7th formatting rules to implement: author lists join with `, ` and an `&` before the last; 1–20 authors are listed in full, 21+ use an ellipsis before the final author. Journal articles need the source title plus `volume(issue), pages` — e.g. `Journal of X, 12(3), 45–67` — which is why `volume`/`issue`/`pages` are captured at import; without them an `@article` APA string is incomplete. (Italics aren't representable in the plain-text export — acceptable.)

Both formats are displayed in a modal with a copy button. No clipboard auto-copy on open.

### Reference list export

`GET /export/references` — iterates selected papers (checkbox selection in the library view; "select all" is the default state), generates one BibTeX entry and one APA entry per paper, writes `exports/references.bib` and `exports/references_apa.txt`, returns a download prompt. Alphabetical by first author last name.

---

## Storage structure (Zotero-inspired, not Zotero-identical)

Zotero's actual storage uses random 8-char folder names (`N7SMB24A/`) with a SQLite database for all metadata. This makes the folder structure opaque — you cannot navigate it with Finder or `ls` without Zotero open.

paper3 inverts this. The folder name IS the identifier. The JSON files ARE the database. Every piece of data is human-readable and greppable.

```
library/
  Vaswani2017_Attention/
    paper.pdf
    metadata.json
    highlights.json
  Brown2020_Language/
    paper.pdf
    metadata.json
    highlights.json
```

To back up: `cp -r library/ backup/`. To search across all papers: `grep -r "attention mechanism" library/*/metadata.json`. To inspect a citation: `cat library/Vaswani2017_Attention/metadata.json | jq .doi`. No Zotero open required.

---

## What is explicitly cut from v0

- **Embedded LLM or API call to generate summary.** The prompts + clipboard IS the LLM integration. Calling an LLM API from the server is v1.
- **PDF annotation overlay (PDF.js highlight layer).** Highlights are on extracted text, not the rendered PDF. The PDF can be opened in the browser's native viewer (feature 12), but paper3 draws no highlight layer or annotations on it.
- **Semantic search or embeddings across the library.** No vector store, no RAG pipeline.
- **Word processor integration** (Word/Google Docs plugin like Zotero has). Not this.
- **Zotero sync or Zotero Web API.** paper3 has no sync. It's a local folder.
- **Group libraries or collaboration.** Single-user, localhost only.
- **Retraction watch or citation alert integration.** Out of scope.
- **ISBN or PubMed import.** arXiv + CrossRef DOI + OpenReview/ACL/PMLR covers ~all AI/ML papers. ISBN is for books; PubMed is biomedical.
- **Web page snapshot/archiving.** PDFs only.
- **Figure or image extraction.** Figures are skipped by the parser; view them in the original PDF (feature 12).
- **Math rendering (MathJax/KaTeX).** Math appears as text.
- **Multi-collection or tag system.** The manifest CSV is the organization layer.
- **Auto-generated summary card fields via LLM.** All four notes fields are manual.
- **DOI-to-PDF resolution beyond Unpaywall.** If Unpaywall has no open-access URL, the user supplies the PDF.

---

## Tech stack

| Component           | Library                  | Version  | Rationale |
|--------------------|--------------------------|----------|-----------|
| PDF parsing         | `pymupdf4llm`             | 0.3.4    | Fast, heading-aware markdown, multi-column arXiv layout |
| Web server          | `flask`                   | 3.1.x    | Simple, no async needed, matches reader3 pattern |
| Template engine     | `jinja2`                  | bundled  | Ships with Flask |
| arXiv fetch         | `arxiv`                   | 2.1.x    | Official wrapper, handles rate limiting |
| DOI metadata        | `httpx`                   | 0.27.x   | CrossRef + Unpaywall + OpenReview/ACL/PMLR fetches (sync, simple) |
| BibTeX parse        | `bibtexparser`            | 1.4.x    | Reads ACL Anthology `.bib` for citation fields |
| Frontend JS         | vanilla + Clipboard API   | —        | No framework. No build step. |
| Package manager     | `uv`                      | latest   | Matches reader3; fast installs |
| Python              | 3.12                      | —        | pymupdf4llm requires ≥3.10 |

No TypeScript. No React. No Tailwind. No npm. No bundler. Style is hand-written CSS — 200 lines max, dark mode via `prefers-color-scheme`.

---

## All decisions resolved

| Question | Decision |
|----------|----------|
| Section granularity | H1 only — one section per top-level heading |
| Prompt templates | 10 preset options in `prompts.json`, user-editable directly |
| arXiv PDF storage | Download and store in `library/{slug}/paper.pdf` |
| Missing venue/metadata | Manual input form — never guessed, never silently empty |
| Summary card generation | Manual fill — v1 will add LLM-assisted pre-fill |
| Highlight re-attachment on re-parse | `difflib.SequenceMatcher` fuzzy match at ratio ≥ 0.85 — handles OCR variation and minor text shifts; below-threshold highlights are orphaned in a warnings panel, not dropped |
| Highlight anchoring | Stable `section_id` + character `start`/`end`, not heading + raw text — disambiguates repeated phrases and overlaps |
| Unpaywall email | Stored in `~/.paper3rc`. Whichever process needs it first (CLI `--doi` or the server) prompts once and writes the file; the other reads it |
| Reference list scope | Checkbox selection in library view; default state is all selected |
| arXiv DOIs (`10.48550/arXiv.*`) | Re-routed to the arXiv importer — CrossRef 404s on DataCite DOIs |
| Duplicate imports | Deduplicated on `arxiv_id`/`doi` (version-stripped) before folder creation |
| Slug / citation-key collisions | Disambiguated with a trailing letter; names ASCII-folded; same string used as the BibTeX key |
| Non-arXiv/non-DOI venues | OpenReview, ACL Anthology, and PMLR importers shipped in v0 |
| Citation completeness | `volume`/`issue`/`pages`/`publisher` captured from CrossRef/ACL `.bib`; entry type picks `journal` vs `booktitle` |
| Original PDF | Served to the browser's native viewer via an "Open PDF" link; no in-app render or highlight layer |
| Re-parse safety | Regenerates only `sections`/`parse_warnings`; manual fields and highlights are preserved |
