"""Discover Canvas-created links before a learner's first LTI launch.

Canvas does not send a Deep Linking creation callback. The worker reads actual
saved links via REST, correlates tool-generated selection URLs, and commits only
within the original verified course/client/deployment. No titles or context IDs
are guessed. Remote Canvas content is never modified by this worker.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from contextlib import suppress

from core.database.client import get_connection
from core.lti.canvas_api import (
    CanvasAPIError,
    api_client,
    digest,
    get_access_token,
    launch_marker,
    list_pages,
    numeric_id,
)

logger = logging.getLogger(__name__)
_task: asyncio.Task | None = None


async def record_selection(course_pk: int, kind: str, content_id: str) -> str:
    """The content was already validated by the one-time, signed launch picker."""
    marker = secrets.token_urlsafe(32)
    now = int(time.time())
    db = await get_connection()
    try:
        await db.execute(
            "INSERT INTO canvas_content_selections(marker_hash,course_pk,kind,content_id,created_at) VALUES(?,?,?,?,?)",
            (digest(marker), course_pk, kind, content_id, now),
        )
        await db.execute(
            """UPDATE canvas_api_connections SET next_sync_at=MIN(next_sync_at,?)
                WHERE integration_id IN (SELECT i.id FROM lti_integrations i
                JOIN studio_courses c ON c.issuer=i.issuer AND c.client_id=i.client_id WHERE c.id=?)""",
            (now + 2, course_pk),
        )
        await db.commit()
    finally:
        await db.close()
    return marker


async def _claim_due() -> dict | None:
    now = int(time.time())
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            """SELECT a.*,i.issuer,i.client_id,i.deployment_ids,i.launch_url,i.allowed_frame_ancestors
                FROM canvas_api_connections a JOIN lti_integrations i ON i.id=a.integration_id
                JOIN users u ON u.id=i.user_id
                WHERE u.status='active' AND a.encrypted_access_token IS NOT NULL
                AND a.next_sync_at<=? AND a.lease_until<=? ORDER BY a.next_sync_at LIMIT 1""",
            (now, now),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.commit()
            return None
        row = dict(row)
        row["lease_token"] = secrets.token_urlsafe(24)
        await db.execute(
            "UPDATE canvas_api_connections SET lease_token=?,lease_until=? WHERE integration_id=?",
            (row["lease_token"], now + 120, row["integration_id"]),
        )
        await db.commit()
        return row
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


async def _selection_context(row: dict) -> tuple[dict, dict]:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT s.*,c.deployment_id,c.context_id,m.canvas_course_id
                FROM canvas_content_selections s JOIN studio_courses c ON c.id=s.course_pk
                LEFT JOIN canvas_course_maps m ON m.course_pk=c.id AND m.origin=?
                WHERE c.issuer=? AND c.client_id=? AND (m.canvas_course_id IS NOT NULL OR s.created_at>?)""",
            (row["origin"], row["issuer"], row["client_id"], int(time.time()) - 86400),
        ) as cursor:
            selections = {
                r["marker_hash"]: dict(r)
                for r in await cursor.fetchall()
                if r["deployment_id"] in row["deployment_ids"].split(",")
            }
        async with db.execute(
            """SELECT c.*,m.canvas_course_id FROM studio_courses c
                JOIN canvas_course_maps m ON m.course_pk=c.id AND m.origin=?
                WHERE c.issuer=? AND c.client_id=?""",
            (row["origin"], row["issuer"], row["client_id"]),
        ) as cursor:
            courses = {
                r["id"]: dict(r)
                for r in await cursor.fetchall()
                if r["deployment_id"] in row["deployment_ids"].split(",")
            }
        return selections, courses
    finally:
        await db.close()


