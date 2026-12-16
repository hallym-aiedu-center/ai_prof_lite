"""Best-effort import of this project's older DOCX into editable Markdown.

Pandoc preserves Office Math as LaTeX; python-docx recovers source-code
whitespace that DOCX->GFM often drops in the 1-cell styled code tables.
The result requires editorial review; imported citations are not validated.
"""

from __future__ import annotations
import argparse
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from docx import Document

BLOCK = re.compile(r"<table>.*?</table>", re.DOTALL)
IMAGE = re.compile(r"<img\s+[^>]+/?>\s*", re.I)


def import_chapter(
    source: Path, destination: Path, title: str = "", *, preserve_catalog: bool = False
) -> Path:
    from modules.docs.bibliography import strip_discovery_appendix

    source = Path(source)
    destination = Path(destination)
    if not source.exists():
        raise FileNotFoundError(source)
    with TemporaryDirectory() as td:
        temp = Path(td)
        exported = temp / "raw.md"
        try:
            subprocess.run(
                [
                    "pandoc",
                    str(source),
                    "-f",
                    "docx",
                    "-t",
                    "gfm",
                    "--wrap=none",
                    "--extract-media",
                    str(temp / "media"),
                    "-o",
                    str(exported),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "기존 DOCX 가져오기는 pandoc 프로그램이 필요합니다."
            ) from exc
        text = exported.read_text(encoding="utf-8")
    original = Document(source)
    old_code = []
    for table in original.tables:
        if len(table.columns) != 1:
            continue
        raw = table.cell(0, 0).text
        lines = raw.splitlines()
        if lines and lines[0].strip().upper() in {
            "PYTHON",
            "BASH",
            "TEXT",
            "SHELL",
            "JSON",
            "SQL",
            "JAVASCRIPT",
        }:
            code = "\n".join(lines[1:]).rstrip()
            lang = lines[0].strip().lower()
            old_code.append((lang, code))
    position = 0

    def substitute(match):
        nonlocal position
        if position < len(old_code):
            # Not every 1-col HTML table is a code block. Check first text tag.
            if not re.search(
                r"<th>\s*<strong>\s*(?:PYTHON|BASH|TEXT|SHELL|JSON|SQL|JAVASCRIPT)",
                match.group(0),
                re.I,
            ):
                return match.group(0)
            lang, code = old_code[position]
            position += 1
            return "\n```" + lang + "\n" + code + "\n```\n"
        return match.group(0)

    text = BLOCK.sub(substitute, text)
    if position != len(old_code):
        raise RuntimeError(
            f"코드 표 복구 불일치: {position}/{len(old_code)}. 원고를 직접 점검해야 합니다."
        )
    # The old cover and two chapter indexes are generated material, not book content.
    start = re.search(r"(?m)^#\s+(?:제\s*\d+\s*장|Chapter\s+\d+)\b", text)
    if not start:
        raise ValueError("장 제목을 찾지 못했습니다. 복원 원고를 직접 확인하세요.")
    text = text[start.start() :]
    text = IMAGE.sub("", text)
    text = re.sub(r"(?im)^그림\s*\d+-\d+\.\s*이 장의 학습 순서[^\n]*\n", "", text)
    text = re.sub(r"(?i)</?u>", "", text)
    # Pandoc quotes the generated list as blockquotes. Remove only the old
    # chapter-local TOC, not authorial blockquotes or worked examples.
    text = re.sub(r"(?ms)^##\s*목차\s*\n.*?(?=^##\s+)", "", text)
    if not preserve_catalog:
        text, _ = strip_discovery_appendix(text)
    if not title:
        title = next(
            (p.text.strip() for p in original.paragraphs if "운영체제 핵심" in p.text),
            "",
        )
    title = title or "복원된 전공 교재"
    output = f"# {title}\n\n{text.strip()}\n"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(output, encoding="utf-8")
    return destination


if __name__ == "__main__":
    if not __package__:
        import sys

        project = str(Path(__file__).resolve().parents[2])
        if project not in sys.path:
            sys.path.insert(0, project)

    parser = argparse.ArgumentParser(
        description="기존 교재 Word를 Markdown 원고로 복원 (pandoc 설치 필요)"
    )
    parser.add_argument("docx", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--title", default="")
    args = parser.parse_args()
    print(import_chapter(args.docx, args.out, args.title))
