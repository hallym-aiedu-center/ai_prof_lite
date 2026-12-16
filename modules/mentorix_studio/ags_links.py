"""Per-Canvas-assignment AGS binding and grade passback for individual quiz launches."""

from __future__ import annotations

import json
import logging
from urllib.parse import urlsplit
from fastapi import HTTPException
from core.database.client import get_connection
from modules.mentorix_studio.ags import (
    _get_access_token,
    _ags_for_course,
    _trusted_https,
    LINE,
    SCORE,
)
from modules.mentorix_studio.learning import quiz_for_course

logger = logging.getLogger(__name__)
CLAIM = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"


async def bind_quiz_resource(
    course_pk: int, quiz_id: str, resource_link_id: str, claims: dict, conf
) -> None:
    if not quiz_id or not resource_link_id:
        raise HTTPException(400, "Canvas quiz assignment resource link is required")
    await quiz_for_course(course_pk, quiz_id)
    endpoint = claims.get(CLAIM) or {}
    link_url = endpoint.get("lineitem") if isinstance(endpoint, dict) else None
    if link_url:
        expected = (
            urlsplit(conf.frame_ancestors[0]).hostname if conf.frame_ancestors else ""
        )
        _trusted_https(link_url, expected)
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            """SELECT quiz_id FROM studio_quiz_links
          WHERE course_pk=? AND resource_link_id=?""",
            (course_pk, resource_link_id),
        ) as cur:
            old = await cur.fetchone()
        if old and old["quiz_id"] != quiz_id:
            raise HTTPException(409, "Canvas 과제에 연결된 퀴즈가 변경되었습니다")
        await db.execute(
            """INSERT INTO studio_quiz_links(course_pk,resource_link_id,quiz_id,lineitem_url)
          VALUES(?,?,?,?) ON CONFLICT(course_pk,resource_link_id) DO UPDATE SET
          lineitem_url=COALESCE(excluded.lineitem_url,studio_quiz_links.lineitem_url)""",
            (course_pk, resource_link_id, quiz_id, link_url),
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


async def get_quiz_link(course_pk: int, quiz_id: str, resource_link_id: str) -> dict:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT * FROM studio_quiz_links
          WHERE course_pk=? AND quiz_id=? AND resource_link_id=?""",
            (course_pk, quiz_id, resource_link_id),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(
                403, "Canvas 퀴즈 과제와 요청한 퀴즈가 일치하지 않습니다"
            )
        return dict(row)
    finally:
        await db.close()


async def ensure_quiz_link_lineitem(
    course_pk: int, quiz_id: str, resource_link_id: str
) -> str:
    """One Canvas AGS Line Item per distinct resource link (not per quiz)."""
    import httpx

    link = await get_quiz_link(course_pk, quiz_id, resource_link_id)
    quiz = await quiz_for_course(course_pk, quiz_id)
    # v16 could save quiz-wide lineitem_url into multiple links. Never reuse
    # that shared URL as it merges scores for different Canvas modules.
    if link["lineitem_url"] and link["lineitem_url"] != quiz["lineitem_url"]:
        # Detect lineitem URL copied across module links by older versions.
        db = await get_connection()
        try:
            async with db.execute(
                """SELECT COUNT(*) AS copies FROM studio_quiz_links
                 WHERE course_pk=? AND lineitem_url=?""",
                (course_pk, link["lineitem_url"]),
            ) as cur:
                copies = (await cur.fetchone())["copies"]
        finally:
            await db.close()
        if copies == 1:
            return link["lineitem_url"]
    ags = await _ags_for_course(course_pk)
    if LINE not in json.loads(ags["scopes_json"]):
        raise HTTPException(403, "Canvas AGS Line Item 권한이 없습니다")
    token = await _get_access_token(ags, [LINE])
    endpoint = ags["lineitems_url"]
    _trusted_https(endpoint, urlsplit(endpoint).hostname)
    # resourceId is module-specific; do not send resourceLinkId for a
    # non-graded Canvas Module external tool (Canvas can return HTTP 404).
    from hashlib import sha256

    resource_hash = sha256(f"{course_pk}:{resource_link_id}".encode()).hexdigest()[:24]
    payload = {
        "label": f"{quiz['title']} · 모듈 {resource_hash[:8]}",
        "scoreMaximum": 100,
        "resourceId": f"mentorix-module-{resource_hash}",
        "tag": "mentorix-studio-module-quiz",
    }
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        response = await client.post(
            endpoint,
            json=payload,
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/vnd.ims.lis.v2.lineitem+json",
                "Accept": "application/vnd.ims.lis.v2.lineitem+json",
            },
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError:
            logger.error(
                "Canvas module AGS item create failed link=%s code=%s canvas_error=%s",
                resource_hash,
                response.status_code,
                response.text[:500],
            )
            raise
    url = response.json().get("id")
    if not isinstance(url, str):
        raise HTTPException(502, "Canvas did not return line item ID")
    _trusted_https(url, urlsplit(endpoint).hostname)
    db = await get_connection()
    try:
        await db.execute(
            """UPDATE studio_quiz_links SET lineitem_url=? WHERE course_pk=?
          AND quiz_id=? AND resource_link_id=?""",
            (url, course_pk, quiz_id, resource_link_id),
        )
        await db.commit()
    finally:
        await db.close()
    return url


async def send_quiz_link_score(
    course_pk: int, quiz_id: str, resource_link_id: str, subject: str
) -> dict:
    from datetime import datetime, timezone
    from httpx import AsyncClient, HTTPError

    try:
        url = await ensure_quiz_link_lineitem(course_pk, quiz_id, resource_link_id)
        ags = await _ags_for_course(course_pk)
        if SCORE not in json.loads(ags["scopes_json"]):
            raise HTTPException(403, "AGS score permission missing")
        db = await get_connection()
        try:
            async with db.execute(
                """SELECT score FROM studio_quiz_module_attempts
                WHERE course_pk=? AND quiz_id=? AND platform_subject=? AND resource_link_id=?""",
                (course_pk, quiz_id, subject, resource_link_id),
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        if not row:
            raise HTTPException(404, "Quiz attempt missing")
        token = await _get_access_token(ags, [SCORE])
        path, sep, query = url.partition("?")
        endpoint = f"{path.rstrip('/')}/scores{sep}{query}"

        _trusted_https(endpoint, urlsplit(ags["lineitems_url"]).hostname)
        async with AsyncClient(timeout=12, follow_redirects=False) as client:
            response = await client.post(
                endpoint,
                json={
                    "userId": subject,
                    "scoreGiven": row["score"],
                    "scoreMaximum": 100,
                    "activityProgress": "Completed",
                    "gradingProgress": "FullyGraded",
                    "timestamp": datetime.now(timezone.utc)
                    .isoformat()
                    .replace("+00:00", "Z"),
                },
                headers={
                    "Authorization": "Bearer " + token,
                    "Content-Type": "application/vnd.ims.lis.v1.score+json",
                },
            )
            response.raise_for_status()
        status = "synced"
        reason = None
    except (HTTPException, HTTPError, ValueError, KeyError) as exc:
        logger.warning(
            "Canvas quiz score passback failed, quiz=%s link=%s: %s",
            quiz_id,
            resource_link_id,
            exc,
        )
        status = "failed"
        reason = "Canvas AGS 권한 또는 과제 연결 상태를 확인하세요"
    db = await get_connection()
    try:
        await db.execute(
            """UPDATE studio_quiz_module_attempts SET canvas_sync=? WHERE course_pk=?
                            AND quiz_id=? AND platform_subject=? AND resource_link_id=?""",
            (status, course_pk, quiz_id, subject, resource_link_id),
        )
        await db.commit()
    finally:
        await db.close()
    return {"canvas_sync": status, **({"reason": reason} if reason else {})}