async def synchronize(row: dict) -> None:
    if row["origin"] not in {
        value.rstrip("/") for value in row["allowed_frame_ancestors"].split()
    }:
        raise CanvasAPIError("lti.sync_error_origin")
    selections, courses = await _selection_context(row)
    unknown = any(not s["canvas_course_id"] for s in selections.values())
    selections = {
        key: selection
        for key, selection in selections.items()
        if selection["canvas_course_id"]
    }
    course_ids = {c["canvas_course_id"] for c in courses.values()}
    async with api_client() as client:
        token = await get_access_token(client, row)
        # The signed Canvas picker return URL establishes the original course.
        # A lone copied URL in a different course must not establish that identity.
        discoveries = []
        errors = ["lti.sync_error_course"] if unknown else []
        for canvas_course in sorted(course_ids):
            prefix = f"/api/v1/courses/{canvas_course}"
            try:
                tools = await list_pages(
                    client,
                    row["origin"],
                    prefix + "/external_tools",
                    token,
                    include_parents="true",
                )
                tools = {
                    numeric_id(t.get("id")): t
                    for t in tools
                    if str(t.get("developer_key_id", "")) == row["client_id"]
                    and t.get("deployment_id") in row["deployment_ids"].split(",")
                }
                if not tools:
                    continue
                resources = await list_pages(
                    client, row["origin"], prefix + "/lti_resource_links", token
                )
            except CanvasAPIError as exc:
                # Some enrolled courses are read-only; still sync courses we can manage.
                errors.append(str(exc))
                continue
            for resource in resources:
                tool = tools.get(numeric_id(resource.get("context_external_tool_id")))
                if not tool or resource.get("workflow_state") != "active":
                    continue
                marker = launch_marker(resource.get("url"), row["launch_url"])
                selection = selections.get(digest(marker)) if marker else None
                if selection:
                    if selection["deployment_id"] != tool["deployment_id"]:
                        continue
                    if (
                        selection["canvas_course_id"]
                        and selection["canvas_course_id"] != canvas_course
                    ):
                        continue  # A copied URL must never import into the old course.
                    discoveries.append((canvas_course, resource, selection))
                else:
                    # Previously observed links also gain their REST identifiers.
                    # Without a selection we don't infer a new content binding.
                    for course in courses.values():
                        if (
                            course["canvas_course_id"] == canvas_course
                            and course["deployment_id"] == tool["deployment_id"]
                        ):
                            discoveries.append(
                                (canvas_course, resource, {"course_pk": course["id"]})
                            )
    # Reject ambiguous copies before writing anything to a previously unknown course.
    candidates: dict[int, set[str]] = {}
    for canvas_course, _, selection in discoveries:
        candidates.setdefault(selection["course_pk"], set()).add(canvas_course)
    for canvas_course, resource, selection in discoveries:
        if len(candidates[selection["course_pk"]]) != 1:
            errors.append("lti.sync_error_ambiguous")
            continue
        await _import_resource(row, canvas_course, resource, selection)
    if errors:
        raise CanvasAPIError(errors[0])


