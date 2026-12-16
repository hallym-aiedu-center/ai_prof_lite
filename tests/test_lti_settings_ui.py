"""Local-login Canvas LTI settings: isolation, persistence, and effective OIDC selection."""

import asyncio
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from core.database.client import get_connection
from core.database.migrations import init_database
from core.lti.integrations import get_for_user, resolve_platform
from core.lti.oidc import consume_state, start_login, validate_id_token
from core.lti.settings_routes import router
from modules.auth.session import get_csrf_token
from modules.mentorix_studio.schema import ensure_studio_schema


@pytest.mark.asyncio
async def test_account_saved_settings_used_by_lti(monkeypatch):
    await init_database()
    db = await get_connection()
    await db.execute(
        "INSERT INTO users(id,email,password_hash) VALUES(1,'owner@example.test','fake')"
    )
    await db.commit()
    await db.close()
    await ensure_studio_schema()
    monkeypatch.delenv("LTI_TOKEN_SECRET", raising=False)
    data = dict(
        issuer="https://canvas.instructure.com",
        client_id="11111",
        deployment_ids="deploy-7,deploy-8",
        auth_url="https://sso.canvaslms.com/api/lti/authorize_redirect",
        jwks_url="https://sso.canvaslms.com/api/lti/security/jwks",
        launch_url="https://studio.example.com/lti/launch",
        allowed_frame_ancestors="https://canvas.example.edu",
    )
    from core.lti.integrations import save_for_user, validate_input

    await save_for_user(1, validate_input(**data))
    assert (await get_for_user(1))["client_id"] == "11111"
    _, conf = await resolve_platform(data["issuer"], "11111")
    assert conf.deployments == frozenset({"deploy-7", "deploy-8"})
    assert conf.frame_ancestors == ("https://canvas.example.edu",)
    url = await start_login(
        dict(
            iss=data["issuer"],
            client_id="11111",
            login_hint="login-1",
            target_link_uri=data["launch_url"],
        )
    )
    query = parse_qs(urlsplit(url).query)
    assert query["client_id"] == ["11111"]
    nonce, persisted = await consume_state(query["state"][0])
    assert nonce == query["nonce"][0] and persisted.client_id == "11111"
    # Saved Client ID / Issuer / Deployment ID must be used in JWT verification.
    import base64
    from datetime import datetime, timezone, timedelta
    import httpx
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from core.lti.sessions import parse_identity

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()

    def b64(number):
        return (
            base64.urlsafe_b64encode(
                number.to_bytes((number.bit_length() + 7) // 8, "big")
            )
            .rstrip(b"=")
            .decode()
        )

    jwk = {"kid": "test-key", "kty": "RSA", "n": b64(numbers.n), "e": b64(numbers.e)}
    original_client = httpx.AsyncClient

    def client(*args, **kwargs):
        return original_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"keys": [jwk]})
            ),
            *args,
            **kwargs,
        )

    monkeypatch.setattr(httpx, "AsyncClient", client)
    now = datetime.now(timezone.utc)
    claims = {
        "iss": persisted.issuer,
        "aud": "11111",
        "sub": "teacher",
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "nonce": nonce,
        "https://purl.imsglobal.org/spec/lti/claim/version": "1.3.0",
        "https://purl.imsglobal.org/spec/lti/claim/message_type": "LtiResourceLinkRequest",
        "https://purl.imsglobal.org/spec/lti/claim/deployment_id": "deploy-7",
        "https://purl.imsglobal.org/spec/lti/claim/context": {"id": "context-1"},
        "https://purl.imsglobal.org/spec/lti/claim/roles": [
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"
        ],
    }
    encoded = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test-key"})
    verified = await validate_id_token(encoded, nonce, persisted)
    assert parse_identity(verified, persisted).context_id == "context-1"
    with pytest.raises(Exception):
        await consume_state(query["state"][0])
    for kind, value in (
        ("auth_url", "http://example.org/oidc"),
        ("launch_url", "https://studio.example.com/elsewhere"),
        ("allowed_frame_ancestors", "https://localhost"),
    ):
        bad = {**data, kind: value}
        with pytest.raises(ValueError):
            validate_input(**bad)


def test_login_and_csrf_settings_form(monkeypatch):
    async def setup():
        await init_database()
        db = await get_connection()
        await db.execute(
            "INSERT INTO users(id,email,password_hash) VALUES(1,'owner@example.test','fake')"
        )
        await db.execute("INSERT INTO user_profiles(user_id,name) VALUES(1,'테스터')")
        await db.execute("INSERT INTO user_settings(user_id,language) VALUES(1,'auto')")
        await db.commit()
        await db.close()
        await ensure_studio_schema()

    asyncio.run(setup())
    from core.templates import templates

    monkeypatch.setitem(templates.env.globals, "t", lambda name, **kwargs: name)
    app = FastAPI()
    app.add_middleware(
        SessionMiddleware, secret_key="test-only-secure-session-secret-32plus"
    )
    app.include_router(router)

    @app.get("/test-login")
    def fake_login(request: Request):
        request.session["user_id"] = 1
        return JSONResponse({"csrf": get_csrf_token(request)})

    with TestClient(app) as client:
        assert client.get("/settings/lti", follow_redirects=False).status_code == 303
        csrf = client.get("/test-login").json()["csrf"]
        page = client.get("/settings/lti")
        assert page.status_code == 200 and "Client ID" in page.text
        fields = dict(
            csrf_token="wrong",
            issuer="https://canvas.instructure.com",
            client_id="abc123",
            deployment_ids="deploy99",
            auth_url="https://sso.canvaslms.com/api/lti/authorize_redirect",
            jwks_url="https://sso.canvaslms.com/api/lti/security/jwks",
            launch_url="https://studio.example.org/lti/launch",
            allowed_frame_ancestors="https://canvas.example.org",
        )
        assert client.post("/settings/lti", data=fields).status_code == 403
        fields["csrf_token"] = csrf
        assert (
            client.post(
                "/settings/lti", data=fields, follow_redirects=False
            ).status_code
            == 303
        )
        updated = client.get("/settings/lti")
        assert "abc123" in updated.text
        fields["deployment_ids"] = "deploy100"
        assert (
            client.post(
                "/settings/lti", data=fields, follow_redirects=False
            ).status_code
            == 303
        )
    saved = asyncio.run(get_for_user(1))
    assert saved["deployment_ids"] == "deploy100"
