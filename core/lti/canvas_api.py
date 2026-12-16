"""Owner-scoped Canvas REST authorization, separate from LTI Advantage tokens."""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import httpx
from fastapi import HTTPException

from core.database.client import get_connection
from core.database.secrets import decrypt_secret, encrypt_secret

SCOPES = (
    "url:GET|/api/v1/courses/:course_id/external_tools",
    "url:GET|/api/v1/courses/:course_id/lti_resource_links",
)
MARKER = "mentorix_binding"


async def ensure_canvas_sync_schema() -> None:
    db = await get_connection()
    try:
        await db.executescript("""
        CREATE TABLE IF NOT EXISTS canvas_api_connections (
            integration_id INTEGER PRIMARY KEY REFERENCES lti_integrations(id) ON DELETE CASCADE,
            origin TEXT NOT NULL, oauth_client_id TEXT NOT NULL,
            encrypted_client_secret BLOB NOT NULL, revision TEXT NOT NULL,
            redirect_uri TEXT NOT NULL DEFAULT '',
            encrypted_access_token BLOB, encrypted_refresh_token BLOB,
            expires_at INTEGER NOT NULL DEFAULT 0, canvas_user_name TEXT NOT NULL DEFAULT '',
            last_sync_at INTEGER, last_error TEXT NOT NULL DEFAULT '',
            next_sync_at INTEGER NOT NULL DEFAULT 0,
            lease_token TEXT NOT NULL DEFAULT '', lease_until INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS canvas_api_oauth_states (
            state_hash TEXT PRIMARY KEY,
            integration_id INTEGER NOT NULL REFERENCES canvas_api_connections(integration_id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            revision TEXT NOT NULL, session_hash TEXT NOT NULL,
            redirect_uri TEXT NOT NULL, expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS canvas_content_selections (
            marker_hash TEXT PRIMARY KEY,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('video','quiz')),
            content_id TEXT NOT NULL, created_at INTEGER NOT NULL,
            confirmed_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_canvas_selection_course ON canvas_content_selections(course_pk);
        CREATE TABLE IF NOT EXISTS canvas_course_maps (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            origin TEXT NOT NULL, canvas_course_id TEXT NOT NULL,
            PRIMARY KEY(course_pk,origin)
        );
        CREATE TABLE IF NOT EXISTS canvas_resource_metadata (
            course_pk INTEGER NOT NULL, resource_link_id TEXT NOT NULL,
            origin TEXT NOT NULL, canvas_course_id TEXT NOT NULL,
            canvas_resource_id TEXT NOT NULL, canvas_module_item_id TEXT,
            canvas_assignment_id TEXT,
            PRIMARY KEY(course_pk,resource_link_id),
            FOREIGN KEY(course_pk,resource_link_id)
                REFERENCES studio_resource_links(course_pk,resource_link_id) ON DELETE CASCADE
        );
        """)
        await db.commit()
    finally:
        await db.close()


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def numeric_id(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value)
    return (
        str(int(text))
        if text.isascii() and text.isdecimal() and 0 < len(text) <= 30 and int(text) > 0
        else None
    )


def launch_marker(target: str, launch_url: str) -> str | None:
    """The marker correlates a selection; it never authorizes an LTI launch."""
    if not isinstance(target, str) or len(target) > 2048:
        return None
    parsed, base = urlsplit(target), urlsplit(launch_url)
    if (parsed.scheme, parsed.netloc, parsed.path) != (
        base.scheme,
        base.netloc,
        base.path,
    ) or parsed.fragment:
        return None
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    if len(pairs) != 1 or pairs[0][0] != MARKER:
        return None
    marker = pairs[0][1]
    if len(marker) != 43 or any(
        c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
        for c in marker
    ):
        return None
    return marker


