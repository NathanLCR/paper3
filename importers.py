"""URL-based importers: OpenReview, ACL Anthology, PMLR, and the /import router."""

import io
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import bibtexparser
import httpx

from paper3 import (
    import_arxiv, import_doi, import_pdf,
    make_slug, unique_slug, find_existing,
    _write_meta, _init_highlights,
    LIBRARY,
)
from parse import parse_pdf

import json
from datetime import datetime, timezone


# ---------------------------------------------------------------------------
# URL normalisation + routing
# ---------------------------------------------------------------------------

def route_url(url: str) -> tuple[str, str]:
    """Return (importer_name, key) for a URL.

    importer_name is one of: arxiv, doi, openreview, acl, pmlr, manual
    """
    parsed = urlparse(url)
    host = parsed.netloc.lower().lstrip("www.")
    path = parsed.path.rstrip("/")
    query = parsed.query

    # arXiv
    if host in ("arxiv.org",):
        m = re.match(r"/abs/(.+)", path) or re.match(r"/pdf/(.+)", path)
        if m:
            return "arxiv", m.group(1).rstrip("/")

    # DOI
    if host in ("doi.org", "dx.doi.org"):
        doi = path.lstrip("/")
        return "doi", doi

    # OpenReview
    if host == "openreview.net":
        m = re.search(r"[?&]id=([^&]+)", query)
        if m:
            return "openreview", m.group(1)

    # ACL Anthology
    if host == "aclanthology.org":
        acl_id = path.lstrip("/").rstrip("/")
        return "acl", acl_id

    # PMLR
    if host == "proceedings.mlr.press":
        return "pmlr", url

    return "manual", url


def dispatch_import(url: str) -> Path:
    """Import a paper from a URL, routing to the right importer."""
    importer, key = route_url(url)
    if importer == "arxiv":
        return import_arxiv(key)
    if importer == "doi":
        return import_doi(key)
    if importer == "openreview":
        return import_openreview(key)
    if importer == "acl":
        return import_acl(key)
    if importer == "pmlr":
        return import_pmlr(key)
    # manual — return None so the server can redirect to the form
    return None


# ---------------------------------------------------------------------------
# OpenReview
# ---------------------------------------------------------------------------

