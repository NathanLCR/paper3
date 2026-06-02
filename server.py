#!/usr/bin/env python3
"""paper3 Flask server. Run: python server.py"""

import csv
import difflib
import io
import json
import os
import re
import string
from datetime import datetime, timezone
from pathlib import Path

from flask import (
    Flask, abort, jsonify, redirect, render_template,
    request, send_file, send_from_directory, url_for,
)

import citations
import rc
from importers import dispatch_import, route_url

BASE = Path(__file__).parent
# User data (papers, exports, prompts) can be relocated out of the code dir via
# PAPER3_DATA — the macOS app points this at ~/Documents/PaperReader. Unset, it
# defaults to the repo dir, so the plain `python server.py` web app is unchanged.
DATA_DIR = Path(os.environ.get("PAPER3_DATA", BASE))
LIBRARY = DATA_DIR / "library"
EXPORTS = DATA_DIR / "exports"
PROMPTS_FILE = DATA_DIR / "prompts.json"

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 200 MB


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_meta(slug: str) -> dict:
    p = LIBRARY / slug / "metadata.json"
    if not p.exists():
        abort(404)
    return json.loads(p.read_text())


def _save_meta(slug: str, meta: dict) -> None:
    (LIBRARY / slug / "metadata.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False)
    )


def _load_highlights(slug: str) -> dict:
    p = LIBRARY / slug / "highlights.json"
    if not p.exists():
        return {"schema_version": 1, "highlights": []}
    return json.loads(p.read_text())


def _save_highlights(slug: str, hl: dict) -> None:
    (LIBRARY / slug / "highlights.json").write_text(
        json.dumps(hl, indent=2, ensure_ascii=False)
    )


