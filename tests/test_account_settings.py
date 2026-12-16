"""Real account/credential/ledger integration without paid provider calls."""

import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from lxml import html

from core.database.client import get_connection
from core.openai.usage import finalize_usage, reserve_usage
from modules.credentials.routes import router as credential_router
from modules.credentials.service import get_credential, save_credential
from modules.users.routes import router as user_router
from modules.users.service import get_user
from core.templates import templates
from starlette.requests import Request
from modules.credentials.providers import PROVIDERS


@pytest.fixture
async def account_client(database, monkeypatch):
    monkeypatch.setenv("OPENAI_KEY_MODE", "user")
    db = await get_connection()
    try:
        await db.execute(
            "INSERT INTO users(id,email,password_hash) VALUES(2,'other@example.test','unused')"
        )
        await db.execute(
            "INSERT INTO user_profiles(user_id,name) VALUES(1,'Account owner')"
        )
        await db.execute(
            "INSERT INTO user_settings(user_id,language,openai_budget_usd) VALUES(1,'ko',10)"
        )
        await db.commit()
    finally:
        await db.close()
    for owner, secret in [(1, "OWNER_PRIVATE_KEY"), (2, "OTHER_PRIVATE_KEY")]:
        await save_credential(
            user_id=owner, provider="openai", credential_type="api_key", secret=secret
        )
        event = await reserve_usage(
            user_id=owner,
            kind="responses",
            model="gpt-5.6",
            reserve_usd=0.1,
            operation=f"owner-{owner}-usage",
        )
        await finalize_usage(event, cost_usd=0.05 * owner)
    app = FastAPI()

    @app.middleware("http")
    async def session(request, call_next):
        request.scope["session"] = {"csrf_token": "test-csrf"}
        if request.headers.get("x-test-anonymous") != "true":
            request.scope["session"]["user_id"] = 1
        return await call_next(request)

    app.include_router(user_router)
    app.include_router(credential_router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client


async def test_account_centre_has_one_menu_and_private_tabs(account_client):
    for tab in ("profile", "usage", "connections", "withdrawal"):
        response = await account_client.get(f"/settings/profile?tab={tab}")
        assert (
            response.status_code == 200
            and response.headers["cache-control"] == "no-store"
        )
        document = html.fromstring(response.text)
        root = document.get_element_by_id("account-settings")
        assert root.get("data-initial-tab") == tab
        for name in ("profile", "usage", "connections", "withdrawal"):
            panel = root.get_element_by_id("account-panel-" + name)
            assert (panel.get("hidden") is None) == (name == tab)
            assert (
                root.get_element_by_id("account-tab-" + name).get("aria-selected")
                == str(name == tab).lower()
            )
        profile = root.get_element_by_id("account-panel-profile")
        withdrawal = root.get_element_by_id("account-panel-withdrawal")
        assert not profile.xpath(
            ".//form[@action='/settings/account/delete'] | .//*[@data-account-link='usage']"
        )
        assert "사용내역 보기" not in profile.text_content()
        assert withdrawal.xpath(".//form[@action='/settings/account/delete']")
        assert "owner-1-usage" in response.text and "owner-2-usage" not in response.text
        assert "PRIVATE_KEY" not in response.text
        assert document.xpath(
            "//aside/nav//a[starts-with(@href,'/settings/')]/@href"
        ) == ["/settings/lti", "/settings/profile"]
        for form in root.xpath(".//form[@method='post']"):
            assert form.xpath(".//input[@name='csrf_token']/@value") == ["test-csrf"]
        for field in root.xpath(".//input[not(@type='hidden')] | .//select"):
            assert root.xpath(".//label[@for=$identity]", identity=field.get("id")), (
                field.get("name")
            )


async def test_legacy_settings_links_and_anonymous_access(account_client):
    for path, target in [
        ("/settings/credentials", "/settings/profile?tab=connections"),
        ("/settings/openai-usage", "/settings/profile?tab=usage"),
    ]:
        response = await account_client.get(path)
        assert response.status_code == 303 and response.headers["location"] == target
    response = await account_client.get("/settings/credentials?saved=openai")
    assert (
        response.headers["location"] == "/settings/profile?tab=connections&saved=openai"
    )
    response = await account_client.get("/settings/profile?tab=unknown")
    assert (
        html.fromstring(response.text)
        .get_element_by_id("account-settings")
        .get("data-initial-tab")
        == "profile"
    )
    response = await account_client.get("/settings/profile?delete_failed=1")
    assert (
        html.fromstring(response.text)
        .get_element_by_id("account-settings")
        .get("data-initial-tab")
        == "withdrawal"
    )
    for path in (
        "/settings/profile",
        "/settings/credentials",
        "/settings/openai-usage",
    ):
        response = await account_client.get(path, headers={"x-test-anonymous": "true"})
        assert response.status_code == 303 and response.headers["location"] == "/login"


async def test_withdrawal_validation_returns_to_its_tab_without_deleting_account(
    account_client, monkeypatch
):
    password_checks = []

    async def invalid_password(**fields):
        password_checks.append(fields["user_id"])
        return False

    async def unexpected_deletion(user_id):
        raise AssertionError(
            "Invalid withdrawal submissions must not delete an account"
        )

    monkeypatch.setattr("modules.users.routes.verify_user_password", invalid_password)
    monkeypatch.setattr("modules.users.routes.delete_account", unexpected_deletion)
    fields = {
        "password": "invalid-password",
        "confirmation": "회원탈퇴",
        "csrf_token": "test-csrf",
    }
    response = await account_client.post(
        "/settings/account/delete", data={**fields, "csrf_token": "bad"}
    )
    assert response.status_code == 403
    for confirmation in ("wrong phrase", "회원탈퇴"):
        response = await account_client.post(
            "/settings/account/delete", data={**fields, "confirmation": confirmation}
        )
        assert response.status_code == 303
        assert (
            response.headers["location"]
            == "/settings/profile?tab=withdrawal&delete_failed=1"
        )
        page = await account_client.get(response.headers["location"])
        document = html.fromstring(page.text)
        assert (
            document.get_element_by_id("account-panel-withdrawal").get("hidden") is None
        )
        assert (
            document.get_element_by_id("account-panel-profile").get("hidden")
            is not None
        )
        assert (
            "비밀번호와 확인 문구를 다시 확인하세요."
            in document.get_element_by_id("account-panel-withdrawal").text_content()
        )
    assert password_checks == [1]
    assert await get_user(1) is not None


async def test_profile_budget_save_and_server_mode_remain_independent(
    account_client, monkeypatch
):
    fields = {
        "csrf_token": "test-csrf",
        "name": "Updated owner",
        "nickname": "Member",
        "language": "ko",
        "openai_budget_usd": "20.25",
    }
    response = await account_client.post(
        "/settings/profile", data={**fields, "csrf_token": "bad"}
    )
    assert response.status_code == 403
    response = await account_client.post("/settings/profile", data=fields)
    assert (
        response.status_code == 303
        and response.headers["location"] == "/settings/profile?saved=1"
    )
    assert (await get_user(1))["openai_budget_usd"] == pytest.approx(20.25)
    assert (await get_user(2))["openai_budget_usd"] is None
    monkeypatch.setenv("OPENAI_KEY_MODE", "server")
    monkeypatch.setenv("SERVER_OPENAI_ACCOUNT_BUDGET_USD", "5.00")
    page = await account_client.get("/settings/profile?tab=connections")
    document = html.fromstring(page.text)
    assert not document.xpath("//*[@name='openai_budget_usd']")
    assert not document.xpath("//form[@action='/settings/credentials/openai']")
    assert "$5.00" in page.text
    await account_client.post(
        "/settings/profile", data={**fields, "openai_budget_usd": "999"}
    )
    assert (await get_user(1))["openai_budget_usd"] == pytest.approx(20.25)


async def test_credential_save_error_and_remove_stay_on_connections_tab(
    account_client, monkeypatch
):
    async def validate(secret):
        if secret == "REJECTED_PRIVATE_KEY":
            raise RuntimeError("provider rejected key")

    monkeypatch.setattr("modules.credentials.routes.validate_openai_api_key", validate)
    response = await account_client.post(
        "/settings/credentials/openai",
        data={"csrf_token": "test-csrf", "secret": "NEW_PRIVATE_KEY"},
    )
    assert response.status_code == 303
    assert (
        response.headers["location"] == "/settings/profile?tab=connections&saved=openai"
    )
    assert (
        await get_credential(user_id=1, provider="openai", credential_type="api_key")
    )["secret"] == "NEW_PRIVATE_KEY"
    response = await account_client.post(
        "/settings/credentials/openai",
        data={"csrf_token": "test-csrf", "secret": "REJECTED_PRIVATE_KEY"},
    )
    assert response.status_code == 422 and "PRIVATE_KEY" not in response.text
    assert (
        html.fromstring(response.text)
        .get_element_by_id("account-panel-connections")
        .get("hidden")
        is None
    )
    assert (
        await get_credential(user_id=1, provider="openai", credential_type="api_key")
    )["secret"] == "NEW_PRIVATE_KEY"
    response = await account_client.post(
        "/settings/credentials/openai/remove", data={"csrf_token": "bad"}
    )
    assert response.status_code == 403
    response = await account_client.post(
        "/settings/credentials/openai/remove", data={"csrf_token": "test-csrf"}
    )
    assert (
        response.headers["location"]
        == "/settings/profile?tab=connections&removed=openai"
    )
    assert (
        await get_credential(user_id=1, provider="openai", credential_type="api_key")
        is None
    )
    assert (
        await get_credential(user_id=2, provider="openai", credential_type="api_key")
    )["secret"] == "OTHER_PRIVATE_KEY"


async def test_moodle_validation_preserves_url_without_echoing_token(account_client):
    response = await account_client.post(
        "/settings/credentials/moodle",
        data={
            "csrf_token": "test-csrf",
            "secret": "MOODLE_PRIVATE_TOKEN",
            "base_url": "not-a-url",
        },
    )
    assert response.status_code == 422 and "MOODLE_PRIVATE_TOKEN" not in response.text
    document = html.fromstring(response.text)
    assert document.get_element_by_id("account-moodle-url").get("value") == "not-a-url"
    assert document.get_element_by_id("account-secret-moodle").get("value") is None


@pytest.mark.parametrize("provider", ["google", "github"])
async def test_removed_provider_cannot_register_a_token(provider, monkeypatch):
    async def unexpected_credential_access(**kwargs):
        raise AssertionError("Removed providers must not read or save credentials")

    monkeypatch.setattr(
        "modules.credentials.routes.get_credential", unexpected_credential_access
    )
    monkeypatch.setattr(
        "modules.credentials.routes.save_credential", unexpected_credential_access
    )
    app = FastAPI()

    @app.middleware("http")
    async def session(request, call_next):
        request.scope["session"] = {"user_id": 1, "csrf_token": "test-csrf"}
        return await call_next(request)

    app.include_router(credential_router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            f"/settings/credentials/{provider}",
            data={"secret": "REMOVED_PROVIDER_TOKEN", "csrf_token": "test-csrf"},
        )
    assert response.status_code == 303
    assert response.headers["location"] == "/settings/profile?tab=connections"
    assert "REMOVED_PROVIDER_TOKEN" not in response.text


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_account_tab_navigation_preserves_drafts_without_storage():
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        ["node", str(root / "tests/account_settings.cjs")],
        cwd=root,
        check=True,
        timeout=15,
    )


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
@pytest.mark.parametrize("tab", ["profile", "usage", "connections", "withdrawal"])
def test_account_panels_resolve_translations(language, tab):
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/settings/profile",
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("localhost", 8000),
            "session": {"user_id": 1},
        }
    )
    context = dict(
        request=request,
        user={
            "name": "Member",
            "email": "test@example.test",
            "language": language,
            "openai_budget_usd": None,
        },
        active_page="profile",
        account_tab=tab,
        csrf_token="test",
        providers=PROVIDERS,
        connected={},
        openai_usage={
            "spent": 0,
            "reserved": 0,
            "remaining": None,
            "budget": None,
            "breakdown": {},
        },
        usage_events=[],
        openai_server_mode=False,
        openai_key_mode="user",
    )
    markup = templates.env.get_template("settings/profile.html").render(**context)
    root = html.fromstring(markup).get_element_by_id("account-settings")
    assert root.get("data-initial-tab") == tab
    assert "settings.account." not in root.text_content()
    assert "settings.profile." not in root.text_content()
    assert len(root.xpath(".//nav[@role='tablist']/a[@role='tab']")) == 4
    assert not root.xpath(".//input[@type='password' and @value]")
    assert set(
        root.xpath(".//form[starts-with(@action,'/settings/credentials/')]/@action")
    ) == {
        "/settings/credentials/openai",
        "/settings/credentials/moodle",
    }


