"""High coverage LaTeX -> editable Word OMML via Pandoc, strict on failure.

Pandoc's texmath parser supports far more mathematical structures than a small
handwritten parser (accents, limits, cases, matrices, arrows, logical operators).
No unsupported-expression text is ever inserted into the published DOCX.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile
from lxml import etree
from modules.docs.pandoc_runtime import find_pandoc, PandocSetupError

MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


class EquationBuildError(RuntimeError):
    pass


def convert_all(formulas: dict[str, tuple[str, bool]]) -> dict[str, etree._Element]:
    """Convert one batch of inline/display math. Keys follow source document order."""
    if not formulas:
        return {}
    try:
        exe = find_pandoc()
    except PandocSetupError as exc:
        raise EquationBuildError(str(exc)) from exc

    source = []
    for latex, display in formulas.values():
        if not latex.strip():
            raise EquationBuildError("빈 LaTeX 수식이 있습니다")
        # Each is a separate paragraph; math delimiters do not enter the TeX AST.
        source.append(
            ("$$\n" + latex.strip() + "\n$$")
            if display
            else ("$" + latex.strip() + "$")
        )
    with tempfile.TemporaryDirectory(prefix="textbook_eq_") as tmp:
        root = Path(tmp)
        inp = root / "equations.md"
        out = root / "equations.docx"
        inp.write_text("\n\n".join(source) + "\n", encoding="utf-8")
        args = [
            exe,
            str(inp),
            "-f",
            "markdown+tex_math_dollars+tex_math_single_backslash",
            "-t",
            "docx",
            "-o",
            str(out),
        ]
        proc = subprocess.run(args, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise EquationBuildError(
                "수식 엔진 처리 실패: " + (proc.stderr or proc.stdout)[:1200]
            )
        with zipfile.ZipFile(out) as archive:
            xml = archive.read("word/document.xml")

    tree = etree.fromstring(xml)
    # Avoid duplicate nested <m:oMath> when collecting display equations.
    found = tree.xpath(
        "//m:oMathPara | //m:oMath[not(ancestor::m:oMathPara)]",
        namespaces={"m": MATH_NS},
    )
    if len(found) != len(formulas):
        # Incomplete conversion must not produce a DOCX with literal TeX fragments.
        rendered = len(found)
        expected = len(formulas)
        raise EquationBuildError(
            f"Pandoc 수식 변환 불완전: {expected}개 중 {rendered}개만 Word 수식으로 변환. "
            f"LaTeX 문법을 수정하거나 원본 수식과 대조하세요. {proc.stderr[:400]}"
        )
    result = {}
    for (key, (latex, display)), node in zip(formulas.items(), found):
        # Pandoc maps \bar to the U+203E overline accent. LibreOffice renders
        # that inconsistently. Native m:bar uses a real horizontal rule in both
        # Word and LibreOffice and preserves semantic markup.
        for acc in list(node.xpath(".//m:acc", namespaces={"m": MATH_NS})):
            prop = acc.find(f"{{{MATH_NS}}}accPr")
            mark = prop.find(f"{{{MATH_NS}}}chr") if prop is not None else None
            if mark is None or mark.get(f"{{{MATH_NS}}}val") not in {"‾", "¯", "̄"}:
                continue
            element = etree.Element(f"{{{MATH_NS}}}bar")
            barpr = etree.SubElement(element, f"{{{MATH_NS}}}barPr")
            position = etree.SubElement(barpr, f"{{{MATH_NS}}}pos")
            position.set(f"{{{MATH_NS}}}val", "top")
            body = acc.find(f"{{{MATH_NS}}}e")
            if body is not None:
                element.append(deepcopy(body))
            acc.getparent().replace(acc, element)
        # Preserve natural Korean glyph widths in upright \text{...} math runs.
        # In Word these are editable math runs, with a Hangul-specific font.
        for math_run in node.xpath(".//m:r", namespaces={"m": MATH_NS}):
            contents = "".join(
                math_run.xpath("./m:t/text()", namespaces={"m": MATH_NS})
            )
            if not re.search(r"[가-힣]", contents):
                continue
            wpr = math_run.find(f"{{{WORD_NS}}}rPr")
            if wpr is None:
                wpr = etree.Element(f"{{{WORD_NS}}}rPr")
                # Office Math schema: optional m:rPr then w:rPr then m:t
                idx = (
                    1 if len(math_run) and math_run[0].tag == f"{{{MATH_NS}}}rPr" else 0
                )
                math_run.insert(idx, wpr)
            fonts = wpr.find(f"{{{WORD_NS}}}rFonts")
            if fonts is None:
                fonts = etree.Element(f"{{{WORD_NS}}}rFonts")
                wpr.insert(0, fonts)
            fonts.set(f"{{{WORD_NS}}}eastAsia", "맑은 고딕")
        visible = "".join(node.xpath(".//m:t/text()", namespaces={"m": MATH_NS}))
        if re.search(r"\\[A-Za-z]+", visible):
            raise EquationBuildError(
                f"수식 내 처리되지 않은 TeX 명령이 있습니다 ({key}): {latex[:160]}"
            )
        if display and node.tag != f"{{{MATH_NS}}}oMathPara":
            raise EquationBuildError(
                f"블록 수식 구조가 올바르지 않습니다 ({key}): {latex[:160]}"
            )
        if not display and node.tag != f"{{{MATH_NS}}}oMath":
            raise EquationBuildError(
                f"인라인 수식 구조가 올바르지 않습니다 ({key}): {latex[:160]}"
            )
        result[key] = deepcopy(node)
    return result
