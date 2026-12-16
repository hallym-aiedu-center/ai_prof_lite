from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile
from fastapi.responses import FileResponse

from core.lti.sessions import require_identity, require_instructor
from core.lti.settings import token_secret
from modules.mentorix_studio.repository import (
    authenticate_api_key,
    create_api_key,
    get_video,
    list_api_keys,
    list_videos,
    lookup_course,
    revoke_api_key,
)
from modules.mentorix_studio.storage import resolve_video_path, save_upload
from modules.mentorix_studio.progress import (
    ProgressUpdate,
    videos_for_user,
    progress_for_user,
    save_progress,
)

from modules.mentorix_studio.learning import (
    course_student_report,
    list_quizzes,
    create_quiz,
    QuizCreate,
    QuizSubmit,
    submit_quiz,
    attempts_for_user,
    grades_for_teacher,
)
from modules.mentorix_studio.ags import ensure_lineitem, send_score

router = APIRouter(tags=["Mentorix Studio"])


def require_mode(identity, mode: str) -> None:
    """Enforce signed LTI custom-field routing on the API, not just HTML tabs."""
    if identity.mode != mode:
        raise HTTPException(403, f"{mode} 전용 LTI 실행에서만 접근할 수 있습니다")


async def require_linked_video(identity, video_id: str | None = None) -> None:
    """A verified module link may only access videos in its ordered playlist."""
    if not identity.resource_link_id:
        return  # Ordinary course-navigation page uses the whole course library.
    from modules.mentorix_studio.video_links import lookup_linked_videos

    linked = await lookup_linked_videos(
        await lookup_course(identity), identity.resource_link_id
    )
    if not linked:
        raise HTTPException(403, "이 Canvas 모듈에 등록된 영상이 없습니다")
    if video_id and video_id not in linked:
        raise HTTPException(403, "이 Canvas 모듈의 영상이 아닙니다")


_assets = Path(__file__).parent / "static"


def _bearer(request: Request) -> str:
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not value:
        raise HTTPException(401, "Bearer token is required")
    return value


async def _upload_from_request(
    request: Request, course_pk: int, created_by: str, source: str
):
    # Parse multipart only AFTER verifying identity/token, preventing anonymous spool floods.
    async with request.form(max_files=6, max_fields=3) as form:
        file = form.get("file")
        title = form.get("title")
        if not isinstance(file, UploadFile):
            raise HTTPException(422, "Multipart field 'file' is required")
        if not isinstance(title, str):
            title = file.filename or "영상"
        materials = [
            f
            for f in form.getlist("materials")
            if isinstance(f, UploadFile) and f.filename
        ]
        return await save_upload(
            file=file,
            title=title,
            course_pk=course_pk,
            created_by=created_by,
            source=source,
            material_files=materials,
        )


