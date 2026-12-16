"""Short-edition equation provenance and fail-safe source extraction.

Keep each equation from the *reviewed long manuscript* byte-for-byte at the
LaTeX-content level. The summarizer sees numbered placeholders, not editable
formula text. This guarantees provenance to the long manuscript (NOT external
original-paper validation).
"""

from __future__ import annotations
import re
from modules.docs.math_render import tokenize_math

TOKEN_PATTERN = re.compile(r"\u27e6MATH\d{5}\u27e7")


class MathProtectionError(ValueError):
    """An editor changed a protected equation ID or its position."""


def _canon(expr: str) -> str:
    # Matching conservatively ignores whitespace differences only; this is
    # not a mathematical or TeX semantic-equivalence engine.
    return re.sub(r"\s+", "", expr)


def new_equations(long_chapter: str, short_chapter: str) -> list[str]:
    """Equations appearing in short, but not verbatim (modulo whitespace) in long."""
    _, long_eq = tokenize_math(long_chapter)
    _, short_eq = tokenize_math(short_chapter)
    allowed = {_canon(code) for code, _ in long_eq.values()}
    return [code for code, _ in short_eq.values() if _canon(code) not in allowed]


def protect_formulas(markdown: str) -> tuple[str, dict[str, tuple[str, bool]]]:
    """Replace all recognized inline and display LaTeX with unique opaque IDs."""
    masked, equations = tokenize_math(markdown)
    ledger: dict[str, tuple[str, bool]] = {}
    for idx, (original_key, entry) in enumerate(equations.items(), 1):
        token = f"\u27e6MATH{idx:05d}\u27e7"
        ledger[token] = entry
        masked = masked.replace(original_key, token)
    return masked, ledger


def restore_formulas(markdown: str, ledger: dict[str, tuple[str, bool]]) -> str:
    """Restore only known formula IDs; reject edited/hallucinated/unresolved IDs."""
    for token in TOKEN_PATTERN.findall(markdown):
        if token not in ledger:
            raise MathProtectionError(f"원문에 없는 수식 식별자: {token}")
    if "\u27e6MATH" in markdown or "MATH\u27e7" in markdown:
        # A truncated or edited identifier must not leak into a textbook.
        unknown = re.findall(r"\u27e6MATH[^\u27e7\n]*\u27e7?", markdown)
        for token in unknown:
            if token not in ledger:
                raise MathProtectionError(f"손상된 수식 식별자: {token[:50]}")
    # Never put a formula ID into Markdown code: it would become escaped
    # literal LaTeX in the Word export instead of a mathematical equation.
    fence: str | None = None
    for line in markdown.splitlines():
        fence_mark = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence_mark:
            seq = fence_mark.group(1)
            if fence is None:
                fence = seq
            elif seq[0] == fence[0] and len(seq) >= len(fence):
                fence = None
        if fence is not None and TOKEN_PATTERN.search(line):
            raise MathProtectionError("수식 식별자를 코드 블록 내부에 배치했습니다")
        for literal_code in re.findall(r"`+[^`\n]*`+", line):
            if TOKEN_PATTERN.search(literal_code):
                raise MathProtectionError(
                    "수식 식별자를 인라인 코드 내부에 배치했습니다"
                )
    result = markdown
    for token, (latex, display) in ledger.items():
        if token not in result:
            continue  # omitting equations is a legitimate summarization choice
        if display:
            for line in result.splitlines():
                if token in line and line.strip() != token:
                    raise MathProtectionError(
                        f"블록 수식이 문장/표 안으로 이동했습니다: {token}"
                    )
            result = result.replace(token, "$$\n" + latex + "\n$$")
        else:
            result = result.replace(token, "$" + latex + "$")
    if TOKEN_PATTERN.search(result) or "\u27e6MATH" in result:
        raise MathProtectionError("복원되지 않은 수식 식별자가 남아 있습니다")
    return result
