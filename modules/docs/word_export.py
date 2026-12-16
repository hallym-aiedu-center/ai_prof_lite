"""Print-friendly Korean technical textbook DOCX renderer from Markdown.

Uses python-docx; reads headings, lists, inline formatting, fenced code,
Markdown tables, references, and inserts chapter figures.
"""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from markdown_it import MarkdownIt
from modules.docs.language_control import UI, resolve_language
from modules.docs.math_render import tokenize_math, TOKEN_RE
from modules.docs.equation_engine import convert_all
from modules.docs.publication_checks import gate_manuscript, repair_legacy_math_markers
from copy import deepcopy
from modules.docs.bibliography import prepare_print_manuscript
from modules.docs.teaching_quality import add_generic_rubric

NAVY = RGBColor(21, 41, 74)
DARK = RGBColor(32, 44, 62)
TEAL = RGBColor(3, 123, 137)
MUTED = RGBColor(100, 115, 134)
LIGHT = "F0F5F9"
PAPER = "F6F8FA"
COBALT = RGBColor(48, 76, 123)
GOLD = RGBColor(180, 118, 42)
ACCENT = "078E9D"

# Academic textbook layout: print-first, single-column, restrained monochrome.
INK = RGBColor(32, 32, 32)
CHARCOAL = RGBColor(61, 61, 61)
BOOK_GRAY = RGBColor(109, 109, 109)
BOOK_BODY_FONT = "Noto Serif CJK KR"
BOOK_HEAD_FONT = "Noto Sans CJK KR"


def _font(run, family: str = "맑은 고딕", size=None, bold=None, color=None) -> None:
    run.font.name = family
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.rFonts
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    fonts.set(qn("w:eastAsia"), family)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color


def _set_shading(cell, fill):
    tcpr = cell._tc.get_or_add_tcPr()
    shd = tcpr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tcpr.append(shd)
    shd.set(qn("w:fill"), fill)


def _set_cell_margin(cell, top=110, start=135, bottom=100, end=135):
    tcpr = cell._tc.get_or_add_tcPr()
    margins = tcpr.first_child_found_in("w:tcMar")
    if margins is None:
        margins = OxmlElement("w:tcMar")
        tcpr.append(margins)
    for name, val in [("top", top), ("start", start), ("bottom", bottom), ("end", end)]:
        v = OxmlElement("w:" + name)
        v.set(qn("w:w"), str(val))
        v.set(qn("w:type"), "dxa")
        margins.append(v)


def _paragraph_border(paragraph, side="bottom", color="D6E2E8", size=8):
    ppr = paragraph._p.get_or_add_pPr()
    borders = ppr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        ppr.append(borders)
    node = OxmlElement("w:" + side)
    node.set(qn("w:val"), "single")
    node.set(qn("w:sz"), str(size))
    node.set(qn("w:color"), color)
    node.set(qn("w:space"), "6")
    borders.append(node)


def _keep_table_rows(rows):
    # Header rows are not permitted to split; long code rows remain splittable.
    for row in rows:
        props = row._tr.get_or_add_trPr()
        item = OxmlElement("w:cantSplit")
        props.append(item)


def _add_field(paragraph, instruction: str):
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    body = OxmlElement("w:instrText")
    body.set(qn("xml:space"), "preserve")
    body.text = instruction
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = "1"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for e in (begin, body, separate, text, end):
        run._r.append(e)


def _bookmark(paragraph, name: str, idx: int):
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(idx))
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(idx))
    paragraph._p.insert(0, start)
    paragraph._p.append(end)


def _internal_link(paragraph, text: str, anchor: str, color=TEAL):
    link = OxmlElement("w:hyperlink")
    link.set(qn("w:anchor"), anchor)
    r = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    c = OxmlElement("w:color")
    c.set(qn("w:val"), f"{color[0]:02X}{color[1]:02X}{color[2]:02X}")
    rpr.append(c)
    r.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    r.append(t)
    link.append(r)
    paragraph._p.append(link)


def _external_link(paragraph, text: str, url: str):
    """Emit actual clickable hyperlink, not merely underlined source labels."""
    rel_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    elem = OxmlElement("w:hyperlink")
    elem.set(qn("r:id"), rel_id)
    run = OxmlElement("w:r")
    style = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "078E9D")
    under = OxmlElement("w:u")
    under.set(qn("w:val"), "single")
    style.append(color)
    style.append(under)
    run.append(style)
    value = OxmlElement("w:t")
    value.text = text
    run.append(value)
    elem.append(run)
    paragraph._p.append(elem)


