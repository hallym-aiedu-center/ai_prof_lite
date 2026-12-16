from __future__ import annotations

import shutil
import uuid
from hashlib import sha256
from pathlib import Path

from fastapi import HTTPException, UploadFile

from core.config import data_dir, positive_int
from modules.mentorix_studio.repository import insert_video

_ALLOWED = {".mp4": "video/mp4", ".webm": "video/webm"}


def max_video_bytes() -> int:
    return positive_int("STUDIO_MAX_VIDEO_MB", 512) * 1024 * 1024


def video_root() -> Path:
    return data_dir() / "studio_videos"


def video_thumbnail_path(relative_path: str) -> Path:
    # Uploaded media directories may be read-only to the current web worker.
    key = sha256(relative_path.encode("utf-8")).hexdigest()
    return data_dir() / "studio_video_thumbnails" / f"{key}.jpg"


def validate_header(suffix: str, header: bytes) -> None:
    # Cheap format check; transcoding and full media inspection remain deployment work.
    if suffix == ".mp4" and not (len(header) >= 12 and header[4:8] == b"ftyp"):
        raise HTTPException(415, "Invalid MP4 file header")
    if suffix == ".webm" and not header.startswith(b"\x1a\x45\xdf\xa3"):
        raise HTTPException(415, "Invalid WebM file header")


async def save_upload(
    *,
    file: UploadFile,
    title: str,
    course_pk: int,
    created_by: str,
    source: str,
    material_files: list[UploadFile] | None = None,
) -> dict:
    if not title.strip() or len(title.strip()) > 200:
        raise HTTPException(422, "Video title must be 1-200 characters")
    original = Path(file.filename or "").name
    suffix = Path(original).suffix.lower()
    if suffix not in _ALLOWED:
        raise HTTPException(415, "Only .mp4 and .webm videos are supported")
    video_id = uuid.uuid4().hex
    rel = f"{course_pk}/{video_id}{suffix}"
    path = video_root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    from modules.mentorix_studio.materials import (
        prepare_materials,
        remove_material_files,
    )

    size = 0
    materials = []
    try:
        materials = await prepare_materials(material_files or [], course_pk)
        with path.open("xb") as handle:
            first = await file.read(1024 * 1024)
            validate_header(suffix, first[:16])
            chunk = first
            while chunk:
                size += len(chunk)
                if size > max_video_bytes():
                    raise HTTPException(413, "Video exceeds configured size limit")
                handle.write(chunk)
                chunk = await file.read(1024 * 1024)
        await insert_video(
            course_pk=course_pk,
            title=title.strip(),
            original_name=original,
            relative_path=rel,
            nbytes=size,
            mime=_ALLOWED[suffix],
            source=source,
            created_by=created_by,
            video_id=video_id,
            materials=materials,
        )
    except BaseException:
        path.unlink(missing_ok=True)
        remove_material_files(materials)
        raise
    finally:
        await file.close()
    return {"id": video_id, "title": title.strip(), "bytes": size, "source": source}


async def import_generated(
    *, source_file: str, lecture_id: int, course_pk: int, title: str, created_by: str
) -> str:
    """Idempotently copy a completed local AI video into a course library."""
    from modules.mentorix_studio.repository import existing_ai_video

    if await existing_ai_video(course_pk, lecture_id):
        return "already-imported"
    src = Path(source_file).resolve(strict=True)
    # A worker-provided source is never accepted from browser/API paths.
    if src.suffix.lower() not in _ALLOWED or not src.is_file():
        raise ValueError("AI final video must be an MP4 or WebM file")
    if src.stat().st_size > max_video_bytes():
        raise ValueError("AI final video exceeds STUDIO_MAX_VIDEO_MB")
    with src.open("rb") as handle:
        validate_header(src.suffix.lower(), handle.read(16))
    video_id = uuid.uuid4().hex
    rel = f"{course_pk}/{video_id}{src.suffix.lower()}"
    dst = video_root() / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        # Copy into its own private location; cleanup of lecture temporary files is safe.
        shutil.copyfile(src, dst)
        await insert_video(
            course_pk=course_pk,
            title=title,
            original_name=src.name,
            relative_path=rel,
            nbytes=dst.stat().st_size,
            mime=_ALLOWED[src.suffix.lower()],
            source="ai",
            created_by=created_by,
            source_lecture_id=lecture_id,
            video_id=video_id,
        )
    except Exception:
        dst.unlink(missing_ok=True)
        if await existing_ai_video(course_pk, lecture_id):
            return "already-imported"
        raise
    return video_id


def resolve_video_path(relative_path: str) -> Path:
    root = video_root().resolve()
    file = (root / relative_path).resolve()
    if not file.is_relative_to(root) or not file.is_file():
        raise HTTPException(404, "Media not found")
    return file
