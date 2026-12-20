import os

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from core.config import openai_key_mode
from core.templates import templates
from modules.auth.session import (
    current_user_id,
    get_csrf_token,
    login_redirect,
)
from modules.credentials.service import list_user_credentials
from modules.lecture.repository import list_lectures
from modules.lecture.repository_lectures import get_lecture_statistics
from modules.users.service import get_user

router = APIRouter()


@router.get("/")
async def root(request: Request):
    if current_user_id(request):
        return RedirectResponse(
            url="/dashboard",
            status_code=303,
        )

    return RedirectResponse(
        url="/login",
        status_code=303,
    )


@router.get("/dashboard")
async def dashboard(request: Request):
    user_id = current_user_id(request)

    if user_id is None:
        return login_redirect()

    user = await get_user(user_id)
    credentials = await list_user_credentials(user_id)
    lectures = await list_lectures(
        user_id=user_id,
        limit=8,
    )

    provider_map = {row["provider"]: row for row in credentials}

    openai_server_mode = openai_key_mode() == "server"
    openai_connected = (
        bool(os.getenv("SERVER_OPENAI_API_KEY", "").strip())
        if openai_server_mode
        else "openai" in provider_map
    )

    provider_status = [
        {
            "key": "openai",
            "name": "OpenAI",
            "connected": openai_connected,
            "detail_key": "dashboard.provider.openai_server_key"
            if openai_server_mode
            else "dashboard.provider.openai_byok",
        },
        {
            "key": "moodle",
            "name": "Moodle",
            "connected": "moodle" in provider_map,
            "detail_key": "dashboard.provider.moodle_features",
        },
    ]

    stats = await get_lecture_statistics(user_id)
    completed = stats.get("completed", 0)
    running = stats.get("queued", 0) + stats.get("running", 0)

    return templates.TemplateResponse(
        request=request,
        name="dashboard/index.html",
        context={
            "user": user,
            "active_page": "dashboard",
            "csrf_token": get_csrf_token(request),
            "provider_status": provider_status,
            "connected_count": sum(1 for item in provider_status if item["connected"]),
            "lectures": lectures,
            "completed_count": completed,
            "running_count": running,
        },
    )
