"""Validate textbook sources with the existing bounded document upload reader."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import HTTPException, UploadFile

from modules.lecture.reference_files import (
    cleanup_reference_files,
    save_reference_files,
)
from modules.docs.original_sources import collect_originals


async def prepare_references(uploads: list[UploadFile] | None) -> list[dict]:
    saved = await save_reference_files(uploads)
    try:
        for item in saved:
            try:
                text, _manifest = await asyncio.to_thread(
                    collect_originals, [item["path"]]
                )
            except Exception as exc:
                raise HTTPException(
                    422, f"참고 문서를 읽을 수 없습니다: {item['name']}"
                ) from exc
            if not text.strip():
                raise HTTPException(
                    422, f"참고 문서에서 텍스트를 찾을 수 없습니다: {item['name']}"
                )
        return saved
    except BaseException:
        cleanup_reference_files(saved)
        raise


def store_references(folder: Path, saved: list[dict]) -> list[dict]:
    """Keep originals inside the owner's job, with distinct readable file names."""
    if not saved:
        return []
    directory = folder / "references"
    directory.mkdir(mode=0o700)
    result = []
    for index, item in enumerate(saved, 1):
        filename = f"{index:02d}-{item['name']}"
        Path(item["path"]).replace(directory / filename)
        result.append(
            {"name": item["name"], "filename": filename, "size": item["size"]}
        )
    return result
