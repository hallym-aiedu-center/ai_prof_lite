from __future__ import annotations

import os
import hashlib
import hmac
from dataclasses import dataclass
from urllib.parse import urlparse


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} must be configured for Canvas LTI")
    return value


def _https_url(value: str, label: str) -> str:
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise RuntimeError(f"{label} must be a public HTTPS URL")
    return value


@dataclass(frozen=True)
class LTISettings:
    issuer: str
    client_id: str
    auth_url: str
    jwks_url: str
    launch_url: str
    deployments: frozenset[str]
    frame_ancestors: tuple[str, ...]
    token_secret: str
    ags_token_url: str = ""


def token_secret() -> str:
    """Use the existing per-deployment server secret if no separate LTI key is set."""
    secret = os.getenv("LTI_TOKEN_SECRET", "").strip()
    if secret:
        if len(secret) < 32 or secret.lower().startswith(("change-me", "replace-")):
            raise RuntimeError("LTI_TOKEN_SECRET must be a random 32+ character secret")
        return secret
    from core.config import session_secret

    return hmac.new(
        session_secret().encode(), b"mentorix:lti-jwt:v1", hashlib.sha256
    ).hexdigest()


def settings() -> LTISettings:
    issuer = _require("LTI_ISSUER")
    if not issuer.startswith("https://"):
        raise RuntimeError("LTI_ISSUER must be HTTPS")
    client_id = _require("LTI_CLIENT_ID")
    auth_url = _https_url(_require("LTI_AUTH_URL"), "LTI_AUTH_URL")
    jwks_url = _https_url(_require("LTI_JWKS_URL"), "LTI_JWKS_URL")
    launch_url = _https_url(_require("LTI_LAUNCH_URL"), "LTI_LAUNCH_URL")
    if urlparse(launch_url).path != "/lti/launch" or urlparse(launch_url).query:
        raise RuntimeError("LTI_LAUNCH_URL must end in /lti/launch with no query")
    deployments = frozenset(
        x.strip() for x in _require("LTI_DEPLOYMENT_IDS").split(",") if x.strip()
    )
    ancestors = tuple(x for x in _require("LTI_ALLOWED_FRAME_ANCESTORS").split() if x)
    for ancestor in ancestors:
        parsed = urlparse(ancestor)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or "*" in ancestor
        ):
            raise RuntimeError(
                "LTI_ALLOWED_FRAME_ANCESTORS must contain exact HTTPS origins"
            )
    return LTISettings(
        issuer,
        client_id,
        auth_url,
        jwks_url,
        launch_url,
        deployments,
        ancestors,
        token_secret(),
    )


def frame_csp(ancestors: tuple[str, ...] = ()) -> str:
    return (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; "
        "font-src 'self'; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors "
        + (" ".join(ancestors) if ancestors else "'none'")
    )
