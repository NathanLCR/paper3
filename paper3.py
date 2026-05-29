#!/usr/bin/env python3
"""paper3 ingestion CLI.

Usage:
    python paper3.py --arxiv 1706.03762
    python paper3.py --doi 10.18653/v1/2021.acl-long.1
    python paper3.py path/to/paper.pdf
"""

import argparse
import json
import re
import shutil
import string
import sys
import unicodedata
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

import arxiv
import httpx

import rc
from parse import parse_pdf

LIBRARY = Path(__file__).parent / "library"
SERVER_URL = "http://localhost:8123"

STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "and", "or",
    "but", "is", "are", "was", "were", "be", "been", "being", "it", "its",
    "with", "by", "from", "that", "this", "which", "as", "not",
}


# ---------------------------------------------------------------------------
# Slug helpers
# ---------------------------------------------------------------------------

def _ascii_fold(text: str) -> str:
    """Normalize unicode → ASCII (ü→u, é→e, etc.)."""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c) and ord(c) < 128)


def _first_nonstop_word(title: str) -> str:
    words = re.split(r"[\s\-_]+", title)
    for w in words:
        # strip leading punctuation/numbers
        clean = re.sub(r"^[^A-Za-z]+", "", w)
        if clean and clean.lower() not in STOPWORDS:
            return clean.capitalize()
    # fallback: first alphabetic word regardless of stopword status
    for w in words:
        clean = re.sub(r"^[^A-Za-z]+", "", w)
        if clean:
            return clean.capitalize()
    return "Unknown"


def make_slug(authors: list[str], year: int | str, title: str) -> str:
    last = _ascii_fold(authors[0].split()[-1]) if authors else "Unknown"
    last = re.sub(r"[^A-Za-z0-9]", "", last)
    word = _ascii_fold(_first_nonstop_word(title))
    word = re.sub(r"[^A-Za-z0-9]", "", word)
    return f"{last}{year}_{word}"


def unique_slug(base: str) -> str:
    LIBRARY.mkdir(exist_ok=True)
    if not (LIBRARY / base).exists():
        return base
    for letter in string.ascii_lowercase:
        candidate = f"{base}_{letter}"
        if not (LIBRARY / candidate).exists():
            return candidate
    raise RuntimeError(f"Could not disambiguate slug for {base}")


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------

def _norm_arxiv(arxiv_id: str) -> str:
    """Strip version suffix and .pdf."""
    aid = re.sub(r"\.pdf$", "", arxiv_id, flags=re.I)
    aid = re.sub(r"v\d+$", "", aid)
    return aid.strip()