def _setup_styles(doc, language="ko", edition="long", title=""):
    labels = UI[resolve_language(language)]
    sec = doc.sections[0]
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(2.35)
    sec.bottom_margin = Cm(2.1)
    sec.left_margin = Cm(2.5)
    sec.right_margin = Cm(2.25)
    sec.header_distance = Cm(1.05)
    sec.footer_distance = Cm(1.0)
    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = "맑은 고딕"
    normal.font.size = Pt(10.35 if edition == "long" else 10)
    normal.font.color.rgb = DARK
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "맑은 고딕")
    normal.paragraph_format.line_spacing = 1.48 if edition == "long" else 1.38
    normal.paragraph_format.space_after = Pt(8 if edition == "long" else 6)
    normal.paragraph_format.widow_control = True
    for style, sz, col, before, after in [
        ("Heading 1", 21.5, NAVY, 23, 12),
        ("Heading 2", 14.0, COBALT, 17, 8),
        ("Heading 3", 11.2, TEAL, 11, 5),
    ]:
        s = styles[style]
        s.font.name = "맑은 고딕"
        s.font.size = Pt(sz)
        s.font.color.rgb = col
        s.font.bold = True
        s._element.rPr.rFonts.set(qn("w:eastAsia"), "맑은 고딕")
        s.paragraph_format.space_before = Pt(before)
        s.paragraph_format.space_after = Pt(after)
        s.paragraph_format.keep_with_next = True
        s.paragraph_format.keep_together = True
    for typ in ("List Bullet", "List Number"):
        styles[typ].font.name = "맑은 고딕"
        styles[typ].font.size = Pt(10)
    settings = doc.settings.element
    update = OxmlElement("w:updateFields")
    update.set(qn("w:val"), "true")
    settings.append(update)
    # distinct running head
    head = sec.header.paragraphs[0]
    head.text = (
        ("본교재  |  " if edition == "long" else "학생용 복습 노트  |  ")
        + (title[:46] or labels["running"])
        if language == "ko"
        else (
            ("TEXTBOOK  |  " if edition == "long" else "STUDY NOTES  |  ") + title[:46]
        )
    )
    head.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for r in head.runs:
        _font(r, size=8, color=MUTED)
    _paragraph_border(head, "bottom", "D3DEE5", 5)
    footer = sec.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = footer.add_run(
        ("TEXTBOOK · MAIN CHAPTER" if edition == "long" else "STUDY NOTES · REVIEW")
        + "  |  "
    )
    _font(r, size=7.7, color=MUTED)
    _add_field(footer, "PAGE")


def _md() -> MarkdownIt:
    return MarkdownIt("commonmark").enable("table").enable("strikethrough")


def _is_chapter_heading(text):
    return bool(
        re.match(
            r"^\s*(?:제\s*\d+\s*장|제\d+章|第\s*\d+\s*章|\d+\s*장|Chapter\s+\d+|Capítulo\s+\d+|Chapitre\s+\d+|Kapitel\s+\d+)",
            text,
            re.I,
        )
    )


def _is_book_title(text, title, index):
    return index == 0 and (
        text.strip() == title.strip() or not _is_chapter_heading(text.strip())
    )


def _collect_headings(tokens, title):
    heads = []
    idx = 0
    for i, t in enumerate(tokens):
        if t.type != "heading_open" or i + 1 >= len(tokens):
            continue
        text = tokens[i + 1].content.strip()
        level = int(t.tag[1])
        if text.strip().lower() in ("목차", "table of contents"):
            idx += 1
            continue
        if level == 1 and _is_book_title(text, title, idx):
            idx += 1
            continue
        idx += 1
        anchor = f"textbook_h_{i}"
        heads.append((i, level, text, anchor))
    return heads


def _insert_equation(paragraph, key, equations, *, display=False):
    """Insert a pre-validated native OMML equation. No text fallbacks."""
    if key not in equations:
        raise RuntimeError(f"Word 수식 사전 변환 결과가 없습니다: {key}")
    paragraph._p.append(deepcopy(equations[key]))
    if display:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_before = Pt(9)
        paragraph.paragraph_format.space_after = Pt(14)
        paragraph.paragraph_format.keep_together = True


def _inline(paragraph, token, language="ko", equations=None):
    children = token.children or []
    bold = 0
    italic = 0
    strike = 0
    link = None
    for c in children:
        if c.type == "strong_open":
            bold += 1
        elif c.type == "strong_close":
            bold = max(0, bold - 1)
        elif c.type == "em_open":
            italic += 1
        elif c.type == "em_close":
            italic = max(0, italic - 1)
        elif c.type == "s_open":
            strike += 1
        elif c.type == "s_close":
            strike = max(0, strike - 1)
        elif c.type == "link_open":
            link = dict(c.attrs or {}).get("href")
        elif c.type == "link_close":
            link = None
        elif c.type in ("text", "code_inline", "html_inline"):
            text = (
                c.content
                if c.type != "html_inline"
                else re.sub(r"<[^>]+>", "", c.content)
            )
            if not text:
                continue
            if link and c.type == "text":
                _external_link(paragraph, text, link)
                continue
            # Korean postpositions after a closing ')' occasionally make
            # CommonMark keep emphasis delimiters as literal text.
            # Recover only remaining literal **bold** / *italic* spans.
            fragments = (
                re.split(r"(\*\*[^*\n]+\*\*|(?<!\*)\*[^*\n]+\*(?!\*))", text)
                if c.type == "text"
                else [text]
            )
            for frag in fragments:
                if not frag:
                    continue
                extra_bold = frag.startswith("**") and frag.endswith("**")
                extra_italic = (
                    not extra_bold and frag.startswith("*") and frag.endswith("*")
                )
                frag = (
                    frag[2:-2] if extra_bold else frag[1:-1] if extra_italic else frag
                )
                # LaTeX has been shielded from Markdown's escaping and underscore
                # emphasis processing. Insert real Office Math objects in-place.
                parts = (
                    TOKEN_RE.split(frag) if c.type == "text" and equations else [frag]
                )
                keys = TOKEN_RE.findall(frag) if c.type == "text" and equations else []
                for n, plain in enumerate(parts):
                    if plain:
                        run = paragraph.add_run(plain)
                        _font(
                            run,
                            family="Consolas"
                            if c.type == "code_inline"
                            else "맑은 고딕",
                            size=9 if c.type == "code_inline" else None,
                            bold=bool(bold) or extra_bold,
                            color=TEAL if link else None,
                        )
                        run.italic = bool(italic) or extra_italic
                        run.font.strike = bool(strike)
                        if link:
                            run.underline = True
                    if n < len(keys):
                        _insert_equation(paragraph, keys[n], equations, display=False)
        elif c.type in ("softbreak", "hardbreak"):
            paragraph.add_run("\n")
        elif c.type == "image":
            paragraph.add_run(
                "["
                + UI[resolve_language(language)]["image"]
                + ": "
                + (c.content or "")
                + "]"
            )
    if not children and token.content:
        paragraph.add_run(token.content)


