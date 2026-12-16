"""Authenticated settings UI for multiple Canvas LTI 1.3 integrations."""

from __future__ import annotations

import os
import secrets
from urllib.parse import urlsplit
import httpx

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from core.lti.integrations import (
    create_for_user,
    delete_for_user,
    get_by_id_for_user,
    list_for_user,
    update_for_user,
    validate_input,
)
from core.templates import templates
from modules.auth.session import (
    current_user_id,
    get_csrf_token,
    login_redirect,
    verify_csrf,
)
from modules.users.service import get_user
from modules.mentorix_studio.repository import list_launched_courses_for_user
from core.lti import canvas_api

router = APIRouter(prefix="/settings/lti", tags=["Canvas LTI Settings"])


def _defaults() -> dict:
    public_base = os.environ.get(
        "LTI_PUBLIC_BASE_URL", ""
    ).rstrip("/")
    return {
        "display_name": "",
        "issuer": "https://canvas.instructure.com",
        "client_id": "",
        "deployment_ids": "",
        "auth_url": "https://sso.canvaslms.com/api/lti/authorize_redirect",
        "jwks_url": "https://sso.canvaslms.com/api/lti/security/jwks",
        "launch_url": public_base + "/lti/launch",
        "allowed_frame_ancestors": "https://canvas-lms.mentorix.kr",
        "ags_token_url": "https://canvas-lms.mentorix.kr/login/oauth2/token",
    }


async def _show(
    request: Request,
    user_id: int,
    *,
    edit_id: int | None = None,
    fields: dict | None = None,
    error: str | None = None,
    canvas_error: bool = False,
    code: int = 200,
):
    integrations = await list_for_user(user_id)
    integration_courses: dict[int, list[dict]] = {}
    for course in await list_launched_courses_for_user(user_id):
        integration_courses.setdefault(course["integration_id"], []).append(course)
    editing = None
    if edit_id is not None:
        editing = next((i for i in integrations if i["id"] == edit_id), None)
        if editing is None:
            raise HTTPException(404, "이 Canvas 연동을 찾을 수 없습니다.")
    config = {**_defaults(), **(editing or {}), **(fields or {})}
    from core.lti.jwks import public_jwk

    public_base = os.environ.get(
        "LTI_PUBLIC_BASE_URL", ""
    ).rstrip("/")
    outgoing = {
        "oidc_login_url": public_base + "/lti/login",
        "target_link_uri": public_base + "/lti/launch",
        "redirect_uri": public_base + "/lti/launch",
        "tool_jwks_url": public_base + "/lti/jwks",
        "jwk_method": "Public JWK URL",
        "jwk_kid": public_jwk()["kid"],
    }
    return templates.TemplateResponse(
        request=request,
        name="settings/lti.html",
        context={
            "user": await get_user(user_id),
            "active_page": "lti_settings",
            "csrf_token": get_csrf_token(request),
            "config": config,
            "integrations": integrations,
            "integration_courses": integration_courses,
            "canvas_connections": await canvas_api.public_connections(user_id),
            "canvas_oauth_redirect": public_base + "/settings/lti/canvas/callback",
            "canvas_api_scopes": canvas_api.SCOPES,
            "editing": editing,
            "saved": request.query_params.get("saved") == "1",
            "deleted": request.query_params.get("deleted") == "1",
            "error": error,
            "canvas_error": canvas_error,
            "outgoing": outgoing,
        },
        status_code=code,
        headers={"Cache-Control": "no-store"},
    )


def _require_user(request: Request) -> int | None:
    return current_user_id(request)


@router.get("")
async def settings_page(request: Request, edit: int | None = None):
    user_id = _require_user(request)
    if user_id is None:
        return login_redirect()
    return await _show(request, user_id, edit_id=edit)


