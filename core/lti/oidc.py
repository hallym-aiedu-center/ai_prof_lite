from __future__ import annotations

import json
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException

from core.database.client import get_connection
from core.lti.settings import LTISettings
from core.lti.integrations import resolve_platform, get_platform_by_id
from core.lti.sessions import _DEPLOYMENT, _MESSAGE, _VERSION


async def start_login(params) -> str:
    """Validate platform initiation and construct OIDC auth redirect URL."""
    integration_id, conf = await resolve_platform(
        str(params.get("iss", "")), params.get("client_id")
    )
    if params.get("iss") != conf.issuer:
        raise HTTPException(400, "Unexpected LTI issuer")
    if params.get("client_id") not in (None, conf.client_id):
        raise HTTPException(400, "Unexpected LTI client_id")
    target = params.get("target_link_uri")
    if target and target != conf.launch_url:
        from core.lti.canvas_api import launch_marker

        if not launch_marker(target, conf.launch_url):
            raise HTTPException(400, "Unexpected target_link_uri")
    login_hint = params.get("login_hint")
    if not login_hint or len(login_hint) > 2048:
        raise HTTPException(400, "Invalid login_hint")
    message_hint = params.get("lti_message_hint", "")
    if len(message_hint) > 4096:
        raise HTTPException(400, "Invalid lti_message_hint")
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    db = await get_connection()
    try:
        await db.execute(
            "DELETE FROM lti_login_states WHERE expires_at < ?", (int(time.time()),)
        )
        await db.execute(
            "INSERT INTO lti_login_states (state, nonce, expires_at, integration_id) VALUES (?, ?, ?, ?)",
            (state, nonce, int(time.time()) + 300, integration_id),
        )
        await db.commit()
    finally:
        await db.close()
    query = {
        "scope": "openid",
        "response_type": "id_token",
        "response_mode": "form_post",
        "prompt": "none",
        "client_id": conf.client_id,
        "redirect_uri": conf.launch_url,
        "login_hint": login_hint,
        "state": state,
        "nonce": nonce,
    }
    if message_hint:
        query["lti_message_hint"] = message_hint
    return conf.auth_url + ("&" if "?" in conf.auth_url else "?") + urlencode(query)


async def consume_state(state: str) -> tuple[str, LTISettings]:
    if not state or len(state) > 256:
        raise HTTPException(400, "Invalid LTI state")
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT nonce, expires_at, integration_id FROM lti_login_states WHERE state=?",
            (state,),
        ) as cursor:
            row = await cursor.fetchone()
        await db.execute("DELETE FROM lti_login_states WHERE state=?", (state,))
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()
    if not row or row["expires_at"] < int(time.time()):
        raise HTTPException(400, "Invalid, expired, or replayed LTI state")
    if row["integration_id"] is not None:
        conf = await get_platform_by_id(int(row["integration_id"]))
    else:
        from core.lti.settings import settings

        conf = settings()
    return str(row["nonce"]), conf


async def validate_id_token(
    id_token: str, expected_nonce: str, conf: LTISettings | None = None
) -> dict:
    if conf is None:
        from core.lti.settings import settings

        conf = settings()
    if not id_token or len(id_token) > 32768:
        raise HTTPException(400, "Invalid id_token")
    try:
        header = jwt.get_unverified_header(id_token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise ValueError("Unsupported JWT algorithm or kid")
        async with httpx.AsyncClient(timeout=6) as client:
            response = await client.get(conf.jwks_url)
            response.raise_for_status()
        keys = response.json()["keys"]
        jwk = next(
            k for k in keys if k.get("kid") == header["kid"] and k.get("kty") == "RSA"
        )
        public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        claims = jwt.decode(
            id_token,
            public_key,
            algorithms=["RS256"],
            audience=conf.client_id,
            issuer=conf.issuer,
            leeway=30,
            options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]},
        )
        if claims.get("nonce") != expected_nonce:
            raise ValueError("Invalid nonce")
        aud = claims.get("aud")
        if (
            isinstance(aud, list)
            and len(aud) > 1
            and claims.get("azp") != conf.client_id
        ):
            raise ValueError("Invalid azp")
        if claims.get(_VERSION) != "1.3.0" or claims.get(_MESSAGE) not in {
            "LtiResourceLinkRequest",
            "LtiDeepLinkingRequest",
        }:
            raise ValueError("Unsupported LTI message type")
        if claims.get(_DEPLOYMENT) not in conf.deployments:
            raise ValueError("Unrecognized deployment")
        return claims
    except (
        httpx.HTTPError,
        KeyError,
        StopIteration,
        ValueError,
        jwt.PyJWTError,
        TypeError,
    ) as exc:
        raise HTTPException(401, "LTI token verification failed") from exc