def _code_block(doc, code, lang=""):
    table = doc.add_table(rows=1, cols=1)
    table.autofit = False
    table.columns[0].width = Cm(16.0)
    cell = table.cell(0, 0)
    _set_shading(cell, "F0F4F7")
    _set_cell_margin(cell, 150, 170, 150, 170)
    para = cell.paragraphs[0]
    para.paragraph_format.space_after = Pt(0)
    para.paragraph_format.line_spacing = 1.1
    para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    para.paragraph_format.first_line_indent = Cm(0)
    if lang:
        r = para.add_run(lang.upper() + "\n")
        _font(r, family="Consolas", size=8, bold=True, color=TEAL)
    lines = code.rstrip("\n").splitlines()
    for idx, line in enumerate(lines):
        if idx > 0:
            para.add_run("\n")
        r = para.add_run(line or " ")
        _font(r, family="Consolas", size=8.2, color=DARK)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)


def _table(doc, rows, equations=None):
    if not rows:
        return
    cols = max(len(r) for r in rows)
    t = doc.add_table(rows=len(rows), cols=cols)
    t.style = "Table Grid"
    t.autofit = True
    for i, row in enumerate(rows):
        for j in range(cols):
            c = t.cell(i, j)
            c.text = ""
            cell_value = str(row[j]) if j < len(row) else ""
            cell_para = c.paragraphs[0]
            # Table contents are Markdown inline, not literal strings.
            # This preserves bold and code and avoids printing **markers**.
            parsed = _md().parseInline(cell_value)
            if parsed:
                _inline(cell_para, parsed[0], equations=equations)
            elif cell_value:
                cell_para.add_run(cell_value)
            c.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            _set_cell_margin(c, 90, 110, 85, 110)
            if i == 0:
                _set_shading(c, "E6F3F5")
            elif i % 2 == 0:
                _set_shading(c, "F7F9FB")
            for p in c.paragraphs:
                p.paragraph_format.space_after = Pt(1)
                # Short textbook comparison tables read better unbroken.
                if i == 0 or (len(rows) <= 5 and i < len(rows) - 1):
                    p.paragraph_format.keep_with_next = True
                for r in p.runs:
                    _font(
                        r,
                        size=8.6,
                        bold=i == 0 or bool(r.bold),
                        color=NAVY if i == 0 else DARK,
                    )
    _keep_table_rows(t.rows[:1])
    # Repeat column labels when the table spans more than one printed page.
    header_pr = t.rows[0]._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    header_pr.append(repeat)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)


def _add_figure(doc, image_path, caption):
    path = Path(image_path)
    if not path.exists():
        return
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    run = p.add_run()
    run.add_picture(str(path), width=Cm(15.9))
    c = doc.add_paragraph()
    c.alignment = WD_ALIGN_PARAGRAPH.CENTER
    c.paragraph_format.space_after = Pt(15)
    r = c.add_run(caption)
    _font(r, size=8.7, color=MUTED)