async def _import_resource(
    row: dict, canvas_course: str, resource: dict, selection: dict
) -> None:
    resource_id = resource.get("resource_link_uuid")
    canvas_resource = numeric_id(resource.get("id"))
    if (
        not isinstance(resource_id, str)
        or not resource_id
        or len(resource_id) > 255
        or not canvas_resource
    ):
        raise CanvasAPIError("lti.sync_error_response")
    if (
        resource.get("context_type") == "Course"
        and numeric_id(resource.get("context_id")) != canvas_course
    ):
        raise CanvasAPIError("lti.sync_error_response")
    if resource.get("context_type") not in ("Course", "Assignment"):
        return
    course_pk = selection["course_pk"]
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        # Recheck authorization inside the same transaction as bindings. A stale
        # HTTP request cannot commit after disconnect, config edit or revocation.
        async with db.execute(
            """SELECT c.deployment_id,i.deployment_ids,a.origin,a.revision,a.lease_token,a.lease_until,
                i.allowed_frame_ancestors,i.launch_url
                FROM studio_courses c JOIN lti_integrations i ON i.issuer=c.issuer AND i.client_id=c.client_id
                JOIN canvas_api_connections a ON a.integration_id=i.id JOIN users u ON u.id=i.user_id
                WHERE c.id=? AND i.id=? AND u.status='active' AND a.encrypted_access_token IS NOT NULL""",
            (course_pk, row["integration_id"]),
        ) as cursor:
            authorization = await cursor.fetchone()
        if (
            not authorization
            or authorization["revision"] != row["revision"]
            or authorization["lease_token"] != row["lease_token"]
            or authorization["lease_until"] <= int(time.time())
            or authorization["origin"] != row["origin"]
            or authorization["deployment_id"]
            not in authorization["deployment_ids"].split(",")
        ):
            raise CanvasAPIError("lti.sync_error_config")
        if (
            row["origin"]
            not in {
                value.rstrip("/")
                for value in authorization["allowed_frame_ancestors"].split()
            }
            or row["launch_url"] != authorization["launch_url"]
        ):
            raise CanvasAPIError("lti.sync_error_config")
        async with db.execute(
            "SELECT canvas_course_id FROM canvas_course_maps WHERE course_pk=? AND origin=?",
            (course_pk, row["origin"]),
        ) as cursor:
            mapping = await cursor.fetchone()
        if mapping and mapping["canvas_course_id"] != canvas_course:
            raise CanvasAPIError("lti.sync_error_ambiguous")
        async with db.execute(
            "SELECT kind FROM studio_resource_links WHERE course_pk=? AND resource_link_id=?",
            (course_pk, resource_id),
        ) as cursor:
            existing = await cursor.fetchone()
        if not existing:
            # Preserve bindings from before the observed-resource registry existed.
            async with db.execute(
                """SELECT 'quiz' AS kind WHERE EXISTS (
                    SELECT 1 FROM studio_quiz_links WHERE course_pk=? AND resource_link_id=?)
                    UNION SELECT 'video' AS kind WHERE EXISTS (
                    SELECT 1 FROM studio_video_module_items WHERE course_pk=? AND resource_link_id=?)
                    OR EXISTS (SELECT 1 FROM studio_video_links WHERE course_pk=? AND resource_link_id=?)""",
                (
                    course_pk,
                    resource_id,
                    course_pk,
                    resource_id,
                    course_pk,
                    resource_id,
                ),
            ) as cursor:
                legacy = await cursor.fetchall()
            if len(legacy) > 1:
                raise CanvasAPIError("lti.sync_error_ambiguous")
            existing = legacy[0] if legacy else None
        if "kind" not in selection and not existing:
            await db.commit()
            return  # A generic URL carries no verified content selection.
        kind = selection.get("kind") or existing["kind"]
        if existing and existing["kind"] != kind:
            raise CanvasAPIError("lti.sync_error_ambiguous")
        content_id = selection.get("content_id")
        if content_id:
            table = "studio_quizzes" if kind == "quiz" else "studio_videos"
            async with db.execute(
                f"SELECT 1 FROM {table} WHERE id=? AND course_pk=?",
                (content_id, course_pk),
            ) as cursor:
                if not await cursor.fetchone():
                    raise CanvasAPIError("lti.sync_error_content")
            if kind == "video" and not existing:
                async with db.execute(
                    "SELECT 1 FROM studio_video_module_items WHERE course_pk=? AND resource_link_id=?",
                    (course_pk, resource_id),
                ) as cursor:
                    bound = await cursor.fetchone()
                if not bound:
                    await db.execute(
                        "INSERT INTO studio_video_module_items(course_pk,resource_link_id,video_id,position) VALUES(?,?,?,0)",
                        (course_pk, resource_id, content_id),
                    )
            elif kind == "quiz":
                async with db.execute(
                    "SELECT quiz_id FROM studio_quiz_links WHERE course_pk=? AND resource_link_id=?",
                    (course_pk, resource_id),
                ) as cursor:
                    bound = await cursor.fetchone()
                if bound and bound["quiz_id"] != content_id:
                    raise CanvasAPIError("lti.sync_error_ambiguous")
                await db.execute(
                    "INSERT OR IGNORE INTO studio_quiz_links(course_pk,resource_link_id,quiz_id) VALUES(?,?,?)",
                    (course_pk, resource_id, content_id),
                )
        title = resource.get("title")
        title = title.strip()[:200] if isinstance(title, str) else ""
        if kind == "quiz" and title:
            await db.execute(
                """INSERT INTO studio_quiz_link_titles(course_pk,resource_link_id,title) VALUES(?,?,?)
                    ON CONFLICT(course_pk,resource_link_id) DO UPDATE SET title=excluded.title""",
                (course_pk, resource_id, title),
            )
        await db.execute(
            """INSERT INTO studio_resource_links(course_pk,resource_link_id,kind,title)
                VALUES(?,?,?,?) ON CONFLICT(course_pk,resource_link_id) DO UPDATE SET
                title=CASE WHEN excluded.title<>'' THEN excluded.title ELSE studio_resource_links.title END,
                last_seen_at=CURRENT_TIMESTAMP""",
            (course_pk, resource_id, kind, title),
        )
        await db.execute(
            "INSERT OR IGNORE INTO canvas_course_maps(course_pk,origin,canvas_course_id) VALUES(?,?,?)",
            (course_pk, row["origin"], canvas_course),
        )
        module_item = (
            numeric_id(resource.get("associated_content_id"))
            if resource.get("associated_content_type") == "ModuleItem"
            else None
        )
        assignment = (
            numeric_id(resource.get("context_id"))
            if resource.get("context_type") == "Assignment"
            else None
        )
        await db.execute(
            """INSERT INTO canvas_resource_metadata
                (course_pk,resource_link_id,origin,canvas_course_id,canvas_resource_id,canvas_module_item_id,canvas_assignment_id)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(course_pk,resource_link_id) DO UPDATE SET
                origin=excluded.origin,canvas_course_id=excluded.canvas_course_id,
                canvas_resource_id=excluded.canvas_resource_id,canvas_module_item_id=excluded.canvas_module_item_id,
                canvas_assignment_id=excluded.canvas_assignment_id""",
            (
                course_pk,
                resource_id,
                row["origin"],
                canvas_course,
                canvas_resource,
                module_item,
                assignment,
            ),
        )
        if selection.get("marker_hash"):
            await db.execute(
                "UPDATE canvas_content_selections SET confirmed_at=COALESCE(confirmed_at,?) WHERE marker_hash=?",
                (int(time.time()), selection["marker_hash"]),
            )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


