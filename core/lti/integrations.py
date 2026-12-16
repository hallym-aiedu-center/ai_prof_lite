"""Multi-Canvas LTI 1.3 registrations owned by locally authenticated users.

Identity resolution ALWAYS uses signed OIDC state plus (issuer, client_id); a
user-editable display label or deployment ID alone must never authorize access.
"""

from __future__ import annotations

import ipaddress
import sqlite3
from urllib.parse import urlsplit

from fastapi import HTTPException

from core.database.client import get_connection
from core.lti.settings import LTISettings, token_secret


_NEW_TABLE = """
    CREATE TABLE IF NOT EXISTS lti_integrations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        display_name TEXT NOT NULL DEFAULT '',
        issuer TEXT NOT NULL,
        client_id TEXT NOT NULL,
        deployment_ids TEXT NOT NULL,
        auth_url TEXT NOT NULL,
        jwks_url TEXT NOT NULL,
        launch_url TEXT NOT NULL,
        allowed_frame_ancestors TEXT NOT NULL,
        ags_token_url TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(issuer, client_id)
    )
"""


async def ensure_integration_schema() -> None:
    """Migrate the old UNIQUE(user_id) schema without losing rows or IDs.

    Preserving IDs is important: an OIDC login state may reference an integration.
    On SQLite we must rebuild the table to remove its implicit UNIQUE index.
    """
    db = await get_connection()
    try:
        await db.execute(_NEW_TABLE)
        async with db.execute("PRAGMA table_info(lti_integrations)") as cursor:
            fields = {row["name"] for row in await cursor.fetchall()}
        if "ags_token_url" not in fields:
            await db.execute(
                "ALTER TABLE lti_integrations ADD COLUMN ags_token_url TEXT NOT NULL DEFAULT ''"
            )
        if "display_name" not in fields:
            await db.execute(
                "ALTER TABLE lti_integrations ADD COLUMN display_name TEXT NOT NULL DEFAULT ''"
            )

        # Identify the *single-column* UNIQUE(user_id), not the ordinary index
        # on issuer/client_id.  Fresh installations need no migration.
        async with db.execute("PRAGMA index_list(lti_integrations)") as cursor:
            indexes = await cursor.fetchall()
        legacy_unique = False
        for idx in indexes:
            if not idx["unique"]:
                continue
            async with db.execute(f'PRAGMA index_info("{idx["name"]}")') as cursor:
                columns = [r["name"] for r in await cursor.fetchall()]
            if columns == ["user_id"]:
                legacy_unique = True
                break

        if legacy_unique:
            # No foreign key references point at lti_integrations in this
            # application, but temporarily disable FK checks for a safe rebuild.
            await db.commit()
            await db.execute("PRAGMA foreign_keys=OFF")
            try:
                await db.execute("BEGIN IMMEDIATE")
                await db.execute("DROP TABLE IF EXISTS lti_integrations_multi_v10")
                await db.execute(
                    _NEW_TABLE.replace(
                        "lti_integrations", "lti_integrations_multi_v10", 1
                    )
                )
                await db.execute("""
                    INSERT INTO lti_integrations_multi_v10
                    (id, user_id, display_name, issuer, client_id, deployment_ids,
                     auth_url, jwks_url, launch_url, allowed_frame_ancestors,
                     ags_token_url, updated_at)
                    SELECT id, user_id, display_name, issuer, client_id, deployment_ids,
                           auth_url, jwks_url, launch_url, allowed_frame_ancestors,
                           ags_token_url, updated_at
                    FROM lti_integrations
                """)
                await db.execute("DROP TABLE lti_integrations")
                await db.execute(
                    "ALTER TABLE lti_integrations_multi_v10 RENAME TO lti_integrations"
                )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
            finally:
                await db.execute("PRAGMA foreign_keys=ON")

        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_lti_integrations_owner ON lti_integrations(user_id, id)"
        )
        # The state table is created by ensure_studio_schema() before this runs.
        async with db.execute("PRAGMA table_info(lti_login_states)") as cursor:
            cols = {r["name"] for r in await cursor.fetchall()}
        if "integration_id" not in cols:
            await db.execute(
                "ALTER TABLE lti_login_states ADD COLUMN integration_id INTEGER"
            )
        await db.commit()
    finally:
        await db.close()