def _add_cover(doc, title, audience, author, cover_path, language="ko", edition="long"):
    """Textbook chapter and student notes get different, restrained print covers."""
    is_ko = resolve_language(language) == "ko"
    long = edition == "long"
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(60)
    r = p.add_run(
        "UNIVERSITY · COMPUTER SCIENCE" if long else "STUDENT EDITION · QUICK REVIEW"
    )
    _font(r, size=9.2, bold=True, color=TEAL if long else GOLD)
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    _paragraph_border(p, "top", "078E9D" if long else "B4762A", 20)
    p.paragraph_format.space_after = Pt(30)
    kicker = (
        ("본교재  |  개념·원리·실습" if long else "학생용 복습 자료  |  핵심·예제·점검")
        if is_ko
        else ("MAIN TEXTBOOK CHAPTER" if long else "STUDY AND REVIEW NOTES")
    )
    r = p.add_run(kicker)
    _font(r, size=12, bold=True, color=COBALT if long else GOLD)
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(13)
    p.paragraph_format.space_after = Pt(20)
    p.paragraph_format.keep_together = True
    r = p.add_run(title)
    _font(r, size=29 if len(title) > 36 else 32, bold=True, color=NAVY)
    p = doc.add_paragraph()
    r = p.add_run(
        (
            "기초 개념에서 실습·평가까지 이어지는 대학 강의용 장별 원고"
            if long
            else "강의 전후 15분 복습을 위한 핵심 학습 노트"
        )
        if is_ko
        else (
            "Concepts, examples and assessed labs"
            if long
            else "Review essentials and self-check"
        )
    )
    _font(r, size=11.6, color=MUTED)
    _paragraph_border(p, "bottom", "B5CAD6", 6)
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(21)
    r = p.add_run(("대상 독자   " if is_ko else "Audience  ") + audience)
    _font(r, size=10, color=DARK)
    if long and Path(cover_path).exists():
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(22)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run().add_picture(str(cover_path), width=Cm(14.4))
    else:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(32)
        r = p.add_run("READ  /  RECALL  /  APPLY")
        _font(r, size=13, bold=True, color=TEAL)
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(24)
    r = p.add_run(
        author
        + "   |   "
        + (
            "강의용 편집 초안 · 출판 전 원전 및 코드 검수 필요"
            if is_ko
            else "Editorial draft · verify sources and code"
        )
    )
    _font(r, size=8.4, color=MUTED)
    doc.add_page_break()


def _add_toc(doc, heads, language="ko"):
    labels = UI[resolve_language(language)]
    p = doc.add_paragraph(
        ("학습 안내 · 목차" if language == "ko" else labels["toc"]), style="Heading 1"
    )
    p.paragraph_format.space_after = Pt(18)
    for _, lvl, txt, anchor in heads:
        if lvl > 2:
            continue
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.7 if lvl == 2 else 0)
        p.paragraph_format.space_after = Pt(6 if lvl == 1 else 3)
        _internal_link(p, txt, anchor, color=NAVY if lvl == 1 else TEAL)
        for run in p.runs:
            _font(run, size=10.4 if lvl == 1 else 9.3, bold=lvl == 1)
    n = doc.add_paragraph()
    r = n.add_run(labels["toc_note"])
    _font(r, size=8, color=MUTED)
    doc.add_page_break()


def _compact_standalone_source_notes(content: str) -> str:
    """Suppress report-like standalone evidence paragraphs in the printed book.

    Bibliography preparation must run first, so source links remain recorded.
    The original Markdown is never edited.
    """
    return re.sub(
        r"(?m)^\s*(?:근거(?:와\s*수식\s*출처)?|근거\s*자료|Sources?|Evidence)\s*[:：]\s*[^\n]+\n",
        "",
        content,
    )


def _book_field(paragraph, label: str = ""):
    if label:
        run = paragraph.add_run(label)
        _font(run, family=BOOK_HEAD_FONT, size=8, color=BOOK_GRAY)
    _add_field(paragraph, "PAGE")


