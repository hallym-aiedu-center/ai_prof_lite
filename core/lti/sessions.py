"""Short-lived server-signed session tokens; no third-party cookies required."""

from __future__ import annotations

from dataclasses import dataclass

import jwt
from fastapi import HTTPException, Request

from core.lti.settings import settings, token_secret, LTISettings

_CONTEXT = "https://purl.imsglobal.org/spec/lti/claim/context"
_ROLES = "https://purl.imsglobal.org/spec/lti/claim/roles"
_DEPLOYMENT = "https://purl.imsglobal.org/spec/lti/claim/deployment_id"
_MESSAGE = "https://purl.imsglobal.org/spec/lti/claim/message_type"
_VERSION = "https://purl.imsglobal.org/spec/lti/claim/version"
_INSTRUCTOR = "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"
_TA = "http://purl.imsglobal.org/vocab/lis/v2/membership/Instructor#TeachingAssistant"


@dataclass(frozen=True)
class Identity:
    issuer: str
    client_id: str
    deployment_id: str
    context_id: str
    context_title: str
    subject: str
    instructor: bool
    resource_link_id: str = ""
    quiz_id: str = ""
    video_id: str = ""
    mode: str = "video"


def parse_identity(claims: dict, config: LTISettings | None = None) -> Identity:
    if config is None:
        config = settings()
    if claims.get("iss") != config.issuer:
        raise ValueError("Invalid LTI issuer")
    if (
        claims.get(_MESSAGE) not in {"LtiResourceLinkRequest", "LtiDeepLinkingRequest"}
        or claims.get(_VERSION) != "1.3.0"
    ):
        raise ValueError("Unsupported LTI launch")
    deployment = claims.get(_DEPLOYMENT)
    if not isinstance(deployment, str) or deployment not in config.deployments:
        raise ValueError("Unrecognized deployment_id")
    context = claims.get(_CONTEXT)
    if (
        not isinstance(context, dict)
        or not isinstance(context.get("id"), str)
        or not context["id"]
    ):
        raise ValueError("LTI context.id is required")
    if len(context["id"]) > 255:
        raise ValueError("LTI context.id too long")
    roles = claims.get(_ROLES)
    if not isinstance(roles, list) or any(not isinstance(x, str) for x in roles):
        raise ValueError("LTI roles are required")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        raise ValueError("LTI subject is required")
    # Canvas gives TAs the generic Instructor membership plus a TA sub-role.
    instructor = _INSTRUCTOR in roles and _TA not in roles
    resource = (
        claims.get("https://purl.imsglobal.org/spec/lti/claim/resource_link") or {}
    )
    custom = claims.get("https://purl.imsglobal.org/spec/lti/claim/custom") or {}
    rid = resource.get("id", "") if isinstance(resource, dict) else ""
    qid = custom.get("mentorix_quiz_id", "") if isinstance(custom, dict) else ""
    vid = custom.get("mentorix_video_id", "") if isinstance(custom, dict) else ""
    # A verified Canvas custom claim selects the whole course tool UI.
    # Omitted custom field always means video (never mixed).
    raw_mode = custom.get("mentorix_picker") if isinstance(custom, dict) else None
    if raw_mode is None or raw_mode == "":
        mode = "video"
    elif isinstance(raw_mode, str) and raw_mode.strip() in ("video", "quiz"):
        mode = raw_mode.strip()
    else:
        raise ValueError("Invalid mentorix_picker: expected video or quiz")
    # A Deep Linking response also embeds this picker in each resource, so
    # subsequent ResourceLinkRequest launches keep the selected mode.
    if (qid and mode != "quiz") or (vid and mode != "video"):
        raise ValueError("LTI resource kind does not match mentorix_picker")
    if (
        not isinstance(rid, str)
        or len(rid) > 255
        or not isinstance(qid, str)
        or len(qid) > 100
        or not isinstance(vid, str)
        or len(vid) > 100
        or (qid and vid)
    ):
        raise ValueError("Invalid LTI resource identifiers")
    if (qid or vid) and not rid:
        raise ValueError("LTI resource link required for selected content")
    return Identity(
        config.issuer,
        config.client_id,
        deployment,
        context["id"],
        str(context.get("title") or "강좌")[:200],
        subject,
        instructor,
        rid,
        qid,
        vid,
        mode,
    )


def issue_token(identity: Identity) -> str:
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "iss": "mentorix-studio",
            "aud": "mentorix-studio-session",
            "iat": now,
            "exp": now + timedelta(hours=2),
            "platform_iss": identity.issuer,
            "client_id": identity.client_id,
            "deployment_id": identity.deployment_id,
            "context_id": identity.context_id,
            "context_title": identity.context_title,
            "sub": identity.subject,
            "instructor": identity.instructor,
            "resource_link_id": identity.resource_link_id,
            "quiz_id": identity.quiz_id,
            "video_id": identity.video_id,
            "mode": identity.mode,
        },
        token_secret(),
        algorithm="HS256",
    )


def decode_session(token: str) -> Identity:
    try:
        decoded = jwt.decode(
            token,
            token_secret(),
            algorithms=["HS256"],
            issuer="mentorix-studio",
            audience="mentorix-studio-session",
            options={"require": ["exp", "iat", "iss", "aud"]},
        )
        if not all(
            isinstance(decoded.get(key), str) and decoded[key]
            for key in (
                "platform_iss",
                "client_id",
                "deployment_id",
                "context_id",
                "sub",
            )
        ):
            raise ValueError("Invalid session fields")
        if decoded.get("mode", "video") not in ("video", "quiz"):
            raise ValueError("Invalid session mode")
        if type(decoded.get("instructor")) is not bool:
            raise ValueError("Invalid session role")
        return Identity(
            decoded["platform_iss"],
            decoded["client_id"],
            decoded["deployment_id"],
            decoded["context_id"],
            decoded["context_title"],
            decoded["sub"],
            decoded["instructor"] is True,
            decoded.get("resource_link_id", ""),
            decoded.get("quiz_id", ""),
            decoded.get("video_id", ""),
            decoded.get("mode", "video"),
        )
    except (jwt.PyJWTError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(
            401, "Invalid or expired Studio session; relaunch from Canvas"
        ) from exc


async def require_identity(request: Request) -> Identity:
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not value or len(value) > 4096:
        raise HTTPException(401, "Studio session required")
    identity = decode_session(value)
    # A saved configuration change/deletion immediately revokes the old launch
    # instead of leaving obsolete deployments valid until the token expires.
    from core.lti.integrations import resolve_platform

    _, conf = await resolve_platform(identity.issuer, identity.client_id)
    if identity.deployment_id not in conf.deployments:
        raise HTTPException(401, "Canvas deployment is no longer configured")
    return identity


def require_instructor(identity: Identity) -> None:
    if not identity.instructor:
        raise HTTPException(403, "Course instructor role required")