@router.get("/canvas/status")
async def canvas_sync_status(request: Request):
    user_id = _require_user(request)
    if user_id is None:
        raise HTTPException(401, "Login required")
    courses: dict[int, list[dict]] = {}
    for course in await list_launched_courses_for_user(user_id):
        courses.setdefault(course["integration_id"], []).append(course)
    return templates.TemplateResponse(
        request=request,
        name="settings/_lti_course_resources.html",
        context={
            "user": await get_user(user_id),
            "sync_fragment": True,
            "integrations": await list_for_user(user_id),
            "integration_courses": courses,
            "canvas_connections": await canvas_api.public_connections(user_id),
            "canvas_api_scopes": canvas_api.SCOPES,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{integration_id:int}/canvas/configure")
async def configure_canvas_api(
    integration_id: int,
    request: Request,
    csrf_token: str = Form(...),
    canvas_origin: str = Form(...),
    oauth_client_id: str = Form(...),
    oauth_client_secret: str = Form(""),
):
    user_id = _require_user(request)
    if user_id is None:
        return login_redirect()
    verify_csrf(request, csrf_token)
    try:
        await canvas_api.configure(
            user_id, integration_id, canvas_origin, oauth_client_id, oauth_client_secret
        )
    except ValueError as exc:
        from core.lang import resolve_language, translate

        return await _show(
            request,
            user_id,
            error=translate(
                str(exc), resolve_language(request, await get_user(user_id))
            ),
            canvas_error=True,
            code=422,
        )
    return RedirectResponse(
        "/settings/lti?api_configured=1#lti-panel-connections", status_code=303
    )


@router.post("/{integration_id:int}/canvas/connect")
async def authorize_canvas_api(
    integration_id: int, request: Request, csrf_token: str = Form(...)
):
    user_id = _require_user(request)
    if user_id is None:
        return login_redirect()
    verify_csrf(request, csrf_token)
    nonce = request.session.setdefault("canvas_oauth_nonce", secrets.token_urlsafe(32))
    public_base = os.environ.get(
        "LTI_PUBLIC_BASE_URL", ""
    ).rstrip("/")
    if not public_base:
        raise HTTPException(400, "LTI_PUBLIC_BASE_URL is not configured")
    target = await canvas_api.begin_authorization(
        user_id, integration_id, nonce, public_base + "/settings/lti/canvas/callback"
    )
    origin = urlsplit(target)
    return RedirectResponse(
        target,
        status_code=303,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "form-action "
            + origin.scheme
            + "://"
            + origin.netloc,
        },
    )


@router.get("/canvas/callback")
async def complete_canvas_authorization(
    request: Request, state: str = "", code: str = "", error: str = ""
):
    user_id = _require_user(request)
    if user_id is None:
        return login_redirect()
    row = await canvas_api.consume_authorization(
        user_id, state, request.session.get("canvas_oauth_nonce", "")
    )
    try:
        if error:
            raise canvas_api.CanvasAPIError("lti.sync_error_auth")
        await canvas_api.finish_authorization(row, code)
    except (canvas_api.CanvasAPIError, httpx.HTTPError) as exc:
        from core.lang import resolve_language, translate

        key = (
            str(exc)
            if isinstance(exc, canvas_api.CanvasAPIError)
            else "lti.sync_error_network"
        )
        return await _show(
            request,
            user_id,
            error=translate(key, resolve_language(request, await get_user(user_id))),
            canvas_error=True,
            code=422,
        )
    return RedirectResponse(
        "/settings/lti?api_connected=1#lti-panel-connections",
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post("/{integration_id:int}/canvas/disconnect")
async def disconnect_canvas_api(
    integration_id: int, request: Request, csrf_token: str = Form(...)
):
    user_id = _require_user(request)
    if user_id is None:
        return login_redirect()
    verify_csrf(request, csrf_token)
    if not await get_by_id_for_user(user_id, integration_id):
        raise HTTPException(404, "Canvas connection not found")
    from core.database.client import get_connection

    db = await get_connection()
    try:
        await db.execute(
            """UPDATE canvas_api_connections SET encrypted_access_token=NULL,
                encrypted_refresh_token=NULL,expires_at=0,canvas_user_name='',last_error='',
                revision=?,lease_token='',lease_until=0 WHERE integration_id=?""",
            (secrets.token_urlsafe(24), integration_id),
        )
        await db.execute(
            "DELETE FROM canvas_api_oauth_states WHERE integration_id=?",
            (integration_id,),
        )
        await db.commit()
    finally:
        await db.close()
    return RedirectResponse("/settings/lti#lti-panel-connections", status_code=303)


async def _submit(
    request: Request,
    csrf_token: str,
    *,
    integration_id: int | None,
    display_name: str,
    issuer: str,
    client_id: str,
    deployment_ids: str,
    auth_url: str,
    jwks_url: str,
    launch_url: str,
    allowed_frame_ancestors: str,
    ags_token_url: str,
):
    user_id = _require_user(request)
    if user_id is None:
        return login_redirect()
    verify_csrf(request, csrf_token)
    # Fail closed even if an attacker posts an otherwise valid integration ID.
    if integration_id is not None and not await get_by_id_for_user(
        user_id, integration_id
    ):
        raise HTTPException(404, "이 Canvas 연동을 수정할 권한이 없습니다.")
    values = dict(
        display_name=display_name,
        issuer=issuer,
        client_id=client_id,
        deployment_ids=deployment_ids,
        auth_url=auth_url,
        jwks_url=jwks_url,
        launch_url=launch_url,
        allowed_frame_ancestors=allowed_frame_ancestors,
        ags_token_url=ags_token_url,
    )
    try:
        data = validate_input(**values)
        if integration_id is None:
            await create_for_user(user_id, data)
        else:
            if not await update_for_user(user_id, integration_id, data):
                raise HTTPException(404, "이 Canvas 연동을 수정할 권한이 없습니다.")
    except ValueError as exc:
        return await _show(
            request,
            user_id,
            edit_id=integration_id,
            fields=values,
            error=str(exc),
            code=422,
        )
    return RedirectResponse("/settings/lti?saved=1", status_code=303)


@router.post("/add")
async def add_settings(
    request: Request,
    csrf_token: str = Form(...),
    display_name: str = Form(""),
    issuer: str = Form(...),
    client_id: str = Form(...),
    deployment_ids: str = Form(...),
    auth_url: str = Form(...),
    jwks_url: str = Form(...),
    launch_url: str = Form(...),
    allowed_frame_ancestors: str = Form(...),
    ags_token_url: str = Form(""),
):
    return await _submit(
        request,
        csrf_token,
        integration_id=None,
        display_name=display_name,
        issuer=issuer,
        client_id=client_id,
        deployment_ids=deployment_ids,
        auth_url=auth_url,
        jwks_url=jwks_url,
        launch_url=launch_url,
        allowed_frame_ancestors=allowed_frame_ancestors,
        ags_token_url=ags_token_url,
    )


@router.post("/{integration_id:int}/update")
async def edit_settings(
    integration_id: int,
    request: Request,
    csrf_token: str = Form(...),
    display_name: str = Form(""),
    issuer: str = Form(...),
    client_id: str = Form(...),
    deployment_ids: str = Form(...),
    auth_url: str = Form(...),
    jwks_url: str = Form(...),
    launch_url: str = Form(...),
    allowed_frame_ancestors: str = Form(...),
    ags_token_url: str = Form(""),
):
    return await _submit(
        request,
        csrf_token,
        integration_id=integration_id,
        display_name=display_name,
        issuer=issuer,
        client_id=client_id,
        deployment_ids=deployment_ids,
        auth_url=auth_url,
        jwks_url=jwks_url,
        launch_url=launch_url,
        allowed_frame_ancestors=allowed_frame_ancestors,
        ags_token_url=ags_token_url,
    )


@router.post("/{integration_id:int}/delete")
async def remove_settings(
    integration_id: int, request: Request, csrf_token: str = Form(...)
):
    user_id = _require_user(request)
    if user_id is None:
        return login_redirect()
    verify_csrf(request, csrf_token)
    if not await delete_for_user(user_id, integration_id):
        raise HTTPException(404, "이 Canvas 연동을 삭제할 권한이 없습니다.")
    return RedirectResponse("/settings/lti?deleted=1", status_code=303)


# Compatibility with the previous single-record settings POST endpoint:
# existing automated deployments may POST to /settings/lti without /add.
@router.post("")
async def legacy_save_settings(
    request: Request,
    csrf_token: str = Form(...),
    display_name: str = Form(""),
    issuer: str = Form(...),
    client_id: str = Form(...),
    deployment_ids: str = Form(...),
    auth_url: str = Form(...),
    jwks_url: str = Form(...),
    launch_url: str = Form(...),
    allowed_frame_ancestors: str = Form(...),
    ags_token_url: str = Form(""),
):
    user_id = _require_user(request)
    if user_id is None:
        return login_redirect()
    # Backward-compatible update of first registration; new UI uses /add.
    existing = await list_for_user(user_id)
    first_id = existing[0]["id"] if existing else None
    return await _submit(
        request,
        csrf_token,
        integration_id=first_id,
        display_name=display_name,
        issuer=issuer,
        client_id=client_id,
        deployment_ids=deployment_ids,
        auth_url=auth_url,
        jwks_url=jwks_url,
        launch_url=launch_url,
        allowed_frame_ancestors=allowed_frame_ancestors,
        ags_token_url=ags_token_url,
    )
