"""Canvas NRPS name synchronization, explicitly invoked by course instructor."""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit
import httpx
from fastapi import HTTPException
from core.database.client import get_connection
from modules.mentorix_studio.ags import _get_access_token, _trusted_https
from modules.mentorix_studio.learning import upsert_course_member

CLAIM = "https://purl.imsglobal.org/spec/lti-nrps/claim/namesroleservice"
SCOPE = "https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly"


async def record_nrps_claim(course_pk: int, claims: dict, conf) -> None:
    nrps = claims.get(CLAIM)
    if not isinstance(nrps, dict) or not isinstance(
        nrps.get("context_memberships_url"), str
    ):
        return
    canvas_origin = conf.frame_ancestors[0] if conf.frame_ancestors else ""
    host = urlsplit(canvas_origin).hostname
    if not host:
        return
    try:
        _trusted_https(nrps["context_memberships_url"], host)
    except HTTPException:
        return
    token_url = conf.ags_token_url
    if not token_url:
        return
    # Avoid storing arbitrary platform-supplied URL targets.
    try:
        _trusted_https(token_url, host)
    except HTTPException:
        return
    db = await get_connection()
    try:
        await db.execute(
            """INSERT INTO studio_course_nrps(course_pk,membership_url,token_url)
         VALUES(?,?,?) ON CONFLICT(course_pk) DO UPDATE SET
         membership_url=excluded.membership_url,token_url=excluded.token_url,
         updated_at=CURRENT_TIMESTAMP""",
            (course_pk, nrps["context_memberships_url"], token_url),
        )
        await db.commit()
    finally:
        await db.close()


async def synchronize_names(course_pk: int) -> dict:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT n.*,c.client_id FROM studio_course_nrps n
          JOIN studio_courses c ON c.id=n.course_pk WHERE n.course_pk=?""",
            (course_pk,),
        ) as cur:
            row = await cur.fetchone()
    finally:
        await db.close()
    if not row:
        raise HTTPException(
            409,
            "Canvas NRPS 명단 서비스를 사용할 수 없습니다. Developer Key에서 NRPS 권한을 활성화하세요.",
        )
    conf = dict(row)
    token = await _get_access_token(conf, [SCOPE])
    host = urlsplit(conf["membership_url"]).hostname
    next_url = conf["membership_url"]
    members = 0
    named = 0
    unnamed = 0
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
        for _ in range(15):
            if not next_url:
                break
            _trusted_https(next_url, host)
            response = await client.get(
                next_url,
                headers={
                    "Authorization": "Bearer " + token,
                    "Accept": "application/vnd.ims.lti-nrps.v2.membershipcontainer+json",
                },
            )
            response.raise_for_status()
            payload = response.json()
            for m in payload.get("members", []):
                if not isinstance(m, dict):
                    continue
                sub = m.get("user_id")
                roles = m.get("roles", [])
                if (
                    not isinstance(sub, str)
                    or not sub
                    or len(sub) > 255
                    or not isinstance(roles, list)
                ):
                    continue
                is_learner = any(
                    isinstance(role, str)
                    and (role.endswith("#Learner") or role.endswith("#Student"))
                    for role in roles
                )
                if not is_learner:
                    continue
                name = m.get("name")
                if not isinstance(name, str) or not name.strip():
                    name = " ".join(
                        str(m.get(k) or "").strip()
                        for k in ("family_name", "given_name")
                    ).strip()
                # Distinguish Canvas responding with a member ID from responding with a name.
                if name:
                    named += 1
                else:
                    unnamed += 1
                await upsert_course_member(
                    course_pk, sub, name if name else None, "learner"
                )
                members += 1
                if members >= 15000:
                    raise HTTPException(
                        413, "Canvas 명단이 허용된 최대 크기를 초과했습니다"
                    )
            # NRPS pagination is a standard HTTP Link relation, not browser-supplied.
            link = response.links.get("next", {})
            next_url = (
                urljoin(str(response.url), link["url"])
                if isinstance(link, dict) and link.get("url")
                else None
            )
    return {
        "synced_members": members,
        "named_members": named,
        "unnamed_members": unnamed,
        "message": f"Canvas 명단 {members}명 조회 / 이름 수신 {named}명 / 이름 미수신 {unnamed}명. 이름 미수신은 Canvas NRPS 원본 응답을 확인하세요.",
    }
