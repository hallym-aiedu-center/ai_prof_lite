"""Generate a conservative no-API short extract of an existing long textbook.

Newly authored short editions should use the dedicated editorial model prompt
in main.py. The offline fallback keeps paragraphs/LaTeX intact rather than
risking incorrect rewritten formulas or references.
"""

from __future__ import annotations
import re


def derive_short_without_api(markdown: str) -> str:
    """Retain headings, main explanations, math and first practice example.

    This is an *extract*, not a semantic summary. It works offline and never
    modifies equations; for a polished short edition regenerate with --edition
    both so each section is condensed by the writing model.
    """
    from modules.docs.student_exercises import split_student_teacher

    markdown, _teacher_only = split_student_teacher(markdown)
    blocks = re.split(r"\n\s*\n", markdown.strip())
    output = []
    section_count = 0
    kept_prose = 0
    seen_code = False
    in_sources = False
    in_exercises = False
    for b in blocks:
        trimmed = b.strip()
        if not trimmed:
            continue
        if re.match(r"^#{1,6}\s", trimmed):
            level = len(trimmed) - len(trimmed.lstrip("#"))
            if level <= 3:
                kept_prose = 0
                seen_code = False
                section_count += 1
            if re.search(
                r"(수집된 검색 출처|Collected references|参考文献|Quellenverzeichnis)",
                trimmed,
                re.I,
            ):
                in_sources = True
            in_exercises = bool(
                re.search(r"연습문제|Exercises|Questions|练习|Übungen", trimmed, re.I)
            )
            output.append(trimmed)
            continue
        if in_sources or in_exercises:
            # Retain student exercises; solutions were removed by the source split.
            output.append(trimmed)
            continue
        if trimmed.startswith(("$$", r"\[")):
            output.append(trimmed)
            continue
        if trimmed.startswith("```") or trimmed.startswith("~~~"):
            if not seen_code:
                output.append(trimmed)
                seen_code = True
            continue
        if re.search(r"(?im)^\s*[-*]\s+|^\s*\d+[.)]\s+", trimmed):
            # Keep the beginning of a checklist, not hundreds of bullets.
            items = trimmed.splitlines()
            output.append("\n".join(items[:5]))
            continue
        if trimmed.startswith("|"):
            output.append(trimmed)
            continue
        if trimmed.startswith(">"):
            output.append(trimmed)
            continue
        if trimmed == "---":
            continue
        if kept_prose < 1:
            # Keep the full first paragraph, with complete citations & math.
            output.append(trimmed)
            kept_prose += 1
    return "\n\n".join(output).strip() + "\n"
