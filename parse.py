"""PDF → sections via pymupdf4llm. H1-only split with multi-format fallback."""

import re
from pathlib import Path

# Matches markdown H1/H2 headings: "# Title" or "## Title"
_RE_MD_HEADING = re.compile(r"^#{1,2}\s+(.+)$", re.MULTILINE)

# Matches numbered top-level bold sections: "**1** **Introduction**"
# or "**1** **Introduction**" or "**Abstract**" (no number)
# Top-level = single integer section number, not "3.1"
_RE_BOLD_SECTION = re.compile(
    r"^\*\*(\d+)\*\*\s+\*\*([^*]+)\*\*\s*$",
    re.MULTILINE,
)

# Standalone bold heading with no number: "**Abstract**", "**References**"
_RE_BOLD_PLAIN = re.compile(
    r"^\*\*([A-Z][A-Za-z ]{2,40})\*\*\s*$",
    re.MULTILINE,
)


def parse_pdf(pdf_path: Path) -> tuple[list[dict], list[str]]:
    import pymupdf4llm

    md_pages: list[dict] = pymupdf4llm.to_markdown(str(pdf_path), page_chunks=True)
    full_md = "\n\n".join(p["text"] for p in md_pages)
    pages_by_char = _build_char_page_map(md_pages)

    # Try markdown headings first
    sections = _split_by_pattern(full_md, _md_matches(full_md), pages_by_char)
    if len(sections) >= 3:
        return sections, _check_warnings(sections)

    # Fallback: numbered bold headings (arXiv two-column style)
    sections = _split_by_pattern(full_md, _bold_num_matches(full_md), pages_by_char)
    if len(sections) >= 3:
        return sections, _check_warnings(sections)

    # Fallback: any standalone bold heading
    sections = _split_by_pattern(full_md, _bold_plain_matches(full_md), pages_by_char)
    if len(sections) >= 3:
        return sections, _check_warnings(sections)

    # Give up — return whole text as one block
    sections = _whole_doc_section(full_md, pages_by_char)
    return sections, _check_warnings(sections)


# ---------------------------------------------------------------------------
# Match extractors — each returns list of (start, end, heading) tuples
# ---------------------------------------------------------------------------

def _md_matches(md: str) -> list[tuple[int, int, str]]:
    out = []
    for m in _RE_MD_HEADING.finditer(md):
        heading = m.group(1).strip().strip("*").strip()
        out.append((m.start(), m.end(), heading))
    return out


def _bold_num_matches(md: str) -> list[tuple[int, int, str]]:
    """Top-level numbered bold headings only (single integer, not 3.1)."""
    out = []
    for m in _RE_BOLD_SECTION.finditer(md):
        heading = m.group(2).strip()
        out.append((m.start(), m.end(), heading))
    # Prepend **Abstract** if found before first numbered section
    for m in _RE_BOLD_PLAIN.finditer(md):
        label = m.group(1).strip()
        if label.lower() in ("abstract", "references", "acknowledgements",
                              "acknowledgments", "conclusion", "appendix"):
            pos = m.start()
            # Only add if not already covered
            if not any(s <= pos <= e for s, e, _ in out):
                out.append((pos, m.end(), label))
    return sorted(out, key=lambda x: x[0])


def _bold_plain_matches(md: str) -> list[tuple[int, int, str]]:
    out = []
    for m in _RE_BOLD_PLAIN.finditer(md):
        label = m.group(1).strip()
        # Skip author names etc — require at least one of these common headings
        if any(kw in label.lower() for kw in (
            "abstract", "introduction", "method", "result", "discussion",
            "conclusion", "related", "experiment", "background", "reference",
            "approach", "model", "training", "evaluation", "analysis",
            "implementation", "dataset", "baseline", "appendix",
        )):
            out.append((m.start(), m.end(), label))
    return out


# ---------------------------------------------------------------------------
# Core splitter
# ---------------------------------------------------------------------------

def _split_by_pattern(
    md: str, matches: list[tuple[int, int, str]], pages_by_char: list
) -> list[dict]:
    sections = []

    # Pre-heading preamble
    if matches and matches[0][0] > 0:
        pre = md[: matches[0][0]].strip()
        if pre:
            sections.append({
                "id": f"sec-{len(sections)+1:02d}",
                "heading": "Preamble",
                "level": 1,
                "content": pre,
                "page_start": _page_for_offset(pages_by_char, 0),
            })

    if not matches:
        return sections

    for i, (m_start, m_end, heading) in enumerate(matches):
        content_start = m_end
        content_end = matches[i + 1][0] if i + 1 < len(matches) else len(md)
        content = md[content_start:content_end].strip()
        sections.append({
            "id": f"sec-{len(sections)+1:02d}",
            "heading": heading,
            "level": 1,
            "content": content,
            "page_start": _page_for_offset(pages_by_char, m_start),
        })

    return sections


def _whole_doc_section(md: str, pages_by_char: list) -> list[dict]:
    return [{
        "id": "sec-01",
        "heading": "Full text",
        "level": 1,
        "content": md.strip(),
        "page_start": 1,
    }]


# ---------------------------------------------------------------------------
# Page map helpers
# ---------------------------------------------------------------------------

def _build_char_page_map(md_pages: list[dict]) -> list[tuple[int, int, int]]:
    mapping = []
    offset = 0
    for i, page in enumerate(md_pages):
        text = page["text"]
        end = offset + len(text) + 2
        mapping.append((offset, end, i + 1))
        offset = end
    return mapping


def _page_for_offset(mapping: list, offset: int) -> int:
    for start, end, page in mapping:
        if start <= offset < end:
            return page
    return mapping[-1][2] if mapping else 1


# ---------------------------------------------------------------------------
# Warning checks
# ---------------------------------------------------------------------------

def _check_warnings(sections: list[dict]) -> list[str]:
    warnings = []
    if len(sections) < 3:
        warnings.append("fewer-than-3-sections")
    if len(sections) == 1 and sections[0]["heading"] in ("Preamble", "Full text"):
        warnings.append("single-body-block")
    return warnings