def _setup_classic_styles(doc, language="ko", edition="long", title=""):
    """Korean B5-ish printed university textbook, with genuine running furniture."""
    sec = doc.sections[0]
    sec.page_width = Cm(18.8)
    sec.page_height = Cm(25.7)
    sec.top_margin = Cm(2.12)
    sec.bottom_margin = Cm(2.03)
    sec.left_margin = Cm(2.33)
    sec.right_margin = Cm(1.92)
    sec.header_distance = Cm(1.12)
    sec.footer_distance = Cm(1.1)
    # In a one-file chapter the first page has no running head, as in print books.
    sec.different_first_page_header_footer = True
    doc.settings.odd_and_even_pages_header_footer = True
    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = BOOK_BODY_FONT
    normal.font.size = Pt(9.7 if edition == "long" else 9.4)
    normal.font.color.rgb = INK
    normal._element.get_or_add_rPr().get_or_add_rFonts().set(
        qn("w:eastAsia"), BOOK_BODY_FONT
    )
    fmt = normal.paragraph_format
    fmt.line_spacing = 1.4 if edition == "long" else 1.34
    fmt.space_after = Pt(5.0 if edition == "long" else 3.7)
    fmt.first_line_indent = Cm(0.38)
    fmt.widow_control = True
    fmt.keep_together = False
    fmt.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    for sty, sz, bef, aft in [
        ("Heading 1", 19.0, 17, 12),
        ("Heading 2", 12.7, 17, 6),
        ("Heading 3", 10.55, 11, 4),
    ]:
        h = styles[sty]
        h.font.name = BOOK_HEAD_FONT
        h.font.size = Pt(sz)
        h.font.bold = True
        h.font.color.rgb = INK
        h._element.get_or_add_rPr().get_or_add_rFonts().set(
            qn("w:eastAsia"), BOOK_HEAD_FONT
        )
        h.paragraph_format.space_before = Pt(bef)
        h.paragraph_format.space_after = Pt(aft)
        h.paragraph_format.first_line_indent = Cm(0)
        h.paragraph_format.keep_with_next = True
        h.paragraph_format.keep_together = True
        h.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    for style in ("List Bullet", "List Number"):
        st = styles[style]
        st.font.name = BOOK_BODY_FONT
        st.font.size = Pt(9.5)
        st._element.get_or_add_rPr().get_or_add_rFonts().set(
            qn("w:eastAsia"), BOOK_BODY_FONT
        )
        st.paragraph_format.space_after = Pt(2.7)
        st.paragraph_format.first_line_indent = Cm(0)
    settings = doc.settings.element
    update = OxmlElement("w:updateFields")
    update.set(qn("w:val"), "true")
    settings.append(update)
    # Running head: half-spread conventions (outer-aligned, thin lower rule).
    chapter_header = next(
        (w for w in re.split(r"[—:：|]", title) if w.strip()), title
    ).strip()
    odd = sec.header.paragraphs[0]
    odd.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = odd.add_run(chapter_header[:42])
    _font(r, BOOK_HEAD_FONT, 8, color=CHARCOAL)
    _paragraph_border(odd, "bottom", "8B8B8B", 4)
    even = sec.even_page_header.paragraphs[0]
    even.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = even.add_run(
        "운영체제" if language == "ko" and "운영체제" in title else title[:38]
    )
    _font(r, BOOK_HEAD_FONT, 8, color=CHARCOAL)
    _paragraph_border(even, "bottom", "8B8B8B", 4)
    for which, alignment in (
        (sec.footer, WD_ALIGN_PARAGRAPH.RIGHT),
        (sec.even_page_footer, WD_ALIGN_PARAGRAPH.LEFT),
        (sec.first_page_footer, WD_ALIGN_PARAGRAPH.CENTER),
    ):
        foot = which.paragraphs[0]
        foot.alignment = alignment
        _book_field(foot)
        for rr in foot.runs:
            _font(rr, BOOK_HEAD_FONT, 8, color=INK)


def _setup_report_styles(doc, language="ko", edition="long", title="", audience=""):
    """A4 report with one body column, symmetric margins and restrained headings."""
    _setup_classic_styles(doc, language, edition, title)
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.4)
    sec.top_margin = sec.bottom_margin = Cm(2.2)
    sec.different_first_page_header_footer = False
    doc.settings.odd_and_even_pages_header_footer = False
    columns = sec._sectPr.find(qn("w:cols"))
    if columns is None:
        columns = OxmlElement("w:cols")
        sec._sectPr.append(columns)
    columns.set(qn("w:num"), "1")
    for name in ("Normal", "List Bullet", "List Number"):
        style = doc.styles[name]
        style.font.name = BOOK_HEAD_FONT
        style.font.size = Pt(10.5)
        style._element.get_or_add_rPr().get_or_add_rFonts().set(
            qn("w:eastAsia"), BOOK_HEAD_FONT
        )
    normal = doc.styles["Normal"].paragraph_format
    normal.first_line_indent = Cm(0)
    normal.alignment = WD_ALIGN_PARAGRAPH.LEFT
    normal.space_after = Pt(7)
    normal.line_spacing = 1.45
    for name in ("Heading 1", "Heading 2", "Heading 3"):
        doc.styles[name].font.color.rgb = NAVY
    heading = doc.add_paragraph()
    _font(heading.add_run(title), BOOK_HEAD_FONT, 23, bold=True, color=NAVY)
    heading.paragraph_format.space_after = Pt(8)
    if audience:
        meta = doc.add_paragraph()
        _font(meta.add_run(audience), BOOK_HEAD_FONT, 10, color=MUTED)
        meta.paragraph_format.space_after = Pt(16)


def _book_chapter_opening(doc, label: str, edition="long"):
    """Typeset a chapter opening, not a presentation cover page."""
    match = re.match(
        r"^\s*(?:제\s*(\d+)\s*장|Chapter\s+(\d+))\s*[:：.]?\s*(.*)$", label, re.I
    )
    num = (match.group(1) or match.group(2)) if match else None
    name = match.group(3).strip() if match else label
    if num:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(34 if edition == "long" else 15)
        p.paragraph_format.space_after = Pt(7)
        p.paragraph_format.first_line_indent = Cm(0)
        p.paragraph_format.keep_with_next = True
        r = p.add_run(f"제 {num} 장" if edition == "long" else f"{num}  |  핵심 복습")
        _font(r, BOOK_HEAD_FONT, 10.5 if edition == "long" else 10, True, BOOK_GRAY)
    p = doc.add_paragraph(style="Heading 1")
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(15 if edition == "long" else 9)
    r = p.add_run(name)
    _font(r, BOOK_HEAD_FONT, 20.5 if edition == "long" else 16.2, True, INK)
    _paragraph_border(p, "bottom", "888888", 6)
    return p