def _secure_url(value: str, *, name: str, endpoint: bool = False) -> str:
    value = value.strip()
    if not value or len(value) > 2048:
        raise ValueError(f"{name}: HTTPS URL을 입력하세요.")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or not parsed.netloc
    ):
        raise ValueError(f"{name}: 올바른 HTTPS URL만 허용합니다.")
    host = parsed.hostname.lower().strip(".")
    if host in {"localhost"} or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError(f"{name}: 내부 네트워크 주소는 허용하지 않습니다.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not ip.is_global:
            raise ValueError(f"{name}: 사설 네트워크 IP는 허용하지 않습니다.")
    if endpoint and (parsed.path != "/lti/launch" or parsed.query):
        raise ValueError("Launch URL은 /lti/launch로 끝나야 합니다(쿼리 없이).")
    return value


def validate_input(
    *,
    issuer: str,
    client_id: str,
    deployment_ids: str,
    auth_url: str,
    jwks_url: str,
    launch_url: str,
    allowed_frame_ancestors: str,
    ags_token_url: str = "",
    display_name: str = "",
) -> dict:
    display_name = display_name.strip()
    if len(display_name) > 100 or any(ord(ch) < 32 for ch in display_name):
        raise ValueError("연동 이름은 100자 이내로 입력하세요.")
    issuer = _secure_url(issuer, name="Issuer").rstrip("/")
    client_id = client_id.strip()
    if not client_id or len(client_id) > 255 or any(c.isspace() for c in client_id):
        raise ValueError("Client ID를 올바르게 입력하세요.")
    deployments = tuple(
        dict.fromkeys(
            x.strip() for x in deployment_ids.replace("\n", ",").split(",") if x.strip()
        )
    )
    if (
        not deployments
        or len(deployments) > 50
        or any(len(x) > 255 or any(c.isspace() for c in x) for x in deployments)
    ):
        raise ValueError("Deployment ID를 쉼표로 구분해 입력하세요(최대 50개).")
    auth_url = _secure_url(auth_url, name="OIDC 인증 URL")
    jwks_url = _secure_url(jwks_url, name="JWKS URL")
    launch_url = _secure_url(launch_url, name="Launch URL", endpoint=True)
    ancestors = allowed_frame_ancestors.strip().split()
    if not ancestors or len(ancestors) > 20:
        raise ValueError("Canvas iframe 허용 도메인을 입력하세요.")
    for item in ancestors:
        parsed = urlsplit(_secure_url(item, name="Canvas 도메인"))
        if parsed.path not in ("", "/") or parsed.query or "*" in item:
            raise ValueError(
                "Canvas 도메인은 경로 없는 정확한 HTTPS origin이어야 합니다."
            )
    ags_token_url = (
        _secure_url(ags_token_url, name="AGS Token URL")
        if ags_token_url.strip()
        else ""
    )
    return dict(
        display_name=display_name,
        issuer=issuer,
        client_id=client_id,
        deployment_ids=",".join(deployments),
        auth_url=auth_url,
        jwks_url=jwks_url,
        launch_url=launch_url,
        allowed_frame_ancestors=" ".join(ancestors),
        ags_token_url=ags_token_url,
    )


async def list_for_user(user_id: int) -> list[dict]:
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT * FROM lti_integrations WHERE user_id=? ORDER BY id", (user_id,)
        ) as cur:
            return [dict(row) for row in await cur.fetchall()]
    finally:
        await db.close()


async def get_by_id_for_user(user_id: int, integration_id: int) -> dict | None:
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT * FROM lti_integrations WHERE id=? AND user_id=?",
            (integration_id, user_id),
        ) as cur:
            row = await cur.fetchone()
        return dict(row) if row else None
    finally:
        await db.close()