async def record_verified_course_map(course_pk: int, claims: dict, conf) -> None:
    """Read numeric course identity from signed services/custom values only.

    A context.id is opaque. Line-item IDs are never interpreted as assignment IDs.
    Unavailable Canvas variable substitutions remain literal and are ignored.
    """
    candidates = set()
    deep_linking = claims.get(
        "https://purl.imsglobal.org/spec/lti-dl/claim/deep_linking_settings"
    )
    return_url = (
        deep_linking.get("deep_link_return_url")
        if isinstance(deep_linking, dict)
        else None
    )
    if claims.get(
        "https://purl.imsglobal.org/spec/lti/claim/message_type"
    ) == "LtiDeepLinkingRequest" and isinstance(return_url, str):
        parsed = urlsplit(return_url)
        origin = parsed.scheme + "://" + parsed.netloc
        match = re.fullmatch(r"/courses/([0-9]+)/deep_linking_response/?", parsed.path)
        if (
            match
            and origin in {value.rstrip("/") for value in conf.frame_ancestors}
            and not parsed.username
            and not parsed.password
            and not parsed.fragment
        ):
            course_id = numeric_id(match.group(1))
            if course_id:
                candidates.add((origin, course_id))
    for claim, key, suffix in (
        (
            "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint",
            "lineitems",
            "line_items",
        ),
        (
            "https://purl.imsglobal.org/spec/lti-nrps/claim/namesroleservice",
            "context_memberships_url",
            "names_and_roles",
        ),
    ):
        service = claims.get(claim)
        url = service.get(key) if isinstance(service, dict) else None
        if not isinstance(url, str):
            continue
        parsed = urlsplit(url)
        origin = parsed.scheme + "://" + parsed.netloc
        match = re.fullmatch(
            r"/api/lti/courses/([0-9]+)/" + suffix + r"/?", parsed.path
        )
        if (
            match
            and origin in {value.rstrip("/") for value in conf.frame_ancestors}
            and not parsed.username
            and not parsed.password
            and not parsed.fragment
        ):
            course_id = numeric_id(match.group(1))
            if course_id:
                candidates.add((origin, course_id))
    custom = claims.get("https://purl.imsglobal.org/spec/lti/claim/custom")
    course_id = (
        numeric_id(custom.get("canvas_course_id")) if isinstance(custom, dict) else None
    )
    if course_id and len(conf.frame_ancestors) == 1:
        candidates.add((conf.frame_ancestors[0].rstrip("/"), course_id))
    if len(candidates) != 1:
        return
    origin, course_id = candidates.pop()
    db = await get_connection()
    try:
        # Conflicting claims never replace a previously established mapping.
        await db.execute(
            "INSERT OR IGNORE INTO canvas_course_maps(course_pk,origin,canvas_course_id) VALUES(?,?,?)",
            (course_pk, origin, course_id),
        )
        await db.commit()
    finally:
        await db.close()