@router.get("/studio/assets/app.js")
async def js_asset():
    return FileResponse(
        _assets / "app.js",
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/studio/assets/app.css")
async def css_asset():
    return FileResponse(
        _assets / "app.css",
        media_type="text/css",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.post("/studio/api/ai-jobs", status_code=202)
async def browser_start_ai_generation(request: Request):
    from modules.mentorix_studio.ai_jobs import create_ai_job

    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    return await create_ai_job(request, identity)


@router.get("/studio/api/ai-jobs")
async def browser_list_ai_jobs(request: Request):
    from modules.mentorix_studio.ai_jobs import list_ai_jobs

    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    return {"jobs": await list_ai_jobs(identity)}


class ModuleVideoPlaylist(BaseModel):
    video_ids: list[str] = Field(min_length=1, max_length=100)


@router.post("/studio/api/instructor/module-video-bind")
async def instructor_bind_module_video(request: Request, payload: ModuleVideoPlaylist):
    """Instructor-controlled playlist, bound only to this signed resource link."""
    from modules.mentorix_studio.video_links import set_module_video_playlist

    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    if not identity.resource_link_id:
        raise HTTPException(400, "Canvas 모듈 LTI에서 실행해야 합니다")
    ids = await set_module_video_playlist(
        await lookup_course(identity), identity.resource_link_id, payload.video_ids
    )
    return {"video_ids": ids}


@router.get("/studio/api/videos")
async def browser_list_videos(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "video")
    course_pk = await lookup_course(identity)
    if identity.quiz_id:
        raise HTTPException(403, "퀴즈 전용 LTI 실행에서는 영상을 조회할 수 없습니다")
    videos = await videos_for_user(course_pk, identity.subject)
    if not identity.resource_link_id:
        return {"videos": videos, "module_bound": True, "module_video": False}
    from modules.mentorix_studio.video_links import lookup_linked_videos

    linked_ids = await lookup_linked_videos(course_pk, identity.resource_link_id)
    by_id = {v["id"]: v for v in videos}
    linked_videos = [by_id[vid] for vid in linked_ids if vid in by_id]
    result = {
        "videos": linked_videos,
        "module_bound": bool(linked_ids),
        "module_video": True,
    }
    if identity.instructor:
        # The faculty member needs the entire course catalog to assign items;
        # students never receive another module's videos in this response.
        result["available_videos"] = videos
        result["selected_video_ids"] = linked_ids
    return result


@router.get("/studio/api/history")
async def browser_viewing_history(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "video")
    if identity.quiz_id:
        return {"history": []}
    course_pk = await lookup_course(identity)
    history = await progress_for_user(course_pk, identity.subject)
    if identity.resource_link_id:
        from modules.mentorix_studio.video_links import lookup_linked_videos

        allowed = set(await lookup_linked_videos(course_pk, identity.resource_link_id))
        history = [item for item in history if item["video_id"] in allowed]
    return {"history": history}


@router.put("/studio/api/videos/{video_id}/progress")
async def browser_update_progress(
    request: Request, video_id: str, payload: ProgressUpdate
):
    identity = await require_identity(request)
    require_mode(identity, "video")
    if identity.quiz_id:
        raise HTTPException(403, "퀴즈 LTI에서는 영상을 재생할 수 없습니다")
    await require_linked_video(identity, video_id)
    course_pk = await lookup_course(identity)
    return await save_progress(course_pk, identity.subject, video_id, payload)


@router.post("/studio/api/videos", status_code=201)
async def browser_upload(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    pk = await lookup_course(identity)
    return await _upload_from_request(request, pk, f"lti:{identity.subject}", "upload")


@router.get("/studio/api/keys")
async def browser_list_keys(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    return {"keys": await list_api_keys(await lookup_course(identity))}


@router.get("/studio/api/videos/{video_id}/materials")
async def browser_list_materials(request: Request, video_id: str):
    from modules.mentorix_studio.materials import (
        list_materials,
        import_lecture_material,
    )

    identity = await require_identity(request)
    require_mode(identity, "video")
    await require_linked_video(identity, video_id)
    course_pk = await lookup_course(identity)
    video = await get_video(video_id, course_pk)
    # Existing AI videos also gain their generated slides without re-uploading.
    if video.get("source_lecture_id"):
        from modules.lecture.repository import get_lecture

        lecture = await get_lecture(video["source_lecture_id"])
        if lecture:
            await import_lecture_material(video_id, course_pk, lecture)
    return {"materials": await list_materials(video_id)}


@router.post("/studio/api/videos/{video_id}/materials", status_code=201)
async def browser_attach_materials(request: Request, video_id: str):
    from modules.mentorix_studio.materials import (
        attach_materials,
        list_materials,
        MAX_FILES,
    )

    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    course_pk = await lookup_course(identity)
    await get_video(video_id, course_pk)
    async with request.form(max_files=MAX_FILES, max_fields=1) as form:
        files = [
            f
            for f in form.getlist("materials")
            if isinstance(f, UploadFile) and f.filename
        ]
        if not files:
            raise HTTPException(422, "수업자료를 선택하세요")
        await attach_materials(video_id, course_pk, files)
    return {"materials": await list_materials(video_id)}


@router.post("/studio/api/videos/{video_id}/materials/{material_id}/download")
async def browser_material_download(request: Request, video_id: str, material_id: str):
    from modules.mentorix_studio.materials import get_material

    identity = await require_identity(request)
    require_mode(identity, "video")
    await require_linked_video(identity, video_id)
    course_pk = await lookup_course(identity)
    await get_material(material_id, video_id, course_pk)
    now = datetime.now(timezone.utc)
    access = jwt.encode(
        {
            "iss": "mentorix-studio",
            "aud": "mentorix-studio-material",
            "iat": now,
            "exp": now + timedelta(minutes=5),
            "sub": identity.subject,
            "pk": course_pk,
            "vid": video_id,
            "mid": material_id,
            "rid": identity.resource_link_id,
        },
        token_secret(),
        algorithm="HS256",
    )
    return {"url": f"/studio/materials/{material_id}?access={access}"}


@router.get("/studio/materials/{material_id}")
async def download_material(material_id: str, access: str):
    from modules.mentorix_studio.materials import get_material, resolve_material_path

    try:
        claims = jwt.decode(
            access,
            token_secret(),
            algorithms=["HS256"],
            audience="mentorix-studio-material",
            issuer="mentorix-studio",
            options={
                "require": ["exp", "iat", "iss", "aud", "sub", "pk", "vid", "mid"]
            },
        )
        if claims["mid"] != material_id or not isinstance(claims["pk"], int):
            raise ValueError("Wrong material")
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise HTTPException(401, "Expired or invalid material token") from exc
    if claims.get("rid"):
        from modules.mentorix_studio.video_links import verify_video_resource

        await verify_video_resource(claims["pk"], claims["vid"], claims["rid"])
    material = await get_material(material_id, claims["vid"], claims["pk"])
    return FileResponse(
        resolve_material_path(material["relative_path"]),
        media_type=material["mime"],
        filename=material["name"],
        headers={
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/studio/api/keys", status_code=201)
async def browser_create_key(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    # Constrain JSON body to small input to avoid unbounded parse.
    if int(request.headers.get("content-length", "0") or 0) > 2048:
        raise HTTPException(413, "Body too large")
    payload = await request.json()
    if not isinstance(payload, dict) or not isinstance(
        payload.get("label", "자동 업로드"), str
    ):
        raise HTTPException(422, "Invalid key label")
    key = await create_api_key(
        await lookup_course(identity),
        identity.subject,
        payload.get("label", "자동 업로드"),
    )
    return {
        **key,
        "context_id": identity.context_id,
        "upload_url": f"/api/studio/v1/courses/{identity.context_id}/videos",
    }


@router.delete("/studio/api/keys/{key_id}", status_code=204)
async def browser_revoke_key(request: Request, key_id: str):
    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    await revoke_api_key(await lookup_course(identity), key_id)


@router.post("/api/studio/v1/courses/{context_id}/videos", status_code=201)
async def api_upload(request: Request, context_id: str):
    pk, key_id = await authenticate_api_key(_bearer(request), context_id)
    # API caller cannot self-assert that a video was generated by our worker.
    return await _upload_from_request(request, pk, f"api-key:{key_id}", "api")


def _make_play_token(
    course_pk: int, video_id: str, subject: str, resource_link_id: str = ""
) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "iss": "mentorix-studio",
            "aud": "mentorix-studio-media",
            "iat": now,
            "exp": now + timedelta(hours=4),
            "pk": course_pk,
            "vid": video_id,
            "sub": subject,
            "rid": resource_link_id,
        },
        token_secret(),
        algorithm="HS256",
    )


@router.post("/studio/api/videos/{video_id}/play")
async def browser_get_play_url(request: Request, video_id: str):
    identity = await require_identity(request)
    require_mode(identity, "video")
    if identity.quiz_id:
        raise HTTPException(403, "퀴즈 LTI에서는 영상을 재생할 수 없습니다")
    await require_linked_video(identity, video_id)
    course_pk = await lookup_course(identity)
    await get_video(video_id, course_pk)
    token = _make_play_token(
        course_pk, video_id, identity.subject, identity.resource_link_id
    )
    return {"url": f"/studio/media/{video_id}?access={token}"}


@router.get("/studio/media/{video_id}")
async def stream_video(video_id: str, access: str):
    try:
        claims = jwt.decode(
            access,
            token_secret(),
            algorithms=["HS256"],
            audience="mentorix-studio-media",
            issuer="mentorix-studio",
            options={"require": ["exp", "iat", "iss", "aud", "sub", "pk", "vid"]},
        )
        if claims["vid"] != video_id or not isinstance(claims["pk"], int):
            raise ValueError("Wrong video")
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise HTTPException(401, "Expired or invalid media token") from exc
    video = await get_video(video_id, claims["pk"])
    if claims.get("rid"):
        from modules.mentorix_studio.video_links import verify_video_resource

        await verify_video_resource(claims["pk"], video_id, claims["rid"])
    path = resolve_video_path(video["relative_path"])
    return FileResponse(
        path=path,
        media_type=video["mime"],
        headers={
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ---- v7: class learning analytics + quizzes ----


@router.get("/studio/api/instructor/learning")
async def instructor_learning_report(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "video")
    require_instructor(identity)
    course_pk = await lookup_course(identity)
    report = await course_student_report(course_pk)
    if identity.resource_link_id:
        from modules.mentorix_studio.video_links import lookup_linked_videos

        allowed = set(await lookup_linked_videos(course_pk, identity.resource_link_id))
        report["details"] = [r for r in report["details"] if r["video_id"] in allowed]
        by_student = {}
        for row in report["details"]:
            item = by_student.setdefault(row["platform_subject"], [])
            item.append(row)
        for learner in report["learners"]:
            observed = by_student.get(learner["platform_subject"], [])
            learner["viewed_count"] = len(observed)
            learner["completed_count"] = sum(int(r["completed"]) for r in observed)
            learner["watched_seconds"] = sum(
                float(r["watched_seconds"]) for r in observed
            )
            learner["available_videos"] = len(allowed)
    return report


@router.get("/studio/api/quizzes")
async def quizzes(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    quizzes = await list_quizzes(
        await lookup_course(identity), include_answers=identity.instructor
    )
    if identity.video_id:
        return {"quizzes": []}
    if identity.quiz_id:
        quizzes = [q for q in quizzes if q["id"] == identity.quiz_id]
    elif identity.resource_link_id and not identity.instructor:
        # An unconfigured Canvas module cannot expose the entire course bank.
        quizzes = []
    return {"quizzes": quizzes}


class ModuleQuizAssignment(BaseModel):
    quiz_id: str = Field(min_length=1, max_length=100)


@router.post("/studio/api/instructor/module-quiz-bind")
async def instructor_bind_module_quiz(request: Request, payload: ModuleQuizAssignment):
    from dataclasses import replace
    from core.lti.sessions import issue_token
    from modules.mentorix_studio.quiz_resource import assign_link_to_quiz

    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    if not identity.resource_link_id:
        raise HTTPException(400, "Canvas 모듈의 LTI 링크에서 실행해 주세요")
    course_pk = await lookup_course(identity)
    await assign_link_to_quiz(course_pk, identity.resource_link_id, payload.quiz_id)
    bound = replace(identity, quiz_id=payload.quiz_id)
    return {"session_token": issue_token(bound), "quiz_id": payload.quiz_id}


@router.get("/studio/api/quiz-module-options")
async def quiz_module_options(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    return {"videos": await list_videos(await lookup_course(identity))}


@router.post("/studio/api/quizzes", status_code=201)
async def instructor_create_quiz(request: Request, payload: QuizCreate):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    return await create_quiz(await lookup_course(identity), payload)


@router.get("/studio/api/quizzes/attempts/me")
async def my_quiz_attempts(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    if identity.resource_link_id and identity.quiz_id:
        from modules.mentorix_studio.ags_links import get_quiz_link

        await get_quiz_link(
            await lookup_course(identity), identity.quiz_id, identity.resource_link_id
        )
    attempts = await attempts_for_user(
        await lookup_course(identity),
        identity.subject,
        identity.resource_link_id if identity.quiz_id else "",
    )
    if identity.resource_link_id and not identity.quiz_id:
        attempts = []
    elif identity.quiz_id:
        attempts = [a for a in attempts if a["quiz_id"] == identity.quiz_id]
    return {"attempts": attempts}


@router.get("/studio/api/quizzes/{quiz_id}/result")
async def student_quiz_result(request: Request, quiz_id: str):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    if identity.instructor:
        raise HTTPException(403, "학생 전용 결과 조회입니다")
    if identity.resource_link_id and not identity.quiz_id:
        raise HTTPException(403, "이 Canvas 모듈 항목에 연결된 퀴즈가 없습니다")
    if identity.quiz_id and identity.quiz_id != quiz_id:
        raise HTTPException(403, "이 LTI 링크의 퀴즈가 아닙니다")
    from modules.mentorix_studio.learning import quiz_result_for_user

    if identity.resource_link_id:
        from modules.mentorix_studio.ags_links import get_quiz_link

        await get_quiz_link(
            await lookup_course(identity), quiz_id, identity.resource_link_id
        )
    return await quiz_result_for_user(
        await lookup_course(identity),
        identity.subject,
        quiz_id,
        identity.resource_link_id if identity.quiz_id else "",
    )


@router.post("/studio/api/quizzes/{quiz_id}/submit")
async def student_submit_quiz(request: Request, quiz_id: str, payload: QuizSubmit):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    if identity.instructor:
        raise HTTPException(403, "강의자는 학생 퀴즈 응시를 할 수 없습니다")
    pk = await lookup_course(identity)
    # Quiz-mode course navigation is a valid quiz launch. Each quiz uses its
    # own AGS Line Item; a Deep-Linked quiz continues using its linked line item.
    if identity.quiz_id:
        if identity.quiz_id != quiz_id or not identity.resource_link_id:
            raise HTTPException(403, "Canvas 퀴즈 링크가 요청 퀴즈와 다릅니다")
        from modules.mentorix_studio.ags_links import get_quiz_link

        await get_quiz_link(pk, quiz_id, identity.resource_link_id)
    if identity.resource_link_id and not identity.quiz_id:
        raise HTTPException(403, "이 Canvas 모듈 항목에 연결된 퀴즈가 없습니다")
    # Grade and persist first; optional AI feedback can never modify the score.
    result = await submit_quiz(
        pk,
        identity.subject,
        quiz_id,
        payload,
        identity.resource_link_id if identity.quiz_id else "",
    )
    if result.get("already_submitted"):
        # No repeat grading, no duplicate AGS/AI work. The original result
        # is returned unchanged even if submitted answers differ.
        return result

    import asyncio
    import logging
    from modules.mentorix_studio.ai_feedback import generate_feedback
    from modules.mentorix_studio.learning import save_quiz_feedback

    async def sync_canvas_grade():
        try:
            if identity.quiz_id:
                from modules.mentorix_studio.ags_links import send_quiz_link_score

                return await send_quiz_link_score(
                    pk, quiz_id, identity.resource_link_id, identity.subject
                )
            await ensure_lineitem(pk, quiz_id)
            return await send_score(pk, quiz_id, identity.subject)
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Quiz score sync deferred: %s", type(exc).__name__
            )
            return {"canvas_sync": "pending"}

    async def write_study_feedback():
        feedback = await generate_feedback(result["review"], result["score"])
        try:
            await save_quiz_feedback(
                pk,
                identity.subject,
                quiz_id,
                payload.answers,
                feedback,
                identity.resource_link_id if identity.quiz_id else "",
            )
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Feedback persistence failed: %s", type(exc).__name__
            )
        return feedback

    # Independent tasks: an AI outage never breaks a deterministic score or AGS.
    grade_sync, feedback = await asyncio.gather(
        sync_canvas_grade(), write_study_feedback()
    )
    result.update(grade_sync)
    result["feedback"] = feedback
    return result


@router.get("/studio/api/instructor/grades")
async def instructor_quiz_grades(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    return {"grades": await grades_for_teacher(await lookup_course(identity))}


class LegacyAttemptReconcile(BaseModel):
    quiz_id: str = Field(min_length=1, max_length=100)
    platform_subject: str = Field(min_length=1, max_length=300)
    resource_link_id: str = Field(min_length=1, max_length=255)


@router.get("/studio/api/instructor/quizzes/legacy-unassigned")
async def instructor_legacy_unassigned(request: Request):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    from modules.mentorix_studio.learning import list_unassigned_legacy_attempts

    return {
        "attempts": await list_unassigned_legacy_attempts(await lookup_course(identity))
    }


@router.post("/studio/api/instructor/quizzes/legacy-reconcile")
async def instructor_legacy_reconcile(
    request: Request, payload: LegacyAttemptReconcile
):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    from modules.mentorix_studio.learning import reconcile_legacy_attempt

    # Instructors explicitly choose the Canvas module. No automatic guessing.
    return await reconcile_legacy_attempt(
        course_pk=await lookup_course(identity),
        quiz_id=payload.quiz_id,
        subject=payload.platform_subject,
        resource_link_id=payload.resource_link_id,
        instructor_subject=identity.subject,
    )


@router.post("/studio/api/instructor/quizzes/{quiz_id}/canvas-lineitem")
async def instructor_quiz_lineitem(request: Request, quiz_id: str):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    pk = await lookup_course(identity)
    return {"lineitem_url": await ensure_lineitem(pk, quiz_id)}


@router.post("/studio/api/instructor/quizzes/{quiz_id}/resync")
async def instructor_resync_grades(request: Request, quiz_id: str):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    pk = await lookup_course(identity)
    from core.database.client import get_connection
    from modules.mentorix_studio.ags_links import send_quiz_link_score

    db = await get_connection()
    try:
        async with db.execute(
            """SELECT resource_link_id,platform_subject
          FROM studio_quiz_module_attempts WHERE course_pk=? AND quiz_id=?""",
            (pk, quiz_id),
        ) as cur:
            module_attempts = [dict(x) for x in await cur.fetchall()]
        async with db.execute(
            """SELECT a.platform_subject FROM studio_quiz_attempts a
          WHERE a.course_pk=? AND a.quiz_id=? AND NOT EXISTS (
            SELECT 1 FROM studio_quiz_module_attempts ma
            WHERE ma.course_pk=a.course_pk AND ma.quiz_id=a.quiz_id
              AND ma.platform_subject=a.platform_subject)
          AND NOT EXISTS (
            SELECT 1 FROM studio_quiz_links l
            WHERE l.course_pk=a.course_pk AND l.quiz_id=a.quiz_id)
          """,
            (pk, quiz_id),
        ) as cur:
            legacy_students = [r["platform_subject"] for r in await cur.fetchall()]
    finally:
        await db.close()
    results = []
    for attempt in module_attempts:
        results.append(
            await send_quiz_link_score(
                pk, quiz_id, attempt["resource_link_id"], attempt["platform_subject"]
            )
        )
    if legacy_students:
        await ensure_lineitem(pk, quiz_id)
        for student in legacy_students:
            results.append(await send_score(pk, quiz_id, student))
    return {
        "synced": sum(r["canvas_sync"] == "synced" for r in results),
        "failed_or_pending": sum(r["canvas_sync"] != "synced" for r in results),
    }


@router.put("/studio/api/instructor/quizzes/{quiz_id}")
async def instructor_edit_quiz(request: Request, quiz_id: str, payload: QuizCreate):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    from modules.mentorix_studio.learning import update_quiz

    return await update_quiz(await lookup_course(identity), quiz_id, payload)


@router.delete("/studio/api/instructor/quizzes/{quiz_id}", status_code=204)
async def instructor_delete_quiz(request: Request, quiz_id: str):
    identity = await require_identity(request)
    require_mode(identity, "quiz")
    require_instructor(identity)
    from modules.mentorix_studio.learning import delete_quiz

    await delete_quiz(await lookup_course(identity), quiz_id)


@router.post("/studio/api/instructor/roster-sync")
async def sync_canvas_student_names(request: Request):
    identity = await require_identity(request)
    # Professors can synchronize student names from either LTI mode.
    require_instructor(identity)
    from modules.mentorix_studio.roster import synchronize_names

    return await synchronize_names(await lookup_course(identity))