def import_openreview(note_id: str) -> Path:
    existing = find_existing(None, None)  # no arxiv/doi yet; check after fetch

    print(f"Fetching OpenReview metadata for {note_id}...")
    resp = httpx.get(
        f"https://api2.openreview.net/notes",
        params={"id": note_id},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    notes = data.get("notes") or []
    if not notes:
        raise ValueError(f"OpenReview note not found: {note_id}")
    note = notes[0]
    content = note.get("content", {})

    def _val(field):
        v = content.get(field, "")
        return v.get("value", "") if isinstance(v, dict) else v

    title = _val("title")
    abstract = _val("abstract")
    authors_raw = _val("authors") or []
    if isinstance(authors_raw, dict):
        authors_raw = authors_raw.get("value", [])
    authors = [str(a) for a in authors_raw]
    venue = _val("venue") or _val("venueid") or ""
    year_match = re.search(r"\b(20\d{2})\b", venue)
    year = int(year_match.group(1)) if year_match else None

    doi = _val("doi") or None

    slug = unique_slug(make_slug(authors, year or "0000", title))
    paper_dir = LIBRARY / slug
    paper_dir.mkdir(parents=True)

    # Download PDF
    pdf_url = f"https://openreview.net/pdf?id={note_id}"
    pdf_path = paper_dir / "paper.pdf"
    print("Downloading PDF from OpenReview...")
    _download_pdf(pdf_url, pdf_path)

    sections, warnings = [], ["no-pdf"]
    if pdf_path.exists():
        print("Parsing PDF...")
        sections, warnings = parse_pdf(pdf_path)

    meta = {
        "schema_version": 1,
        "id": slug,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi,
        "arxiv_id": None,
        "arxiv_version": None,
        "volume": None,
        "issue": None,
        "pages": None,
        "publisher": None,
        "abstract": abstract,
        "source_url": f"https://openreview.net/forum?id={note_id}",
        "added_at": datetime.now(timezone.utc).isoformat(),
        "parse_warnings": warnings,
        "sections": sections,
        "summary_card": {
            "key_contributions": "",
            "method_summary": "",
            "datasets_used": "",
            "main_results": "",
            "relevance_score": None,
            "notes": "",
        },
    }
    _write_meta(paper_dir, meta)
    _init_highlights(paper_dir)
    print(f"Imported: {slug}")
    return paper_dir


# ---------------------------------------------------------------------------
# ACL Anthology
# ---------------------------------------------------------------------------

def import_acl(acl_id: str) -> Path:
    # Normalise: strip .pdf suffix if present
    acl_id = re.sub(r"\.pdf$", "", acl_id, flags=re.I)

    bib_url = f"https://aclanthology.org/{acl_id}.bib"
    pdf_url = f"https://aclanthology.org/{acl_id}.pdf"

    print(f"Fetching ACL Anthology BibTeX for {acl_id}...")
    resp = httpx.get(bib_url, follow_redirects=True, timeout=15)
    resp.raise_for_status()

    bib_db = bibtexparser.loads(resp.text)
    if not bib_db.entries:
        raise ValueError(f"No BibTeX entry found for ACL ID: {acl_id}")
    entry = bib_db.entries[0]

    title = entry.get("title", "").strip("{}")
    authors_raw = entry.get("author", "")
    authors = [a.strip() for a in re.split(r"\s+and\s+", authors_raw)]
    # Convert "Last, First" → "First Last"
    authors = [_flip_name(a) for a in authors if a]
    year_str = entry.get("year", "0")
    try:
        year = int(year_str)
    except ValueError:
        year = None
    venue = entry.get("booktitle") or entry.get("journal") or ""
    doi = entry.get("doi") or None
    volume = entry.get("volume")
    issue = entry.get("number")
    pages = entry.get("pages")
    publisher = entry.get("publisher")

    existing = find_existing(None, doi) if doi else None
    if existing:
        print(f"Already in library: {existing.name}")
        return existing

    slug = unique_slug(make_slug(authors, year or "0000", title))
    paper_dir = LIBRARY / slug
    paper_dir.mkdir(parents=True)

    pdf_path = paper_dir / "paper.pdf"
    print("Downloading PDF from ACL Anthology...")
    _download_pdf(pdf_url, pdf_path)

    sections, warnings = [], ["no-pdf"]
    if pdf_path.exists():
        print("Parsing PDF...")
        sections, warnings = parse_pdf(pdf_path)

    meta = {
        "schema_version": 1,
        "id": slug,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi,
        "arxiv_id": None,
        "arxiv_version": None,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "publisher": publisher,
        "abstract": entry.get("abstract", ""),
        "source_url": f"https://aclanthology.org/{acl_id}",
        "added_at": datetime.now(timezone.utc).isoformat(),
        "parse_warnings": warnings,
        "sections": sections,
        "summary_card": {
            "key_contributions": "",
            "method_summary": "",
            "datasets_used": "",
            "main_results": "",
            "relevance_score": None,
            "notes": "",
        },
    }
    _write_meta(paper_dir, meta)
    _init_highlights(paper_dir)
    print(f"Imported: {slug}")
    return paper_dir


def _flip_name(name: str) -> str:
    """Convert 'Last, First' → 'First Last'; passthrough 'First Last'."""
    if "," in name:
        parts = [p.strip() for p in name.split(",", 1)]
        return f"{parts[1]} {parts[0]}"
    return name


# ---------------------------------------------------------------------------
# PMLR
# ---------------------------------------------------------------------------

def import_pmlr(url: str) -> Path:
    print(f"Fetching PMLR page: {url}...")
    resp = httpx.get(url, follow_redirects=True, timeout=15)
    resp.raise_for_status()
    html = resp.text

    def _meta(name: str) -> str:
        m = re.search(rf'<meta[^>]+name=["\']?{name}["\']?[^>]+content=["\']([^"\']+)', html, re.I)
        if m:
            return m.group(1).strip()
        m = re.search(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']?{name}["\']?', html, re.I)
        return m.group(1).strip() if m else ""

    def _metas(name: str) -> list[str]:
        return re.findall(rf'<meta[^>]+name=["\']?{name}["\']?[^>]+content=["\']([^"\']+)', html, re.I)

    title = _meta("citation_title")
    authors = _metas("citation_author") or [_meta("citation_author")]
    authors = [a for a in authors if a]
    year_str = _meta("citation_publication_date")[:4] if _meta("citation_publication_date") else ""
    try:
        year = int(year_str)
    except ValueError:
        year = None
    pdf_url = _meta("citation_pdf_url")
    venue = _meta("citation_conference_title") or _meta("citation_journal_title") or ""
    doi = _meta("citation_doi") or None

    if not title:
        raise ValueError(f"Could not extract metadata from PMLR page: {url}")

    existing = find_existing(None, doi) if doi else None
    if existing:
        print(f"Already in library: {existing.name}")
        return existing

    slug = unique_slug(make_slug(authors, year or "0000", title))
    paper_dir = LIBRARY / slug
    paper_dir.mkdir(parents=True)

    pdf_path = paper_dir / "paper.pdf"
    if pdf_url:
        print("Downloading PDF from PMLR...")
        _download_pdf(pdf_url, pdf_path)

    sections, warnings = [], ["no-pdf"]
    if pdf_path.exists():
        print("Parsing PDF...")
        sections, warnings = parse_pdf(pdf_path)

    meta = {
        "schema_version": 1,
        "id": slug,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi,
        "arxiv_id": None,
        "arxiv_version": None,
        "volume": None,
        "issue": None,
        "pages": None,
        "publisher": None,
        "abstract": "",
        "source_url": url,
        "added_at": datetime.now(timezone.utc).isoformat(),
        "parse_warnings": warnings,
        "sections": sections,
        "summary_card": {
            "key_contributions": "",
            "method_summary": "",
            "datasets_used": "",
            "main_results": "",
            "relevance_score": None,
            "notes": "",
        },
    }
    _write_meta(paper_dir, meta)
    _init_highlights(paper_dir)
    print(f"Imported: {slug}")
    return paper_dir


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _download_pdf(url: str, dest: Path) -> bool:
    try:
        r = httpx.get(url, follow_redirects=True, timeout=30)
        if "pdf" in r.headers.get("content-type", "").lower() or url.endswith(".pdf"):
            dest.write_bytes(r.content)
            return True
    except Exception as e:
        print(f"PDF download failed: {e}")
    return False
