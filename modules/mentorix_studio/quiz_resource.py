"""Server-enforced mapping of one Canvas LTI resource link to one quiz.

Canvas context.id is a course, whereas resource_link.id identifies an LTI
placement. A course-wide quiz catalogue must never be served as a linked item.
"""

from __future__ import annotations

from fastapi import HTTPException
from core.database.client import get_connection
from modules.mentorix_studio.learning import quiz_for_course


async def lookup_linked_quiz(course_pk: int, resource_link_id: str) -> str | None:
    if not resource_link_id:
        return None
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT quiz_id FROM studio_quiz_links WHERE course_pk=? AND resource_link_id=?",
            (course_pk, resource_link_id),
        ) as cursor:
            row = await cursor.fetchone()
        return str(row["quiz_id"]) if row else None
    finally:
        await db.close()


async def assign_link_to_quiz(
    course_pk: int, resource_link_id: str, quiz_id: str
) -> None:
    """One-time instructor binding. Never silently overwrite an existing link."""
    if not resource_link_id or len(resource_link_id) > 255:
        raise HTTPException(400, "Canvas Resource Link ID가 없습니다")
    if not quiz_id or len(quiz_id) > 100:
        raise HTTPException(422, "퀴즈를 선택하세요")
    await quiz_for_course(course_pk, quiz_id)
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT quiz_id FROM studio_quiz_links WHERE course_pk=? AND resource_link_id=?",
            (course_pk, resource_link_id),
        ) as cursor:
            existing = await cursor.fetchone()
        if existing:
            if existing["quiz_id"] != quiz_id:
                raise HTTPException(
                    409, "이 Canvas 모듈 항목은 이미 다른 퀴즈에 연결돼 있습니다"
                )
        else:
            await db.execute(
                "INSERT INTO studio_quiz_links(course_pk,resource_link_id,quiz_id) VALUES(?,?,?)",
                (course_pk, resource_link_id, quiz_id),
            )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


async def record_quiz_link_title(
    course_pk: int, resource_link_id: str, title: str
) -> None:
    """Label from a verified LTI resource_link claim; never from student input."""
    if not resource_link_id or not isinstance(title, str) or not title.strip():
        return
    db = await get_connection()
    try:
        await db.execute(
            """INSERT INTO studio_quiz_link_titles(course_pk,resource_link_id,title)
          VALUES(?,?,?) ON CONFLICT(course_pk,resource_link_id) DO UPDATE SET
          title=excluded.title""",
            (course_pk, resource_link_id, title.strip()[:200]),
        )
        await db.commit()
    finally:
        await db.close()
