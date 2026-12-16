"""Tests for Mentorix's own public JWK URL and signing key persistence."""

from __future__ import annotations

import stat

import jwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.lti.jwks import public_jwks, sign_tool_jwt
from core.lti.routes import router


def test_public_jwks_and_persistent_signing(monkeypatch, tmp_path):
    path = tmp_path / "tool_private_key.pem"
    monkeypatch.setenv("LTI_PRIVATE_KEY_PATH", str(path))
    first = public_jwks()
    assert len(first["keys"]) == 1
    jwk = first["keys"][0]
    assert jwk["kty"] == "RSA" and jwk["alg"] == "RS256"
    assert "d" not in jwk and "p" not in jwk and "q" not in jwk
    assert path.exists() and stat.S_IMODE(path.stat().st_mode) == 0o600
    signed = sign_tool_jwt(
        {"iss": "https://aiproflite.mentorix.kr", "aud": "canvas-test", "sub": "test"}
    )
    assert jwt.get_unverified_header(signed)["kid"] == jwk["kid"]
    assert (
        jwt.decode(
            signed,
            jwt.algorithms.RSAAlgorithm.from_jwk(jwk),
            algorithms=["RS256"],
            audience="canvas-test",
        )["sub"]
        == "test"
    )
    assert public_jwks() == first

    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        r = client.get("/lti/jwks")
        assert r.status_code == 200
        assert r.json() == first
        assert r.headers["cache-control"] == "public, max-age=300"
        assert "private" not in r.text.lower()


def test_private_key_permission_check(monkeypatch, tmp_path):
    import pytest

    path = tmp_path / "tool_private_key.pem"
    monkeypatch.setenv("LTI_PRIVATE_KEY_PATH", str(path))
    public_jwks()
    path.chmod(0o644)
    with pytest.raises(RuntimeError, match="0600"):
        public_jwks()
