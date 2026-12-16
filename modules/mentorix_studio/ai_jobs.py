"""Start an AI lecture from a verified Canvas LTI session, without course IDs or API keys.

The existing AI Professor Lite worker still processes the lecture; its completion
hook publishes the finished file into the immutable course target.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import uuid

from argon2 import PasswordHasher
from fastapi import HTTPException, Request
from starlette.datastructures import UploadFile

from core.config import openai_key_mode, positive_int
from core.database.client import get_connection
from core.jobs.factory import get_queue
from core.lti.sessions import Identity, require_instructor
from modules.mentorix_studio.repository import lookup_course, set_lecture_target

logger = logging.getLogger(__name__)


def _pseudo_email(identity: Identity) -> str:
    # NEVER trust email, user_id, or Canvas course_id sent by the browser.
    payload = json.dumps(
        [identity.issuer, identity.client_id, identity.deployment_id, identity.subject],
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return f"lti-{hashlib.sha256(payload.encode()).hexdigest()}@users.invalid"


async def get_or_create_lti_user(identity: Identity) -> int:
    """Local worker owner for a verified LTI teacher; NOT an interactive login."""
    require_instructor(identity)
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            """
            SELECT m.user_id,u.status FROM studio_lti_users m JOIN users u ON u.id=m.user_id
            WHERE m.issuer=? AND m.client_id=? AND m.deployment_id=? AND m.subject=?
        """,
            (
                identity.issuer,
                identity.client_id,
                identity.deployment_id,
                identity.subject,
            ),
        ) as cur:
            existing = await cur.fetchone()
        if existing:
            if existing["status"] != "active":
                raise HTTPException(403, "Studio instructor account is disabled")
            await db.commit()
            return int(existing["user_id"])
        # A deliberately unguessable password for compatibility with the existing
        # lectures.user_id FK. LTI accounts have no password-login provisioning UI.
        pwd_hash = await asyncio.to_thread(
            PasswordHasher().hash, secrets.token_urlsafe(64)
        )
        cursor = await db.execute(
            """
            INSERT INTO users(email,password_hash,email_verified,status)
            VALUES(?,?,0,'active')
        """,
            (_pseudo_email(identity), pwd_hash),
        )
        uid = int(cursor.lastrowid)
        await db.execute(
            "INSERT INTO user_profiles(user_id,name) VALUES(?,?)",
            (uid, "Canvas 강의자"),
        )
        await db.execute(
            "INSERT INTO user_settings(user_id,language) VALUES(?,'auto')", (uid,)
        )
        await db.execute(
            """
            INSERT INTO studio_lti_users(issuer,client_id,deployment_id,subject,user_id)
            VALUES(?,?,?,?,?)
        """,
            (
                identity.issuer,
                identity.client_id,
                identity.deployment_id,
                identity.subject,
                uid,
            ),
        )
        await db.commit()
        return uid
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


async def _reserve_job_slot(course_pk: int, user_id: int) -> str:
    """Atomic count+reservation limits cost spikes from concurrent POSTs."""
    max_daily = positive_int("STUDIO_AI_JOBS_PER_COURSE_DAY", 10)
    max_active = positive_int("STUDIO_AI_ACTIVE_JOBS_PER_COURSE", 3)
    db = await get_connection()
    reservation = uuid.uuid4().hex
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            """
            SELECT COUNT(*) AS n FROM studio_ai_job_slots
            WHERE course_pk=? AND created_at >= datetime('now','-1 day')
        """,
            (course_pk,),
        ) as cur:
            if (await cur.fetchone())["n"] >= max_daily:
                raise HTTPException(429, "Course AI generation daily limit reached")
        async with db.execute(
            """
            SELECT COUNT(*) AS n FROM studio_ai_job_slots s
            LEFT JOIN lectures l ON l.id=s.lecture_id
            WHERE s.course_pk=? AND (s.lecture_id IS NULL OR
                 l.status NOT IN ('completed','failed','cancelled'))
        """,
            (course_pk,),
        ) as cur:
            if (await cur.fetchone())["n"] >= max_active:
                raise HTTPException(
                    429, "Too many active AI generation jobs in this course"
                )
        await db.execute(
            """
            INSERT INTO studio_ai_job_slots(id,course_pk,user_id) VALUES(?,?,?)
        """,
            (reservation, course_pk, user_id),
        )
        await db.commit()
        return reservation
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


async def _release_slot(reservation: str) -> None:
    db = await get_connection()
    try:
        await db.execute("DELETE FROM studio_ai_job_slots WHERE id=?", (reservation,))
        await db.commit()
    finally:
        await db.close()


async def _attach_slot(reservation: str, lecture_id: int) -> None:
    db = await get_connection()
    try:
        cur = await db.execute(
            "UPDATE studio_ai_job_slots SET lecture_id=? WHERE id=? AND lecture_id IS NULL",
            (lecture_id, reservation),
        )
        if cur.rowcount != 1:
            raise RuntimeError("AI job reservation lost")
        await db.commit()
    finally:
        await db.close()


async def create_ai_job(request: Request, identity: Identity) -> dict:
    from modules.credentials.required import (
        MissingCredentialError,
        require_user_openai_api_key,
    )
    from modules.lecture.submission import (
        persist_lecture_submission,
        validate_lecture_submission,
    )

    require_instructor(identity)
    # The AI service uses the existing worker's credential resolver. A server
    # key is essential unless first-party user credential linking is built.
    if openai_key_mode() != "server":
        raise HTTPException(503, "Canvas AI generation requires OPENAI_KEY_MODE=server")
    course_pk = await lookup_course(identity)
    user_id = await get_or_create_lti_user(identity)
    try:
        await require_user_openai_api_key(user_id)
    except MissingCredentialError as exc:
        raise HTTPException(503, str(exc)) from exc

    # Authorization and limits are checked BEFORE multipart is parsed/spooled.
    reservation = await _reserve_job_slot(course_pk, user_id)
    created_lecture = None
    try:
        async with request.form(max_files=6, max_fields=20) as form:
            portrait = form.get("portrait")
            if not isinstance(portrait, UploadFile):
                raise HTTPException(422, "portrait image is required")
            reference_files = form.getlist("reference_files")
            if (
                any(not isinstance(v, UploadFile) for v in reference_files)
                or len(reference_files) > 5
            ):
                raise HTTPException(422, "Up to five reference files allowed")
            # Always use admin-provided model selection and disable manual review
            # so generated videos publish without another user action.
            try:
                submission = validate_lecture_submission(
                    title=str(form.get("title", "")),
                    topic=str(form.get("topic", "")),
                    text_model=os.getenv("LECTURE_TEXT_MODEL", "gpt-5.1"),
                    image_model=os.getenv("LECTURE_IMAGE_MODEL", "gpt-image-2"),
                    tts_model=os.getenv("LECTURE_TTS_MODEL", "gpt-4o-mini-tts"),
                    tts_voice=os.getenv("LECTURE_TTS_VOICE", "alloy"),
                    generate_images="yes"
                    if form.get("generate_images") == "yes"
                    else None,
                    target_duration_minutes=int(
                        form.get("target_duration_minutes", "40")
                    ),
                    target_slide_count=int(form.get("target_slide_count", "10")),
                    review_before_video=None,
                    reference_mode="rag",
                    upload_to_moodle=None,
                    moodle_course_id="",
                    moodle_section_num="",
                    moodle_deploy_mode="create",
                    moodle_videotracker_cmid="",
                )
            except (TypeError, ValueError) as exc:
                raise HTTPException(422, "Invalid lecture settings") from exc
            created_lecture = await persist_lecture_submission(
                user_id=user_id,
                submission=submission,
                portrait=portrait,
                reference_files=reference_files,
            )
        # Immutable server-side binding: not supplied by POST.
        await set_lecture_target(created_lecture, course_pk, user_id)
        await _attach_slot(reservation, created_lecture)
    except BaseException:
        # A persisted but unbound queued lecture must never reach the worker.
        # Mark it failed (not queued) so queue reconciliation cannot run it.
        if created_lecture is not None:
            db = await get_connection()
            try:
                await db.execute(
                    """
                    UPDATE lectures SET status='failed',
                      error_message='Studio course binding failed' WHERE id=? AND user_id=?
                """,
                    (created_lecture, user_id),
                )
                await db.commit()
            finally:
                await db.close()
        await _release_slot(reservation)
        raise

    try:
        await get_queue().enqueue(created_lecture)
    except Exception:
        # Matches existing lecture submission semantics: job is durable in DB;
        # queue reconciliation can enqueue it once a worker is restored.
        logger.exception("Studio AI job %s queued but enqueue failed", created_lecture)
    return {
        "lecture_id": created_lecture,
        "status": "queued",
        "course_title": identity.context_title,
    }


async def list_ai_jobs(identity: Identity) -> list[dict]:
    require_instructor(identity)
    course_pk = await lookup_course(identity)
    uid = await get_or_create_lti_user(identity)
    db = await get_connection()
    try:
        async with db.execute(
            """
            SELECT l.id AS lecture_id,l.title,l.status,l.progress,l.status_message,
                   l.error_message,l.created_at
            FROM studio_lecture_targets t JOIN lectures l ON l.id=t.lecture_id
            WHERE t.course_pk=? AND t.configured_by=?
            ORDER BY l.created_at DESC,l.id DESC LIMIT 100
        """,
            (course_pk, uid),
        ) as cursor:
            return [dict(x) for x in await cursor.fetchall()]
    finally:
        await db.close()