def _load_prompts() -> list[dict]:
    try:
        return json.loads(PROMPTS_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []


# ---------------------------------------------------------------------------
# Structured literature-review notes
# ---------------------------------------------------------------------------
# These grouped fields mirror Nathan's literature-review template. One schema
# drives three things: the reader's notes side-panel, the per-paper Markdown
# export (the filled-in template), and the cross-paper review matrix columns.
# (key, label, placeholder/help)
REVIEW_GROUPS = [
    ("Summary", [
        ("problem", "Problem", "What gap or failure does this paper address?"),
        ("research_question", "Research Question", "What are they actually trying to answer?"),
        ("method", "Method", "How did they do it? Be specific — architecture, pipeline, prompts."),
        ("dataset", "Dataset", "Name · size · language(s) · domain · publicly available? (Yes/No/Partial)"),
        ("models_used", "Models Used", "List all LLMs, retrievers, embedders involved."),
        ("metrics", "Metrics", "What did they measure and how?"),
        ("main_findings", "Main Findings", "What actually came out of this? Be blunt."),
        ("limitations", "Limitations", "What did they admit? What did they miss?"),
    ]),
    ("Critical Notes (Nathan's Analysis)", [
        ("relevance", "Relevance to My Dissertation", "How does this connect to my research question?"),
        ("gaps", "Gaps / What This Leaves Open", "What does this fail to resolve that I could address?"),
        ("disagreements", "Disagreements / Weak Points", "Where is the evidence thin or the claims overreached?"),
        ("quotes", "Quotes / Passages to Cite", "> exact quote — page/section"),
    ]),
    ("Use in My Dissertation", [
        ("cite_where", "Where I can cite this", "Introduction / Literature Review / Methodology / Evaluation / Limitations"),
        ("cite_how", "How I should use it", "Support / contrast / critique / background / methodology reference"),
        ("takeaway", "One-sentence takeaway", "The single sentence this paper contributes to my dissertation."),
    ]),
    ("Connections", [
        ("connections", "Connections", "Links to other papers / themes: [[Paper Name]]"),
    ]),
]

# Flat lookups derived from the grouped schema
REVIEW_FIELDS = [(k, label) for _, fields in REVIEW_GROUPS for k, label, _ in fields]
REVIEW_KEYS = [k for k, _ in REVIEW_FIELDS]
REVIEW_LABELS = dict(REVIEW_FIELDS)

# The subset of review fields shown as columns in the cross-paper matrix
# (the full set lives in the per-paper Markdown export).
MATRIX_COLS = ["problem", "method", "dataset", "main_findings",
               "limitations", "relevance", "takeaway"]


def _review_dict(meta: dict) -> dict:
    """Return the review notes for a paper with every field present."""
    r = meta.get("review") or {}
    return {k: (r.get(k) or "") for k in REVIEW_KEYS}


def _all_papers() -> list[dict]:
    papers = []
    for meta_path in sorted(LIBRARY.glob("*/metadata.json")):
        try:
            m = json.loads(meta_path.read_text())
            m["_slug"] = meta_path.parent.name
            m["_has_warning"] = bool(m.get("parse_warnings"))
            papers.append(m)
        except (json.JSONDecodeError, OSError):
            continue
    return papers


EXPORTS.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Library view
# ---------------------------------------------------------------------------

@app.route("/")
def library():
    papers = _all_papers()
    sort = request.args.get("sort", "year")
    reverse = request.args.get("order", "desc") == "desc"
    if sort == "title":
        papers.sort(key=lambda p: p.get("title", "").lower(), reverse=reverse)
    else:
        papers.sort(key=lambda p: p.get("year") or 0, reverse=reverse)
    return render_template("library.html", papers=papers, sort=sort,
                           order="desc" if reverse else "asc")


# ---------------------------------------------------------------------------
# Corpus search
# ---------------------------------------------------------------------------

def _snippet(text: str, lo: int, hi: int, pad: int = 50) -> str:
    start = max(0, lo - pad)
    end = min(len(text), hi + pad)
    s = text[start:end].replace("\n", " ").strip()
    if start > 0:
        s = "…" + s
    if end < len(text):
        s = s + "…"
    return s


def _find_all(haystack: str, needle: str, limit: int = 3):
    """Yield (start, end) of up to `limit` case-insensitive matches."""
    hay = haystack.lower()
    nee = needle.lower()
    start = 0
    found = 0
    while found < limit:
        i = hay.find(nee, start)
        if i == -1:
            break
        yield i, i + len(needle)
        start = i + len(needle)
        found += 1


def _search_corpus(query: str) -> list[dict]:
    q = query.strip()
    results = []
    if not q:
        return results

    for meta in _all_papers():
        slug = meta["_slug"]
        matches = []

        # Title / abstract
        for field, label in (("title", "Title"), ("abstract", "Abstract")):
            val = meta.get(field) or ""
            for lo, hi in _find_all(val, q, limit=1):
                matches.append({"kind": label, "snippet": _snippet(val, lo, hi)})

        # Highlights + notes (the user's own annotations — surface these first)
        for hl in _load_highlights(slug).get("highlights", []):
            for field, label in (("text", "Highlight"), ("note", "Note")):
                val = hl.get(field) or ""
                for lo, hi in _find_all(val, q, limit=1):
                    matches.append({
                        "kind": label,
                        "page": hl.get("page"),
                        "section_id": hl.get("section_id"),
                        "snippet": _snippet(val, lo, hi),
                    })

        # Sections
        for sec in meta.get("sections", []):
            content = sec.get("content") or ""
            hits = list(_find_all(content, q))
            if hits:
                for lo, hi in hits:
                    matches.append({
                        "kind": "Section",
                        "label": sec.get("heading", ""),
                        "section_id": sec.get("id"),
                        "page": sec.get("page_start"),
                        "snippet": _snippet(content, lo, hi),
                    })

        if matches:
            results.append({
                "slug": slug,
                "title": meta.get("title") or "(untitled)",
                "year": meta.get("year"),
                "count": len(matches),
                "matches": matches[:8],
            })

    results.sort(key=lambda r: r["count"], reverse=True)
    return results


@app.route("/api/search")
def search():
    q = request.args.get("q", "")
    return jsonify({"query": q, "results": _search_corpus(q)})


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------

@app.route("/import", methods=["GET", "POST"])
def import_route():
    url = request.args.get("url") or request.form.get("url", "")
    error = None
    success_slug = None

    if request.method == "POST" or url:
        identifier = request.form.get("identifier") or url
        if identifier:
            try:
                paper_dir = dispatch_import(identifier.strip())
                if paper_dir:
                    return redirect(url_for("reader", slug=paper_dir.name))
                else:
                    # Manual fallback — pre-fill notes with the URL
                    return redirect(url_for("metadata_form", slug="_new") + f"?url={identifier}")
            except Exception as e:
                error = str(e)

    return render_template("import.html", url=url, error=error)


# ---------------------------------------------------------------------------
# Reader
# ---------------------------------------------------------------------------

@app.route("/paper/<slug>")
def reader(slug: str):
    meta = _load_meta(slug)
    highlights = _load_highlights(slug)
    prompts = _load_prompts()
    return render_template(
        "reader.html",
        meta=meta,
        slug=slug,
        highlights=highlights["highlights"],
        prompts=prompts,
        review=_review_dict(meta),
        review_groups=REVIEW_GROUPS,
    )


# ---------------------------------------------------------------------------
# Open original PDF
# ---------------------------------------------------------------------------

@app.route("/pdf/<slug>")
def serve_pdf(slug: str):
    pdf_path = LIBRARY / slug / "paper.pdf"
    if not pdf_path.exists():
        abort(404)
    return send_file(str(pdf_path), mimetype="application/pdf")


# ---------------------------------------------------------------------------
# Metadata form
# ---------------------------------------------------------------------------

@app.route("/metadata/<slug>", methods=["GET", "POST"])
def metadata_form(slug: str):
    if slug == "_new":
        meta = {
            "schema_version": 1,
            "id": "",
            "title": "",
            "authors": [],
            "year": None,
            "venue": "",
            "doi": None,
            "arxiv_id": None,
            "arxiv_version": None,
            "volume": None,
            "issue": None,
            "pages": None,
            "publisher": None,
            "abstract": "",
            "source_url": request.args.get("url", ""),
            "added_at": datetime.now(timezone.utc).isoformat(),
            "parse_warnings": [],
            "sections": [],
            "summary_card": {
                "key_contributions": "",
                "method_summary": "",
                "datasets_used": "",
                "main_results": "",
                "relevance_score": None,
                "notes": "",
            },
        }
    else:
        meta = _load_meta(slug)

    if request.method == "POST":
        f = request.form
        meta["title"] = f.get("title", "").strip()
        meta["authors"] = [a.strip() for a in f.get("authors", "").split(";") if a.strip()]
        try:
            meta["year"] = int(f.get("year", "")) or None
        except ValueError:
            meta["year"] = None
        meta["venue"] = f.get("venue", "").strip()
        meta["doi"] = f.get("doi", "").strip() or None
        meta["arxiv_id"] = f.get("arxiv_id", "").strip() or None
        meta["volume"] = f.get("volume", "").strip() or None
        meta["issue"] = f.get("issue", "").strip() or None
        meta["pages"] = f.get("pages", "").strip() or None
        meta["publisher"] = f.get("publisher", "").strip() or None
        meta["abstract"] = f.get("abstract", "").strip()

        sc = meta.setdefault("summary_card", {})
        sc["key_contributions"] = f.get("key_contributions", "")
        sc["method_summary"] = f.get("method_summary", "")
        sc["datasets_used"] = f.get("datasets_used", "")
        sc["main_results"] = f.get("main_results", "")
        try:
            sc["relevance_score"] = int(f.get("relevance_score", "")) or None
        except ValueError:
            sc["relevance_score"] = None
        sc["notes"] = f.get("notes", "")

        if slug == "_new":
            # Create new paper entry with manual PDF drop path
            from paper3 import make_slug, unique_slug, _init_highlights
            import shutil
            base_slug = make_slug(
                meta["authors"] or ["Unknown"],
                meta["year"] or "0000",
                meta["title"] or "paper",
            )
            slug = unique_slug(base_slug)
            meta["id"] = slug
            paper_dir = LIBRARY / slug
            paper_dir.mkdir(parents=True)
            _init_highlights(paper_dir)

        _save_meta(slug, meta)
        return redirect(url_for("reader", slug=slug))

    return render_template("metadata.html", meta=meta, slug=slug)


# ---------------------------------------------------------------------------
# Highlights API
# ---------------------------------------------------------------------------

@app.route("/api/highlights/<slug>", methods=["GET"])
def get_highlights(slug: str):
    return jsonify(_load_highlights(slug))


@app.route("/api/highlights/<slug>", methods=["POST"])
def create_highlight(slug: str):
    _load_meta(slug)  # 404 guard
    hl_store = _load_highlights(slug)
    body = request.get_json()

    hl_list = hl_store.get("highlights", [])
    existing_ids = {h["id"] for h in hl_list}
    n = len(hl_list) + 1
    while f"h-{n:03d}" in existing_ids:
        n += 1
    new_id = f"h-{n:03d}"

    # PDF-anchored highlight (schema v2) — page + text
    hl = {
        "id": new_id,
        "page": body.get("page", 1),
        "text": body.get("text", ""),
        "color": body.get("color", "yellow"),
        "note": body.get("note", ""),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    hl_list.append(hl)
    hl_store["highlights"] = hl_list
    _save_highlights(slug, hl_store)
    return jsonify(hl), 201


@app.route("/api/highlights/<slug>/<hl_id>", methods=["PATCH"])
def update_highlight(slug: str, hl_id: str):
    hl_store = _load_highlights(slug)
    body = request.get_json()
    hl_list = hl_store.get("highlights", [])
    for hl in hl_list:
        if hl["id"] == hl_id:
            if "note" in body:
                hl["note"] = body["note"]
            if "color" in body:
                hl["color"] = body["color"]
            _save_highlights(slug, hl_store)
            return jsonify(hl)
    abort(404)


@app.route("/api/highlights/<slug>/<hl_id>", methods=["DELETE"])
def delete_highlight(slug: str, hl_id: str):
    hl_store = _load_highlights(slug)
    hl_list = hl_store.get("highlights", [])
    hl_store["highlights"] = [h for h in hl_list if h["id"] != hl_id]
    _save_highlights(slug, hl_store)
    return "", 204


# ---------------------------------------------------------------------------
# Review notes API
# ---------------------------------------------------------------------------

@app.route("/api/review/<slug>", methods=["GET"])
def get_review(slug: str):
    meta = _load_meta(slug)
    return jsonify(_review_dict(meta))


@app.route("/api/review/<slug>", methods=["PATCH"])
def update_review(slug: str):
    """Merge the posted {field: value} pairs into the paper's review notes.

    Used by the reader's notes panel for debounced field-level autosave.
    """
    meta = _load_meta(slug)
    body = request.get_json() or {}
    review = meta.get("review") or {}
    for key, value in body.items():
        if key in REVIEW_KEYS:
            review[key] = value if value is None else str(value)
    meta["review"] = review
    _save_meta(slug, meta)
    return jsonify(_review_dict(meta))


# ---------------------------------------------------------------------------
# Per-paper review template export (filled-in Markdown)
# ---------------------------------------------------------------------------

def _review_markdown(meta: dict) -> str:
    """Render a paper's review notes as the filled-in literature-review template."""
    r = _review_dict(meta)
    authors = "; ".join(meta.get("authors") or [])
    doi = meta.get("doi") or meta.get("source_url") or ""
    L = [
        f"# {meta.get('title') or '(untitled)'}",
        "",
        "## Bibliographic Info",
        f"- **Authors:** {authors}",
        f"- **Year:** {meta.get('year') or ''}",
        f"- **Venue/Journal:** {meta.get('venue') or ''}",
        f"- **DOI/URL:** {doi}",
        "",
        "---",
        "",
    ]
    # Summary fields are flat ## sections (matching the template).
    for key, label, _ in dict(REVIEW_GROUPS)["Summary"]:
        L += [f"## {label}", r[key], ""]

    # Analytical groups: a ## group heading with ### sub-fields, divider above.
    for group_name in ("Critical Notes (Nathan's Analysis)", "Use in My Dissertation"):
        L += ["---", "", f"## {group_name}", ""]
        for key, label, _ in dict(REVIEW_GROUPS)[group_name]:
            L += [f"### {label}", r[key], ""]

    # Connections sits directly under "Use in My Dissertation" (no divider).
    for key, label, _ in dict(REVIEW_GROUPS)["Connections"]:
        L += [f"## {label}", r[key], ""]

    return "\n".join(L).rstrip() + "\n"


@app.route("/export/review/<slug>.md")
def export_review_md(slug: str):
    meta = _load_meta(slug)
    out = EXPORTS / f"{slug}_review.md"
    out.write_text(_review_markdown(meta), encoding="utf-8")
    return send_from_directory(str(EXPORTS), out.name, as_attachment=True)


@app.route("/api/review/<slug>/markdown")
def review_md_text(slug: str):
    """Return the filled template as text for clipboard copy."""
    meta = _load_meta(slug)
    return jsonify({"markdown": _review_markdown(meta)})


# ---------------------------------------------------------------------------
# Re-parse
# ---------------------------------------------------------------------------

@app.route("/api/reparse/<slug>", methods=["POST"])
def reparse(slug: str):
    from parse import parse_pdf
    pdf_path = LIBRARY / slug / "paper.pdf"
    if not pdf_path.exists():
        return jsonify({"error": "no PDF"}), 400

    meta = _load_meta(slug)
    old_sections = {s["id"]: s for s in meta.get("sections", [])}
    sections, warnings = parse_pdf(pdf_path)

    # Re-anchor highlights
    hl_store = _load_highlights(slug)
    new_sections_map = {s["id"]: s for s in sections}
    orphaned = []
    for hl in hl_store.get("highlights", []):
        sid = hl["section_id"]
        if sid in new_sections_map and sid in old_sections:
            old_content = old_sections[sid]["content"]
            new_content = new_sections_map[sid]["content"]
            new_start, new_end, ratio = _reanchor(
                old_content, new_content, hl["start"], hl["end"]
            )
            if ratio >= 0.85:
                hl["start"] = new_start
                hl["end"] = new_end
            else:
                hl["orphaned"] = True
                orphaned.append(hl["id"])
        else:
            hl["orphaned"] = True
            orphaned.append(hl["id"])
    _save_highlights(slug, hl_store)

    # Merge: only overwrite sections and parse_warnings
    meta["sections"] = sections
    meta["parse_warnings"] = warnings
    _save_meta(slug, meta)

    return jsonify({"sections": len(sections), "warnings": warnings, "orphaned": orphaned})


def _reanchor(old: str, new: str, start: int, end: int) -> tuple[int, int, float]:
    snippet = old[start:end]
    matcher = difflib.SequenceMatcher(None, old, new)
    best_start, best_end, best_ratio = start, end, 0.0

    # Find the closest matching block in new content
    for block in matcher.get_matching_blocks():
        a, b, size = block
        if size == 0:
            continue
        # Check if our snippet overlaps this block
        if a <= start < a + size or a < end <= a + size:
            offset = b - a
            new_start = max(0, start + offset)
            new_end = min(len(new), end + offset)
            candidate = new[new_start:new_end]
            ratio = difflib.SequenceMatcher(None, snippet, candidate).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_start, best_end = new_start, new_end

    if best_ratio == 0.0:
        # Full substring search fallback
        m = difflib.SequenceMatcher(None, snippet, new)
        match = m.find_longest_match(0, len(snippet), 0, len(new))
        if match.size > 0:
            best_start = match.b
            best_end = match.b + len(snippet)
            best_ratio = difflib.SequenceMatcher(None, snippet, new[best_start:best_end]).ratio()

    return best_start, best_end, best_ratio


# ---------------------------------------------------------------------------
# Citations
# ---------------------------------------------------------------------------

@app.route("/api/cite/<slug>")
def cite(slug: str):
    meta = _load_meta(slug)
    return jsonify({
        "bibtex": citations.bibtex(meta),
        "apa": citations.apa(meta),
    })


# ---------------------------------------------------------------------------
# Reference export
# ---------------------------------------------------------------------------

@app.route("/export/references", methods=["POST"])
def export_references():
    selected = request.form.getlist("slugs") or [p["_slug"] for p in _all_papers()]
    bib_lines = []
    apa_lines = []
    papers = []
    for slug in selected:
        try:
            meta = _load_meta(slug)
            papers.append(meta)
        except Exception:
            continue
    papers.sort(key=lambda m: (m.get("authors") or [""])[0].split()[-1].lower())

    for meta in papers:
        bib_lines.append(citations.bibtex(meta))
        apa_lines.append(citations.apa(meta))

    bib_text = "\n\n".join(bib_lines)
    apa_text = "\n\n".join(apa_lines)

    (EXPORTS / "references.bib").write_text(bib_text, encoding="utf-8")
    (EXPORTS / "references_apa.txt").write_text(apa_text, encoding="utf-8")

    return jsonify({
        "bib_path": str(EXPORTS / "references.bib"),
        "apa_path": str(EXPORTS / "references_apa.txt"),
        "count": len(papers),
    })


@app.route("/export/references.bib")
def download_bib():
    return send_from_directory(str(EXPORTS), "references.bib", as_attachment=True)


@app.route("/export/references_apa.txt")
def download_apa():
    return send_from_directory(str(EXPORTS), "references_apa.txt", as_attachment=True)


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------

@app.route("/export/csv/<slug>")
def export_csv(slug: str):
    meta = _load_meta(slug)
    row = _meta_to_csv_row(meta)
    filename = f"{slug}_manifest_row.csv"
    out_path = EXPORTS / filename
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["title", "authors", "year", "venue", "doi", "relevance_score", "notes"],
            quoting=csv.QUOTE_ALL,
        )
        writer.writeheader()
        writer.writerow(row)
    return send_from_directory(str(EXPORTS), filename, as_attachment=True)


@app.route("/api/csv/<slug>")
def csv_row_text(slug: str):
    """Return CSV row text for clipboard copy."""
    meta = _load_meta(slug)
    row = _meta_to_csv_row(meta)
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=["title", "authors", "year", "venue", "doi", "relevance_score", "notes"],
        quoting=csv.QUOTE_ALL,
    )
    writer.writerow(row)
    return jsonify({"csv": buf.getvalue().strip()})


