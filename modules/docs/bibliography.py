"""Editorial bibliography: separate search discovery logs from cited textbook works.

This does NOT claim that a link has been verified against the primary document.
Only explicit links in the chapter body become bibliography entries. The complete
search registry stays in sources.md / sources.json for editors to audit.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse
from pathlib import Path
from modules.docs.research_workflow import canonical_url

# Search logs appended by older project versions; not authored bibliography.
CATALOG_HEADING = re.compile(
    r"(?im)^#{1,3}\s+(?:검색으로 발견한 참고 문헌|수집된 검색 출처|"
    r"Collected references|Discovered references|参考文献|Quellenverzeichnis)\s*$"
)
INLINE_LINK = re.compile(r'(?<!!)\[([^\]\n]+)\]\((https?://[^\s)]+)(?:\s+"[^"]*")?\)')
URL_INLINE = re.compile(r"https?://[^\s<>]+")


def strip_discovery_appendix(text: str) -> tuple[str, bool]:
    """Cut ONLY generated discovery appendices, never manually named References."""
    match = CATALOG_HEADING.search(text)
    return (text[: match.start()].rstrip(), True) if match else (text.rstrip(), False)


def cited_references(
    text: str, sources: list[dict] | None = None
) -> list[dict[str, str]]:
    """Return ordered, de-duplicated citations explicit in authorial body."""
    known = {canonical_url(s.get("url", "")): s for s in (sources or [])}
    used: set[str] = set()
    result: list[dict[str, str]] = []
    # Markdown fenced blocks and inline code must not count as citations.
    clean = re.sub(r"(?ms)^\s*(```|~~~).*?^\s*\1\s*$", "", text)
    clean = re.sub(r"`[^`\n]*`", "", clean)
    for match in INLINE_LINK.finditer(clean):
        label, url = re.sub(r"<[^>]*>", "", match.group(1)).strip(), match.group(2)
        normalized = canonical_url(url)
        if not normalized or normalized in used:
            continue
        used.add(normalized)
        entry = known.get(normalized, {})
        title = str(entry.get("title") or label)
        # Don't treat empty generic source titles as authoritative bibliography.
        if (
            title.startswith(("http://", "https://"))
            or title.lower()
            in {"single.dvi", "raw.githubusercontent.com", "www.usenix.org"}
            or title == urlparse(url).netloc
        ):
            title = label
        result.append(
            {"title": title, "url": url, "label": label, "registry_match": bool(entry)}
        )
    return result


OSTEP_CHAPTERS = {
    "intro.pdf": "Introduction",
    "cpu-intro.pdf": "The Process",
    "cpu-mechanisms.pdf": "Limited Direct Execution",
    "cpu-sched.pdf": "CPU Scheduling",
    "threads-intro.pdf": "Threads",
    "threads-locks.pdf": "Locks",
    "threads-cv.pdf": "Condition Variables",
    "vm-paging.pdf": "Paging",
    "vm-tlbs.pdf": "TLBs",
    "file-intro.pdf": "Files and Directories",
    "file-journaling.pdf": "Journaling",
}


def group_print_references(
    refs: list[dict[str, str]], language: str = "ko"
) -> list[str]:
    """Consolidate several chapter PDFs of one cited book into one work.

    Keep a hyperlink for each chapter cited, so no provenance is lost.
    """
    groups = []
    osteps = []
    for r in refs:
        url = r["url"]
        parsed = urlparse(url)
        filename = parsed.path.rstrip("/").split("/")[-1]
        if (
            parsed.netloc.lower() == "pages.cs.wisc.edu"
            and "/OSTEP/" in parsed.path
            and filename in OSTEP_CHAPTERS
        ):
            osteps.append((OSTEP_CHAPTERS[filename], url))
        else:
            groups.append(f"[{r['title']}]({url})")
    if osteps:
        label = (
            "Arpaci-Dusseau, R. H. · Arpaci-Dusseau, A. C., "
            "*Operating Systems: Three Easy Pieces*. 해당 장: "
            if language == "ko"
            else "Arpaci-Dusseau, R. H. and Arpaci-Dusseau, A. C., "
            "*Operating Systems: Three Easy Pieces*. Cited chapters: "
        )
        chapters = " · ".join(f"[{title}]({url})" for title, url in osteps)
        groups.insert(0, label + chapters)
    return groups


def prepare_print_manuscript(
    text: str, sources: list[dict] | None = None, language: str = "ko"
) -> tuple[str, dict]:
    """Prepare print-only copy; preserve original book.md and full discovery log."""
    body, removed = strip_discovery_appendix(text)
    refs = cited_references(body, sources)
    grouped = group_print_references(refs, language)
    audit = {
        "discovery_appendix_removed": removed,
        "printed_bibliography_entry_count": len(grouped),
        "cited_reference_count": len(refs),
        "cited_references": refs,
        "uncatalogued_reference_count": sum(not x["registry_match"] for x in refs),
        "needs_human_fact_check": True,
        "note": (
            "참고문헌의 링크 사용 여부만 기계적으로 확인했습니다. 저자·발행연도·원문 내용과 주장 일치는 사람이 대조해야 합니다."
            if language == "ko"
            else "Reference links only. Authors, publication years and claim-level fidelity require manual verification."
        ),
    }
    if refs:
        title = "인용 자료" if language == "ko" else "Cited sources"
        preface = (
            "본문에서 직접 인용한 온라인 자료만 표시합니다. 상세 서지사항은 원문 대조 후 확정합니다."
            if language == "ko"
            else "Links explicitly cited in the chapters. Check full bibliographic metadata against the originals."
        )
        section = (
            "\n\n# "
            + title
            + "\n\n"
            + preface
            + "\n\n"
            + "\n".join(f"{i}. {work}" for i, work in enumerate(grouped, 1))
        )
        body += section
    return body.strip() + "\n", audit


def write_bibliography_audit(
    folder: Path,
    original: str,
    sources: list[dict] | None = None,
    language: str = "ko",
    name: str = "bibliography_audit.json",
) -> dict:
    import json

    _, audit = prepare_print_manuscript(original, sources, language)
    (folder / name).write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return audit
