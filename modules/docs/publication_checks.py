"""Manuscript validation and conservative migration of legacy math markers.

Never remove unresolved editorial errors from a publishable Word document.
Legacy math markers are repaired only when the actual original TeX is present.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

BLOCKING = [
    (
        re.compile(
            r"\[(?:수식\s*확인\s*필요|검증\s*필요|원문\s*대조\s*필요|출처\s*필요|확인\s*필요)[^\]]*\]"
        ),
        "미해결 편집 표식",
    ),
    (
        re.compile(
            r"(?<!\w)(?:TODO|TBD|FIXME|XXX)(?!\w)|지원되지 않는 LaTeX 명령", re.I
        ),
        "미완료 작업 표식",
    ),
    (re.compile(r"\[\s*여기에\s*[^\]]*\]"), "미완성 자리표시자"),
    (re.compile(r"ZZTMATH(?:D|I)\d{5}ZZ"), "남아 있는 수식 토큰"),
]

# The older converter embedded the warning right before the intact source TeX.
LEGACY_MATH = re.compile(
    r"\[수식\s*확인\s*필요:\s*지원되지 않는 LaTeX 명령:\s*\\(?P<command>[a-zA-Z]+)\s*\]"
)
INLINE_LABELED_ACCENT = re.compile(
    r"^(?P<math>\\(?:bar|overline|hat|vec|tilde|widehat|widetilde)\s*\{[^{}]+\})"
    r"(?P<text>\s*[:：]\s*.+)$"
)


@dataclass
class Issue:
    line: int
    reason: str
    excerpt: str


def repair_legacy_math_markers(content: str) -> tuple[str, list[str]]:
    """Recover ONLY legacy markers whose full LaTeX expression is still present.

    Block math is wrapped in $$; variable-definition bullets get $...$.
    All other warnings remain untouched, so the publishing gate rejects them.
    Does not mutate the input manuscript on disk.
    """
    lines = content.splitlines(keepends=True)
    out: list[str] = []
    fixes: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\r\n")
        match = LEGACY_MATH.search(line)
        if not match:
            out.append(lines[i])
            i += 1
            continue
        prefix = line[: match.start()]
        remainder = line[match.end() :].strip()
        # The TeX source is required. Merely removing the warning is unsafe.
        if not remainder.startswith("\\"):
            out.append(lines[i])
            i += 1
            continue
        definition = INLINE_LABELED_ACCENT.match(remainder)
        if definition:
            out.append(
                prefix
                + "$"
                + definition.group("math")
                + "$"
                + definition.group("text")
                + "\n"
            )
            fixes.append(
                f"{i + 1}행: {match.group('command')} 변수 정의 인라인 수식 복구"
            )
            i += 1
            continue
        # A formula may span multiple lines. Stop before prose, new lists, or headings.
        expr = [remainder]
        end = i + 1
        while end < len(lines) and len(expr) < 40:
            nxt = lines[end].strip()
            if not nxt or nxt.startswith(
                ("# ", "## ", "### ", "- ", "* ", "• ", "```", "$$", r"\]", r"\[")
            ):
                break
            # If this is Korean prose outside \text{...}, do not consume it.
            if not (
                nxt.startswith(
                    ("\\", "(", "{", "[", "|", "=", "<", ">", "+", "-", "^", "_")
                )
                or re.match(r"^[\w\d]+\s*[=<>+\-*/^_]", nxt)
            ):
                break
            expr.append(nxt)
            end += 1
        # List/bullet-like prefix belongs to prose. Don't reformat an embedded formula as a block.
        if prefix.strip() not in ("",):
            out.append(lines[i])
            i += 1
            continue
        raw_math = "\n".join(expr)
        # If formula already has math delimiters do not nest them.
        if raw_math.startswith(("$$", r"\[")):
            out.append(lines[i])
            i += 1
            continue
        out.append("$$\n" + raw_math + "\n$$\n")
        fixes.append(f"{i + 1}~{end}행: {match.group('command')} 블록 수식 복구")
        i = end
    return "".join(out), fixes


def scan_manuscript(
    content: str, *, sources: list[dict] | None = None, require_citations: bool = False
) -> list[Issue]:
    issues = []
    fence_char = None
    fence_width = 0
    for ln, line in enumerate(content.splitlines(), 1):
        # A fenced example (shell, Python, etc.) is not editorial prose.
        # Track fences rather than using an over-broad regex over the whole text.
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence_char is not None:
            if (
                marker
                and marker.group(1)[0] == fence_char
                and len(marker.group(1)) >= fence_width
                and not marker.group(2).strip()
            ):
                fence_char, fence_width = None, 0
            continue
        if marker:
            fence_char, fence_width = marker.group(1)[0], len(marker.group(1))
            continue

        # Ignore inline code snippets as well. Keep prose outside them searchable.
        scan_line = re.sub(r"(`+)(.*?)\1", "", line)
        for pattern, reason in BLOCKING:
            if pattern.search(scan_line):
                issues.append(Issue(ln, reason, line.strip()[:180]))
    # Citation completeness is an editorial WARNING rather than a blocking defect.
    # University textbooks may document references in a chapter-end bibliography,
    # not necessarily as inline URL links. Do not charge the user another API
    # call or discard finished text for this optional formatting policy.
    return issues


def scan_citation_warnings(
    content: str, *, require_citations: bool = False, sources: list[dict] | None = None
) -> list[Issue]:
    """Editorial source warnings, never Word-publication failures."""
    warnings = []
    if sources is not None:
        allowed = {str(item.get("url", "")) for item in sources}
        for ln, line in enumerate(content.splitlines(), 1):
            for match in re.finditer(r"\[[^\]]+\]\((https?://[^\s)]+)\)", line):
                if match.group(1) not in allowed:
                    warnings.append(
                        Issue(
                            ln, "자료 조사 목록 외 URL 인용 확인 권장", match.group(1)
                        )
                    )
    if require_citations:
        has_url_citation = bool(re.search(r"\[[^\]]+\]\(https?://", content))
        has_local_citation = bool(re.search(r"\[원문:\s*[^\]]+\]", content))
        has_bibliography = bool(
            re.search(
                r"(?im)^#{1,6}\s*(참고문헌|참고 자료|References|Bibliography)\b",
                content,
            )
        )
        if not (has_url_citation or has_local_citation or has_bibliography):
            warnings.append(
                Issue(
                    0,
                    "참고문헌 정보 확인 권장",
                    "본문 인용이나 장말 참고문헌을 확인하세요. 이 경고는 Word 생성을 중단하지 않습니다.",
                )
            )
    return warnings


def gate_manuscript(
    book_md: Path,
    *,
    sources: list[dict] | None = None,
    require_citations: bool = False,
    content_override: str | None = None,
) -> None:
    content = (
        content_override
        if content_override is not None
        else Path(book_md).read_text(encoding="utf-8")
    )
    issues = scan_manuscript(
        content, sources=sources, require_citations=require_citations
    )
    if issues:
        report = Path(book_md).with_name("publication_errors.txt")
        report.write_text(
            "원고 발행 차단: 다음 항목을 해결해야 합니다.\n"
            + "\n".join(f"{v.line}행 | {v.reason} | {v.excerpt}" for v in issues)
            + "\n",
            encoding="utf-8",
        )
        raise ValueError(
            f"교재 원고 검수에 실패했습니다 ({len(issues)}건). 오류 목록: {report}"
        )
