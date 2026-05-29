"""BibTeX and APA 7th citation generation from metadata dicts."""

import re

KNOWN_CONFERENCES = re.compile(
    r"\b(NeurIPS|ICML|ICLR|EMNLP|NAACL|CVPR|ICCV|ECCV|AAAI|IJCAI|ACL|COLING|"
    r"EACL|Findings|proceedings|workshop)\b",
    re.I,
)


def bibtex(meta: dict) -> str:
    slug = meta["id"]
    title = meta.get("title", "")
    authors = meta.get("authors") or []
    year = meta.get("year", "")
    venue = meta.get("venue") or ""
    doi = meta.get("doi") or ""
    arxiv_id = meta.get("arxiv_id") or ""
    volume = meta.get("volume") or ""
    issue = meta.get("issue") or ""
    pages = meta.get("pages") or ""
    publisher = meta.get("publisher") or ""

    # Determine entry type
    if arxiv_id and not venue:
        entry_type = "misc"
    elif venue and KNOWN_CONFERENCES.search(venue):
        entry_type = "inproceedings"
    elif venue:
        entry_type = "article"
    else:
        entry_type = "misc"

    # Format authors: "Last, First and Last, First"
    author_str = " and ".join(_format_author_bib(a) for a in authors)

    lines = [f"@{entry_type}{{{slug},"]
    lines.append(f"  title     = {{{title}}},")
    lines.append(f"  author    = {{{author_str}}},")
    lines.append(f"  year      = {{{year}}},")

    if entry_type == "inproceedings":
        lines.append(f"  booktitle = {{{venue}}},")
    elif entry_type == "article":
        lines.append(f"  journal   = {{{venue}}},")
        if volume:
            lines.append(f"  volume    = {{{volume}}},")
        if issue:
            lines.append(f"  number    = {{{issue}}},")
        if pages:
            lines.append(f"  pages     = {{{pages}}},")
        if publisher:
            lines.append(f"  publisher = {{{publisher}}},")
    elif entry_type == "misc":
        if venue:
            lines.append(f"  howpublished = {{{venue}}},")

    if doi:
        lines.append(f"  doi       = {{{doi}}},")
    if arxiv_id:
        lines.append(f"  eprint    = {{{arxiv_id}}},")
        lines.append(f"  archivePrefix = {{arXiv}},")

    lines.append("}")
    return "\n".join(lines)


def apa(meta: dict) -> str:
    authors = meta.get("authors") or []
    year = meta.get("year", "n.d.")
    title = meta.get("title", "")
    venue = meta.get("venue") or ""
    doi = meta.get("doi") or ""
    volume = meta.get("volume") or ""
    issue = meta.get("issue") or ""
    pages = meta.get("pages") or ""

    # Author list: APA 7th — up to 20 full, 21+ use ellipsis before last
    if len(authors) <= 20:
        if len(authors) == 1:
            author_str = _format_author_apa(authors[0])
        else:
            parts = [_format_author_apa(a) for a in authors]
            author_str = ", ".join(parts[:-1]) + ", & " + parts[-1]
    else:
        parts = [_format_author_apa(a) for a in authors[:19]]
        author_str = ", ".join(parts) + ", ... " + _format_author_apa(authors[-1])

    # Title: sentence case (only first word + proper nouns — approximate: lower all)
    title_sc = title[0].upper() + title[1:].lower() if title else ""

    # Source
    source_parts = []
    if venue:
        if volume:
            if issue:
                source_parts.append(f"{venue}, {volume}({issue})")
            else:
                source_parts.append(f"{venue}, {volume}")
            if pages:
                source_parts.append(f", {pages}")
        else:
            source_parts.append(venue)
    source_str = "".join(source_parts)

    doi_str = f"https://doi.org/{doi}" if doi else ""

    parts_out = [f"{author_str} ({year}). {title_sc}."]
    if source_str:
        parts_out.append(f" {source_str}.")
    if doi_str:
        parts_out.append(f" {doi_str}")

    return "".join(parts_out)


def _format_author_bib(name: str) -> str:
    """Convert 'First Last' to 'Last, First' for BibTeX."""
    parts = name.strip().split()
    if len(parts) >= 2:
        return f"{parts[-1]}, {' '.join(parts[:-1])}"
    return name


def _format_author_apa(name: str) -> str:
    """Convert 'First Last' → 'Last, F.' for APA."""
    parts = name.strip().split()
    if len(parts) >= 2:
        initials = ". ".join(p[0].upper() for p in parts[:-1]) + "."
        return f"{parts[-1]}, {initials}"
    return name
