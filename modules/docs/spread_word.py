"""Editable two-page-spread-inspired Korean print textbook Word layout.

Outer margin notes, blue running furniture, boxed section markers, tables and
anchored illustrations are genuine DOCX paragraphs/tables (not a page image).
Generic Markdown is paginated into one layout table per Word page. The conservative
packing limit is intentionally lower than the physical limit to prevent overflow.
"""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import math
import re
from io import BytesIO

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image
from markdown_it import MarkdownIt

BLUE = RGBColor(47, 117, 177)
SKY = RGBColor(89, 151, 207)
MID = RGBColor(109, 159, 205)
NAVY = RGBColor(20, 70, 121)
INK = RGBColor(36, 40, 47)
GRAY = RGBColor(100, 112, 125)
BORDER = "9CC0E0"
PALE = "EDF5FD"
HEAD_FONT = "Noto Sans CJK KR"
BODY_FONT = "Noto Sans CJK KR"
MONO = "DejaVu Sans Mono"


@dataclass
class Block:
    kind: str
    text: str
    level: int = 0
    data: object = None
    anchor: str = ""


# spread_word.py


def _norm_key(s: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"[`*_~#:.()\[\]<>/\-]", "", s or "")).casefold()


def _resolve_figure_path(fig: dict, base: Path | None = None) -> Path | None:
    path = Path(fig["path"])
    if not path.exists() and base:
        path = base / path
    return path if path.exists() else None


def _append_figure_block(
    blocks: list, fig: dict, base: Path | None, image_count_ref: list[int]
):
    path = _resolve_figure_path(fig, base)
    if path is not None:
        blocks.append(Block("figure", fig.get("caption", "그림"), data=path))
        image_count_ref[0] += 1


def _color(run, sz, *, bold=False, color=INK, font=BODY_FONT):
    run.font.name = font
    run.font.size = Pt(sz)
    run.font.bold = bold
    run.font.color.rgb = color
    rf = run._element.get_or_add_rPr().get_or_add_rFonts()
    rf.set(qn("w:eastAsia"), font)


def _shade(cell, fill):
    tcpr = cell._tc.get_or_add_tcPr()
    node = tcpr.find(qn("w:shd"))
    if node is None:
        node = OxmlElement("w:shd")
        tcpr.append(node)
    node.set(qn("w:fill"), fill)


def _margin(cell, top=70, start=80, bottom=70, end=80):
    tcpr = cell._tc.get_or_add_tcPr()
    mar = tcpr.find(qn("w:tcMar"))
    if mar is None:
        mar = OxmlElement("w:tcMar")
        tcpr.append(mar)
    for name, val in [("top", top), ("start", start), ("bottom", bottom), ("end", end)]:
        node = mar.find(qn("w:" + name))
        if node is None:
            node = OxmlElement("w:" + name)
            mar.append(node)
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")


def _border(cell, side="left", color=BORDER, size=7, typ="dotted"):
    pr = cell._tc.get_or_add_tcPr()
    borders = pr.find(qn("w:tcBorders"))
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        pr.append(borders)
    b = OxmlElement("w:" + side)
    b.set(qn("w:val"), typ)
    b.set(qn("w:sz"), str(size))
    b.set(qn("w:color"), color)
    borders.append(b)


def _noborder(table):
    pr = table._tbl.tblPr
    borders = pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        pr.append(borders)
    for side in ["top", "left", "bottom", "right", "insideH", "insideV"]:
        node = OxmlElement("w:" + side)
        node.set(qn("w:val"), "nil")
        borders.append(node)


def _no_row_split(row):
    trpr = row._tr.get_or_add_trPr()
    obj = OxmlElement("w:cantSplit")
    trpr.append(obj)


def _min_paragraph(p, before=0, after=0, line=1.20, keep=False):
    fmt = p.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing = line
    fmt.first_line_indent = Cm(0)
    fmt.left_indent = Cm(0)
    fmt.keep_with_next = keep


def _parsed_inline(paragraph, text, formulas, equations):
    # Reuse existing publication-grade Markdown and equation formatting.
    from modules.docs.word_export import _inline

    tok = MarkdownIt("commonmark").parseInline(text)
    if tok:
        _inline(paragraph, tok[0], "ko", equations)
    else:
        _color(paragraph.add_run(text), 9.2)
    for run in paragraph.runs:
        _color(run, 9.0, bold=(run.bold is True), color=INK, font=BODY_FONT)


def _plain(s):
    return re.sub(r"\*\*|__|`|\[[^\]]+\]\([^)]*\)", "", s).strip()


def _fit_col_widths(rows, total_cm=11.25, min_cm=1.15):
    """내용 길이에 비례해 열 너비를 계산한다."""
    if not rows or not rows[0]:
        return []

    cols = len(rows[0])
    scores = []

    for c in range(cols):
        values = []
        for row in rows:
            if c < len(row):
                values.append(len(_plain(str(row[c]))))
            else:
                values.append(0)

        header_len = values[0] if values else 0
        body_len = max(values[1:] or [0])

        # 헤더는 약간 더 가중치
        score = max(header_len * 1.35, body_len, 4)
        scores.append(score)

    total_score = sum(scores) or cols
    widths = [max(min_cm, total_cm * (s / total_score)) for s in scores]

    # 최소폭 보정 후 남는/넘치는 폭 정리
    current = sum(widths)
    if current < total_cm:
        widths[scores.index(max(scores))] += total_cm - current
    elif current > total_cm:
        overflow = current - total_cm
        order = sorted(range(cols), key=lambda i: widths[i], reverse=True)
        for idx in order:
            reducible = max(0, widths[idx] - min_cm)
            delta = min(reducible, overflow)
            widths[idx] -= delta
            overflow -= delta
            if overflow <= 0.01:
                break

    return widths