def find_existing(arxiv_id: str | None, doi: str | None) -> Path | None:
    for meta_path in LIBRARY.glob("*/metadata.json"):
        try:
            m = json.loads(meta_path.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if arxiv_id and m.get("arxiv_id"):
            if _norm_arxiv(m["arxiv_id"]) == _norm_arxiv(arxiv_id):
                return meta_path.parent
        if doi and m.get("doi"):
            if m["doi"].lower().rstrip("/") == doi.lower().rstrip("/"):
                return meta_path.parent
    return None


# ---------------------------------------------------------------------------
# arXiv import
# ---------------------------------------------------------------------------

def _normalize_arxiv_id(raw: str) -> str:
    """Strip .pdf, version; accept old-style category IDs."""
    aid = re.sub(r"\.pdf$", "", raw.strip(), flags=re.I)
    aid = re.sub(r"v\d+$", "", aid)
    return aid


def import_arxiv(raw_id: str, pdf_src: Path | None = None) -> Path:
    arxiv_id = _normalize_arxiv_id(raw_id)

    existing = find_existing(arxiv_id, None)
    if existing:
        print(f"Already in library: {existing.name}")
        return existing

    print(f"Fetching arXiv metadata for {arxiv_id}...")
    client = arxiv.Client()
    results = list(client.results(arxiv.Search(id_list=[arxiv_id])))
    if not results:
        raise ValueError(f"arXiv ID not found: {arxiv_id}")

    r = results[0]
    authors = [str(a) for a in r.authors]
    year = r.published.year
    title = r.title.strip()

    # Extract arxiv version from entry_id URL
    version_match = re.search(r"v(\d+)$", r.entry_id)
    arxiv_version = f"v{version_match.group(1)}" if version_match else None

    doi = r.doi or f"10.48550/arXiv.{arxiv_id}"

    slug = unique_slug(make_slug(authors, year, title))
    paper_dir = LIBRARY / slug
    paper_dir.mkdir(parents=True)

    if pdf_src:
        shutil.copy(pdf_src, paper_dir / "paper.pdf")
    else:
        print("Downloading PDF...")
        r.download_pdf(dirpath=str(paper_dir), filename="paper.pdf")

    print("Parsing PDF...")
    sections, warnings = parse_pdf(paper_dir / "paper.pdf")

    meta = {
        "schema_version": 1,
        "id": slug,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": getattr(r, "journal_ref", None) or "",
        "doi": doi,
        "arxiv_id": arxiv_id,
        "arxiv_version": arxiv_version,
        "volume": None,
        "issue": None,
        "pages": None,
        "publisher": None,
        "abstract": r.summary.strip(),
        "source_url": r.entry_id,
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
# DOI import
# ---------------------------------------------------------------------------

def import_doi(doi: str, pdf_src: Path | None = None) -> Path:
    doi = doi.strip()

    # Re-route arXiv DOIs
    if re.match(r"10\.48550/arXiv\.", doi, re.I):
        arxiv_id = doi.split("arXiv.", 1)[1]
        return import_arxiv(arxiv_id, pdf_src)

    existing = find_existing(None, doi)
    if existing:
        print(f"Already in library: {existing.name}")
        return existing

    print(f"Fetching CrossRef metadata for {doi}...")
    resp = httpx.get(
        f"https://api.crossref.org/works/{doi}",
        headers={"User-Agent": "paper3/0.1 (mailto:paper3@local)"},
        follow_redirects=True,
        timeout=15,
    )
    resp.raise_for_status()
    msg = resp.json()["message"]

    title = (msg.get("title") or [""])[0].strip()
    authors_raw = msg.get("author") or []
    authors = [
        f"{a.get('given', '')} {a.get('family', '')}".strip()
        for a in authors_raw
    ]
    date_parts = (msg.get("published") or msg.get("published-print") or {}).get("date-parts", [[]])
    year = date_parts[0][0] if date_parts and date_parts[0] else None
    venue = (msg.get("container-title") or [""])[0].strip()
    volume = msg.get("volume")
    issue = msg.get("issue")
    pages = msg.get("page")
    publisher = msg.get("publisher")

    slug = unique_slug(make_slug(authors, year or "0000", title))
    paper_dir = LIBRARY / slug
    paper_dir.mkdir(parents=True)

    # Try to obtain PDF
    pdf_path = paper_dir / "paper.pdf"
    if pdf_src:
        shutil.copy(pdf_src, pdf_path)
    else:
        email = rc.require_email()
        pdf_obtained = False
        if email:
            pdf_obtained = _try_unpaywall(doi, email, pdf_path)
        if not pdf_obtained:
            print(f"Could not obtain PDF automatically.")
            print(f"Please copy the PDF to: {pdf_path}")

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
        "abstract": (msg.get("abstract") or "").strip(),
        "source_url": f"https://doi.org/{doi}",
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


def _try_unpaywall(doi: str, email: str, dest: Path) -> bool:
    try:
        resp = httpx.get(
            f"https://api.unpaywall.org/v2/{doi}",
            params={"email": email},
            follow_redirects=True,
            timeout=10,
        )
        if resp.status_code != 200:
            return False
        data = resp.json()
        loc = data.get("best_oa_location") or {}
        url = loc.get("url_for_pdf") or loc.get("url")
        if not url:
            return False
        # Validate it's actually a PDF
        head = httpx.head(url, follow_redirects=True, timeout=10)
        ct = head.headers.get("content-type", "")
        if "pdf" not in ct.lower():
            return False
        pdf_bytes = httpx.get(url, follow_redirects=True, timeout=30).content
        dest.write_bytes(pdf_bytes)
        return True
    except Exception as e:
        print(f"Unpaywall lookup failed: {e}")
        return False


# ---------------------------------------------------------------------------
# Manual PDF drop
# ---------------------------------------------------------------------------

def import_pdf(pdf_path: Path) -> Path:
    pdf_path = pdf_path.resolve()
    if not pdf_path.exists():
        raise FileNotFoundError(pdf_path)

    print("Parsing PDF...")
    sections, warnings = parse_pdf(pdf_path)

    # Use filename as temporary slug; user will fix in the form
    stem = re.sub(r"[^A-Za-z0-9_]", "", pdf_path.stem)[:40] or "paper"
    slug = unique_slug(stem)
    paper_dir = LIBRARY / slug
    paper_dir.mkdir(parents=True)
    shutil.copy(pdf_path, paper_dir / "paper.pdf")

    meta = {
        "schema_version": 1,
        "id": slug,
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
        "source_url": str(pdf_path),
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
    print(f"Created: {slug}")
    print(f"Opening metadata form at {SERVER_URL}/metadata/{slug}")
    webbrowser.open(f"{SERVER_URL}/metadata/{slug}")
    return paper_dir


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_meta(paper_dir: Path, meta: dict) -> None:
    (paper_dir / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))


def _init_highlights(paper_dir: Path) -> None:
    hl_path = paper_dir / "highlights.json"
    if not hl_path.exists():
        hl_path.write_text(json.dumps({"schema_version": 1, "highlights": []}, indent=2))


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="paper3 ingestion CLI")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--arxiv", metavar="ID", help="Import by arXiv ID")
    group.add_argument("--doi", metavar="DOI", help="Import by DOI")
    parser.add_argument("pdf", nargs="?", metavar="PDF", help="Import a local PDF file")
    args = parser.parse_args()

    try:
        if args.arxiv:
            paper_dir = import_arxiv(args.arxiv)
            print(f"Open: {SERVER_URL}/paper/{paper_dir.name}")
        elif args.doi:
            paper_dir = import_doi(args.doi)
            print(f"Open: {SERVER_URL}/paper/{paper_dir.name}")
        elif args.pdf:
            import_pdf(Path(args.pdf))
        else:
            parser.print_help()
            sys.exit(1)
    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
