from __future__ import annotations

from fastapi import APIRouter, Request
from dataclasses import replace
from fastapi.responses import RedirectResponse, JSONResponse

from core.lti.oidc import consume_state, start_login, validate_id_token
from core.lti.sessions import issue_token, parse_identity
from modules.mentorix_studio.repository import (
    record_launched_resource_link,
    upsert_course,
)
from modules.mentorix_studio.views import studio_launch_response

router = APIRouter(prefix="/lti", tags=["Canvas LTI 1.3"])


@router.api_route("/login", methods=["GET", "POST"])
async def lti_login(request: Request):
    params = request.query_params if request.method == "GET" else await request.form()
    url = await start_login(params)
    return RedirectResponse(
        url=url,
        status_code=302,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post("/launch")
async def lti_launch(request: Request):
    form = await request.form()
    nonce, conf = await consume_state(str(form.get("state", "")))
    claims = await validate_id_token(str(form.get("id_token", "")), nonce, conf)
    try:
        identity = parse_identity(claims, conf)
    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(401, str(exc)) from exc
    request.state.lti_frame_ancestors = conf.frame_ancestors
    course_pk = await upsert_course(identity)
    from core.lti.canvas_api import record_verified_course_map

    await record_verified_course_map(course_pk, claims, conf)
    from modules.mentorix_studio.learning import upsert_course_member

    verified_name = claims.get("name")
    if not isinstance(verified_name, str) or not verified_name.strip():
        verified_name = " ".join(
            str(claims.get(k) or "").strip() for k in ("family_name", "given_name")
        ).strip()
    await upsert_course_member(
        course_pk,
        identity.subject,
        verified_name,
        "instructor" if identity.instructor else "learner",
    )
    if identity.instructor:
        from modules.mentorix_studio.ags import record_ags_claim

        await record_ags_claim(course_pk, claims, conf)
    message_type = claims.get("https://purl.imsglobal.org/spec/lti/claim/message_type")
    if message_type == "LtiDeepLinkingRequest":
        from modules.mentorix_studio.deep_linking import selection_screen

        return await selection_screen(identity, course_pk, claims, conf)
    # Canvas assigns the resource ID. A Deep Linking picker/response cannot
    # predict it; register the signed ID when the actual Canvas link launches.
    resource = claims.get("https://purl.imsglobal.org/spec/lti/claim/resource_link")
    await record_launched_resource_link(
        course_pk,
        identity,
        resource.get("title") if isinstance(resource, dict) else None,
    )
    if identity.mode == "video" and identity.resource_link_id:
        from modules.mentorix_studio.video_links import (
            bind_video_resource,
            lookup_linked_videos,
        )

        # A Deep-Linked video seeds an *initial* playlist; a module does not
        # become a one-video player. Instructor may assign more videos later.
        if identity.video_id:
            current = await lookup_linked_videos(course_pk, identity.resource_link_id)
            if not current:
                await bind_video_resource(
                    course_pk, identity.video_id, identity.resource_link_id
                )
        playlist = await lookup_linked_videos(course_pk, identity.resource_link_id)
        request.state.module_video_unbound = not bool(playlist)
        identity = replace(identity, video_id="")
    if identity.quiz_id:
        from modules.mentorix_studio.ags_links import bind_quiz_resource

        await bind_quiz_resource(
            course_pk, identity.quiz_id, identity.resource_link_id, claims, conf
        )
    elif identity.mode == "quiz" and identity.resource_link_id:
        # Custom Field identifies the APP TYPE, not which quiz belongs to this
        # Canvas module item. Retrieve the latter using signed resource_link.id.
        from modules.mentorix_studio.quiz_resource import lookup_linked_quiz

        selected_quiz = await lookup_linked_quiz(course_pk, identity.resource_link_id)
        if selected_quiz:
            identity = replace(identity, quiz_id=selected_quiz)
    if identity.mode == "quiz" and identity.resource_link_id:
        # Canvas has cryptographically verified this claim; preserve the label
        # before or after binding so teachers can identify a module by name.
        resource = (
            claims.get("https://purl.imsglobal.org/spec/lti/claim/resource_link") or {}
        )
        if isinstance(resource, dict):
            from modules.mentorix_studio.quiz_resource import record_quiz_link_title

            await record_quiz_link_title(
                course_pk, identity.resource_link_id, resource.get("title")
            )
    if identity.instructor:
        from modules.mentorix_studio.roster import record_nrps_claim

        await record_nrps_claim(course_pk, claims, conf)
    return studio_launch_response(request, identity, issue_token(identity))


@router.get("/jwks", include_in_schema=True)
async def tool_public_jwks():
    """Public tool key for Canvas Developer Key -> JWK Method: Public JWK URL."""
    from core.lti.jwks import public_jwks

    return JSONResponse(
        public_jwks(),
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/deep-link/submit")
async def canvas_deep_link_submit(request: Request):
    from modules.mentorix_studio.deep_linking import deep_link_submit

    return await deep_link_submit(request)
