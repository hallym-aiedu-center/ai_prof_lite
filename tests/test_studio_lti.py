"""Unit tests; run: python -m pytest tests/test_studio_lti.py -q"""

from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from core.lti.oidc import validate_id_token
from core.lti.sessions import decode_session, issue_token, parse_identity
from modules.mentorix_studio.storage import validate_header


def _env(monkeypatch):
    values = {
        "LTI_ISSUER": "https://canvas.instructure.com",
        "LTI_CLIENT_ID": "client-1",
        "LTI_AUTH_URL": "https://sso.canvaslms.com/api/lti/authorize_redirect",
        "LTI_JWKS_URL": "https://sso.canvaslms.com/api/lti/security/jwks",
        "LTI_LAUNCH_URL": "https://studio.example.com/lti/launch",
        "LTI_DEPLOYMENT_IDS": "deploy-1",
        "LTI_ALLOWED_FRAME_ANCESTORS": "https://canvas.example.com",
        "LTI_TOKEN_SECRET": "THIS_IS_A_RANDOM_SECRET_FOR_TESTS_ONLY_123456789",
    }
    for k, v in values.items():
        monkeypatch.setenv(k, v)


def _claims(role="http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"):
    now = datetime.now(timezone.utc)
    return {
        "iss": "https://canvas.instructure.com",
        "aud": "client-1",
        "sub": "instructor-7",
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "nonce": "expected-nonce",
        "https://purl.imsglobal.org/spec/lti/claim/version": "1.3.0",
        "https://purl.imsglobal.org/spec/lti/claim/message_type": "LtiResourceLinkRequest",
        "https://purl.imsglobal.org/spec/lti/claim/deployment_id": "deploy-1",
        "https://purl.imsglobal.org/spec/lti/claim/roles": [role],
        "https://purl.imsglobal.org/spec/lti/claim/context": {
            "id": "canvas-context-abc",
            "title": "AI 개론",
        },
    }


def test_verified_context_and_roles(monkeypatch):
    _env(monkeypatch)
    person = parse_identity(_claims())
    assert person.context_id == "canvas-context-abc" and person.instructor
    student = parse_identity(
        _claims("http://purl.imsglobal.org/vocab/lis/v2/membership#Learner")
    )
    assert not student.instructor
    claims = _claims()
    claims["https://purl.imsglobal.org/spec/lti/claim/roles"].append(
        "http://purl.imsglobal.org/vocab/lis/v2/membership/Instructor#TeachingAssistant"
    )
    assert not parse_identity(claims).instructor
    claims["https://purl.imsglobal.org/spec/lti/claim/context"] = {"id": ""}
    with pytest.raises(ValueError):
        parse_identity(claims)


def test_studio_session_cannot_be_modified(monkeypatch):
    _env(monkeypatch)
    signed = issue_token(parse_identity(_claims()))
    restored = decode_session(signed)
    assert restored.instructor and restored.context_id == "canvas-context-abc"
    with pytest.raises(HTTPException) as caught:
        decode_session(signed + "x")
    assert caught.value.status_code == 401


@pytest.mark.asyncio
async def test_signed_canvas_launch_and_nonce(monkeypatch):
    _env(monkeypatch)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private.public_key().public_numbers()
    import base64

    def b64(num):
        raw = num.to_bytes((num.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    jwk = {"kty": "RSA", "kid": "canvas-key", "n": b64(public.n), "e": b64(public.e)}
    claims = _claims()
    token = jwt.encode(
        claims, private, algorithm="RS256", headers={"kid": "canvas-key"}
    )
    original_client = httpx.AsyncClient

    def client(*args, **kwargs):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"keys": [jwk]})
        )
        return original_client(transport=transport, *args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    assert (await validate_id_token(token, "expected-nonce"))["sub"] == "instructor-7"
    with pytest.raises(HTTPException):
        await validate_id_token(token, "wrong-nonce")
    with pytest.raises(HTTPException):
        await validate_id_token(
            jwt.encode(
                claims,
                "testing-but-not-actual-rsa-private-32plus",
                algorithm="HS256",
                headers={"kid": "canvas-key"},
            ),
            "expected-nonce",
        )


def test_format_checks():
    validate_header(".mp4", b"\0\0\0\x18ftypisom")
    validate_header(".webm", b"\x1a\x45\xdf\xa3")
    with pytest.raises(HTTPException):
        validate_header(".mp4", b"not an mp4")