async def public_connections(user_id: int) -> dict[int, dict]:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT a.integration_id,a.origin,a.oauth_client_id,
                a.canvas_user_name,a.last_sync_at,a.last_error,
                a.encrypted_access_token IS NOT NULL AS connected
                FROM canvas_api_connections a JOIN lti_integrations i ON i.id=a.integration_id
                WHERE i.user_id=?""",
            (user_id,),
        ) as cursor:
            return {r["integration_id"]: dict(r) for r in await cursor.fetchall()}
    finally:
        await db.close()


async def owned_connection(user_id: int, integration_id: int) -> dict:
    from core.lti.integrations import get_by_id_for_user

    integration = await get_by_id_for_user(user_id, integration_id)
    if not integration:
        raise HTTPException(404, "Canvas connection not found")
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT * FROM canvas_api_connections WHERE integration_id=?",
            (integration_id,),
        ) as cursor:
            row = await cursor.fetchone()
    finally:
        await db.close()
    if not row or row["origin"] not in {
        value.rstrip("/") for value in integration["allowed_frame_ancestors"].split()
    }:
        raise HTTPException(422, "Canvas API configuration required")
    return {**dict(row), "integration": integration}


async def configure(
    user_id: int, integration_id: int, origin: str, client_id: str, client_secret: str
) -> None:
    from core.lti.integrations import _secure_url, get_by_id_for_user

    integration = await get_by_id_for_user(user_id, integration_id)
    if not integration:
        raise HTTPException(404, "Canvas connection not found")
    origin = _secure_url(origin, name="Canvas API").rstrip("/")
    if origin not in {
        v.rstrip("/") for v in integration["allowed_frame_ancestors"].split()
    }:
        raise ValueError("lti.sync_error_origin")
    client_id = numeric_id(client_id.strip())
    if (
        not client_id
        or len(client_secret) > 4096
        or any(ord(c) < 32 for c in client_secret)
    ):
        raise ValueError("lti.sync_error_config")
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT * FROM canvas_api_connections WHERE integration_id=?",
            (integration_id,),
        ) as cursor:
            old = await cursor.fetchone()
        if not client_secret:
            if old and old["origin"] == origin and old["oauth_client_id"] == client_id:
                return  # Keeping a saved secret must also keep the authorized tokens.
            raise ValueError("lti.sync_error_config")
        encrypted = encrypt_secret(client_secret)
        await db.execute(
            """INSERT INTO canvas_api_connections
                (integration_id,origin,oauth_client_id,encrypted_client_secret,revision)
                VALUES(?,?,?,?,?) ON CONFLICT(integration_id) DO UPDATE SET
                origin=excluded.origin,oauth_client_id=excluded.oauth_client_id,
                encrypted_client_secret=excluded.encrypted_client_secret,revision=excluded.revision,
                encrypted_access_token=NULL,encrypted_refresh_token=NULL,expires_at=0,
                canvas_user_name='',last_sync_at=NULL,last_error='',next_sync_at=0,lease_token='',lease_until=0""",
            (integration_id, origin, client_id, encrypted, secrets.token_urlsafe(24)),
        )
        await db.execute(
            "DELETE FROM canvas_api_oauth_states WHERE integration_id=?",
            (integration_id,),
        )
        await db.commit()
    finally:
        await db.close()


async def begin_authorization(
    user_id: int, integration_id: int, session_nonce: str, redirect_uri: str
) -> str:
    row = await owned_connection(user_id, integration_id)
    state = secrets.token_urlsafe(32)
    db = await get_connection()
    try:
        await db.execute(
            "DELETE FROM canvas_api_oauth_states WHERE expires_at<?",
            (int(time.time()),),
        )
        await db.execute(
            """INSERT INTO canvas_api_oauth_states
                (state_hash,integration_id,user_id,revision,session_hash,redirect_uri,expires_at)
                VALUES(?,?,?,?,?,?,?)""",
            (
                digest(state),
                integration_id,
                user_id,
                row["revision"],
                digest(session_nonce),
                redirect_uri,
                int(time.time()) + 600,
            ),
        )
        await db.commit()
    finally:
        await db.close()
    return (
        row["origin"]
        + "/login/oauth2/auth?"
        + urlencode(
            dict(
                client_id=row["oauth_client_id"],
                response_type="code",
                redirect_uri=redirect_uri,
                state=state,
                scope=" ".join(SCOPES),
                purpose="Mentorix Studio automatic content sync",
            )
        )
    )


async def consume_authorization(user_id: int, state: str, session_nonce: str) -> dict:
    if not state or len(state) > 128 or not session_nonce:
        raise HTTPException(400, "Invalid Canvas OAuth state")
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            """SELECT * FROM canvas_api_oauth_states
                WHERE state_hash=? AND user_id=? AND session_hash=?""",
            (digest(state), user_id, digest(session_nonce)),
        ) as cursor:
            state_row = await cursor.fetchone()
        if not state_row or state_row["expires_at"] < int(time.time()):
            raise HTTPException(400, "Invalid, expired or replayed Canvas OAuth state")
        await db.execute(
            "DELETE FROM canvas_api_oauth_states WHERE state_hash=?", (digest(state),)
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()
    row = await owned_connection(user_id, state_row["integration_id"])
    if row["revision"] != state_row["revision"]:
        raise HTTPException(400, "Canvas API configuration changed")
    row["redirect_uri"] = state_row["redirect_uri"]
    return row


class CanvasAPIError(Exception):
    """Only a translation key may reach the UI/log; never include tokens or URLs."""


def api_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False)


async def token_request(client: httpx.AsyncClient, row: dict, **grant) -> dict:
    response = await client.post(
        row["origin"] + "/login/oauth2/token",
        data={
            "client_id": row["oauth_client_id"],
            "client_secret": decrypt_secret(row["encrypted_client_secret"]),
            **grant,
        },
    )
    if response.status_code != 200:
        raise CanvasAPIError("lti.sync_error_auth")
    try:
        data = response.json()
        token, expiry = data["access_token"], data["expires_in"]
        if (
            not isinstance(token, str)
            or not token
            or len(token) > 16384
            or not isinstance(expiry, int)
            or isinstance(expiry, bool)
            or not 60 <= expiry <= 86400
        ):
            raise ValueError
        if str(data.get("token_type", "")).lower() != "bearer":
            raise ValueError
        return data
    except (KeyError, TypeError, ValueError) as exc:
        raise CanvasAPIError("lti.sync_error_response") from exc


async def finish_authorization(row: dict, code: str) -> None:
    if not code or len(code) > 4096:
        raise CanvasAPIError("lti.sync_error_auth")
    async with api_client() as client:
        data = await token_request(
            client,
            row,
            grant_type="authorization_code",
            code=code,
            redirect_uri=row["redirect_uri"],
        )
    refresh = data.get("refresh_token")
    if not isinstance(refresh, str) or not refresh or len(refresh) > 16384:
        raise CanvasAPIError("lti.sync_error_auth")
    user = data.get("user")
    name = user.get("name", "") if isinstance(user, dict) else ""
    db = await get_connection()
    try:
        result = await db.execute(
            """UPDATE canvas_api_connections SET
                encrypted_access_token=?,encrypted_refresh_token=?,expires_at=?,canvas_user_name=?,
                last_error='',next_sync_at=0,lease_token='',lease_until=0,revision=?,redirect_uri=?
                WHERE integration_id=? AND revision=?""",
            (
                encrypt_secret(data["access_token"]),
                encrypt_secret(refresh),
                int(time.time()) + data["expires_in"],
                name[:200] if isinstance(name, str) else "",
                secrets.token_urlsafe(24),
                row["redirect_uri"],
                row["integration_id"],
                row["revision"],
            ),
        )
        if result.rowcount != 1:
            raise CanvasAPIError("lti.sync_error_config")
        await db.commit()
    finally:
        await db.close()


async def get_access_token(client: httpx.AsyncClient, row: dict) -> str:
    if row["expires_at"] > int(time.time()) + 60:
        return decrypt_secret(row["encrypted_access_token"])
    data = await token_request(
        client,
        row,
        grant_type="refresh_token",
        refresh_token=decrypt_secret(row["encrypted_refresh_token"]),
        redirect_uri=row["redirect_uri"],
    )
    db = await get_connection()
    try:
        result = await db.execute(
            """UPDATE canvas_api_connections SET encrypted_access_token=?,expires_at=?
                WHERE integration_id=? AND revision=? AND lease_token=? AND lease_until>?""",
            (
                encrypt_secret(data["access_token"]),
                int(time.time()) + data["expires_in"],
                row["integration_id"],
                row["revision"],
                row["lease_token"],
                int(time.time()),
            ),
        )
        if result.rowcount != 1:
            raise CanvasAPIError("lti.sync_error_config")
        await db.commit()
    finally:
        await db.close()
    return data["access_token"]


async def list_pages(
    client: httpx.AsyncClient, origin: str, path: str, token: str, **params
) -> list[dict]:
    """Follow Canvas pagination without forwarding credentials to another origin/path."""
    url = origin + path + "?" + urlencode({"per_page": 100, **params})
    expected = urlsplit(origin)
    seen, items = set(), []
    while url:
        parsed = urlsplit(url)
        if (
            (parsed.scheme, parsed.netloc) != (expected.scheme, expected.netloc)
            or parsed.path != path
            or parsed.username
            or parsed.password
            or parsed.fragment
            or url in seen
            or len(seen) >= 100
        ):
            raise CanvasAPIError("lti.sync_error_response")
        seen.add(url)
        response = await client.get(
            url,
            headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
        )
        if response.status_code != 200:
            key = (
                "auth"
                if response.status_code == 401
                else "permissions"
                if response.status_code == 403
                else "unsupported"
                if response.status_code == 404
                else "network"
            )
            raise CanvasAPIError("lti.sync_error_" + key)
        try:
            data = response.json()
            if not isinstance(data, list) or not all(
                isinstance(item, dict) for item in data
            ):
                raise ValueError
        except ValueError as exc:
            raise CanvasAPIError("lti.sync_error_response") from exc
        items.extend(data)
        next_url = response.links.get("next", {}).get("url")
        url = urljoin(url, next_url) if next_url else ""
    return items