def _classic_figure(doc, image_path, caption):
    path = Path(image_path)
    if not path.is_file():
        return
    # Printed diagrams are neutral; source art is kept untouched.
    from PIL import Image, ImageOps
    from io import BytesIO

    pic = Image.open(path).convert("RGB")
    pic = ImageOps.grayscale(pic).convert("RGB")
    stream = BytesIO()
    pic.save(stream, format="PNG", optimize=True)
    stream.seek(0)
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.first_line_indent = Cm(0)
    paragraph.paragraph_format.space_before = Pt(8)
    paragraph.paragraph_format.space_after = Pt(2)
    paragraph.paragraph_format.keep_with_next = True
    paragraph.add_run().add_picture(stream, width=Cm(13.65))
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Cm(0)
    p.paragraph_format.space_after = Pt(10)
    p.paragraph_format.keep_together = True
    r = p.add_run(caption)
    _font(r, BOOK_HEAD_FONT, 8.1, color=CHARCOAL)


def _classic_figure_anchor(spec: dict, label: str) -> bool:
    if spec.get("anchor"):
        return spec["anchor"].casefold() in label.casefold()
    caption = spec.get("caption", "")
    if "상태 전이" in caption or "프로세스" in caption:
        return bool(re.search(r"프로세스|process", label, re.I))
    if "가상 주소" in caption or "메모리" in caption:
        return bool(re.search(r"가상 메모리|주소 변환|virtual memory", label, re.I))
    return bool(re.search(r"개요|구조|architecture|overview", label, re.I))


def _classic_code(doc, code, lang=""):
    _code_block(doc, code, lang)
    table = doc.tables[-1]
    c = table.cell(0, 0)
    _set_shading(c, "F6F6F6")
    for run in c.paragraphs[0].runs:
        if run.font.color and run.font.color.rgb == TEAL:
            run.font.color.rgb = CHARCOAL
    if len(doc.paragraphs):
        doc.paragraphs[-1].paragraph_format.space_after = Pt(2)


def _classic_table(doc, rows, equations=None):
    _table(doc, rows, equations)
    t = doc.tables[-1]
    for idx, row in enumerate(t.rows):
        for c in row.cells:
            _set_shading(
                c, "EAEAEA" if idx == 0 else ("FFFFFF" if idx % 2 else "F7F7F7")
            )
            for p in c.paragraphs:
                p.paragraph_format.first_line_indent = Cm(0)
                for r in p.runs:
                    _font(
                        r,
                        BOOK_HEAD_FONT if idx == 0 else BOOK_BODY_FONT,
                        8.3,
                        bold=idx == 0 or bool(r.bold),
                        color=INK,
                    )


