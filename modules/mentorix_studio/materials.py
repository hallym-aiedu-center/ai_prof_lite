"""Private course materials attached to a Studio video."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile

from core.config import data_dir, positive_int
from core.database.client import get_connection

MAX_FILES = 5
ALLOWED = {
    ".pdf": "application/pdf",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
}


def material_root() -> Path:
    return data_dir() / "studio_materials"


def max_material_bytes() -> int:
    return positive_int("STUDIO_MAX_MATERIAL_MB", 25) * 1024 * 1024


def resolve_material_path(relative_path: str) -> Path:
    root = material_root().resolve()
    path = (root / relative_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "수업자료를 찾을 수 없습니다")
    return path


def validate_material_header(suffix: str, header: bytes) -> None:
    valid = True
    if suffix == ".pdf":
        valid = header.startswith(b"%PDF-")
    elif suffix in {".pptx", ".docx"}:
        valid = header.startswith(b"PK\x03\x04")
    elif suffix in {".ppt", ".doc"}:
        valid = header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if not valid:
        raise HTTPException(415, "수업자료의 파일 형식이 올바르지 않습니다")


def remove_material_files(materials: list[dict]) -> None:
    for item in materials:
        (material_root() / item["relative_path"]).unlink(missing_ok=True)


async def prepare_materials(files: list[UploadFile], course_pk: int) -> list[dict]:
    if len(files) > MAX_FILES:
        raise HTTPException(422, "수업자료는 영상당 최대 5개까지 첨부할 수 있습니다")
    result = []
    try:
        for file in files:
            name = Path((file.filename or "").replace("\\", "/")).name
            suffix = Path(name).suffix.lower()
            if suffix not in ALLOWED:
                raise HTTPException(
                    415, "수업자료는 PDF, PPT, PPTX, DOC, DOCX, TXT만 지원합니다"
                )
            material_id = uuid.uuid4().hex
            relative = f"{course_pk}/{material_id}{suffix}"
            path = material_root() / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            item = {
                "id": material_id,
                "name": name[:255],
                "relative_path": relative,
                "bytes": 0,
                "mime": ALLOWED[suffix],
                "source_key": None,
            }
            result.append(item)
            with path.open("xb") as handle:
                chunk = await file.read(1024 * 1024)
                validate_material_header(suffix, chunk[:16])
                while chunk:
                    item["bytes"] += len(chunk)
                    if item["bytes"] > max_material_bytes():
                        raise HTTPException(
                            413, "수업자료가 파일 크기 제한을 초과했습니다"
                        )
                    handle.write(chunk)
                    chunk = await file.read(1024 * 1024)
            if not item["bytes"]:
                raise HTTPException(422, "빈 수업자료는 첨부할 수 없습니다")
        return result
    except BaseException:
        remove_material_files(result)
        raise
    finally:
        for file in files:
            await file.close()


async def insert_material_rows(db, video_id: str, materials: list[dict]) -> None:
    await db.executemany(
        """INSERT INTO studio_video_materials
           (id,video_id,name,relative_path,bytes,mime,source_key) VALUES(?,?,?,?,?,?,?)""",
        [
            (
                m["id"],
                video_id,
                m["name"],
                m["relative_path"],
                m["bytes"],
                m["mime"],
                m.get("source_key"),
            )
            for m in materials
        ],
    )


async def attach_materials(
    video_id: str, course_pk: int, files: list[UploadFile]
) -> None:
    materials = await prepare_materials(files, course_pk)
    db = None
    try:
        db = await get_connection()
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT 1 FROM studio_videos WHERE id=? AND course_pk=?",
            (video_id, course_pk),
        ) as cur:
            if not await cur.fetchone():
                raise HTTPException(404, "이 강좌의 영상이 아닙니다")
        async with db.execute(
            "SELECT COUNT(*) FROM studio_video_materials WHERE video_id=?", (video_id,)
        ) as cur:
            count = (await cur.fetchone())[0]
        if count + len(materials) > MAX_FILES:
            raise HTTPException(
                422, "수업자료는 영상당 최대 5개까지 첨부할 수 있습니다"
            )
        await insert_material_rows(db, video_id, materials)
        await db.commit()
    except BaseException:
        if db is not None:
            await db.rollback()
        remove_material_files(materials)
        raise
    finally:
        if db is not None:
            await db.close()


async def list_materials(video_id: str) -> list[dict]:
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT id,name,bytes FROM studio_video_materials WHERE video_id=? ORDER BY created_at,rowid",
            (video_id,),
        ) as cur:
            return [dict(row) for row in await cur.fetchall()]
    finally:
        await db.close()


async def get_material(material_id: str, video_id: str, course_pk: int) -> dict:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT m.* FROM studio_video_materials m JOIN studio_videos v ON v.id=m.video_id
               WHERE m.id=? AND m.video_id=? AND v.course_pk=?""",
            (material_id, video_id, course_pk),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "수업자료를 찾을 수 없습니다")
        return dict(row)
    finally:
        await db.close()


async def import_lecture_material(video_id: str, course_pk: int, lecture: dict) -> None:
    """Keep a private PPTX copy; repeated publish/recovery calls are harmless."""
    source = lecture.get("pptx_path")
    if not source or not Path(source).is_file():
        return
    src = Path(source)
    if src.suffix.lower() != ".pptx" or src.stat().st_size > max_material_bytes():
        return
    db = await get_connection()
    copied = []
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT 1 FROM studio_video_materials WHERE video_id=? AND source_key='lecture-pptx'",
            (video_id,),
        ) as cur:
            if await cur.fetchone():
                return
        async with db.execute(
            "SELECT COUNT(*) FROM studio_video_materials WHERE video_id=?", (video_id,)
        ) as cur:
            if (await cur.fetchone())[0] >= MAX_FILES:
                return
        with src.open("rb") as handle:
            validate_material_header(".pptx", handle.read(16))
        material_id = uuid.uuid4().hex
        relative = f"{course_pk}/{material_id}.pptx"
        dst = material_root() / relative
        dst.parent.mkdir(parents=True, exist_ok=True)
        item = {
            "id": material_id,
            "name": "수업자료.pptx",
            "relative_path": relative,
            "bytes": src.stat().st_size,
            "mime": ALLOWED[".pptx"],
            "source_key": "lecture-pptx",
        }
        copied.append(item)
        shutil.copyfile(src, dst)
        await insert_material_rows(db, video_id, copied)
        await db.commit()
    except BaseException:
        await db.rollback()
        remove_material_files(copied)
        raise
    finally:
        await db.close()
