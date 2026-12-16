"""Compose the existing account, credential and usage views without secrets."""

from urllib.parse import urlencode

from fastapi import Request

from core.config import openai_key_mode
from core.openai.usage import list_usage_events, usage_summary
from modules.auth.session import get_csrf_token
from modules.credentials.providers import PROVIDERS, visible_providers
from modules.credentials.service import list_user_credentials
from modules.docs.web_usage import reconcile_textbook_usage
from modules.users.service import get_user


ACCOUNT_TABS = ("profile", "usage", "connections", "withdrawal")


def account_settings_url(tab: str = "profile", **feedback: str | None) -> str:
    tab = tab if tab in ACCOUNT_TABS else "profile"
    query = {"tab": tab}
    for key in ("saved", "removed"):
        if feedback.get(key) in PROVIDERS:
            query[key] = feedback[key]
    if tab == "withdrawal" and feedback.get("delete_failed") == "1":
        query["delete_failed"] = "1"
    return "/settings/profile?" + urlencode(query)


async def account_settings_context(
    request: Request,
    user_id: int,
    *,
    tab: str | None = None,
    error_provider: str | None = None,
    error_message: str | None = None,
    draft_base_url: str = "",
) -> dict:
    default_tab = (
        "withdrawal" if request.query_params.get("delete_failed") == "1" else "profile"
    )
    selected = tab or request.query_params.get("tab", default_tab)
    selected = selected if selected in ACCOUNT_TABS else "profile"
    # The usage tab remains accurate for historical textbook receipts as before.
    await reconcile_textbook_usage(user_id)
    user = await get_user(user_id)
    credentials = await list_user_credentials(user_id)
    mode = openai_key_mode()
    return {
        "user": user,
        "active_page": "profile",
        "account_tab": selected,
        "csrf_token": get_csrf_token(request),
        "saved": request.query_params.get("saved") == "1",
        "delete_failed": request.query_params.get("delete_failed") == "1",
        "openai_usage": await usage_summary(user_id),
        "usage_events": await list_usage_events(user_id, limit=100),
        "openai_server_mode": mode == "server",
        "openai_key_mode": mode,
        "providers": visible_providers(),
        "connected": {row["provider"]: row for row in credentials},
        "saved_provider": request.query_params.get("saved")
        if request.query_params.get("saved") in PROVIDERS
        else None,
        "removed_provider": request.query_params.get("removed")
        if request.query_params.get("removed") in PROVIDERS
        else None,
        "error_provider": error_provider,
        "error_message": error_message,
        "draft_base_url": draft_base_url,
    }