def export_docx(
    book_md: Path,
    dest: Path,
    *,
    title: str,
    audience: str = "",
    author: str = "학습 교재",
    image_map: dict | None = None,
    language: str = "ko",
    edition: str = "long",
    sources: list[dict] | None = None,
    layout: str = "spread",
    instructor: bool = False,
) -> Path:
    """No OpenAI call; deterministic DOCX creation using existing Markdown."""
    book_md = Path(book_md)
    dest = Path(dest)
    # Recover earlier math warnings only when the intact LaTeX survives.
    # Validate the repaired text BEFORE creating a Word document. Other
    # unresolved editorial warnings cause an explicit publishing error.
    original = book_md.read_text(encoding="utf-8")
    from modules.docs.student_exercises import (
        split_student_teacher,
        assert_student_has_no_answers,
    )

    if not instructor:
        original, _removed_answers = split_student_teacher(original)
        assert_student_has_no_answers(original)
    content, fixes = repair_legacy_math_markers(original)
    gate_manuscript(book_md, content_override=content)
    # Generic pedagogy supplements are labeled as recommendations, not observed facts.
    if layout == "coursepack":
        content, rubric_inserted = add_generic_rubric(content, edition)
    # Never print the complete search-hit list as if it were an authored bibliography.
    content, bibliography_audit = prepare_print_manuscript(content, sources, language)
    if layout in ("report", "classic", "spread"):
        content = _compact_standalone_source_notes(content)
    if fixes:
        book_md.with_name(book_md.stem + ".math_repaired.md").write_text(
            content, encoding="utf-8"
        )
        book_md.with_name(book_md.stem + ".math_repair_report.txt").write_text(
            "원본 원고는 변경하지 않았습니다. 수식 복구 내역:\n"
            + "\n".join(fixes)
            + "\n",
            encoding="utf-8",
        )
    sanitized, formulas = tokenize_math(content)
    # Commands left outside explicit math delimiters are never silently printed.
    # Ignore fenced and inline code where TeX macros can be legitimate examples.
    raw_text = re.sub(r"(?ms)^\s*(```|~~~).*?^\s*\1\s*$", "", sanitized)
    raw_text = re.sub(r"`[^`\n]*`", "", raw_text)
    leftovers = re.findall(
        r"\\(?:iff|implies|bar|overline|hat|frac|dfrac|sum|prod|sqrt|land|lor|leq|geq|begin|end|operatorname|mathbb|text)\b",
        raw_text,
    )
    if leftovers:
        report = book_md.with_name("publication_errors.txt")
        report.write_text(
            "수식 구분자 없이 남아 있는 LaTeX 명령: " + ", ".join(leftovers[:30]),
            encoding="utf-8",
        )
        raise ValueError(
            f"본문에 Word 수식으로 렌더링되지 않는 LaTeX 명령이 있습니다: {report}"
        )
    equations = convert_all(formulas)
    if layout == "spread":
        from modules.docs.spread_word import render_spread

        render_spread(
            content,
            dest,
            title=title,
            image_map=image_map,
            source_dir=book_md.parent,
            edition=edition,
            instructor=instructor,
        )
        return Path(dest)
    tokens = _md().parse(sanitized)
    heads = _collect_headings(tokens, title)
    anchor_lookup = {i: (lvl, txt, anchor) for i, lvl, txt, anchor in heads}
    language = resolve_language(language)
    labels = UI[language]
    doc = Document()
    print_layout = layout in ("report", "classic")
    if layout == "report":
        _setup_report_styles(doc, language, edition, title, audience)
    elif layout == "classic":
        _setup_classic_styles(doc, language, edition, title)
    else:
        _setup_styles(doc, language, edition, title)
    doc.core_properties.language = language
    if not print_layout:
        cover_path = book_md.parent / "images" / "cover_art.png"
        _add_cover(doc, title, audience, author, cover_path, language, edition)
        if (
            edition == "long"
            or sum(
                1 for _, lev, txt, _ in heads if lev == 1 and _is_chapter_heading(txt)
            )
            > 1
        ):
            _add_toc(doc, heads, language)
    chapter_no = 0
    first_title_seen = False
    list_stack = []
    quote = False
    skip_local_toc = False
    pending_figures = []
    figure_no = 0
    current_section_label = ""
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if skip_local_toc and t.type == "heading_open":
            skip_local_toc = False
        if skip_local_toc:
            i += 1
            continue
        if t.type == "heading_open":
            level = int(t.tag[1])
            inline = tokens[i + 1]
            label = inline.content.strip()
            if label.lower() in ("목차", "table of contents"):
                skip_local_toc = True
                i += 3
                continue
            if level == 1 and not first_title_seen:
                first_title_seen = True
                if _is_book_title(label, title, 0):
                    i += 3
                    continue
            if print_layout:
                if level == 1 and _is_chapter_heading(label):
                    if chapter_no > 0:
                        doc.add_page_break()
                    chapter_no += 1
                    p = _book_chapter_opening(doc, label, edition)
                    pending_figures = [
                        fig
                        for fig in (image_map or {}).get(str(chapter_no), [])
                        if fig.get("editions", "both") in ("both", edition)
                    ]
                    figure_no = 0
                else:
                    p = doc.add_paragraph(style=f"Heading {min(level, 3)}")
                    _inline(p, inline, language, equations)
                    p.paragraph_format.first_line_indent = Cm(0)
                    if level == 1:
                        _paragraph_border(p, "bottom", "AAAAAA", 5)
                if i in anchor_lookup:
                    _bookmark(p, anchor_lookup[i][2], i + 1)
                if level == 2:
                    current_section_label = label
                if level in (2, 3) and pending_figures:
                    matched = []
                    for spec in pending_figures:
                        # Slide-style learning-flow illustrations do not enter the printed book.
                        if "학습 순서" in spec.get(
                            "caption", ""
                        ) or "학습 흐름도" in spec.get("caption", ""):
                            matched.append(spec)
                        elif not spec.get("trigger") and _classic_figure_anchor(
                            spec, label
                        ):
                            figure_no += 1
                            _classic_figure(
                                doc,
                                spec["path"],
                                f"{labels['figure']} {chapter_no}-{figure_no}. {spec['caption']}",
                            )
                            matched.append(spec)
                    for spec in matched:
                        pending_figures.remove(spec)
            else:
                if level == 1 and (chapter_no > 0 or _is_chapter_heading(label)):
                    if chapter_no > 0:
                        doc.add_page_break()
                p = doc.add_paragraph(style=f"Heading {min(level, 3)}")
                _inline(p, inline, language, equations)
                if level == 1:
                    _paragraph_border(
                        p, "bottom", "078E9D" if edition == "long" else "B4762A", 13
                    )
                    p.paragraph_format.space_before = Pt(22)
                elif re.search(
                    r"(학습 목표|핵심 정리|학습 점검|연습문제|복습|평가 기준|실습|참고|인용 자료|Learning objectives|Labs|Exercises)",
                    label,
                    re.I,
                ):
                    _paragraph_border(p, "bottom", "D1E3E9", 5)
                if level == 1 and _is_chapter_heading(label):
                    note = doc.add_paragraph()
                    note.paragraph_format.space_after = Pt(15)
                    note.paragraph_format.keep_with_next = True
                    r = note.add_run(
                        "THEORY   /   EXAMPLE   /   LAB   /   REVIEW"
                        if edition == "long"
                        else "SUMMARY   /   RECALL   /   CHECK"
                    )
                    _font(
                        r,
                        size=8.1,
                        bold=True,
                        color=GOLD if edition == "short" else TEAL,
                    )
                if i in anchor_lookup:
                    _bookmark(p, anchor_lookup[i][2], i + 1)
                if level == 1 and _is_chapter_heading(label):
                    chapter_no += 1
                    specs = (image_map or {}).get(str(chapter_no), [])
                    for fig_no, spec in enumerate(specs, 1):
                        _add_figure(
                            doc,
                            spec["path"],
                            f"{labels['figure']} {chapter_no}-{fig_no}. {spec['caption']}",
                        )
            i += 3
            continue
        if t.type in ("bullet_list_open", "ordered_list_open"):
            list_stack.append(
                {
                    "kind": "ordered" if t.type == "ordered_list_open" else "bullet",
                    "number": 0,
                }
            )
        elif t.type in ("bullet_list_close", "ordered_list_close"):
            if list_stack:
                list_stack.pop()
        elif t.type == "blockquote_open":
            quote = True
        elif t.type == "blockquote_close":
            quote = False
        elif t.type == "paragraph_open":
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            if nxt and nxt.type == "inline":
                # A display equation must occupy its own paragraph, not get
                # rendered as a Markdown heading or a literal TeX string.
                candidate = nxt.content.strip()
                if candidate in formulas and formulas[candidate][1]:
                    p = doc.add_paragraph()
                    _insert_equation(p, candidate, equations, display=True)
                    i += 3
                    continue
                if quote:
                    table = doc.add_table(rows=1, cols=1)
                    cell = table.cell(0, 0)
                    _set_shading(cell, "EAF5F7")
                    _set_cell_margin(cell)
                    p = cell.paragraphs[0]
                    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    p.paragraph_format.first_line_indent = Cm(0)
                    _inline(p, nxt, language, equations)
                    for r in p.runs:
                        _font(r, size=9.2, color=TEAL)
                else:
                    ordered = bool(list_stack and list_stack[-1]["kind"] == "ordered")
                    p = doc.add_paragraph(
                        style="List Bullet" if list_stack and not ordered else "Normal"
                    )
                    if ordered:
                        list_stack[-1]["number"] += 1
                        p.paragraph_format.left_indent = Cm(0.8)
                        p.paragraph_format.first_line_indent = Cm(-0.5)
                        r = p.add_run(f"{list_stack[-1]['number']}.   ")
                        _font(r, size=10.3, color=NAVY)
                    if len(list_stack) > 1:
                        p.paragraph_format.left_indent = Cm(0.6 * (len(list_stack) - 1))
                    _inline(p, nxt, language, equations)
                    if print_layout and pending_figures:
                        plain_paragraph = re.sub(r"[*_`]", "", nxt.content)
                        matched = []
                        for spec in pending_figures:
                            trigger = spec.get("trigger")
                            if (
                                trigger
                                and trigger in plain_paragraph
                                and _classic_figure_anchor(spec, current_section_label)
                            ):
                                figure_no += 1
                                _classic_figure(
                                    doc,
                                    spec["path"],
                                    f"{labels['figure']} {chapter_no}-{figure_no}. {spec['caption']}",
                                )
                                matched.append(spec)
                        for spec in matched:
                            pending_figures.remove(spec)
                    # If the next Markdown block is a displayed formula, keep
                    # this explanation with it to avoid a stranded equation
                    # at the top of a new textbook page.
                    if i + 4 < len(tokens) and tokens[i + 3].type == "paragraph_open":
                        after = tokens[i + 4]
                        if after.type == "inline":
                            key = after.content.strip()
                            if key in formulas and formulas[key][1]:
                                p.paragraph_format.keep_with_next = True
                i += 3
                continue
        elif t.type in ("fence", "code_block"):
            (_classic_code if print_layout else _code_block)(
                doc, t.content, t.info.strip() if t.info else ""
            )
        elif t.type == "table_open":
            j = i + 1
            rows = []
            row = []
            in_cell = False
            while j < len(tokens) and tokens[j].type != "table_close":
                cur = tokens[j]
                if cur.type == "tr_open":
                    row = []
                elif cur.type in ("th_open", "td_open"):
                    in_cell = True
                elif cur.type == "inline" and in_cell:
                    row.append(cur.content)
                elif cur.type in ("th_close", "td_close"):
                    in_cell = False
                elif cur.type == "tr_close":
                    rows.append(row)
                j += 1
            (_classic_table if print_layout else _table)(doc, rows, equations)
            i = j
        elif t.type == "hr":
            pass
        i += 1
    if print_layout:
        # Academic print uses neutral ink rather than coursepack UI-style cyan.
        for node in doc.element.body.iter():
            if node.tag == qn("w:color") and node.get(qn("w:val"), "").upper() in (
                "078E9D",
                "037B89",
            ):
                node.set(qn("w:val"), "555555")
            if node.tag == qn("w:shd") and node.get(qn("w:fill"), "").upper() in (
                "EAF5F7",
                "E6F3F5",
                "F0F4F7",
            ):
                node.set(qn("w:fill"), "F2F2F2")
    dest.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest)
    return dest
