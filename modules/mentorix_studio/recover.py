"""Retry linking completed lecture videos after a transient copy/storage failure.

Run: python -m modules.mentorix_studio.recover
"""

from __future__ import annotations

import asyncio
import logging

from core.database.client import get_connection
from modules.mentorix_studio.auto_publish import safe_publish_finished_lecture
from modules.mentorix_studio.schema import ensure_studio_schema


async def main():
    await ensure_studio_schema()
    db = await get_connection()
    try:
        async with db.execute("""
            SELECT t.lecture_id FROM studio_lecture_targets AS t
            JOIN lectures AS l ON l.id=t.lecture_id AND l.status='completed'
            WHERE NOT EXISTS (
                SELECT 1 FROM studio_videos AS v
                WHERE v.course_pk=t.course_pk AND v.source_lecture_id=t.lecture_id
            )
        """) as cursor:
            ids = [int(r["lecture_id"]) for r in await cursor.fetchall()]
    finally:
        await db.close()
    for lecture_id in ids:
        await safe_publish_finished_lecture(lecture_id)
    print(f"Attempted recovery for {len(ids)} AI lectures")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