async def run_once() -> bool:
    row = await _claim_due()
    if not row:
        return False
    error = ""
    succeeded = False
    try:
        await asyncio.wait_for(synchronize(row), timeout=90)
        succeeded = True
    except CanvasAPIError as exc:
        error = str(exc)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # Exception messages from HTTP clients can contain secret query values.
        logger.warning(
            "Canvas sync failed integration=%s type=%s",
            row["integration_id"],
            type(exc).__name__,
        )
        error = "lti.sync_error_network"
    finally:
        db = await get_connection()
        try:
            now = int(time.time())
            async with db.execute(
                """SELECT 1 FROM canvas_content_selections s JOIN studio_courses c ON c.id=s.course_pk
                    WHERE c.issuer=? AND c.client_id=? AND s.confirmed_at IS NULL AND s.created_at>? LIMIT 1""",
                (row["issuer"], row["client_id"], now - 600),
            ) as cursor:
                pending = await cursor.fetchone()
            interval = 120 if error else 2 if pending else 30
            await db.execute(
                """UPDATE canvas_api_connections SET last_error=?,
                    last_sync_at=CASE WHEN ?=1 THEN ? ELSE last_sync_at END,
                    next_sync_at=?,lease_token='',lease_until=0
                    WHERE integration_id=? AND revision=? AND lease_token=?""",
                (
                    error,
                    int(succeeded),
                    now,
                    now + interval,
                    row["integration_id"],
                    row["revision"],
                    row["lease_token"],
                ),
            )
            await db.commit()
        finally:
            await db.close()
    return True


async def _loop() -> None:
    while True:
        try:
            if await run_once():
                continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Canvas sync scheduler failed type=%s", type(exc).__name__)
        await asyncio.sleep(2)


async def start_canvas_sync() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(), name="canvas-content-sync")


async def stop_canvas_sync() -> None:
    global _task
    if _task:
        _task.cancel()
        with suppress(asyncio.CancelledError):
            await _task
        _task = None
