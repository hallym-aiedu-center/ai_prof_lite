"""Final DOCX pass: preserve asymmetric editorial tables and fit section numbers.

The tables in this generator are genuine Word tables.  Setting gridCol widths
without setting each cell's tcW leaves Word free to render a 50/50 split.
This module operates on ALL nested tables; it changes only recognized editorial
banner/section/Point tables, never normal data tables.
"""

from __future__ import annotations
import re
from pathlib import Path
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm

EDITORIAL_FILLS = {"5B96C8": "section", "629BCC": "point", "4E4E50": "banner"}
HEADING_PATTERN = re.compile(r"^(?:\d+(?:\.\d+){0,5}|§)$")


def _get_or_add(parent, tag):
    found = parent.find(qn("w:" + tag))
    if found is None:
        found = OxmlElement("w:" + tag)
        parent.append(found)
    return found


def _role_of_table(tbl):
    """Explicit role, falling back to shade + short heading-label signature."""
    pr = tbl.find(qn("w:tblPr"))
    if pr is not None:
        caption = pr.find(qn("w:tblCaption"))
        if caption is not None:
            value = caption.get(qn("w:val"), "")
            if value.startswith("textbook-layout:"):
                return value.split(":", 1)[1]
    rows = tbl.findall(qn("w:tr"))
    if len(rows) != 1:
        return None
    cells = rows[0].findall(qn("w:tc"))
    if len(cells) != 2:
        return None
    left = cells[0]
    left_text = "".join(n.text or "" for n in left.iter(qn("w:t"))).strip()
    pr = left.find(qn("w:tcPr"))
    shd = pr.find(qn("w:shd")) if pr is not None else None
    fill = shd.get(qn("w:fill"), "").upper() if shd is not None else ""
    role = EDITORIAL_FILLS.get(fill)
    if role == "section" and not HEADING_PATTERN.fullmatch(left_text):
        return None
    if role == "point" and left_text.casefold() != "point":
        return None
    if role == "banner" and not HEADING_PATTERN.fullmatch(left_text):
        return None
    return role


def _grid_total_twips(tbl):
    grid = tbl.find(qn("w:tblGrid"))
    if grid is None:
        return None
    widths = [int(el.get(qn("w:w"), "0")) for el in grid.findall(qn("w:gridCol"))]
    return sum(widths) if len(widths) == 2 and all(w > 0 for w in widths) else None


def _first_label(tbl):
    return "".join(
        n.text or ""
        for n in tbl.findall(qn("w:tr"))[0].findall(qn("w:tc"))[0].iter(qn("w:t"))
    ).strip()


def _label_cm(label):
    """Room for label glyphs and cell padding, but no unnecessary blue band."""
    if label == "§":
        return 1.25
    # Measured target: 1.1=1.35cm, 1.1.1=1.65cm, 1.1.1.1=1.95cm.
    return min(2.60, 1.05 + 0.15 * len(label))


def _set_word_widths(tbl, widths_twips):
    """Synchronize w:tblGrid, every w:tcW, and fixed w:tblW in OOXML."""
    pr = _get_or_add(tbl, "tblPr")
    w = _get_or_add(pr, "tblW")
    w.set(qn("w:type"), "dxa")
    w.set(qn("w:w"), str(sum(widths_twips)))
    layout = _get_or_add(pr, "tblLayout")
    layout.set(qn("w:type"), "fixed")
    grid = _get_or_add(tbl, "tblGrid")
    for node in list(grid):
        if node.tag == qn("w:gridCol"):
            grid.remove(node)
    for width in widths_twips:
        col = OxmlElement("w:gridCol")
        col.set(qn("w:w"), str(width))
        grid.append(col)
    for tr in tbl.findall(qn("w:tr")):
        cells = tr.findall(qn("w:tc"))
        if len(cells) != len(widths_twips):
            continue
        for cell, width in zip(cells, widths_twips):
            cell_pr = _get_or_add(cell, "tcPr")
            cell_width = _get_or_add(cell_pr, "tcW")
            cell_width.set(qn("w:type"), "dxa")
            cell_width.set(qn("w:w"), str(width))


def finalize_layout_tables(doc) -> dict:
    """Run immediately before Document.save. Also fixes older output documents.

    Only section/banner/Point tables are touched. Data tables are preserved.
    """
    stats = {"section": 0, "banner": 0, "point": 0}
    for tbl in doc.element.body.iter(qn("w:tbl")):
        role = _role_of_table(tbl)
        if role not in stats:
            continue
        total = _grid_total_twips(tbl)
        if total is None:
            continue
        if role == "section":
            label = _first_label(tbl)
            label_w = Cm(_label_cm(label)).twips
            label_w = min(label_w, int(total * 0.31))
        else:
            # Existing designed proportional grid for the cover band and Point.
            label_w = int(
                tbl.find(qn("w:tblGrid")).findall(qn("w:gridCol"))[0].get(qn("w:w"))
            )
        _set_word_widths(tbl, [label_w, total - label_w])
        stats[role] += 1
    return stats


def fix_existing_word(src: str | Path, dst: str | Path | None = None):
    src = Path(src)
    if dst is None:
        dst = src.with_name(src.stem + "_fixed.docx")
    dst = Path(dst)
    doc = Document(src)
    stats = finalize_layout_tables(doc)
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dst)
    return dst, stats


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="마지막 단계에서 Word 섹션 제목/Point/장 헤더의 열 너비를 보정"
    )
    parser.add_argument("source", help="기존 DOCX 경로")
    parser.add_argument("--out", help="수정된 DOCX 경로(생략 시 _fixed.docx)")
    args = parser.parse_args()
    output, summary = fix_existing_word(args.source, args.out)
    print(f"보정 완료: {output}")
    print("보정한 표:", summary)
