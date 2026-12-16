"""Canvas LTI Advantage Assignment & Grade Services for quiz scores.

Requires Canvas Developer Key scopes lineitem + score. An instructor LTI launch
supplies the signed AGS lineitems claim before an assignment column is created.
Failures are persisted as pending; never represent local scores as synchronized.
"""

from __future__ import annotations

import json
import os
import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from core.database.client import get_connection
from core.lti.jwks import sign_tool_jwt
from modules.mentorix_studio.learning import quiz_for_course

logger = logging.getLogger(__name__)
CLAIM = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"
LINE = "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem"
SCORE = "https://purl.imsglobal.org/spec/lti-ags/scope/score"


def _trusted_https(url: str, expected_host: str) -> str:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != expected_host
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise HTTPException(400, "Canvas AGS endpoint host or HTTPS invalid")
    return url


async def record_ags_claim(course_pk: int, claims: dict, conf) -> None:
    endpoint = claims.get(CLAIM)
    if not isinstance(endpoint, dict):
        return
    scopes = endpoint.get("scope", [])
    # Do not mistake the URL of ONE line item for the collection URL.
    lineitems = endpoint.get("lineitems")
    if not (
        isinstance(scopes, list) and SCORE in scopes and isinstance(lineitems, str)
    ):
        return
    # The Canvas domain is pinned to the configured, validated iframe origin;
    # never use a URL provided by a browser or unsigned field.
    canvas_host = (
        urlsplit(conf.frame_ancestors[0]).hostname if conf.frame_ancestors else None
    )
    if not canvas_host:
        return
    try:
        _trusted_https(lineitems, canvas_host)
    except HTTPException:
        return
    # Explicit env override for installations whose Canvas uses a separate token host.
    token_url = (
        conf.ags_token_url
        or os.environ.get("LTI_AGS_TOKEN_URL")
        or f"https://{canvas_host}/login/oauth2/token"
    )
    parsed = urlsplit(token_url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        return
    if parsed.hostname != canvas_host and not (
        conf.ags_token_url or os.environ.get("LTI_AGS_TOKEN_URL")
    ):
        return
    db = await get_connection()
    try:
        await db.execute(
            """INSERT INTO studio_course_ags(course_pk,lineitems_url,token_url,scopes_json)
          VALUES(?,?,?,?) ON CONFLICT(course_pk) DO UPDATE SET
          lineitems_url=excluded.lineitems_url,token_url=excluded.token_url,
          scopes_json=excluded.scopes_json,updated_at=CURRENT_TIMESTAMP""",
            (course_pk, lineitems, token_url, json.dumps(scopes)),
        )
        await db.commit()
    finally:
        await db.close()


async def _ags_for_course(course_pk: int) -> dict:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT a.*,c.client_id,c.issuer FROM studio_course_ags a
          JOIN studio_courses c ON c.id=a.course_pk WHERE a.course_pk=?""",
            (course_pk,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(
                409, "Canvas AGS 서비스가 활성화된 강의자 LTI 실행이 필요합니다"
            )
        return dict(row)
    finally:
        await db.close()


async def _get_access_token(config: dict, scopes: list[str]) -> str:
    now = datetime.now(timezone.utc)
    url = config["token_url"]
    assertion = sign_tool_jwt(
        {
            "iss": config["client_id"],
            "sub": config["client_id"],
            "aud": url,
            "iat": now,
            "exp": now + timedelta(minutes=5),
            "jti": secrets.token_urlsafe(24),
        }
    )
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        response = await client.post(
            url,
            data={
                "grant_type": "client_credentials",
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": assertion,
                "scope": " ".join(scopes),
            },
            headers={"Accept": "application/json"},
        )
        response.raise_for_status()
    token = response.json().get("access_token")
    if not isinstance(token, str) or not token:
        raise HTTPException(502, "Canvas did not return an access token")
    return token


async def ensure_lineitem(course_pk: int, quiz_id: str) -> str:
    quiz = await quiz_for_course(course_pk, quiz_id)
    if quiz["lineitem_url"]:
        return quiz["lineitem_url"]
    ags = await _ags_for_course(course_pk)
    if LINE not in json.loads(ags["scopes_json"]):
        raise HTTPException(403, "Missing AGS lineitem scope")
    token = await _get_access_token(ags, [LINE])
    url = ags["lineitems_url"]
    expected = urlsplit(url).hostname
    _trusted_https(url, expected)
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        response = await client.post(
            url,
            json={
                "label": quiz["title"],
                "scoreMaximum": 100,
                "resourceId": f"mentorix-quiz-{quiz_id}",
                "tag": "mentorix-studio-quiz",
            },
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/vnd.ims.lis.v2.lineitem+json",
                "Accept": "application/vnd.ims.lis.v2.lineitem+json",
            },
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError:
            # The previous log omitted the Canvas 404 response reason.
            reason = response.text[:500].replace("\n", " ").replace("\r", " ")
            logger.error(
                "Canvas AGS lineitem create failed course_pk=%s quiz_id=%s "
                "status=%s endpoint=%s canvas_error=%s",
                course_pk,
                quiz_id,
                response.status_code,
                url,
                reason,
            )
            raise
    location = response.json().get("id")
    if not isinstance(location, str):
        raise HTTPException(502, "Canvas did not return line item id")
    _trusted_https(location, expected)
    db = await get_connection()
    try:
        await db.execute(
            "UPDATE studio_quizzes SET lineitem_url=? WHERE id=? AND course_pk=? AND lineitem_url IS NULL",
            (location, quiz_id, course_pk),
        )
        await db.commit()
    finally:
        await db.close()
    return location


async def send_score(course_pk: int, quiz_id: str, subject: str) -> dict:
    quiz = await quiz_for_course(course_pk, quiz_id)
    if not quiz["lineitem_url"]:
        return {
            "canvas_sync": "pending",
            "reason": "Canvas gradebook line item has not been created",
        }
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT score,graded_at FROM studio_quiz_attempts
            WHERE course_pk=? AND quiz_id=? AND platform_subject=?""",
            (course_pk, quiz_id, subject),
        ) as cur:
            attempt = await cur.fetchone()
    finally:
        await db.close()
    if not attempt:
        raise HTTPException(404, "Quiz attempt not found")
    try:
        config = await _ags_for_course(course_pk)
        if SCORE not in json.loads(config["scopes_json"]):
            raise HTTPException(403, "Missing AGS score scope")
        token = await _get_access_token(config, [SCORE])
        path, sep, query = quiz["lineitem_url"].partition("?")
        url = f"{path.rstrip('/')}/scores{sep}{query}"
        _trusted_https(url, urlsplit(config["lineitems_url"]).hostname)
        async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
            response = await client.post(
                url,
                json={
                    "userId": subject,
                    "scoreGiven": attempt["score"],
                    "scoreMaximum": 100,
                    "activityProgress": "Completed",
                    "gradingProgress": "FullyGraded",
                    "timestamp": datetime.now(timezone.utc)
                    .isoformat()
                    .replace("+00:00", "Z"),
                },
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/vnd.ims.lis.v1.score+json",
                },
            )
            response.raise_for_status()
        state = "synced"
    except (HTTPException, httpx.HTTPError, ValueError, KeyError):
        state = "failed"
    db = await get_connection()
    try:
        await db.execute(
            """UPDATE studio_quiz_attempts SET canvas_sync=?
          WHERE course_pk=? AND quiz_id=? AND platform_subject=?""",
            (state, course_pk, quiz_id, subject),
        )
        await db.commit()
    finally:
        await db.close()
    return {"canvas_sync": state}