def _visual_chars(value: str) -> float:
    """Estimate display width; Hangul uses about a full em, Latin ~half em."""
    plain = _plain(str(value))
    return sum(1.0 if (ord(c) > 127) else 0.55 for c in plain)


def table_column_widths(data: list[list[str]], total_cm: float = 11.10) -> list[float]:
    """Allocate fixed column widths from content, instead of equal narrow columns."""
    n = len(data[0]) if data else 0
    if not n:
        return []
    if n == 1:
        return [total_cm]
    # The headers remain readable even when one prose column is much longer.
    low = {2: 2.2, 3: 1.6, 4: 1.3}.get(n, 1.1)
    scores = []
    for c in range(n):
        lengths = [_visual_chars(row[c]) for row in data if c < len(row)]
        header = lengths[0] if lengths else 0
        scores.append(
            max(5.0, min(55.0, max(lengths[:20], default=0) * 0.70 + header * 0.30))
        )
    free = max(0.0, total_cm - low * n)
    score_sum = sum(scores)
    widths = [low + free * score / score_sum for score in scores]
    # Exact total width avoids overflowing the parent cell in Word.
    widths[-1] = total_cm - sum(widths[:-1])
    return widths


def _table_height(data: list[list[str]]) -> float:
    if not data:
        return 0.0
    widths = table_column_widths(data)
    total = 8.0
    for row in data:
        lines = max(
            (
                math.ceil(_visual_chars(value) / max(width * 2.8, 3.0))
                for value, width in zip(row, widths)
            ),
            default=1,
        )
        total += max(22.0, 11.0 * max(1, lines) + 9.0)
    return total


def _table_blocks(data: list[list[str]]) -> list[Block]:
    """Keep printed tables readable; never squeeze 5+ prose columns into 11cm."""
    if not data:
        return []
    n = len(data[0])
    header = data[0]
    rows = data[1:]
    if not rows:
        return [Block("table", "", data=data)]
    wide = n > 4 or any(_visual_chars(cell) > 130 for row in rows for cell in row)
    if wide:
        # Vertical key/value record is legible and keeps all data; no text cut.
        return [Block("table_record", "", data=list(zip(header, row))) for row in rows]
    chunks = []
    current = [header]
    for row in rows:
        # Split by ACTUAL estimated table height, not only number of rows.
        if len(current) > 1 and (
            _table_height(current + [row]) > 240 or len(current) >= 7
        ):
            chunks.append(Block("table", "", data=current))
            current = [header]
        current.append(row)
    if len(current) > 1:
        chunks.append(Block("table", "", data=current))
    return chunks


