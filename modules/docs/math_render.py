"""Small, dependency-free LaTeX -> editable Word OMML converter.

Supports the math notation normally required in algorithm / CS textbooks.
Does not pretend to be a complete TeX engine: unknown macros trigger a
visible [수식 확인 필요] marker, so malformed formulas are never silently printed
as if they were correct. All math stays an editable Office equation object.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt


SYMBOLS = {
    "cap": "∩",
    "cup": "∪",
    "in": "∈",
    "notin": "∉",
    "subset": "⊂",
    "subseteq": "⊆",
    "supset": "⊃",
    "supseteq": "⊇",
    "emptyset": "∅",
    "varnothing": "∅",
    "leq": "≤",
    "le": "≤",
    "geq": "≥",
    "ge": "≥",
    "neq": "≠",
    "ne": "≠",
    "approx": "≈",
    "equiv": "≡",
    "sim": "∼",
    "propto": "∝",
    "times": "×",
    "cdot": "·",
    "pm": "±",
    "mp": "∓",
    "infty": "∞",
    "forall": "∀",
    "exists": "∃",
    "to": "→",
    "rightarrow": "→",
    "leftarrow": "←",
    "leftrightarrow": "↔",
    "Rightarrow": "⇒",
    "Leftarrow": "⇐",
    "Leftrightarrow": "⇔",
    "sum": "∑",
    "prod": "∏",
    "int": "∫",
    "partial": "∂",
    "nabla": "∇",
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "varepsilon": "ε",
    "theta": "θ",
    "lambda": "λ",
    "mu": "μ",
    "pi": "π",
    "rho": "ρ",
    "sigma": "σ",
    "tau": "τ",
    "phi": "φ",
    "varphi": "φ",
    "omega": "ω",
    "Delta": "Δ",
    "Gamma": "Γ",
    "Sigma": "Σ",
    "Pi": "Π",
    "Omega": "Ω",
    "ldots": "…",
    "cdots": "⋯",
    "dots": "…",
    "vert": "∣",
    "lvert": "∣",
    "rvert": "∣",
    "mid": "∣",
    "land": "∧",
    "lor": "∨",
    "neg": "¬",
    "oplus": "⊕",
    "otimes": "⊗",
    "iff": "⇔",
    "implies": "⇒",
    "impliedby": "⇐",
    "lnot": "¬",
    "wedge": "∧",
    "vee": "∨",
    "lim": "lim",
    "min": "min",
    "max": "max",
    "log": "log",
    "ln": "ln",
    "exp": "exp",
}
SPACES = {
    ",": "\u2009",
    ";": "\u2004",
    ":": "\u2005",
    "!": "",
    " ": " ",
    "quad": "  ",
    "qquad": "    ",
}
SAFE_WRAPPERS = {
    "mathrm",
    "mathbf",
    "mathit",
    "mathsf",
    "mathbb",
    "mathcal",
    "text",
    "operatorname",
    "textbf",
    "boldsymbol",
}


def normalize_latex(source: str) -> str:
    source = html.unescape(source).replace("\u00a0", " ")
    source = re.sub(r"\\_\s*(?=\{)", "_", source)
    source = re.sub(r"(?m)^\s*={8,}\s*$", " = ", source)
    # A slash accidentally inserted at a line boundary in AI output.
    source = re.sub(r"\\\s*\n\s*(?=\{)", "\n", source)
    source = source.replace("\r", "").strip()
    return source


def _node(tag, text=None):
    e = OxmlElement("m:" + tag)
    if text is not None:
        e.text = text
    return e


def _math_run(text: str, *, upright: bool = False, bold: bool = False):
    e = _node("r")
    if upright or bold:
        pr = _node("rPr")
        if upright:
            pr.append(_node("nor"))
        if bold:
            sty = _node("sty")
            sty.set(qn("m:val"), "b")
            pr.append(sty)
        e.append(pr)
    rpr = OxmlElement("w:rPr")
    fonts = OxmlElement("w:rFonts")
    fonts.set(qn("w:eastAsia"), "맑은 고딕")
    rpr.append(fonts)
    e.append(rpr)
    t = _node("t", text)
    t.set(qn("xml:space"), "preserve")
    e.append(t)
    return e


def _box(tag, content):
    e = _node(tag)
    for child in content:
        e.append(child)
    return e


def _structured(tag, *parts):
    e = _node(tag)
    for name, nodes in parts:
        e.append(_box(name, nodes))
    return e


@dataclass
class FormulaError(Exception):
    reason: str

    def __str__(self):
        return self.reason


class _Parser:
    def __init__(self, src: str):
        self.src = normalize_latex(src)
        self.i = 0

    def _skip(self):
        while self.i < len(self.src) and self.src[self.i].isspace():
            self.i += 1

    def _group(self):
        self._skip()
        if self.i >= len(self.src):
            raise FormulaError("필수 수식 인자가 없습니다")
        if self.src[self.i] == "{":
            self.i += 1
            nodes = self.parse(end="}")
            if self.i >= len(self.src) or self.src[self.i] != "}":
                raise FormulaError("닫는 중괄호가 없습니다")
            self.i += 1
            return nodes
        return self._atom()

    def _text_group(self):
        self._skip()
        if self.i >= len(self.src) or self.src[self.i] != "{":
            raise FormulaError("문자 수식 인자가 필요합니다")
        self.i += 1
        start = self.i
        depth = 1
        while self.i < len(self.src):
            c = self.src[self.i]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    value = self.src[start : self.i]
                    self.i += 1
                    return value.replace(r"\_", "_").replace(r"\%", "%")
            self.i += 1
        raise FormulaError("닫는 중괄호가 없습니다")

    def _atom(self):
        if self.i >= len(self.src):
            return []
        ch = self.src[self.i]
        if ch == "{":
            return self._group()
        if ch == "\\":
            self.i += 1
            m = re.match(r"[a-zA-Z]+", self.src[self.i :])
            if m:
                macro = m.group()
                self.i += len(macro)
                if macro in ("bar", "overline", "underline", "widebar"):
                    bar = _node("bar")
                    pr = _node("barPr")
                    position = _node("pos")
                    position.set(qn("m:val"), "bot" if macro == "underline" else "top")
                    pr.append(position)
                    bar.append(pr)
                    bar.append(_box("e", self._group()))
                    return [bar]
                if macro in (
                    "hat",
                    "widehat",
                    "tilde",
                    "widetilde",
                    "vec",
                    "dot",
                    "ddot",
                    "check",
                    "breve",
                ):
                    accents = {
                        "hat": "^",
                        "widehat": "^",
                        "tilde": "~",
                        "widetilde": "~",
                        "vec": "⃗",
                        "dot": "̇",
                        "ddot": "̈",
                        "check": "ˇ",
                        "breve": "˘",
                    }
                    acc = _node("acc")
                    pr = _node("accPr")
                    chr_ = _node("chr")
                    chr_.set(qn("m:val"), accents[macro])
                    pr.append(chr_)
                    acc.append(pr)
                    acc.append(_box("e", self._group()))
                    return [acc]
                if macro in ("frac", "dfrac", "tfrac", "cfrac"):
                    num = self._group()
                    den = self._group()
                    return [_structured("f", ("num", num), ("den", den))]
                if macro == "sqrt":
                    self._skip()
                    degree = []
                    if self.i < len(self.src) and self.src[self.i] == "[":
                        self.i += 1
                        degree = self.parse(end="]")
                        if self.i >= len(self.src) or self.src[self.i] != "]":
                            raise FormulaError("제곱근 차수 대괄호가 닫히지 않았습니다")
                        self.i += 1
                    rad = _node("rad")
                    if not degree:
                        pr = _node("radPr")
                        hide = _node("degHide")
                        hide.set(qn("m:val"), "1")
                        pr.append(hide)
                        rad.append(pr)
                    rad.append(_box("deg", degree))
                    rad.append(_box("e", self._group()))
                    return [rad]
                if macro in SAFE_WRAPPERS:
                    if macro in ("text", "operatorname", "textbf"):
                        value = self._text_group()
                        return [_math_run(value, upright=True, bold=macro == "textbf")]
                    nodes = self._group()
                    # m:rPr on each run for stylistic wrappers
                    if macro in ("mathrm", "mathbf", "mathsf", "mathbb", "mathcal"):
                        for n in nodes:
                            if n.tag == qn("m:r"):
                                pr = _node("rPr")
                                if macro != "mathbf":
                                    pr.append(_node("nor"))
                                else:
                                    st = _node("sty")
                                    st.set(qn("m:val"), "b")
                                    pr.append(st)
                                n.insert(0, pr)
                    return nodes
                if macro in ("left", "right"):
                    self._skip()
                    if self.i < len(self.src):
                        delim = self.src[self.i]
                        self.i += 1
                        if delim == ".":
                            return []
                        if delim == "\\":
                            match = re.match(r"[a-zA-Z]+", self.src[self.i :])
                            if match:
                                name = match.group()
                                self.i += len(name)
                                delim = {
                                    "lvert": "∣",
                                    "rvert": "∣",
                                    "vert": "∣",
                                    "lVert": "‖",
                                    "rVert": "‖",
                                    "langle": "⟨",
                                    "rangle": "⟩",
                                    "lbrace": "{",
                                    "rbrace": "}",
                                }.get(name)
                                if delim is None:
                                    raise FormulaError(
                                        f"지원되지 않는 수식 구분자: {name}"
                                    )
                            elif self.i < len(self.src):
                                delim = self.src[self.i]
                                self.i += 1
                        return [_math_run("∣" if delim == "|" else delim)]
                    return []
                if macro in SYMBOLS:
                    return [
                        _math_run(
                            SYMBOLS[macro],
                            upright=macro in ("lim", "log", "ln", "min", "max", "exp"),
                        )
                    ]
                if macro in SPACES:
                    return [_math_run(SPACES[macro])]
                raise FormulaError(f"지원되지 않는 LaTeX 명령: \\{macro}")
            if self.i < len(self.src):
                escaped = self.src[self.i]
                self.i += 1
                if escaped in SPACES:
                    return [_math_run(SPACES[escaped])]
                if escaped in "{}[]$%#&_\\|":
                    return [_math_run(escaped)]
                raise FormulaError(f"인식할 수 없는 이스케이프: \\{escaped}")
            raise FormulaError("마지막 역슬래시")
        self.i += 1
        if ch in "^_":
            raise FormulaError(f"첨자 앞 기호가 없습니다: {ch}")
        if ch == "}":
            raise FormulaError("예상치 못한 닫는 중괄호")
        return [_math_run("∣" if ch == "|" else ch)]

    def parse(self, end=None):
        nodes = []
        while self.i < len(self.src):
            self._skip()
            if self.i >= len(self.src):
                break
            if end and self.src[self.i] == end:
                break
            atom = self._atom()
            self._skip()
            sub = sup = None
            for _ in range(2):
                if self.i < len(self.src) and self.src[self.i] in "_^":
                    mark = self.src[self.i]
                    self.i += 1
                    value = self._group()
                    if mark == "_":
                        sub = value
                    else:
                        sup = value
                    self._skip()
                else:
                    break
            if sub is not None or sup is not None:
                if sub is not None and sup is not None:
                    nodes.append(
                        _structured("sSubSup", ("e", atom), ("sub", sub), ("sup", sup))
                    )
                elif sub is not None:
                    nodes.append(_structured("sSub", ("e", atom), ("sub", sub)))
                else:
                    nodes.append(_structured("sSup", ("e", atom), ("sup", sup)))
            else:
                nodes.extend(atom)
        return nodes


def to_omml(source: str, *, display: bool = False):
    """Return an OMML element for inserting into a python-docx paragraph."""
    parser = _Parser(source)
    nodes = parser.parse()
    if parser.i < len(parser.src):
        raise FormulaError("수식이 끝까지 파싱되지 않았습니다")
    if not nodes:
        raise FormulaError("빈 수식")
    if display:
        root = _node("oMathPara")
        root.append(_box("oMath", nodes))
    else:
        root = _box("oMath", nodes)
    return root


def insert_formula(paragraph, source: str, *, display: bool = False):
    """Append native editable Word equation. Invalid math blocks publication."""
    try:
        elem = to_omml(source, display=display)
    except FormulaError as exc:
        raise FormulaError(f"Word 수식 변환 실패: {exc}. 입력: {source[:160]}") from exc
    paragraph._p.append(elem)
    if display:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_before = Pt(8)
        paragraph.paragraph_format.space_after = Pt(13)
        paragraph.paragraph_format.keep_together = True
    return True


BLOCK_OPEN_RE = re.compile(r"^\s*(\\\[|\$\$|\[)\s*$")
BLOCK_CLOSE = {r"\[": r"\]", "$$": "$$", "[": "]"}
MATH_INLINE_RE = re.compile(r"(?<!\\)\$(?!\$)([^\n$]+?)(?<!\\)\$(?!\$)|\\\((.+?)\\\)")
BLOCK_SINGLE_RE = re.compile(r"^\s*(?:\\\[(.*?)\\\]|\$\$(.*?)\$\$)\s*$")
TOKEN_RE = re.compile(r"ZZTMATH(?:D|I)\d{5}ZZ")


def tokenize_math(markdown: str):
    """Shield inline and block LaTeX from Markdown parsing, including HTML entities.

    Math between raw Markdown fenced-code delimiters is never touched.
    """
    math = {}
    output = []
    lines = markdown.splitlines(keepends=True)
    idx = 0
    in_fence = None
    i = 0

    def marker(latex, kind):
        nonlocal idx
        k = f"ZZTMATH{kind}{idx:05d}ZZ"
        idx += 1
        math[k] = (normalize_latex(latex), kind == "D")
        return k

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        fence_match = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence_match:
            seq = fence_match.group(1)
            if in_fence is None:
                in_fence = seq
            elif seq[0] == in_fence[0] and len(seq) >= len(in_fence):
                in_fence = None
            output.append(line)
            i += 1
            continue
        if in_fence:
            output.append(line)
            i += 1
            continue
        opener = BLOCK_OPEN_RE.match(stripped)
        if opener:
            begin = opener.group(1)
            close = BLOCK_CLOSE[begin]
            j = i + 1
            while j < len(lines) and lines[j].strip() != close:
                j += 1
            if j < len(lines):
                content = "".join(lines[i + 1 : j])
                if begin != "[" or re.search(r"\\[A-Za-z]+|[_^]\\?\{", content):
                    output.append("\n" + marker(content, "D") + "\n")
                    i = j + 1
                    continue
        one = BLOCK_SINGLE_RE.match(stripped)
        if one:
            output.append(marker(one.group(1) or one.group(2), "D") + "\n")
            i += 1
            continue
        # Never transform backtick-enclosed inline code.
        parts = re.split(r"(`+[^`\n]*`+)", line)
        for k, part in enumerate(parts):
            if k % 2:
                continue
            parts[k] = MATH_INLINE_RE.sub(
                lambda m: marker(m.group(1) or m.group(2), "I"), part
            )
        output.append("".join(parts))
        i += 1
    return "".join(output), math
