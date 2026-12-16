"""One LTI 1.3 client, independent video module links and graded quiz assignments.

The signed Canvas placement custom field selects the appropriate picker.
Videos return ungraded ltiResourceLinks; quizzes return graded links.
"""

from __future__ import annotations

import hashlib
import html
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from core.database.client import get_connection
from core.lti.jwks import sign_tool_jwt
from core.lti.sessions import Identity
from modules.mentorix_studio.learning import list_quizzes, quiz_for_course
from modules.mentorix_studio.repository import list_videos, get_video

DL = "https://purl.imsglobal.org/spec/lti-dl/claim/"


def _canvas_https(url: str, origin: str) -> str:
    expected = urlsplit(origin)
    value = urlsplit(url)
    if (
        value.scheme != "https"
        or value.hostname != expected.hostname
        or value.port != expected.port
        or value.username
        or value.password
        or value.fragment
        or not value.path
    ):
        raise HTTPException(400, "Untrusted Canvas deep-link return URL")
    return url


async def selection_screen(
    identity: Identity, course_pk: int, claims: dict, config
) -> HTMLResponse:
    if not identity.instructor:
        raise HTTPException(403, "Only an instructor can select course resources")
    claim = claims.get(DL + "deep_linking_settings")
    if not isinstance(claim, dict) or not isinstance(
        claim.get("deep_link_return_url"), str
    ):
        raise HTTPException(400, "Canvas deep_linking_settings missing")
    origin = config.frame_ancestors[0] if config.frame_ancestors else ""
    url = _canvas_https(claim["deep_link_return_url"], origin)
    # The verified LTI launch selects a single mode. Missing custom=video.
    kind = identity.mode
    if kind == "quiz":
        items = [
            (q["id"], q["title"], f"{q['question_count']}문항")
            for q in await list_quizzes(course_pk)
        ]
    elif kind == "video":
        items = [(v["id"], v["title"], "영상") for v in await list_videos(course_pk)]
    else:
        # Existing Manual Entry keys without placement-specific custom fields:
        # still allow independently selecting videos in Modules and quizzes in Assignments.
        # Configure custom_fields per placement to get automatic picker separation.
        items = [
            ("video:" + v["id"], v["title"], "영상")
            for v in await list_videos(course_pk)
        ]
        items += [
            ("quiz:" + q["id"], q["title"], f"퀴즈 {q['question_count']}문항")
            for q in await list_quizzes(course_pk)
        ]
    state = secrets.token_urlsafe(40)
    db = await get_connection()
    try:
        await db.execute(
            "DELETE FROM studio_deeplink_states WHERE expires_at < ?",
            (int(time.time()),),
        )
        await db.execute(
            """INSERT INTO studio_deeplink_states
           (token_hash,course_pk,platform_subject,return_url,return_data,client_id,issuer,deployment_id,expires_at,kind)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                hashlib.sha256(state.encode()).hexdigest(),
                course_pk,
                identity.subject,
                url,
                claim.get("data") if isinstance(claim.get("data"), str) else None,
                identity.client_id,
                identity.issuer,
                identity.deployment_id,
                int(time.time()) + 600,
                kind,
            ),
        )
        await db.commit()
    finally:
        await db.close()
    options = "".join(
        f'<option value="{html.escape(item_id, quote=True)}">{html.escape(title)} ({html.escape(detail)})</option>'
        for item_id, title, detail in items
    )
    type_label = {"quiz": "퀴즈", "video": "영상", "mixed": "영상 또는 퀴즈"}[kind]
    if not options:
        options = f"<option disabled>먼저 Mentorix Studio에서 {type_label}을 등록하세요.</option>"
    place = (
        "Canvas 과제"
        if kind == "quiz"
        else "Canvas 모듈"
        if kind == "video"
        else "Canvas"
    )
    description = (
        "독립된 성적 항목을 생성합니다."
        if kind == "quiz"
        else "독립된 영상 링크로 등록합니다. 성적 항목은 생성하지 않습니다."
        if kind == "video"
        else "모듈에서는 영상을, 과제에서는 퀴즈를 선택하세요. 자동 분리는 Canvas Placement별 custom_fields를 설정하면 됩니다."
    )
    disabled = "" if items else "disabled"
    doc = f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Canvas {type_label} 선택</title><link rel="stylesheet" href="/studio/assets/app.css?v=20261010-v9"></head><body>
<main style="max-width:900px;margin:20px auto;padding:20px">
<h2>{place}에 연결할 {type_label} 선택</h2><p>선택한 {type_label}은 {place}에서 개별 LTI 링크로 실행됩니다. {description}</p>
<form method="post" action="/lti/deep-link/submit"><input type="hidden" name="state" value="{html.escape(state, quote=True)}">
<label for="item">강좌 {type_label}</label><select name="item_id" id="item" required>{options}</select>
<button type="submit" {disabled}>이 {type_label}을 {place}에 추가</button></form></main></body></html>'''
    response = HTMLResponse(doc)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors "
        + " ".join(config.frame_ancestors)
        + "; base-uri 'none'"
    )
    return response


async def deep_link_submit(request: Request):
    form = await request.form()
    state = str(form.get("state") or "")
    item_id = str(form.get("item_id") or form.get("quiz_id") or "")
    if len(state) > 128 or len(item_id) > 100 or not state or not item_id:
        raise HTTPException(400, "Invalid content selection")
    key = hashlib.sha256(state.encode()).hexdigest()
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT * FROM studio_deeplink_states WHERE token_hash=?", (key,)
        ) as cur:
            row = await cur.fetchone()
        if row:
            await db.execute(
                "DELETE FROM studio_deeplink_states WHERE token_hash=?", (key,)
            )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()
    if not row or row["expires_at"] < int(time.time()):
        raise HTTPException(400, "Expired or reused Canvas selection")
    row = dict(row)
    kind = row.get("kind") or "quiz"
    if kind == "mixed":
        type_prefix, sep, actual_id = item_id.partition(":")
        if sep != ":" or type_prefix not in ("video", "quiz") or not actual_id:
            raise HTTPException(422, "영상 또는 퀴즈를 선택하세요")
        kind, item_id = type_prefix, actual_id
    if kind == "quiz":
        item = await quiz_for_course(int(row["course_pk"]), item_id)
    elif kind == "video":
        item = await get_video(item_id, int(row["course_pk"]))
    else:
        raise HTTPException(400, "Unknown picker type")
    from core.lti.integrations import resolve_platform

    _, conf = await resolve_platform(row["issuer"], row["client_id"])
    if row["deployment_id"] not in conf.deployments:
        raise HTTPException(403, "Canvas deployment revoked")
    origin = conf.frame_ancestors[0]
    request.state.lti_frame_ancestors = conf.frame_ancestors
    _canvas_https(row["return_url"], origin)
    from core.lti.canvas_sync import record_selection
    from core.lti.canvas_api import MARKER

    marker = await record_selection(int(row["course_pk"]), kind, item_id)
    now = datetime.now(timezone.utc)
    content = {
        "type": "ltiResourceLink",
        "title": item["title"],
        "url": conf.launch_url + "?" + MARKER + "=" + marker,
        "custom": {"mentorix_quiz_id": item_id, "mentorix_picker": "quiz"}
        if kind == "quiz"
        else {"mentorix_video_id": item_id, "mentorix_picker": "video"},
    }
    content["custom"].update(
        {
            MARKER: marker,
            "canvas_course_id": "$Canvas.course.id",
            "canvas_module_id": "$Canvas.module.id",
            "canvas_module_item_id": "$Canvas.moduleItem.id",
            "canvas_assignment_id": "$Canvas.assignment.id",
        }
    )
    if kind == "quiz":
        content["lineItem"] = {
            "label": item["title"],
            "scoreMaximum": 100,
            "resourceId": "mentorix-quiz-" + item_id,
            "tag": "mentorix-quiz",
        }
    payload = {
        "iss": conf.client_id,
        "sub": conf.client_id,
        "aud": conf.issuer,
        "azp": conf.client_id,
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "jti": secrets.token_urlsafe(24),
        "https://purl.imsglobal.org/spec/lti/claim/message_type": "LtiDeepLinkingResponse",
        "https://purl.imsglobal.org/spec/lti/claim/version": "1.3.0",
        DL + "content_items": [content],
        "https://purl.imsglobal.org/spec/lti/claim/deployment_id": row["deployment_id"],
    }
    if row["return_data"] is not None:
        payload[DL + "data"] = row["return_data"]
    signed = sign_tool_jwt(payload)
    # Never put signed JWT in GET query strings or browser logs.
    doc = f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="referrer" content="no-referrer"></head><body>
<p>Canvas에 선택한 콘텐츠를 등록하는 중입니다.</p>
<form id="complete" action="{html.escape(row["return_url"], quote=True)}" method="post">
<input type="hidden" name="JWT" value="{html.escape(signed, quote=True)}"><button type="submit">Canvas로 돌아가기</button></form>
<script>document.getElementById('complete').submit()</script></body></html>'''
    resp = HTMLResponse(doc)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'unsafe-inline'; form-action "
        + origin
        + "; frame-ancestors "
        + origin
        + "; base-uri 'none'"
    )
    return resp