def parse_markdown(
    markdown: str,
    *,
    image_map: dict | None = None,
    base: Path | None = None,
    edition: str = "long",
):
    """Parse chapter content, with anchored images and without pre-chapter debris."""
    lines = markdown.splitlines()
    blocks: list[Block] = []
    title = ""
    chapter, i, current = 0, 0, ""
    figures: list[dict] = []
    img_count = 0
    in_chapter = False

    def attach(spec):
        nonlocal img_count
        path = _resolve_figure_path(spec, base)
        if path:
            blocks.append(Block("figure", spec.get("caption", "개념도"), data=path))
            img_count += 1
            return True
        print(f"[그림 누락] 파일을 찾지 못했습니다: {spec.get('path', '')}")
        return False

    def finish_figures():
        # Preserve the chapter's remaining figure assets, even if an anchor is absent.
        for spec in figures[:]:
            if "학습 순서" in spec.get("caption", "") or "학습 흐름도" in spec.get(
                "caption", ""
            ):
                figures.remove(spec)
                continue
            attach(spec)
            figures.remove(spec)

    def anchor_match(anchor, heading):
        a, h = str(anchor or "").strip(), str(heading or "").strip()
        if not a:
            return False
        if re.fullmatch(r"\d+(?:\.\d+)+", a):
            return bool(re.match(r"^" + re.escape(a) + r"(?![\d.])(?:\s|$)", h))
        return _norm_key(a) in _norm_key(h)

    while i < len(lines):
        s, stripped = lines[i], lines[i].strip()
        if not stripped:
            i += 1
            continue
        if re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", stripped):
            i += 1
            continue
        head = re.match(r"^(#{1,6})\s+(.+?)\s*$", s)
        if head:
            level, value = len(head.group(1)), head.group(2).strip()
            ch = bool(
                level == 1
                and re.search(
                    r"^\s*(?:[제第]\s*\d+\s*(?:장|章)|Chapter\s+\d+)", value, re.I
                )
            )
            if chapter == 0 and not ch:
                if level == 1 and not title:
                    title = value
                i += 1
                continue
            if ch:
                if in_chapter:
                    finish_figures()
                chapter += 1
                in_chapter = True
                current = ""
                blocks.append(Block("chapter", value, 1))
                figures = [
                    dict(f)
                    for f in (image_map or {}).get(str(chapter), [])
                    if f.get("editions", "both") in ("both", edition)
                    and not any(
                        k in f.get("caption", "") for k in ("학습 순서", "학습 흐름도")
                    )
                ]
            else:
                blocks.append(Block("heading", value, level))
                if level == 2:
                    current = value
                for spec in figures[:]:
                    if not spec.get("trigger") and anchor_match(
                        spec.get("anchor", ""), value
                    ):
                        attach(spec)
                        figures.remove(spec)
            i += 1
            continue
        if not in_chapter:
            i += 1
            continue
        if stripped.startswith(("```", "~~~")):
            fence = stripped[:3]
            i += 1
            code = []
            while i < len(lines) and not lines[i].lstrip().startswith(fence):
                code.append(lines[i])
                i += 1
            if i < len(lines):
                i += 1
            for k in range(0, len(code), 17):
                blocks.append(Block("code", "\n".join(code[k : k + 17])))
            continue
        if stripped.startswith("$$"):
            formula = [s]
            i += 1
            while i < len(lines) and not lines[i].strip().endswith("$$"):
                formula.append(lines[i])
                i += 1
            if i < len(lines):
                formula.append(lines[i])
                i += 1
            blocks.append(Block("equation", "\n".join(formula)))
            continue
        markdown_image = re.match(r"^!\[([^]]*)\]\(([^)]+)\)\s*$", stripped)
        if markdown_image:
            spec = {"path": markdown_image.group(2), "caption": markdown_image.group(1)}
            attach(spec)
            i += 1
            continue
        if (
            stripped.startswith("|")
            and i + 1 < len(lines)
            and lines[i + 1].lstrip().startswith("|")
        ):
            data = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = [x.strip() for x in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", x or "") for x in cells):
                    data.append(cells)
                i += 1
            blocks.extend(_table_blocks(data))
            continue
        if stripped.startswith(">"):
            notes = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                notes.append(lines[i].lstrip()[1:].strip())
                i += 1
            blocks.append(Block("point", " ".join(notes)))
            continue
        if re.match(r"^(?:[-*+]\s|\d+[.)]\s)", stripped):
            items = []
            while i < len(lines) and re.match(r"^\s*(?:[-*+]\s|\d+[.)]\s)", lines[i]):
                items.append(re.sub(r"^\s*(?:[-*+]\s|\d+[.)]\s)", "", lines[i]))
                i += 1
            for k in range(0, len(items), 5):
                blocks.append(Block("list", "", data=items[k : k + 5]))
            continue
        prose = [stripped]
        i += 1
        while (
            i < len(lines)
            and lines[i].strip()
            and not re.match(r"^\s*(?:#|```|~~~|>|\||[-*+]\s|\d+[.)]\s|!\[)", lines[i])
        ):
            if re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", lines[i].strip()):
                i += 1
                break
            prose.append(lines[i].strip())
            i += 1
        sentence = " ".join(prose)
        blocks.append(Block("paragraph", sentence, anchor=current))
        for spec in figures[:]:
            anchor = spec.get("anchor", "")
            trigger = spec.get("trigger", "")
            if (
                trigger
                and _norm_key(trigger) in _norm_key(sentence)
                and (not anchor or anchor_match(anchor, current))
            ):
                attach(spec)
                figures.remove(spec)
            elif not trigger and not anchor:
                attach(spec)
                figures.remove(spec)
    if in_chapter:
        finish_figures()
    # Move figures placed right after headings after the corresponding first paragraph.
    j = 1
    while j < len(blocks):
        if blocks[j].kind == "figure" and blocks[j - 1].kind == "heading":
            figure = blocks.pop(j)
            k = j
            while k < len(blocks) and blocks[k].kind not in (
                "chapter",
                "heading",
                "paragraph",
            ):
                k += 1
            if k < len(blocks) and blocks[k].kind == "paragraph":
                blocks.insert(k + 1, figure)
            else:
                blocks.insert(j, figure)
            j += 1
        else:
            j += 1
    # Long paragraphs would otherwise place a figure AFTER an entire wall of
    # text. Split at a natural sentence boundary and continue the remaining
    # prose BELOW the figure, improving both pedagogy and page utilization.
    index = 1
    while index < len(blocks):
        if blocks[index].kind == "figure" and blocks[index - 1].kind == "paragraph":
            preceding = blocks[index - 1]
            text = preceding.text
            if len(text) > 420:
                boundaries = [
                    m.end()
                    for m in re.finditer(r"(?<=[.?!。])\s+(?=[가-힣A-Za-z])", text)
                ]
                cutoff = next((pos for pos in boundaries if 220 <= pos <= 420), None)
                if cutoff is not None and len(text) - cutoff >= 90:
                    preceding.text = text[:cutoff].rstrip()
                    blocks.insert(
                        index + 1,
                        Block(
                            "paragraph", text[cutoff:].lstrip(), anchor=preceding.anchor
                        ),
                    )
                    index += 1
        index += 1
    blocks = _reposition_generated_figures(blocks, image_map, edition)
    if not any(b.kind == "chapter" for b in blocks):
        raise ValueError("장 제목 인식 실패: Word에 빈 본문을 저장하지 않습니다.")
    return (
        blocks,
        title or (blocks[0].text if blocks else "교재"),
        sum(1 for b in blocks if b.kind == "figure"),
    )


def _reposition_generated_figures(
    blocks: list[Block], image_map: dict | None, edition: str
) -> list[Block]:
    """Put generated figures after explanations in matching sections/subsections.

    The legacy parser can add unmatched pictures at the end of each chapter.
    This pass moves them beside their content, retaining source Markdown images.
    """
    if not image_map:
        return blocks

    from collections import defaultdict

    def norm(value):
        return re.sub(r"[\W_]+", "", str(value or ""), flags=re.UNICODE).casefold()

    def number(value):
        m = re.match(r"^\s*(\d+(?:\.\d+)+)(?![\d.])", str(value or ""))
        return m.group(1) if m else None

    def eligible(title):
        return not re.search(
            r"목차|차례|학습\s*목표|연습\s*문제|참고\s*문헌|요약|복습|평가\s*기준",
            title,
            re.I,
        )

    output = []
    chapter_starts = [i for i, b in enumerate(blocks) if b.kind == "chapter"]
    if not chapter_starts:
        return blocks
    output.extend(blocks[: chapter_starts[0]])
    chapter_starts.append(len(blocks))

    for chapter_idx in range(len(chapter_starts) - 1):
        chunk = blocks[chapter_starts[chapter_idx] : chapter_starts[chapter_idx + 1]]
        specs = [
            dict(f)
            for f in (image_map or {}).get(str(chapter_idx + 1), [])
            if f.get("editions", "both") in ("both", edition)
            and not any(k in f.get("caption", "") for k in ("학습 순서", "학습 흐름도"))
        ]
        if not specs:
            output.extend(chunk)
            continue
        spec_by_name = defaultdict(list)
        for spec in specs:
            if spec.get("path"):
                spec_by_name[Path(spec["path"]).name].append(spec)

        figures, content = [], []
        for block in chunk:
            filename = (
                Path(block.data).name if block.kind == "figure" and block.data else ""
            )
            if filename and spec_by_name.get(filename):
                figures.append((block, spec_by_name[filename].pop(0)))
            else:
                content.append(block)
        if not figures:
            output.extend(chunk)
            continue

        headings = [
            (i, b.level, b.text)
            for i, b in enumerate(content)
            if b.kind == "heading" and 2 <= b.level <= 4
        ]
        broad_sections = [
            (i, level, title)
            for i, level, title in headings
            if level == 2 and eligible(title)
        ]
        # Key: insertion point in the original block order.
        insertion_points = defaultdict(list)
        section_usage = defaultdict(int)

        for fig_idx, (figure, spec) in enumerate(figures):
            anchor = str(spec.get("anchor") or "")
            title = str(spec.get("section_title") or spec.get("heading") or "")
            anchor_num = number(anchor) or number(title)
            matching = None
            if anchor_num:
                matching = next(
                    (
                        (i, lev, heading)
                        for i, lev, heading in headings
                        if number(heading) == anchor_num
                    ),
                    None,
                )
            if matching is None:
                for key in (title, anchor):
                    plain_key = norm(re.sub(r"^\d+(?:\.\d+)+\s*", "", key))
                    if len(plain_key) < 3:
                        continue
                    matching = next(
                        (
                            (i, lev, heading)
                            for i, lev, heading in headings
                            if plain_key
                            == norm(re.sub(r"^\d+(?:\.\d+)+\s*", "", heading))
                            or (len(plain_key) >= 3 and plain_key in norm(heading))
                        ),
                        None,
                    )
                    if matching:
                        break
            if matching is None and broad_sections:
                order = spec.get("section_index")
                target = (
                    order - 1
                    if isinstance(order, int) and 1 <= order <= len(broad_sections)
                    else min(fig_idx, len(broad_sections) - 1)
                )
                matching = broad_sections[target]
                print(
                    f"[그림 위치 추정] {anchor or title or figure.text} → '{matching[2]}' "
                    "(원고와 그림 계획의 절 제목이 일치하지 않음)"
                )
            if matching is None:
                # Intro-only chapter: do not put the figure at the end of the chapter.
                matching = (0, 1, chunk[0].text)
            at, level, _ = matching
            stop = next(
                (idx for idx, lev, _ in headings if idx > at and lev <= level),
                len(content),
            )
            candidates = [
                pos for pos in range(at + 1, stop) if content[pos].kind == "paragraph"
            ]
            if not candidates:
                candidates = [
                    pos
                    for pos in range(at + 1, stop)
                    if content[pos].kind
                    in ("point", "list", "code", "table", "table_record")
                ]
            if not candidates:
                candidates = [at]
            used = section_usage[at]
            section_usage[at] += 1
            insertion_points[candidates[min(used, len(candidates) - 1)]].append(figure)

        for position, block in enumerate(content):
            pictures = insertion_points.get(position, [])
            if pictures and block.kind == "paragraph" and len(block.text) > 500:
                # Split oversized prose at an actual sentence boundary.
                boundaries = [
                    m.end() for m in re.finditer(r"(?<=[.!?。])\s+", block.text)
                ]
                split_at = next(
                    (offset for offset in boundaries if 200 <= offset <= 360), None
                )
                if split_at and len(block.text) - split_at > 100:
                    output.append(
                        Block(
                            "paragraph",
                            block.text[:split_at].rstrip(),
                            anchor=block.anchor,
                        )
                    )
                    output.extend(pictures)
                    output.append(
                        Block(
                            "paragraph",
                            block.text[split_at:].lstrip(),
                            anchor=block.anchor,
                        )
                    )
                    continue
            output.append(block)
            output.extend(pictures)
    return output


def block_height(b: Block, width_chars=32):
    # Estimate Korean character wraps in the main cell, in points.
    if b.kind == "chapter":
        return 70
    if b.kind == "heading":
        return 46 if b.level == 2 else 29 if b.level == 3 else 24
    if b.kind == "paragraph":
        return 12.6 * (math.ceil(len(_plain(b.text)) / width_chars) + 1) + 5
    if b.kind == "point":
        return 13 * max(2, math.ceil(len(b.text) / width_chars)) + 16
    if b.kind == "list":
        return sum(13 * max(1, math.ceil(len(_plain(s)) / 30)) + 4 for s in b.data) + 8
    if b.kind == "code":
        return 12.4 * (len(b.text.splitlines()) + 1) + 18
    if b.kind == "equation":
        return 43
    if b.kind == "figure":
        try:
            w, h = Image.open(b.data).size
            return min(163, 265 * h / w) + 34
        except Exception:
            return 125
    if b.kind == "table":
        return _table_height(b.data or [])
    if b.kind == "table_record":
        pairs = b.data or []
        return 18 + sum(
            max(21, 11 * math.ceil(_visual_chars(v) / 21) + 8) for k, v in pairs
        )
    return 23


def paginate(blocks: list[Block], *, edition="long"):
    pages = []
    group = []
    height = 0
    for b in blocks:
        size = block_height(b)
        # A little shorter on first chapter-opening page, prevent table wrapping.
        cap = 625 if group and any(bb.kind == "chapter" for bb in group) else 610
        if group and height + size > cap and b.kind not in ("chapter",):
            pages.append(group)
            group = []
            height = 0
        if b.kind == "chapter" and group:
            pages.append(group)
            group = []
            height = 0
        group.append(b)
        height += size
    if group:
        pages.append(group)
    # Never strand a section heading alone at the bottom of a page.
    for i in range(len(pages) - 1):
        while pages[i] and pages[i][-1].kind == "heading":
            pages[i + 1].insert(0, pages[i].pop())
    return [p for p in pages if p]


def _setup(doc, title="운영체제", chapter="제1장"):
    sec = doc.sections[0]
    sec.page_width = Cm(18.8)
    sec.page_height = Cm(25.7)
    sec.top_margin = Cm(1.35)
    sec.bottom_margin = Cm(1.38)
    sec.left_margin = Cm(1.5)
    sec.right_margin = Cm(1.55)
    sec.header_distance = Cm(0.73)
    sec.footer_distance = Cm(0.73)
    doc.settings.odd_and_even_pages_header_footer = True
    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(9.15)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    normal.font.color.rgb = INK
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = 1.25
    for h in ("Heading 1", "Heading 2", "Heading 3"):
        s = doc.styles[h]
        s.font.name = HEAD_FONT
        s.font.bold = True
        s._element.rPr.rFonts.set(qn("w:eastAsia"), HEAD_FONT)
        s.font.color.rgb = NAVY
    for hdr, alignment, label in [
        (sec.header, WD_ALIGN_PARAGRAPH.RIGHT, title[:29]),
        (sec.even_page_header, WD_ALIGN_PARAGRAPH.LEFT, chapter[:32]),
    ]:
        p = hdr.paragraphs[0]
        p.alignment = alignment
        _min_paragraph(p)
        _color(p.add_run(label), 7.8, color=BLUE)
    for ft, align in [
        (sec.footer, WD_ALIGN_PARAGRAPH.RIGHT),
        (sec.even_page_footer, WD_ALIGN_PARAGRAPH.LEFT),
    ]:
        p = ft.paragraphs[0]
        p.alignment = align
        _min_paragraph(p)
        r = p.add_run()
        b = OxmlElement("w:fldChar")
        b.set(qn("w:fldCharType"), "begin")
        t = OxmlElement("w:instrText")
        t.set(qn("xml:space"), "preserve")
        t.text = " PAGE "
        sep = OxmlElement("w:fldChar")
        sep.set(qn("w:fldCharType"), "separate")
        val = OxmlElement("w:t")
        val.text = "1"
        end = OxmlElement("w:fldChar")
        end.set(qn("w:fldCharType"), "end")
        for el in (b, t, sep, val, end):
            r._r.append(el)
        _color(r, 8, bold=True)


def _make_sidebar(cell, blocks):
    # Side-notes reproduce editorial treatment, extracted from the source only.
    _margin(cell, 105, 112, 85, 115)
    _border(cell, "left")
    text = []
    seen = set()
    for b in blocks:
        if b.kind != "paragraph":
            continue
        terms = re.findall(r"\*\*([^*]{2,35})\*\*", b.text)
        for term in terms[
            :1
        ]:  # one concept per source paragraph; no repeated note prose
            key = re.sub(r"\s", "", term)
            if key in seen:
                continue
            seen.add(key)
            description = re.sub(r"\*\*", "", b.text)
            description = re.split(r"(?<=[다요음됨함])\.\s+", description)[0]
            if 20 < len(description) < 320 and len(text) < 3:
                text.append((term, description[:105].rstrip()))
        if len(text) >= 3:
            break
    if not text:
        topics = [b.text for b in blocks if b.kind == "heading"]
        label = topics[0][:20] if topics else "학습 안내"
        text = [("학습 포인트", label + "의 핵심 개념과 본문 그림을 함께 확인하세요.")]
    p = cell.paragraphs[0]
    _min_paragraph(p, 0, 10)
    _color(p.add_run("▣  핵심 용어"), 8.5, bold=True, color=BLUE)
    for j, (word, definition) in enumerate(text):
        p = cell.add_paragraph()
        _min_paragraph(p, 8, 3)
        _color(p.add_run("▤  " + re.sub(r"[`*]", "", word)), 8.2, bold=True, color=BLUE)
        p = cell.add_paragraph()
        _min_paragraph(p, 0, 6, 1.24)
        _color(p.add_run(definition), 7.45, color=INK)
    p = cell.add_paragraph()
    _min_paragraph(p, 12, 4)
    _color(p.add_run("●  더 알아보기"), 8.2, bold=True, color=NAVY)
    p = cell.add_paragraph()
    _min_paragraph(p, 0, 3)
    _color(
        p.add_run("이 페이지의 그림과 표를 본문 설명과 연결하여 읽는다."),
        7.35,
        color=GRAY,
    )


def _tabs(cell, active=1):
    _margin(cell, 0, 0, 0, 0)
    for i in range(1, 15):
        p = cell.paragraphs[0] if i == 1 else cell.add_paragraph()
        _min_paragraph(p, 0, 0, 1.0)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(str(i))
        _color(
            r,
            7.4,
            color=RGBColor(255, 255, 255) if i == active else BLUE,
            bold=i == active,
        )
        if i == active:
            # Paragraph shading without image overlays.
            ppr = p._p.get_or_add_pPr()
            shade = OxmlElement("w:shd")
            shade.set(qn("w:fill"), "477EBA")
            ppr.append(shade)


def _figure(main, b: Block, fig_n: int):
    try:
        im = Image.open(b.data).convert("RGB")
        w, h = im.size
        im = Image.blend(im, Image.new("RGB", im.size, (221, 239, 251)), 0.12)

        # [수정] 그림을 조금 더 크게
        width = min(10.0, 6.3 * w / h)

        buff = BytesIO()
        im.save(buff, format="PNG")
        buff.seek(0)

        frame = main.add_table(rows=1, cols=1)
        frame.autofit = False
        frame.columns[0].width = Cm(12.1)

        _noborder(frame)
        c = frame.cell(0, 0)
        _shade(c, "E8F3FC")
        _margin(c, 60, 55, 55, 55)

        p = c.paragraphs[0]
        _min_paragraph(p, 0, 0, 1.0, keep=False)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run().add_picture(buff, width=Cm(width))

        cap = main.add_paragraph()
        _min_paragraph(cap, 0, 7, 1.07)
        _color(cap.add_run(f"그림 {fig_n}  "), 7.8, bold=True, color=BLUE)
        _color(cap.add_run(b.text), 7.65, color=INK)
    except Exception as exc:
        raise RuntimeError(f"그림 Word 삽입 실패: {b.data}") from exc


def _emit(main, b: Block, formulas: dict, equations: dict, fig_n=0, first=False):
    from modules.docs.word_export import _insert_equation

    if b.kind == "chapter":
        p = main.paragraphs[0] if first else main.add_paragraph()
        _min_paragraph(p, 0, 8, 1.12, keep=True)
        r = p.add_run(b.text)
        _color(r, 13.3, bold=True, color=NAVY)
        return
    elif b.kind == "heading":
        if b.level <= 2:
            t = main.add_table(rows=1, cols=2)
            t.autofit = False
            _noborder(t)

            a, c = t.rows[0].cells

            if m := re.match(r"^((?:\d+\.)+\d*|\d+)[.)]?\s+(.+)", b.text):
                label, txt = m.group(1).rstrip("."), m.group(2)
            else:
                label, txt = "§", b.text

            # [수정] 번호 셀은 내용만큼만, 제목 셀은 나머지 폭 사용
            num_w = min(max(1.45 + 0.22 * len(label), 1.55), 2.45)
            title_w = 11.25 - num_w

            t.columns[0].width = Cm(num_w)
            t.columns[1].width = Cm(title_w)
            a.width = Cm(num_w)
            c.width = Cm(title_w)

            _shade(a, "5B96C8")
            _margin(a, 45, 35, 55, 35)
            p = a.paragraphs[0]
            _min_paragraph(p, 0, 0, 1.10)
            _color(p.add_run(label), 11.4, bold=True, color=RGBColor(255, 255, 255))

            _margin(c, 40, 70, 35, 25)
            p = c.paragraphs[0]
            _min_paragraph(p, 0, 0, 1.12)
            _color(p.add_run(txt), 11.6, bold=True, color=INK)
            return
        p = main.add_paragraph()
        _min_paragraph(p, 9, 4, 1.15, keep=True)
        _color(p.add_run("●  " + b.text), 10.1, bold=True, color=NAVY)
    elif b.kind == "paragraph":
        p = main.add_paragraph()
        _min_paragraph(p, 3, 5, 1.34)
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        # Inline content uses the original markdown inline parser and equation engine.
        _parsed_inline(p, b.text, formulas, equations)
        for r in p.runs:
            if not r.bold and not r.italic and r.font.size is None:
                _color(r, 9.0)
    elif b.kind == "point":
        tab = main.add_table(rows=1, cols=2)
        tab.autofit = False
        tab.columns[0].width = Cm(1.45)
        tab.columns[1].width = Cm(9.8)
        _noborder(tab)
        tag, body = tab.rows[0].cells
        _shade(tag, "629BCC")
        _margin(tag, 65, 35, 65, 35)
        _shade(body, "E6F1FC")
        _margin(body, 70, 90, 70, 70)
        p = tag.paragraphs[0]
        _min_paragraph(p, 0, 0, 1.15)
        _color(p.add_run("Point"), 9, bold=True, color=RGBColor(255, 255, 255))
        p = body.paragraphs[0]
        _min_paragraph(p, 0, 0, 1.22)
        _parsed_inline(
            p,
            re.sub(r"^\s*(?:\*\*Point\*\*|Point)\s*[:：-]?\s*", "", b.text, flags=re.I),
            formulas,
            equations,
        )
    elif b.kind == "list":
        for item in b.data:
            p = main.add_paragraph()
            _min_paragraph(p, 2, 3, 1.24)
            p.paragraph_format.left_indent = Cm(0.28)
            _color(p.add_run("▪  "), 9.3, bold=True, color=SKY)
            _parsed_inline(p, item, formulas, equations)
    elif b.kind == "table":
        data = b.data or []
        if not data:
            return
        widths = table_column_widths(data)
        tbl = main.add_table(rows=len(data), cols=len(widths))
        tbl.autofit = False
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        for k, w in enumerate(widths):
            tbl.columns[k].width = Cm(w)
        tbl.style = "Table Grid"
        for r, row in enumerate(data):
            _no_row_split(tbl.rows[r])
            for c in range(len(widths)):
                value = row[c] if c < len(row) else ""
                cell = tbl.cell(r, c)
                cell.width = Cm(widths[c])
                _margin(cell, 48, 55, 48, 55)
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                if r == 0:
                    _shade(cell, "D6E8F7")
                elif r % 2 == 0:
                    _shade(cell, "F3F8FD")
                p = cell.paragraphs[0]
                _min_paragraph(p, 0, 0, 1.15)
                _parsed_inline(p, value, formulas, equations)
                for run in p.runs:
                    _color(
                        run, 7.55 if len(widths) >= 4 else 8.0, bold=(r == 0), color=INK
                    )
        trpr = tbl.rows[0]._tr.get_or_add_trPr()
        repeat = OxmlElement("w:tblHeader")
        repeat.set(qn("w:val"), "true")
        trpr.append(repeat)
        main.add_paragraph().paragraph_format.space_after = Pt(2)
    elif b.kind == "table_record":
        pairs = b.data or []
        if not pairs:
            return
        t = main.add_table(rows=len(pairs), cols=2)
        t.autofit = False
        t.style = "Table Grid"
        t.columns[0].width = Cm(2.8)
        t.columns[1].width = Cm(8.3)
        for rid, (label, value) in enumerate(pairs):
            _no_row_split(t.rows[rid])
            a, c = t.rows[rid].cells
            a.width = Cm(2.8)
            c.width = Cm(8.3)
            _shade(a, "D6E8F7")
            _margin(a, 48, 60, 48, 60)
            _margin(c, 48, 70, 48, 70)
            p = a.paragraphs[0]
            _min_paragraph(p, 0, 0, 1.16)
            _parsed_inline(p, label, formulas, equations)
            for run in p.runs:
                _color(run, 7.8, bold=True, color=NAVY)
            p = c.paragraphs[0]
            _min_paragraph(p, 0, 0, 1.16)
            _parsed_inline(p, value, formulas, equations)
            for run in p.runs:
                _color(run, 8.0, color=INK)
        main.add_paragraph().paragraph_format.space_after = Pt(2)
    elif b.kind == "code":
        tab = main.add_table(rows=1, cols=1)
        tab.autofit = False
        tab.columns[0].width = Cm(11.25)
        _noborder(tab)
        c = tab.cell(0, 0)
        _shade(c, "F0F3F6")
        _margin(c, 95, 90, 80, 80)
        p = c.paragraphs[0]
        _min_paragraph(p, 0, 0, 1.15)
        _color(p.add_run(b.text), 7.25, font=MONO)
    elif b.kind == "equation":
        p = main.add_paragraph()
        _min_paragraph(p, 4, 6)
        key = b.text.strip()
        if key in equations:
            _insert_equation(p, key, equations, display=True)
        else:
            _color(p.add_run(key), 9.2)
    elif b.kind == "figure":
        _figure(main, b, fig_n)


# spread_word.py

# BEGIN SIDEBAR_V3_PAGE_CONTEXT


def _sidebar_plain_v3(value):
    text = str(value or "")
    text = re.sub(r"!\[[^]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[`*_#]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _sidebar_excerpt_v3(value, max_len=76):
    text = _sidebar_plain_v3(value)
    if len(text) <= max_len:
        return text
    candidates = re.split(r"(?<=[.!?。])\s+", text)
    if candidates and len(candidates[0]) >= 18 and len(candidates[0]) <= max_len:
        return candidates[0]
    return text[: max_len - 1].rstrip() + "…"


def _page_sidebar_notes_v3(page):
    """Notes extracted exclusively from the blocks packed on this page."""
    notes, seen = [], set()

    def add(key, source):
        key = _sidebar_plain_v3(key)[:16]
        source = _sidebar_excerpt_v3(source)
        sig = re.sub(r"\s+", "", source).casefold()
        if not key or len(source) < 5 or sig in seen:
            return
        notes.append((key, source))
        seen.add(sig)

    # Prefer an explicitly named concept with a definition on this page.
    for b in page:
        if b.kind != "paragraph":
            continue
        names = re.findall(r"\*\*([^*\n]{2,25})\*\*", b.text)
        for name in names[:1]:
            if len(_sidebar_plain_v3(b.text)) >= len(name) + 12:
                add(name, b.text)
                break
        if len(notes) >= 2:
            break

    # Add page-specific teaching content; never invent generic book notes.
    for b in page:
        if len(notes) >= 3:
            break
        if b.kind == "paragraph" and len(_sidebar_plain_v3(b.text)) >= 22:
            add("핵심 설명", b.text)
        elif b.kind == "figure":
            add("그림 해설", b.text)
        elif b.kind == "table" and b.data:
            header = b.data[0]
            if len(b.data) > 1:
                values = b.data[1]
                source = " · ".join(
                    f"{_sidebar_plain_v3(h)}: {_sidebar_plain_v3(v)}"
                    for h, v in zip(header, values)
                    if _sidebar_plain_v3(v)
                )
                add("표 읽기", source)
        elif b.kind == "table_record" and b.data:
            add("표 읽기", f"{b.data[0][0]}: {b.data[0][1]}")
        elif b.kind == "point":
            add("핵심 포인트", b.text)
        elif b.kind == "list" and b.data:
            add("확인 항목", b.data[0])
        elif b.kind == "code":
            functions = re.findall(
                r"(?m)^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(", b.text
            )
            if functions:
                add("예제 함수", ", ".join(f + "()" for f in functions[:3]))
    return notes[:3]


def _render_sidebar_v3(cell, page, section_context=""):
    """Render current-page notes. Skip notes entirely when no meaningful source exists."""
    _margin(cell, 85, 88, 70, 78)
    _border(cell, "left")
    notes = _page_sidebar_notes_v3(page)
    if not notes:
        return 0
    title = section_context or next(
        (b.text for b in page if b.kind == "heading" and b.level <= 3),
        "",
    )
    p = cell.paragraphs[0]
    _min_paragraph(p, 0, 7, 1.12)
    _color(p.add_run("▣  페이지 해설"), 8.4, bold=True, color=BLUE)
    if title:
        p = cell.add_paragraph()
        _min_paragraph(p, 0, 6, 1.13)
        _color(p.add_run(_sidebar_excerpt_v3(title, 33)), 7.65, bold=True, color=NAVY)
    for label, explanation in notes:
        p = cell.add_paragraph()
        _min_paragraph(p, 7, 2, 1.12)
        _color(p.add_run("● " + label), 7.6, bold=True, color=BLUE)
        p = cell.add_paragraph()
        _min_paragraph(p, 0, 5, 1.19)
        _color(p.add_run(explanation), 7.2, color=INK)
    return len(notes)


# END SIDEBAR_V3_PAGE_CONTEXT


def render_spread(
    markdown: str,
    dest: Path,
    *,
    title="",
    image_map=None,
    source_dir=None,
    edition="long",
    instructor=False,
):
    from modules.docs.word_export import _compact_standalone_source_notes
    from modules.docs.math_render import tokenize_math
    from modules.docs.equation_engine import convert_all
    from modules.docs.student_exercises import (
        split_student_teacher,
        assert_student_has_no_answers,
    )

    clean, answers = (markdown, "") if instructor else split_student_teacher(markdown)
    if not instructor:
        assert_student_has_no_answers(clean)

    clean = _compact_standalone_source_notes(clean)
    sanitized, formulas = tokenize_math(clean)
    equations = convert_all(formulas)

    # [수정] edition 전달
    first_chapter_for_spread_v3 = re.search(
        r"(?im)^#\s+(?:[제第]\s*\d+\s*(?:장|章)|Chapter\s+\d+\b)", sanitized
    )
    if first_chapter_for_spread_v3:
        sanitized = sanitized[first_chapter_for_spread_v3.start() :]
    blocks, found_title, count = parse_markdown(
        sanitized, image_map=image_map, base=source_dir, edition=edition
    )

    pages = paginate(blocks, edition=edition)
    doc = Document()
    _setup(
        doc,
        title or found_title,
        next((b.text for b in blocks if b.kind == "chapter"), title or found_title),
    )

    fig = 0
    # The opening banner shows the actual chapter (e.g. 제1장), not 1.1.
    # The first subsection is printed normally below it.
    display_band = None

    last_section = ""
    for ix, page in enumerate(pages):
        # Do not force a blank page after every estimated group. Word can use
        # the remaining space; the accompanying notes remain attached to this
        # content group rather than claiming an exact physical page number.

        if ix == 0:
            banner = doc.add_table(rows=1, cols=2)
            banner.autofit = False
            banner.columns[0].width = Cm(2.0)
            banner.columns[1].width = Cm(13.45)
            _noborder(banner)
            left, right = banner.rows[0].cells
            _shade(left, "4E4E50")
            _shade(right, "5895C9")
            _margin(left, 100, 70, 100, 70)
            _margin(right, 100, 120, 100, 70)
            p = left.paragraphs[0]
            _min_paragraph(p, 0, 0, 1.0)
            chapter_text = next(
                (b.text for b in page if b.kind == "chapter"), title or found_title
            )
            match = re.search(r"(?:[제第]\s*)?(\d+)\s*(?:장|章)", chapter_text)
            band_number = match.group(1) if match else "1"
            band_title = (
                display_band[1]
                if display_band
                else re.sub(
                    r"^\s*[제第]\s*\d+\s*(?:장|章)\s*[.:：]?\s*", "", chapter_text
                )
            )
            band_title = (band_title[:29] + "…") if len(band_title) > 30 else band_title
            _color(p.add_run(band_number), 19, bold=True, color=RGBColor(255, 255, 255))
            p = right.paragraphs[0]
            _min_paragraph(p, 0, 0, 1.0)
            _color(
                p.add_run(band_title), 15.5, bold=True, color=RGBColor(255, 255, 255)
            )
            spacer = doc.add_paragraph()
            _min_paragraph(spacer, 0, 5, 1.0)

        # Word's physical page boundary is chosen at render time. Since these
        # content groups can share a page, keep notes consistently on the right;
        # switching sides by GROUP index puts notes on both edges of one page.
        is_left = False
        # A sidebar plus a content cell; never generate the decorative 1-14 rail.
        tbl = doc.add_table(rows=1, cols=2)
        tbl.autofit = False
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        widths = [2.85, 12.55] if is_left else [12.55, 2.85]
        for col, width in zip(tbl.columns, widths):
            col.width = Cm(width)
        cells = tbl.rows[0].cells
        for cell, width in zip(cells, widths):
            cell.width = Cm(width)
        _noborder(tbl)
        if is_left:
            note, main = cells
        else:
            main, note = cells
        main.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
        _margin(main, 24, 55 if is_left else 35, 26, 38 if is_left else 55)
        current_headings = [
            b.text for b in page if b.kind == "heading" and b.level <= 3
        ]
        current_section = (
            last_section
            if page and page[0].kind not in ("chapter", "heading") and last_section
            else (current_headings[0] if current_headings else last_section)
        )
        _render_sidebar_v3(note, page, section_context=current_section)
        if current_headings:
            last_section = current_headings[-1]
        for j, b in enumerate(page):
            if b.kind == "chapter" and ix == 0:
                continue
            if display_band and ix == 0 and j == 1:
                continue
            if b.kind == "figure":
                fig += 1
            _emit(main, b, formulas, equations, fig_n=fig, first=(j == 0))

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest)
    return {
        "pages_packed": len(pages),
        "figure_count": fig,
        "answers_extracted": bool(answers),
        "answer_markdown": answers,
    }