def _meta_to_csv_row(meta: dict) -> dict:
    sc = meta.get("summary_card") or {}
    return {
        "title": meta.get("title", ""),
        "authors": "; ".join(meta.get("authors") or []),
        "year": meta.get("year", ""),
        "venue": meta.get("venue", ""),
        "doi": meta.get("doi", ""),
        "relevance_score": sc.get("relevance_score", ""),
        "notes": sc.get("notes", ""),
    }


# ---------------------------------------------------------------------------
# Review matrix
# ---------------------------------------------------------------------------

# Cross-paper matrix columns, drawn from the structured review notes.
MATRIX_FIELDS = [(key, REVIEW_LABELS[key]) for key in MATRIX_COLS]


def _matrix_rows(slugs: list[str] | None = None) -> list[dict]:
    papers = _all_papers()
    if slugs:
        wanted = set(slugs)
        papers = [p for p in papers if p["_slug"] in wanted]
    papers.sort(key=lambda p: p.get("year") or 0, reverse=True)
    rows = []
    for meta in papers:
        sc = meta.get("summary_card") or {}
        review = _review_dict(meta)
        rows.append({
            "slug": meta["_slug"],
            "title": meta.get("title") or "(untitled)",
            "authors": meta.get("authors") or [],
            "year": meta.get("year"),
            "relevance_score": sc.get("relevance_score"),
            "fields": {key: review[key] for key, _ in MATRIX_FIELDS},
        })
    return rows


