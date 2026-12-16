"""Many video items per signed Canvas LTI resource link.

A resource link identifies a *module entry*, not a single video. One entry has an
ordered playlist; another entry in the same Canvas course can have a different
playlist. Never trust a browser-supplied resource link or course identifier.
"""

from __future__ import annotations

from fastapi import HTTPException
from core.database.client import get_connection
from modules.mentorix_studio.repository import get_video


async def lookup_linked_videos(course_pk: int, resource_link_id: str) -> list[str]:
    if not resource_link_id:
        return []
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT video_id FROM studio_video_module_items
               WHERE course_pk=? AND resource_link_id=?
               ORDER BY position, created_at, video_id""",
            (course_pk, resource_link_id),
        ) as cur:
            return [str(row["video_id"]) for row in await cur.fetchall()]
    finally:
        await db.close()


async def lookup_linked_video(course_pk: int, resource_link_id: str) -> str | None:
    """Backward-compatible first-item helper; new callers must use the list API."""
    items = await lookup_linked_videos(course_pk, resource_link_id)
    return items[0] if items else None


async def bind_video_resource(
    course_pk: int, video_id: str, resource_link_id: str
) -> None:
    """Initial placement link seed; never overwrite an instructor-managed playlist."""
    if not resource_link_id or len(resource_link_id) > 255 or not video_id:
        raise HTTPException(400, "Canvas 모듈 Resource Link ID가 필요합니다")
    await get_video(video_id, course_pk)
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT video_id FROM studio_video_module_items WHERE course_pk=? AND resource_link_id=?",
            (course_pk, resource_link_id),
        ) as cur:
            rows = await cur.fetchall()
        if rows and video_id not in {row["video_id"] for row in rows}:
            raise HTTPException(
                409, "이미 연결된 모듈입니다. 교수자 영상 목록 설정에서 편집하세요"
            )
        if not rows:
            await db.execute(
                """INSERT INTO studio_video_module_items
                   (course_pk,resource_link_id,video_id,position) VALUES(?,?,?,0)""",
                (course_pk, resource_link_id, video_id),
            )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


async def set_module_video_playlist(
    course_pk: int, resource_link_id: str, video_ids: list[str]
) -> list[str]:
    """Explicit instructor action: replace the list atomically, in selected order."""
    if not resource_link_id or len(resource_link_id) > 255:
        raise HTTPException(400, "Canvas 모듈 LTI에서 실행해야 합니다")
    if not video_ids or len(video_ids) > 100 or len(set(video_ids)) != len(video_ids):
        raise HTTPException(422, "영상 1~100개를 중복 없이 선택하세요")
    for video_id in video_ids:
        if not isinstance(video_id, str) or not video_id or len(video_id) > 100:
            raise HTTPException(422, "올바르지 않은 영상 ID입니다")
        await get_video(video_id, course_pk)
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            "DELETE FROM studio_video_module_items WHERE course_pk=? AND resource_link_id=?",
            (course_pk, resource_link_id),
        )
        for position, video_id in enumerate(video_ids):
            await db.execute(
                """INSERT INTO studio_video_module_items
                (course_pk,resource_link_id,video_id,position) VALUES(?,?,?,?)""",
                (course_pk, resource_link_id, video_id, position),
            )
        await db.commit()
        return video_ids
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


async def verify_video_resource(
    course_pk: int, video_id: str, resource_link_id: str
) -> None:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT 1 FROM studio_video_module_items
               WHERE course_pk=? AND resource_link_id=? AND video_id=?""",
            (course_pk, resource_link_id, video_id),
        ) as cur:
            found = await cur.fetchone()
    finally:
        await db.close()
    if not found:
        raise HTTPException(403, "이 Canvas 모듈에 연결된 영상이 아닙니다")
