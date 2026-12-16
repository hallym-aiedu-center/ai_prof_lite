"""Authenticated web front end for the existing standalone textbook generator.

Jobs run in isolated subprocesses; metadata is persisted on disk so status and
artifacts remain available after an application restart. User-key mode is
retained; web workers record paid calls in the shared account usage ledger.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from core.config import PROJECT_ROOT, data_dir, openai_key_mode
from core.templates import templates
from modules.auth.session import (
    current_user_id,
    get_csrf_token,
    login_redirect,
    verify_csrf,
)
from modules.credentials.required import (
    MissingCredentialError,
    require_user_openai_api_key,
)
from modules.credentials.service import (
    get_credential,
    list_user_credentials,
    save_credential,
)
from core.openai.client import validate_api_key
from modules.users.service import get_user
from modules.docs.reference_uploads import prepare_references, store_references
from modules.docs.pptx_options import parse_slide_count
from modules.lecture.reference_files import cleanup_reference_files

router = APIRouter(prefix="/textbooks", tags=["Textbooks"])
ARTIFACTS = (
    "textbook_long.docx",
    "textbook_short.docx",
    "textbook.docx",
    "textbook_long.pptx",
    "textbook_short.pptx",
    "pptx_long_plan.json",
    "pptx_short_plan.json",
    "instructor_answers_long.docx",
    "instructor_answers_short.docx",
    "book.md",
    "book_short.md",
    "sources.md",
    "usage.json",
)
JOB_ID = re.compile(r"[0-9a-f]{32}\Z")
RUNNING = {"queued", "running"}
STATES = RUNNING | {"completed", "failed"}
PAGE_SIZE = 10
DEFAULT_WORDS = 1600


def _timestamp(value: str) -> datetime:
    # Jobs use explicit UTC ISO timestamps; legacy SQL timestamps are also UTC.
    # Respect any explicit offset, including +09:00, instead of adding 9 hours.
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (
            stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp
        ).astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _kst(value: str) -> str:
    stamp = _timestamp(value)
    if stamp == datetime.min.replace(tzinfo=timezone.utc):
        return "—"
    return stamp.astimezone(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M:%S")


def _jobs_root() -> Path:
    return data_dir() / "textbook_jobs"


def _user_jobs(user_id: int) -> Path:
    return _jobs_root() / str(user_id)


def _job_dir(user_id: int, job_id: str) -> Path:
    if not JOB_ID.fullmatch(job_id):
        raise HTTPException(404, "작업을 찾을 수 없습니다")
    folder = _user_jobs(user_id) / job_id
    if not (folder / "job.json").is_file():
        raise HTTPException(404, "작업을 찾을 수 없습니다")
    return folder


def _read_json(path: Path) -> dict:
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def _status(folder: Path) -> dict:
    result = _read_json(folder / "status.json")
    progress = _read_json(folder / "output" / "progress.json")
    updated_at = max(
        (result.get("updated_at", ""), progress.get("updated_at", "")), key=_timestamp
    )
    return {
        "status": result.get("status", "queued"),
        "updated_at": updated_at,
        "started_at": result.get("started_at", ""),
        "completed_at": result.get("completed_at", ""),
        "exit_code": result.get("exit_code"),
        "files": [name for name in ARTIFACTS if (folder / "output" / name).is_file()],
        "progress": progress,
    }


def _log_tail(folder: Path, size: int = 2400) -> str:
    path = folder / "job.log"
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - size))
            value = stream.read().decode("utf-8", errors="replace")
            return re.sub(r"sk-[A-Za-z0-9_\-]+", "[API key redacted]", value)
    except OSError:
        return ""


def _summary(folder: Path) -> dict:
    return {**_read_json(folder / "job.json"), "id": folder.name, **_status(folder)}


def _recent_jobs(user_id: int) -> list[dict]:
    directory = _user_jobs(user_id)
    if not directory.is_dir():
        return []
    result = []
    for item in directory.iterdir():
        if (
            item.is_dir()
            and JOB_ID.fullmatch(item.name)
            and (item / "job.json").is_file()
        ):
            result.append(_summary(item))
    return sorted(
        result,
        key=lambda job: (_timestamp(job.get("created_at", "")), job["id"]),
        reverse=True,
    )


def _list_context(
    user_id: int, query: str, state: str, page: int, snapshot: str
) -> dict:
    all_jobs = _recent_jobs(user_id)
    # Keep the same creation-time boundary across pages. New jobs cannot shift
    # an existing page's offset and cause duplicate/missing rows while browsing.
    boundary = _timestamp(snapshot) if snapshot else datetime.now(timezone.utc)
    snapshot = boundary.isoformat()
    query = query.strip()[:500]
    state = state if state in STATES else ""
    filtered = [
        job
        for job in all_jobs
        if _timestamp(job.get("created_at", "")) <= boundary
        and query.casefold() in str(job.get("topic", "")).casefold()
        and (not state or job["status"] == state)
    ]
    pages = max(1, (len(filtered) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(1, page), pages)

    def page_url(number: int) -> str:
        return "/textbooks?" + urlencode(
            {"q": query, "status": state, "page": number, "snapshot": snapshot}
        )

    return {
        "jobs": filtered[(page - 1) * PAGE_SIZE : page * PAGE_SIZE],
        "stats": {
            "total": len(all_jobs),
            "running": sum(j["status"] in RUNNING for j in all_jobs),
            "completed": sum(j["status"] == "completed" for j in all_jobs),
            "failed": sum(j["status"] == "failed" for j in all_jobs),
        },
        "query": query,
        "state": state,
        "page": page,
        "pages": pages,
        "result_count": len(filtered),
        "snapshot": snapshot,
        "page_url": page_url,
        "kst": _kst,
        "page_numbers": range(max(1, page - 2), min(pages, page + 2) + 1),
    }


def _require_user(request: Request) -> int:
    user_id = current_user_id(request)
    if user_id is None:
        raise HTTPException(401, "로그인이 필요합니다")
    return user_id


def _byok_available() -> bool:
    return openai_key_mode() == "user"


@router.get("")
async def textbook_home(
    request: Request, q: str = "", status: str = "", page: int = 1, snapshot: str = ""
):
    user_id = current_user_id(request)
    if user_id is None:
        return login_redirect()
    return templates.TemplateResponse(
        request=request,
        name="docs/_list.html"
        if request.headers.get("X-Textbooks-Fragment") == "list"
        else "docs/index.html",
        context={
            "user": await get_user(user_id),
            "csrf_token": get_csrf_token(request),
            "active_page": "textbooks",
            **_list_context(user_id, q, status, page, snapshot),
            "byok_available": _byok_available(),
            "draft_user_id": user_id,
            "request_id": uuid4().hex,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/new")
async def textbook_wizard(request: Request):
    user_id = current_user_id(request)
    if user_id is None:
        return login_redirect()
    return RedirectResponse("/textbooks?view=create", status_code=303)


async def _connection_status(user_id: int) -> dict:
    # Only metadata is queried here. Never return a masked or plaintext secret.
    rows = await list_user_credentials(user_id)
    row = next(
        (
            r
            for r in rows
            if r["provider"] == "openai"
            and r["name"] == "default"
            and r["credential_type"] == "api_key"
        ),
        None,
    )
    metadata = (row or {}).get("metadata", {})
    return {
        "configured": row is not None,
        "validation_status": metadata.get("validation_status", "unverified"),
        "checked_at": _kst(metadata.get("checked_at", "")),
        "available": _byok_available(),
    }


@router.get("/api/credentials")
async def textbook_connection(request: Request):
    return JSONResponse(
        await _connection_status(_require_user(request)),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/api/credentials")
async def textbook_save_connection(
    request: Request,
    csrf_token: str = Form(...),
    secret: str = Form("", max_length=1024),
    action: str = Form("save"),
):
    user_id = _require_user(request)
    verify_csrf(request, csrf_token)
    if not _byok_available():
        raise HTTPException(
            403, "서버 공용 키 모드에서는 사용자 키를 변경할 수 없습니다."
        )
    if action not in {"save", "test"}:
        raise HTTPException(422, "지원하지 않는 설정 작업입니다.")
    existing = await get_credential(
        user_id=user_id, provider="openai", credential_type="api_key"
    )
    candidate = secret.strip()
    key = candidate or str((existing or {}).get("secret", ""))
    if not key:
        raise HTTPException(422, "OpenAI API 키를 입력하세요.")
    metadata = dict((existing or {}).get("metadata", {}))
    metadata.update(checked_at=datetime.now(timezone.utc).isoformat())
    try:
        await validate_api_key(key)
    except Exception as exc:
        if not candidate and existing:
            metadata["validation_status"] = "failed"
            await save_credential(
                user_id=user_id,
                provider="openai",
                credential_type="api_key",
                secret=key,
                metadata=metadata,
            )
        # SDK errors can contain request details. Do not expose the exception.
        raise HTTPException(
            422,
            "OpenAI 연결을 확인할 수 없습니다. 키, 접근 권한 및 네트워크를 확인하세요.",
        ) from exc
    if action == "save" or not candidate:
        metadata["validation_status"] = "verified"
        await save_credential(
            user_id=user_id,
            provider="openai",
            credential_type="api_key",
            secret=key,
            metadata=metadata,
        )
    return JSONResponse(
        {
            **await _connection_status(user_id),
            "tested": True,
            "saved": action == "save",
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("", status_code=303)
async def create_textbook(
    request: Request,
    csrf_token: str = Form(...),
    topic: str = Form(..., min_length=3, max_length=5000),
    audience: str = Form("대학생", max_length=120),
    language: str = Form("ko"),
    chapters: int = Form(1, ge=1, le=8),
    words: int = Form(DEFAULT_WORDS, ge=400, le=4000),
    edition: str = Form("both"),
    output_format: str = Form("both"),
    pptx_slide_count: str = Form(""),
    layout: str = Form("report"),
    images: str = Form("diagrams"),
    research_depth: str = Form("quick"),
    confirm_paid: str = Form(""),
    request_id: str = Form("", max_length=32),
    reference_files: list[UploadFile] | None = File(None),
):
    user_id = _require_user(request)
    verify_csrf(request, csrf_token)
    if not _byok_available():
        raise HTTPException(
            503,
            "서버 공용 API 키 모드에서는 교재 생성 비용 계량 연동 전까지 사용할 수 없습니다",
        )
    if confirm_paid != "yes":
        raise HTTPException(422, "OpenAI 유료 호출 동의가 필요합니다")
    topic = topic.strip()
    if len(topic) < 3:
        raise HTTPException(422, "주제를 3자 이상 입력하세요")
    if language not in {"ko", "en", "ja", "zh", "es", "fr", "de"}:
        raise HTTPException(422, "지원하지 않는 언어입니다")
    if edition not in {"both", "long", "short"}:
        raise HTTPException(422, "지원하지 않는 판형입니다")
    if output_format not in {"docx", "pptx", "both"}:
        raise HTTPException(422, "지원하지 않는 출력 형식입니다")
    try:
        slide_count = (
            parse_slide_count(pptx_slide_count)
            if output_format in {"pptx", "both"}
            else None
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if layout not in {"report", "spread", "classic", "coursepack"}:
        raise HTTPException(422, "지원하지 않는 레이아웃입니다")
    if images not in {"none", "diagrams", "ai", "both"}:
        raise HTTPException(422, "지원하지 않는 이미지 방식입니다")
    if research_depth not in {"quick", "deep"}:
        raise HTTPException(422, "지원하지 않는 조사 수준입니다")
    if request_id and not JOB_ID.fullmatch(request_id):
        raise HTTPException(422, "유효하지 않은 생성 요청입니다")

    def created_response(job_id: str):
        url = f"/textbooks/{job_id}"
        if "application/json" in request.headers.get("accept", ""):
            return JSONResponse({"id": job_id, "url": url}, status_code=201)
        return RedirectResponse(url=url, status_code=303)

    jobs = _recent_jobs(user_id)
    previous = next(
        (job for job in jobs if request_id and job.get("request_id") == request_id),
        None,
    )
    if previous:
        return created_response(previous["id"])
    if any(job["status"] in RUNNING for job in jobs):
        raise HTTPException(
            409, "진행 중인 교재 작업이 있습니다. 목록에서 진행 상태를 확인하세요."
        )
    try:
        api_key = await require_user_openai_api_key(user_id)
    except MissingCredentialError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        await validate_api_key(api_key)
    except Exception as exc:
        raise HTTPException(
            422,
            "OpenAI 연결을 확인할 수 없습니다. API 키 설정에서 연결을 테스트하세요.",
        ) from exc

    saved_references = await prepare_references(reference_files)
    try:
        directory = _user_jobs(user_id)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = directory / ".start.lock"
        with lock_path.open("a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                jobs = _recent_jobs(user_id)
                previous = next(
                    (
                        job
                        for job in jobs
                        if request_id and job.get("request_id") == request_id
                    ),
                    None,
                )
                if previous:
                    return created_response(previous["id"])
                if any(job["status"] in RUNNING for job in jobs):
                    raise HTTPException(
                        409, "진행 중인 교재 작업이 있습니다. 완료 후 다시 요청하세요"
                    )
                job_id = uuid4().hex
                folder = directory / job_id
                folder.mkdir(mode=0o700)
                options = {
                    "id": job_id,
                    "topic": topic,
                    "audience": audience.strip() or "대학생",
                    "language": language,
                    "chapters": chapters,
                    "words": words,
                    "edition": edition,
                    "output_format": output_format,
                    "layout": layout,
                    "images": images,
                    "pptx_slide_count": slide_count,
                    "research_depth": research_depth,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "request_id": request_id,
                    "user_id": user_id,
                    "references": store_references(folder, saved_references),
                }
                (folder / "job.json").write_text(
                    json.dumps(options, ensure_ascii=False), encoding="utf-8"
                )
                (folder / "status.json").write_text(
                    json.dumps({"status": "queued"}), encoding="utf-8"
                )
                # Key is passed only through the worker environment, never written to disk.
                env = os.environ.copy()
                env["OPENAI_API_KEY"] = api_key
                try:
                    with (folder / "launcher.log").open("ab") as log:
                        subprocess.Popen(
                            [
                                sys.executable,
                                "-m",
                                "modules.docs.web_worker",
                                str(folder),
                            ],
                            cwd=str(PROJECT_ROOT),
                            env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=log,
                            stderr=subprocess.STDOUT,
                            start_new_session=True,
                        )
                except OSError as exc:
                    (folder / "status.json").write_text(
                        json.dumps(
                            {
                                "status": "failed",
                                "updated_at": datetime.now(timezone.utc).isoformat(),
                            }
                        ),
                        encoding="utf-8",
                    )
                    raise HTTPException(
                        503, "교재 생성 작업을 시작하지 못했습니다"
                    ) from exc
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        return created_response(job_id)
    finally:
        cleanup_reference_files(saved_references)


@router.get("/api/jobs/{job_id}")
async def textbook_status(request: Request, job_id: str):
    folder = _job_dir(_require_user(request), job_id)
    return JSONResponse(
        {"id": job_id, **_status(folder), "log_tail": _log_tail(folder)},
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/{job_id}")
async def textbook_detail(request: Request, job_id: str):
    user_id = current_user_id(request)
    if user_id is None:
        return login_redirect()
    folder = _job_dir(user_id, job_id)
    job = _summary(folder)
    response = templates.TemplateResponse(
        request=request,
        name="docs/_job.html"
        if request.headers.get("X-Textbooks-Fragment") == "job"
        else "docs/detail.html",
        context={
            "user": await get_user(user_id),
            "csrf_token": get_csrf_token(request),
            "active_page": "textbooks",
            "job": job,
            "log_tail": _log_tail(folder),
            "kst": _kst,
        },
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/{job_id}/download/{filename}")
async def textbook_download(request: Request, job_id: str, filename: str):
    folder = _job_dir(_require_user(request), job_id)
    if filename not in ARTIFACTS:
        raise HTTPException(404, "파일을 찾을 수 없습니다")
    path = folder / "output" / filename
    if not path.is_file():
        raise HTTPException(404, "파일을 찾을 수 없습니다")
    return FileResponse(
        path, filename=filename, headers={"Cache-Control": "private, no-store"}
    )