@app.route("/matrix")
def matrix():
    rows = _matrix_rows()
    return render_template("matrix.html", rows=rows, fields=MATRIX_FIELDS)


@app.route("/export/matrix.md")
def export_matrix_md():
    rows = _matrix_rows(_slugs_param())
    headers = ["Paper", "Year"] + [label for _, label in MATRIX_FIELDS] + ["Relevance"]
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        cells = [r["title"], str(r["year"] or "")]
        cells += [_md_cell(r["fields"][key]) for key, _ in MATRIX_FIELDS]
        cells.append("" if r["relevance_score"] is None else str(r["relevance_score"]))
        lines.append("| " + " | ".join(cells) + " |")
    out = EXPORTS / "review_matrix.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return send_from_directory(str(EXPORTS), "review_matrix.md", as_attachment=True)


@app.route("/export/matrix.csv")
def export_matrix_csv():
    rows = _matrix_rows(_slugs_param())
    out = EXPORTS / "review_matrix.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, quoting=csv.QUOTE_ALL)
        writer.writerow(["title", "year", "authors"]
                        + [key for key, _ in MATRIX_FIELDS] + ["relevance_score"])
        for r in rows:
            writer.writerow(
                [r["title"], r["year"] or "", "; ".join(r["authors"])]
                + [r["fields"][key] for key, _ in MATRIX_FIELDS]
                + ["" if r["relevance_score"] is None else r["relevance_score"]]
            )
    return send_from_directory(str(EXPORTS), "review_matrix.csv", as_attachment=True)


def _slugs_param() -> list[str] | None:
    raw = request.args.get("slugs", "").strip()
    return [s for s in raw.split(",") if s] or None


def _md_cell(text: str) -> str:
    return (text or "").replace("\n", " ").replace("|", "\\|").strip()


# ---------------------------------------------------------------------------
# Static files
# ---------------------------------------------------------------------------

@app.route("/static/<path:filename>")
def static_files(filename: str):
    return send_from_directory("static", filename)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("paper3 running at http://localhost:8123")
    app.run(host="127.0.0.1", port=8123, debug=False)
