"""Read user-supplied primary references without claiming extracted PDF maths are exact.

PDF text extraction is lossy for displayed equations. Authors must verify math
against the original PDF image, and the manuscript cannot publish placeholders.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from contextlib import nullcontext

from core.config import positive_int
from modules.lecture.reference_files import extract_reference_text


def collect_originals(
    paths: list[str], *, chars_per_file: int = 33000
) -> tuple[str, list[dict]]:
    sections = []
    manifest = []
    for provided in paths:
        file = Path(provided).expanduser().resolve()
        if not file.is_file():
            raise FileNotFoundError(f"원전 자료를 찾을 수 없습니다: {file}")
        kind = file.suffix.lower()
        if kind not in {".pdf", ".txt", ".md", ".docx", ".pptx"}:
            raise ValueError(
                f"원전 파일은 PDF, DOCX, PPTX, TXT, MD 형식만 지원합니다: {file}"
            )
        digest = sha256(file.read_bytes()).hexdigest()
        contents = []
        pages = None
        if kind == ".pdf":
            try:
                import fitz

                document = fitz.open(file)
            except ImportError:
                from pypdf import PdfReader

                document = nullcontext(PdfReader(str(file), strict=False))
            with document as doc:
                page_items = doc if hasattr(doc, "page_count") else doc.pages
                pages = len(page_items)
                if pages > positive_int("MAX_PDF_PAGES", 300):
                    raise ValueError(
                        f"PDF 페이지 수가 허용 범위를 초과했습니다: {file.name}"
                    )
                per_page = max(600, chars_per_file // max(1, min(pages, 25)))
                used = 0
                for number, page in enumerate(page_items, 1):
                    if used >= chars_per_file:
                        break
                    excerpt = (
                        page.get_text("text")
                        if hasattr(page, "get_text")
                        else page.extract_text() or ""
                    ).strip()
                    if len(excerpt) > positive_int("MAX_PDF_PAGE_CHARS", 200_000):
                        raise ValueError(
                            f"PDF 페이지 텍스트가 허용 범위를 초과했습니다: {file.name}"
                        )
                    if excerpt:
                        sample = excerpt[: min(per_page, chars_per_file - used)]
                        contents.append(
                            f"[원문: {file.name}, PDF p.{number}]\n{sample}"
                        )
                        used += len(sample)
        else:
            txt = extract_reference_text({"path": str(file)}).lstrip("\ufeff")
            if not txt.strip():
                raise ValueError(
                    f"원전에서 읽을 수 있는 텍스트가 없습니다: {file.name}"
                )
            contents = [f"[원문: {file.name}]\n{txt[:chars_per_file]}"]
        if not contents:
            raise ValueError(f"원전에서 읽을 수 있는 텍스트가 없습니다: {file.name}")
        manifest.append(
            {
                "filename": file.name,
                "path": str(file),
                "sha256": digest,
                "pages": pages,
                "extracted_characters": sum(len(x) for x in contents),
                "note": "PDF 수식·표 추출 결과는 원본 그림과 대조해야 함"
                if pages
                else "텍스트 원전",
            }
        )
        sections.append("\n\n".join(contents))
    return "\n\n---\n\n".join(sections), manifest
