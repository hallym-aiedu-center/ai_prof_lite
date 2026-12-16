from __future__ import annotations

import hashlib
import secrets
import sqlite3
import uuid

from fastapi import HTTPException

from core.database.client import get_connection
from core.lti.sessions import Identity


def _asdict(row):
    return dict(row) if row else None


async def upsert_course(identity: Identity) -> int:
    db = await get_connection()
    try:
        await db.execute(
            """
            INSERT INTO studio_courses (issuer, client_id, deployment_id, context_id, title)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(issuer, client_id, deployment_id, context_id)
            DO UPDATE SET title=excluded.title
        """,
            (
                identity.issuer,
                identity.client_id,
                identity.deployment_id,
                identity.context_id,
                identity.context_title,
            ),
        )
        async with db.execute(
            """
            SELECT id FROM studio_courses WHERE issuer=? AND client_id=?
            AND deployment_id=? AND context_id=?
        """,
            (
                identity.issuer,
                identity.client_id,
                identity.deployment_id,
                identity.context_id,
            ),
        ) as cursor:
            row = await cursor.fetchone()
        await db.commit()
        return int(row["id"])
    finally:
        await db.close()


async def lookup_course(identity: Identity) -> int:
    db = await get_connection()
    try:
        async with db.execute(
            """
            SELECT id FROM studio_courses WHERE issuer=? AND client_id=?
            AND deployment_id=? AND context_id=?
        """,
            (
                identity.issuer,
                identity.client_id,
                identity.deployment_id,
                identity.context_id,
            ),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            raise HTTPException(404, "Studio course not provisioned")
        return int(row["id"])
    finally:
        await db.close()


async def record_launched_resource_link(
    course_pk: int, identity: Identity, title: str | None
) -> None:
    """Called only after validating a Canvas ResourceLinkRequest, never a picker."""
    if not identity.resource_link_id:
        return
    verified_title = title.strip()[:200] if isinstance(title, str) else ""
    db = await get_connection()
    try:
        await db.execute(
            """INSERT INTO studio_resource_links(course_pk,resource_link_id,kind,title)
               VALUES(?,?,?,?) ON CONFLICT(course_pk,resource_link_id) DO UPDATE SET
               kind=excluded.kind,
               title=CASE WHEN excluded.title<>'' THEN excluded.title ELSE studio_resource_links.title END,
               last_seen_at=CURRENT_TIMESTAMP""",
            (course_pk, identity.resource_link_id, identity.mode, verified_title),
        )
        await db.commit()
    finally:
        await db.close()


async def list_launched_courses_for_user(user_id: int) -> list[dict]:
    """Read verified courses and resource links owned by active connections."""
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT c.id,c.title,c.context_id,c.deployment_id,
                      i.id AS integration_id,i.deployment_ids AS allowed_deployments
               FROM studio_courses c
               JOIN lti_integrations i ON i.issuer=c.issuer AND i.client_id=c.client_id
               WHERE i.user_id=? ORDER BY i.id,c.title,c.id""",
            (user_id,),
        ) as cursor:
            rows = [dict(row) for row in await cursor.fetchall()]
        courses = []
        for row in rows:
            deployments = {
                value.strip() for value in row.pop("allowed_deployments").split(",")
            }
            if row["deployment_id"] in deployments:
                row["resource_links"] = []
                courses.append(row)
        if not courses:
            return courses
        by_course = {course["id"]: course for course in courses}
        # Include old bindings immediately, without rewriting existing content.
        # One playlist still represents one resource link, regardless of videos.
        async with db.execute(
            """WITH resource_keys AS (
                   SELECT course_pk,resource_link_id FROM studio_resource_links
                   UNION SELECT course_pk,resource_link_id FROM studio_video_module_items
                   UNION SELECT course_pk,resource_link_id FROM studio_video_links
                   UNION SELECT course_pk,resource_link_id FROM studio_quiz_links
                   UNION SELECT course_pk,resource_link_id FROM studio_quiz_link_titles
               ), resources AS (
                   SELECT k.course_pk,k.resource_link_id,
                          COALESCE(r.kind,CASE WHEN q.resource_link_id IS NOT NULL
                              OR t.resource_link_id IS NOT NULL THEN 'quiz' ELSE 'video' END) AS kind,
                          COALESCE(NULLIF(r.title,''),NULLIF(t.title,''),'') AS title,
                          q.quiz_id,meta.canvas_course_id,meta.canvas_resource_id,
                          meta.canvas_module_item_id,meta.canvas_assignment_id
                   FROM resource_keys k
                   JOIN studio_courses c ON c.id=k.course_pk
                   JOIN lti_integrations i ON i.issuer=c.issuer AND i.client_id=c.client_id
                   LEFT JOIN studio_resource_links r ON r.course_pk=k.course_pk AND r.resource_link_id=k.resource_link_id
                   LEFT JOIN canvas_resource_metadata meta ON meta.course_pk=k.course_pk AND meta.resource_link_id=k.resource_link_id
                   LEFT JOIN studio_quiz_links q ON q.course_pk=k.course_pk AND q.resource_link_id=k.resource_link_id
                   LEFT JOIN studio_quiz_link_titles t ON t.course_pk=k.course_pk AND t.resource_link_id=k.resource_link_id
                   WHERE i.user_id=? AND k.resource_link_id<>''
               ), video_items AS (
                   SELECT course_pk,resource_link_id,video_id,position FROM studio_video_module_items
                   UNION ALL SELECT l.course_pk,l.resource_link_id,l.video_id,0 FROM studio_video_links l
                   WHERE NOT EXISTS (SELECT 1 FROM studio_video_module_items m
                       WHERE m.course_pk=l.course_pk AND m.resource_link_id=l.resource_link_id)
                     AND NOT EXISTS (SELECT 1 FROM studio_resource_links seen
                         WHERE seen.course_pk=l.course_pk AND seen.resource_link_id=l.resource_link_id)
               )
               SELECT r.course_pk,r.resource_link_id,r.kind,r.title,
                      r.canvas_course_id,r.canvas_resource_id,r.canvas_module_item_id,r.canvas_assignment_id,
                      CASE WHEN r.kind='quiz' THEN q.id ELSE v.id END AS content_id,
                      CASE WHEN r.kind='quiz' THEN q.title ELSE v.title END AS content_title
               FROM resources r
               LEFT JOIN video_items m ON r.kind='video' AND m.course_pk=r.course_pk AND m.resource_link_id=r.resource_link_id
               LEFT JOIN studio_videos v ON v.id=m.video_id AND v.course_pk=r.course_pk
               LEFT JOIN studio_quizzes q ON r.kind='quiz' AND q.id=r.quiz_id AND q.course_pk=r.course_pk
               ORDER BY r.course_pk,r.title,r.resource_link_id,m.position,m.video_id""",
            (user_id,),
        ) as cursor:
            resources = {}
            for row in await cursor.fetchall():
                course = by_course.get(row["course_pk"])
                if course is None:
                    continue
                key = (row["course_pk"], row["resource_link_id"])
                if key not in resources:
                    resources[key] = {
                        "resource_link_id": row["resource_link_id"],
                        "kind": row["kind"],
                        "title": row["title"],
                        "canvas_course_id": row["canvas_course_id"],
                        "canvas_resource_id": row["canvas_resource_id"],
                        "canvas_module_item_id": row["canvas_module_item_id"],
                        "canvas_assignment_id": row["canvas_assignment_id"],
                        "contents": [],
                    }
                    course["resource_links"].append(resources[key])
                if row["content_id"]:
                    resources[key]["contents"].append(
                        {"id": row["content_id"], "title": row["content_title"]}
                    )
        return courses
    finally:
        await db.close()


async def list_videos(course_pk: int) -> list[dict]:
    db = await get_connection()
    try:
        async with db.execute(
            """
            SELECT id,title,bytes,mime,source,created_at FROM studio_videos
            WHERE course_pk=? ORDER BY created_at DESC, rowid DESC LIMIT 500
        """,
            (course_pk,),
        ) as cursor:
            return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


async def get_video(video_id: str, course_pk: int) -> dict:
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT * FROM studio_videos WHERE id=? AND course_pk=?",
            (video_id, course_pk),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            raise HTTPException(404, "Video not found in this course")
        return dict(row)
    finally:
        await db.close()


async def delete_video(video_id: str, course_pk: int) -> None:
    """Remove one course-owned copy, retaining the original lecture and quizzes."""
    from modules.mentorix_studio.storage import video_root, video_thumbnail_path

    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT relative_path FROM studio_videos WHERE id=? AND course_pk=?",
            (video_id, course_pk),
        ) as cursor:
            video = await cursor.fetchone()
        if not video:
            raise HTTPException(404, "Video not found in this course")
        async with db.execute(
            """SELECT 1 FROM studio_video_links WHERE course_pk=? AND video_id=?
               UNION ALL
               SELECT 1 FROM studio_video_module_items WHERE course_pk=? AND video_id=?
               UNION ALL
               SELECT 1 FROM studio_quizzes q WHERE q.course_pk=? AND q.video_id=?
                 AND (q.lineitem_url IS NOT NULL OR EXISTS (
                   SELECT 1 FROM studio_quiz_links l WHERE l.course_pk=q.course_pk AND l.quiz_id=q.id
                 ))
               LIMIT 1""",
            (course_pk, video_id, course_pk, video_id, course_pk, video_id),
        ) as cursor:
            if await cursor.fetchone():
                raise HTTPException(
                    409,
                    "Canvas 모듈·과제에 연결된 영상은 연결을 해제한 뒤 삭제해 주세요.",
                )
        root = video_root().resolve()
        path = (root / video["relative_path"]).resolve()
        if not path.is_relative_to(root):
            raise HTTPException(404, "Media not found")
        async with db.execute(
            "SELECT relative_path FROM studio_video_materials WHERE video_id=?",
            (video_id,),
        ) as cursor:
            materials = [dict(row) for row in await cursor.fetchall()]
        await db.execute(
            "DELETE FROM studio_videos WHERE id=? AND course_pk=?",
            (video_id, course_pk),
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()

    from modules.mentorix_studio.materials import remove_material_files

    remove_material_files(materials)
    # Missing media must not prevent removal of an orphaned library entry.
    for artifact in (
        path,
        path.with_suffix(".thumbnail.jpg"),
        video_thumbnail_path(video["relative_path"]),
    ):
        try:
            artifact.unlink(missing_ok=True)
        except OSError:
            import logging

            logging.getLogger(__name__).warning(
                "Could not remove Studio media %s", artifact, exc_info=True
            )


async def insert_video(
    *,
    course_pk: int,
    title: str,
    original_name: str,
    relative_path: str,
    nbytes: int,
    mime: str,
    source: str,
    created_by: str,
    source_lecture_id: int | None = None,
    video_id: str | None = None,
    materials: list[dict] | None = None,
) -> str:
    video_id = video_id or uuid.uuid4().hex
    db = await get_connection()
    try:
        await db.execute(
            """
            INSERT INTO studio_videos
            (id,course_pk,title,original_name,relative_path,bytes,mime,source,created_by,source_lecture_id)
            VALUES(?,?,?,?,?,?,?,?,?,?)
        """,
            (
                video_id,
                course_pk,
                title[:200],
                original_name[:255],
                relative_path,
                nbytes,
                mime,
                source,
                created_by[:255],
                source_lecture_id,
            ),
        )
        if materials:
            from modules.mentorix_studio.materials import insert_material_rows

            await insert_material_rows(db, video_id, materials)
        await db.commit()
        return video_id
    finally:
        await db.close()


async def create_api_key(course_pk: int, created_by: str, label: str) -> dict:
    plain = "ms_" + secrets.token_urlsafe(36)
    key_id = uuid.uuid4().hex
    digest = hashlib.sha256(plain.encode()).hexdigest()
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT COUNT(*) AS n FROM studio_api_keys WHERE course_pk=? AND revoked_at IS NULL",
            (course_pk,),
        ) as c:
            count = (await c.fetchone())["n"]
        if count >= 10:
            raise HTTPException(409, "Limit of 10 active keys per course")
        await db.execute(
            """
            INSERT INTO studio_api_keys (id,course_pk,secret_hash,label,created_by)
            VALUES (?,?,?,?,?)
        """,
            (
                key_id,
                course_pk,
                digest,
                label.strip()[:100] or "자동 업로드",
                created_by,
            ),
        )
        await db.commit()
        return {
            "id": key_id,
            "token": plain,
            "label": label.strip()[:100] or "자동 업로드",
        }
    finally:
        await db.close()


async def list_api_keys(course_pk: int) -> list[dict]:
    db = await get_connection()
    try:
        async with db.execute(
            """
            SELECT id,label,created_at FROM studio_api_keys
            WHERE course_pk=? AND revoked_at IS NULL ORDER BY created_at DESC
        """,
            (course_pk,),
        ) as cursor:
            return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


async def revoke_api_key(course_pk: int, key_id: str) -> None:
    db = await get_connection()
    try:
        cursor = await db.execute(
            "UPDATE studio_api_keys SET revoked_at=CURRENT_TIMESTAMP WHERE id=? AND course_pk=? AND revoked_at IS NULL",
            (key_id, course_pk),
        )
        await db.commit()
        if cursor.rowcount != 1:
            raise HTTPException(404, "Active key not found")
    finally:
        await db.close()


async def authenticate_api_key(token: str, context_id: str) -> tuple[int, str]:
    if not token.startswith("ms_") or len(token) > 256:
        raise HTTPException(401, "Invalid Studio API key")
    digest = hashlib.sha256(token.encode()).hexdigest()
    db = await get_connection()
    try:
        async with db.execute(
            """
            SELECT k.id, k.course_pk, c.context_id
            FROM studio_api_keys AS k
            JOIN studio_courses AS c ON c.id=k.course_pk
            WHERE k.secret_hash=? AND k.revoked_at IS NULL
        """,
            (digest,),
        ) as cursor:
            row = await cursor.fetchone()
        if not row or row["context_id"] != context_id:
            raise HTTPException(401, "API key not authorized for this Canvas course")
        return int(row["course_pk"]), str(row["id"])
    finally:
        await db.close()


async def set_lecture_target(
    lecture_id: int, course_pk: int, local_user_id: int
) -> None:
    db = await get_connection()
    try:
        try:
            await db.execute(
                """
                INSERT INTO studio_lecture_targets (lecture_id,course_pk,configured_by)
                VALUES(?,?,?)
            """,
                (lecture_id, course_pk, local_user_id),
            )
        except sqlite3.IntegrityError:
            async with db.execute(
                "SELECT course_pk,configured_by FROM studio_lecture_targets WHERE lecture_id=?",
                (lecture_id,),
            ) as cursor:
                previous = await cursor.fetchone()
            if (
                not previous
                or previous["course_pk"] != course_pk
                or previous["configured_by"] != local_user_id
            ):
                raise HTTPException(409, "Lecture is already linked to another course")
        await db.commit()
    finally:
        await db.close()


async def target_for_lecture(lecture_id: int) -> dict | None:
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT course_pk, configured_by FROM studio_lecture_targets WHERE lecture_id=?",
            (lecture_id,),
        ) as cursor:
            return _asdict(await cursor.fetchone())
    finally:
        await db.close()


async def existing_ai_video(course_pk: int, lecture_id: int) -> bool:
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT id FROM studio_videos WHERE course_pk=? AND source_lecture_id=?",
            (course_pk, lecture_id),
        ) as cursor:
            return await cursor.fetchone() is not None
    finally:
        await db.close()
