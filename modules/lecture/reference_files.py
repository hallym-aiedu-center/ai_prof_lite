from __future__ import annotations

import asyncio
import re
import zipfile
from pathlib import Path
from uuid import uuid4

from defusedxml import ElementTree
from fastapi import HTTPException, UploadFile
from pptx import Presentation

from core.config import data_dir, positive_int

ALLOWED_REFERENCE_TYPES = {
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
}
ALLOWED_SUFFIXES = {".pdf", ".txt", ".md", ".docx", ".pptx"}


def _safe_name(name: str | None, fallback_suffix: str) -> str:
    raw = Path(name or f"reference{fallback_suffix}").name
    suffix = fallback_suffix.lower()
    raw_stem = (
        raw[: -len(suffix)]
        if suffix and raw.lower().endswith(suffix)
        else Path(raw).stem
    )
    stem = re.sub(r"[^0-9A-Za-z가-힣._ -]+", "_", raw_stem).strip(" .") or "reference"
    maximum_stem = max(1, 160 - len(suffix))
    return f"{stem[:maximum_stem]}{suffix}"


async def save_reference_files(uploads: list[UploadFile] | None) -> list[dict]:
    uploads = [upload for upload in (uploads or []) if upload and upload.filename]
    if not uploads:
        return []

    maximum_files = positive_int("MAX_REFERENCE_FILES", 5)
    if len(uploads) > maximum_files:
        raise HTTPException(
            422, f"참고자료는 최대 {maximum_files}개까지 첨부할 수 있습니다."
        )

    maximum_total = positive_int("MAX_REFERENCE_UPLOAD_BYTES", 25 * 1024 * 1024)
    maximum_each = positive_int("MAX_REFERENCE_FILE_BYTES", 10 * 1024 * 1024)
    directory = data_dir() / "uploads" / "references" / uuid4().hex
    directory.mkdir(parents=True, exist_ok=False)
    saved: list[dict] = []
    total = 0

    try:
        for upload in uploads:
            content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
            suffix = Path(upload.filename or "").suffix.lower()
            expected_suffix = ALLOWED_REFERENCE_TYPES.get(content_type)
            if suffix not in ALLOWED_SUFFIXES or (
                expected_suffix and suffix != expected_suffix
            ):
                raise HTTPException(
                    422,
                    "참고자료는 PDF, TXT, Markdown, DOCX, PPTX만 업로드할 수 있습니다.",
                )

            content = bytearray()
            try:
                while chunk := await upload.read(64 * 1024):
                    content.extend(chunk)
                    if len(content) > maximum_each:
                        raise HTTPException(
                            413,
                            f"참고자료 1개는 최대 {maximum_each // (1024 * 1024)}MB입니다.",
                        )
                    if total + len(content) > maximum_total:
                        raise HTTPException(
                            413,
                            f"참고자료 전체 용량은 최대 {maximum_total // (1024 * 1024)}MB입니다.",
                        )
            finally:
                await upload.close()

            if not content:
                raise HTTPException(
                    422, f"빈 참고자료는 사용할 수 없습니다: {upload.filename}"
                )

            filename = _safe_name(upload.filename, suffix)
            path = directory / f"{uuid4().hex}{suffix}"
            temporary = path.with_suffix(path.suffix + ".tmp")
            try:
                await asyncio.to_thread(temporary.write_bytes, bytes(content))
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)

            total += len(content)
            saved.append(
                {
                    "name": filename,
                    "path": str(path),
                    "content_type": content_type or "application/octet-stream",
                    "size": len(content),
                }
            )
        return saved
    except BaseException:
        for item in saved:
            Path(item["path"]).unlink(missing_ok=True)
        try:
            directory.rmdir()
        except OSError:
            pass
        raise


def cleanup_reference_files(files: list[dict] | None) -> None:
    parents: set[Path] = set()
    for item in files or []:
        path = Path(str(item.get("path") or ""))
        if path.is_file():
            path.unlink(missing_ok=True)
        if path.parent.name:
            parents.add(path.parent)
    for parent in parents:
        try:
            parent.rmdir()
        except OSError:
            pass


def _extract_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - installation guard
        raise RuntimeError("PDF 참고자료 처리를 위해 pypdf가 필요합니다.") from exc

    maximum_pages = positive_int("MAX_PDF_PAGES", 300)
    maximum_chars = positive_int("MAX_PDF_EXTRACTED_CHARS", 2_000_000)
    maximum_page_chars = positive_int("MAX_PDF_PAGE_CHARS", 200_000)
    reader = PdfReader(str(path), strict=False)
    if len(reader.pages) > maximum_pages:
        raise ValueError(
            f"PDF 페이지 수가 허용 범위를 초과했습니다: "
            f"{len(reader.pages)} > {maximum_pages}"
        )

    chunks: list[str] = []
    total_chars = 0
    for index, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if len(text) > maximum_page_chars:
            raise ValueError(
                f"PDF {index}페이지의 추출 텍스트가 허용 범위를 초과했습니다: "
                f"{len(text)} > {maximum_page_chars} chars"
            )
        total_chars += len(text)
        if total_chars > maximum_chars:
            raise ValueError(
                "PDF 전체 추출 텍스트가 허용 범위를 초과했습니다: "
                f"> {maximum_chars} chars"
            )
        if text:
            chunks.append(text)
    return "\n\n".join(chunks)