async def create_for_user(user_id: int, data: dict) -> int:
    db = await get_connection()
    try:
        cur = await db.execute(
            """
            INSERT INTO lti_integrations
            (user_id, display_name, issuer, client_id, deployment_ids, auth_url,
             jwks_url, launch_url, allowed_frame_ancestors, ags_token_url)
            VALUES (:user_id, :display_name, :issuer, :client_id, :deployment_ids,
                    :auth_url, :jwks_url, :launch_url, :allowed_frame_ancestors, :ags_token_url)
        """,
            {**data, "user_id": user_id},
        )
        await db.commit()
        return int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ValueError(
            "이 Canvas Issuer / Client ID는 이미 등록되어 있습니다."
        ) from exc
    finally:
        await db.close()


async def update_for_user(user_id: int, integration_id: int, data: dict) -> bool:
    db = await get_connection()
    try:
        cur = await db.execute(
            """
            UPDATE lti_integrations SET
                display_name=:display_name, issuer=:issuer, client_id=:client_id,
                deployment_ids=:deployment_ids, auth_url=:auth_url,
                jwks_url=:jwks_url, launch_url=:launch_url,
                allowed_frame_ancestors=:allowed_frame_ancestors,
                ags_token_url=:ags_token_url, updated_at=CURRENT_TIMESTAMP
            WHERE id=:integration_id AND user_id=:user_id
        """,
            {**data, "integration_id": integration_id, "user_id": user_id},
        )
        await db.commit()
        return cur.rowcount > 0
    except sqlite3.IntegrityError as exc:
        raise ValueError(
            "이 Canvas Issuer / Client ID는 이미 등록되어 있습니다."
        ) from exc
    finally:
        await db.close()


async def delete_for_user(user_id: int, integration_id: int) -> bool:
    db = await get_connection()
    try:
        cur = await db.execute(
            "DELETE FROM lti_integrations WHERE id=? AND user_id=?",
            (integration_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0
    finally:
        await db.close()


# Legacy entry points used by the existing v9 tests and integrations.
async def get_for_user(user_id: int) -> dict | None:
    rows = await list_for_user(user_id)
    return rows[0] if rows else None


async def save_for_user(user_id: int, data: dict) -> None:
    first = await get_for_user(user_id)
    if first:
        await update_for_user(user_id, int(first["id"]), data)
    else:
        await create_for_user(user_id, data)


def to_settings(row: dict) -> LTISettings:
    return LTISettings(
        issuer=row["issuer"],
        client_id=row["client_id"],
        auth_url=row["auth_url"],
        jwks_url=row["jwks_url"],
        launch_url=row["launch_url"],
        deployments=frozenset(row["deployment_ids"].split(",")),
        frame_ancestors=tuple(row["allowed_frame_ancestors"].split()),
        token_secret=token_secret(),
        ags_token_url=row.get("ags_token_url") or "",
    )


async def resolve_platform(
    issuer: str, client_id: str | None
) -> tuple[int | None, LTISettings]:
    """Resolve only uniquely identified registered installations.

    Multiple keys on the same Canvas issuer require an explicit client_id.
    This must not silently choose an arbitrary registration.
    """
    db = await get_connection()
    try:
        if client_id:
            async with db.execute(
                "SELECT * FROM lti_integrations WHERE issuer=? AND client_id=?",
                (issuer, client_id),
            ) as cur:
                rows = await cur.fetchall()
        else:
            async with db.execute(
                "SELECT * FROM lti_integrations WHERE issuer=?", (issuer,)
            ) as cur:
                rows = await cur.fetchall()
    finally:
        await db.close()
    if len(rows) == 1:
        row = dict(rows[0])
        return int(row["id"]), to_settings(row)
    if len(rows) > 1:
        raise HTTPException(400, "Ambiguous Canvas client_id")
    from core.lti.settings import settings

    try:
        old = settings()
    except RuntimeError as exc:
        raise HTTPException(400, "Canvas LTI integration not configured") from exc
    if old.issuer != issuer or (client_id and old.client_id != client_id):
        raise HTTPException(400, "Canvas LTI integration not configured")
    return None, old


async def get_platform_by_id(integration_id: int) -> LTISettings:
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT * FROM lti_integrations WHERE id=?", (integration_id,)
        ) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(401, "Canvas integration no longer exists")
        return to_settings(dict(row))
    finally:
        await db.close()