@pytest.mark.parametrize("old_page", ["profile", "credentials", "openai_usage"])
def test_original_worker_contexts_remain_renderable(old_page):
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/settings/profile",
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("localhost", 8000),
            "session": {"user_id": 1},
        }
    )
    context = dict(
        request=request,
        user={
            "name": "Member",
            "email": "test@example.test",
            "language": "ko",
            "openai_budget_usd": None,
        },
        active_page=old_page,
        csrf_token="test",
    )
    if old_page == "credentials":
        # A running worker may still hold the former provider registry.
        old_providers = {
            **PROVIDERS,
            "google": {"title": "Google"},
            "github": {"title": "GitHub"},
        }
        context.update(
            providers=old_providers,
            connected={},
            openai_key_mode="user",
            saved_provider="google",
            removed_provider="github",
        )
    else:
        context["openai_usage"] = {
            "spent": 0,
            "reserved": 0,
            "remaining": None,
            "budget": None,
            "breakdown": {},
        }
        context[
            "usage_events" if old_page == "openai_usage" else "openai_server_mode"
        ] = [] if old_page == "openai_usage" else False
    root = html.fromstring(
        templates.env.get_template("settings/profile.html").render(**context)
    )
    assert root.get_element_by_id("account-settings") is not None
    assert not root.xpath(
        "//form[contains(@action, '/credentials/google') or contains(@action, '/credentials/github')]"
    )
    assert "Google" not in root.text_content() and "github" not in root.text_content()