def _read_zip_member_limited(
    archive: zipfile.ZipFile, member: str, *, max_bytes: int
) -> bytes:
    """Read one ZIP member without allowing unbounded decompression."""
    try:
        info = archive.getinfo(member)
    except KeyError as exc:
        raise ValueError(f"DOCX에 필수 파일이 없습니다: {member}") from exc

    if info.file_size > max_bytes:
        raise ValueError(
            f"DOCX 내부 XML 해제 크기가 허용 범위를 초과했습니다: "
            f"{info.file_size} > {max_bytes} bytes"
        )

    with archive.open(info, "r") as source:
        raw = source.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(
            f"DOCX 내부 XML 해제 크기가 허용 범위를 초과했습니다: {max_bytes} bytes"
        )
    return raw


def _docx_paragraph_text(paragraph) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        local_name = node.tag.rsplit("}", 1)[-1]
        if local_name == "t" and node.text:
            parts.append(node.text)
        elif local_name == "tab":
            parts.append("\t")
        elif local_name in {"br", "cr"}:
            parts.append("\n")
    return "".join(parts).strip()


def _extract_docx(path: Path) -> str:
    maximum_xml_bytes = positive_int("MAX_DOCX_XML_BYTES", 8 * 1024 * 1024)
    with zipfile.ZipFile(path) as archive:
        raw = _read_zip_member_limited(
            archive,
            "word/document.xml",
            max_bytes=maximum_xml_bytes,
        )

    # defusedxml rejects entity expansion and other dangerous XML constructs.
    root = ElementTree.fromstring(raw)
    paragraphs = [
        text
        for paragraph in root.iter()
        if paragraph.tag.endswith("}p")
        for text in [_docx_paragraph_text(paragraph)]
        if text
    ]
    return "\n\n".join(paragraphs)


def _validate_pptx_archive_size(path: Path) -> None:
    maximum_xml_bytes = positive_int("MAX_PPTX_XML_BYTES", 8 * 1024 * 1024)
    maximum_uncompressed_bytes = positive_int(
        "MAX_PPTX_UNCOMPRESSED_BYTES",
        16 * 1024 * 1024,
    )

    with zipfile.ZipFile(path) as archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]

        # Reject obvious zip bombs from the central directory before doing any
        # decompression. This covers media and embedded objects, not just XML.
        declared_total = 0
        declared_xml = 0
        for info in infos:
            declared_total += max(0, int(info.file_size))
            if declared_total > maximum_uncompressed_bytes:
                raise ValueError(
                    "PPTX 전체 해제 크기 합계가 허용 범위를 초과했습니다: "
                    f"{declared_total} > {maximum_uncompressed_bytes} bytes"
                )

            member = info.filename.lower()
            if member.endswith((".xml", ".rels")):
                declared_xml += max(0, int(info.file_size))
                if declared_xml > maximum_xml_bytes:
                    raise ValueError(
                        "PPTX 내부 XML 해제 크기 합계가 허용 범위를 초과했습니다: "
                        f"{declared_xml} > {maximum_xml_bytes} bytes"
                    )

        # Stream every member through a small buffer as a second bound. This
        # verifies the actual decompressed byte count without retaining media in
        # memory, before python-pptx is allowed to load the package.
        total_uncompressed = 0
        total_xml = 0
        for info in infos:
            member = info.filename.lower()
            is_xml = member.endswith((".xml", ".rels"))
            with archive.open(info, "r") as source:
                while True:
                    remaining = maximum_uncompressed_bytes - total_uncompressed
                    chunk = source.read(min(64 * 1024, remaining + 1))
                    if not chunk:
                        break
                    total_uncompressed += len(chunk)
                    if total_uncompressed > maximum_uncompressed_bytes:
                        raise ValueError(
                            "PPTX 전체 해제 크기 합계가 허용 범위를 초과했습니다: "
                            f"> {maximum_uncompressed_bytes} bytes"
                        )
                    if is_xml:
                        total_xml += len(chunk)
                        if total_xml > maximum_xml_bytes:
                            raise ValueError(
                                "PPTX 내부 XML 해제 크기 합계가 허용 범위를 초과했습니다: "
                                f"> {maximum_xml_bytes} bytes"
                            )


def _extract_pptx(
    path: Path,
    *,
    presentation_cls=Presentation,
    validate_fn=_validate_pptx_archive_size,
) -> str:
    validate_fn(path)
    presentation = presentation_cls(path)
    chunks: list[str] = []
    for index, slide in enumerate(presentation.slides, start=1):
        texts = []
        for shape in slide.shapes:
            text = getattr(shape, "text", "")
            if text and text.strip():
                texts.append(text.strip())
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    values = [cell.text.strip() for cell in row.cells]
                    if any(values):
                        texts.append(" | ".join(values))
        if texts:
            chunks.append(f"[slide {index}]\n" + "\n".join(texts))
    return "\n\n".join(chunks)


def extract_reference_text(item: dict) -> str:
    path = Path(str(item.get("path") or ""))
    if not path.is_file():
        raise FileNotFoundError(f"참고자료 파일을 찾을 수 없습니다: {path}")
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        return _extract_pdf(path)
    if suffix == ".docx":
        return _extract_docx(path)
    if suffix == ".pptx":
        return _extract_pptx(path)
    raise ValueError(f"지원하지 않는 참고자료 형식입니다: {suffix}")
