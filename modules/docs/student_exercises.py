"""Separate assessment items from solutions before any student-facing export.

The operation is idempotent and intentionally conservative: recognized solution
headings and labels are removed from student copies, copied to instructor copies.
Unknown inline answer prose cannot be identified reliably without a label.
"""

from __future__ import annotations
import re

SOLUTION_LABEL = re.compile(
    r"^\s*(?:>\s*)?(?:\*\*|__)?\s*(모범\s*답안|모범답안|정답|오답\s*이유|오답\s*해설|해설|예시\s*답안|참고\s*답안|정답\s*근거|채점\s*기준|Answer|Solution|Answer key|Explanation)\s*(?:\*\*|__)?\s*[:：.]\s*",
    re.I,
)
ANSWER_HEADING = re.compile(
    r"^\s*#{1,6}\s*(?:\d+[.)]?\s*)?(?:정답(?:\s*및\s*해설)?|모범\s*답안|해설(?:\s*및\s*정답)?|교수자용\s*해설|Solutions?|Answer\s*Key|Answers?)(?:\s*\(.*?\))?\s*$",
    re.I,
)
QUESTION = re.compile(
    r"^\s*#{2,6}\s*(?:문제\s*\d+|연습문제\s*\d+|[Qq]\s*\d+|문항\s*\d+)", re.I
)
SECTION = re.compile(r"^\s*(#{1,6})\s+(.+?)\s*$")
# Labels embedded in individual list items are normalized to answer blocks.
NUMBERED_LABEL = re.compile(r"^\s*\*\*(?:해설|정답)\s*\d+\s*[.):]?\*\*", re.I)
INLINE_LABEL = re.compile(
    r"(?i)\*\*(?:모범\s*답안|모범답안|정답|오답\s*이유|해설|예시\s*답안|Answer|Solution)\s*[:：]\*\*"
)


def split_student_teacher(markdown: str) -> tuple[str, str]:
    """Return (student_markdown, instructor_answer_markdown)."""
    lines = markdown.splitlines()
    student: list[str] = []
    teacher: list[str] = ["# 교수자용 정답 및 해설", ""]
    in_solution_section = False
    solution_heading_level = 0
    in_solution_paragraph = False
    question = "개별 문항"
    chunk: list[str] = []
    n_solutions = 0
    in_fence = False
    fence_delim = ""

    def save_chunk():
        nonlocal chunk, n_solutions
        if not chunk or not any(s.strip() for s in chunk):
            chunk = []
            return
        teacher.extend([f"## {question}", ""])
        teacher.extend(chunk)
        teacher.append("")
        n_solutions += 1
        chunk = []

    for line in lines:
        stripped = line.lstrip()
        fence = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence:
            if not in_fence:
                in_fence = True
                fence_delim = fence.group(1)[0]
            elif stripped.startswith(fence_delim * 3):
                in_fence = False
        if in_fence or fence:
            (
                chunk if (in_solution_section or in_solution_paragraph) else student
            ).append(line)
            continue
        heading = SECTION.match(line)
        if heading:
            level = len(heading.group(1))
            if in_solution_section and level <= solution_heading_level:
                save_chunk()
                in_solution_section = False
            if in_solution_paragraph:
                save_chunk()
                in_solution_paragraph = False
            if ANSWER_HEADING.match(line):
                in_solution_section = True
                solution_heading_level = level
                chunk.append("**" + heading.group(2).strip() + "**")
                continue
            if in_solution_section:
                chunk.append(line)
                continue
            if QUESTION.match(line):
                question = heading.group(2).strip()
            if re.search(r"연습\s*문제\s*및\s*해설", line):
                line = re.sub(r"연습\s*문제\s*및\s*해설", "연습문제", line)
            student.append(line)
            continue
        if in_solution_section:
            chunk.append(line)
            continue
        label = SOLUTION_LABEL.match(line) or NUMBERED_LABEL.match(line)
        if label:
            if in_solution_paragraph:
                save_chunk()
            in_solution_paragraph = True
            chunk.append(line)
            continue
        if in_solution_paragraph:
            # Treat contiguous prose, including continuations of an answer, as instructor-only.
            if not stripped:
                save_chunk()
                in_solution_paragraph = False
            else:
                chunk.append(line)
            continue
        if INLINE_LABEL.search(line):
            # A marked solution embedded on same line as prose: isolate it.
            m = INLINE_LABEL.search(line)
            prefix = line[: m.start()].rstrip()
            if prefix:
                student.append(prefix)
            teacher.extend([f"## {question}", "", line[m.start() :], ""])
            n_solutions += 1
            continue
        student.append(line)
    save_chunk()
    clean = "\n".join(student).rstrip() + "\n"
    answer = "\n".join(teacher).rstrip() + "\n" if n_solutions else ""
    return clean, answer


def assert_student_has_no_answers(text: str) -> None:
    """Fail closed on obvious answer leakage. Works on source Markdown too."""
    for line in text.splitlines():
        if (
            ANSWER_HEADING.match(line)
            or SOLUTION_LABEL.match(line)
            or NUMBERED_LABEL.match(line)
            or INLINE_LABEL.search(line)
        ):
            raise ValueError(
                "학생용 본문에 정답 또는 해설이 남아 있습니다: " + line[:90]
            )
