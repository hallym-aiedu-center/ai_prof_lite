"""Small, cached previews for course-owned videos without changing uploads."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from weakref import WeakValueDictionary

from fastapi import HTTPException
from PIL import Image

from modules.lecture.checkpoints import get_stage
from modules.lecture.image_io import is_valid_image, save_image_atomic
from modules.lecture.media import FFMPEG_BIN, run_process
from modules.mentorix_studio.storage import resolve_video_path, video_thumbnail_path

_slots = asyncio.Semaphore(2)
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def _resize_slide(source: Path, target: Path) -> None:
    with Image.open(source) as image:
        preview = image.convert("RGB")
        preview.thumbnail((480, 270), Image.Resampling.LANCZOS)
        save_image_atomic(preview, target, "JPEG")


async def video_thumbnail(video: dict) -> Path:
    media = resolve_video_path(video["relative_path"])
    target = video_thumbnail_path(video["relative_path"])
    lock = _locks.setdefault(str(media), asyncio.Lock())
    async with lock, _slots:
        if is_valid_image(target):
            return target
        if video.get("source_lecture_id"):
            stage = await get_stage(video["source_lecture_id"], "slides")
            images = (stage or {}).get("outputs", {}).get("pngs") or []
            if images:
                try:
                    await asyncio.to_thread(_resize_slide, Path(images[0]), target)
                    if not media.is_file():
                        target.unlink(missing_ok=True)
                        raise HTTPException(404, "Media not found")
                    return target
                except (OSError, ValueError):
                    pass
        temporary = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.jpg")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            await run_process(
                [
                    FFMPEG_BIN,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-threads",
                    "1",
                    "-filter_threads",
                    "1",
                    "-i",
                    str(media),
                    "-vf",
                    "thumbnail=30,scale=480:-2",
                    "-frames:v",
                    "1",
                    "-an",
                    "-y",
                    str(temporary),
                ],
                timeout=15,
            )
            if not is_valid_image(temporary):
                raise HTTPException(404, "Video preview is unavailable")
            temporary.replace(target)
            # A deletion may finish while FFmpeg is processing the old file.
            if not media.is_file():
                target.unlink(missing_ok=True)
                raise HTTPException(404, "Media not found")
            return target
        except (OSError, RuntimeError, TimeoutError) as error:
            raise HTTPException(404, "Video preview is unavailable") from error
        finally:
            temporary.unlink(missing_ok=True)
