"""Course ownership, deletion protections, and cached video previews."""

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest
import httpx
from fastapi import FastAPI, HTTPException, Request
from lxml import html
from PIL import Image
from starlette.responses import Response

from core.database.client import get_connection
from core.lti.integrations import ensure_integration_schema
from core.security_headers import SecurityHeadersMiddleware
from modules.mentorix_studio import console, thumbnails
from modules.mentorix_studio.learning import delete_quiz
from modules.mentorix_studio.repository import delete_video, get_video, insert_video
from modules.mentorix_studio.schema import ensure_studio_schema
from modules.mentorix_studio.storage import video_root, video_thumbnail_path


async def execute(sql, parameters=()):
    db = await get_connection()
    try:
        await db.execute(sql, parameters)
        await db.commit()
    finally:
        await db.close()


async def rows(sql):
    db = await get_connection()
    try:
        async with db.execute(sql) as cursor:
            return [dict(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


@pytest.fixture
async def library(database, tmp_path):
    await ensure_studio_schema()
    await ensure_integration_schema()
    await execute(
        "INSERT INTO users(id,email,password_hash) VALUES(2,'other@example.test','unused')"
    )
    for number in (1, 2):
        await execute(
            """INSERT INTO lti_integrations(user_id,issuer,client_id,deployment_ids,
               auth_url,jwks_url,launch_url,allowed_frame_ancestors)
               VALUES(?,?,'client','deploy','auth','jwks','launch','origin')""",
            (number, f"https://canvas{number}.example.test"),
        )
        await execute(
            """INSERT INTO studio_courses(id,issuer,client_id,deployment_id,context_id,title)
               VALUES(?,?,'client','deploy',?,'Course')""",
            (number, f"https://canvas{number}.example.test", str(number)),
        )
    media = video_root() / "1/video.mp4"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"private copy")
    original = tmp_path / "original.mp4"
    original.write_bytes(b"original")
    await insert_video(
        course_pk=1,
        title="Video",
        original_name="original.mp4",
        relative_path="1/video.mp4",
        nbytes=12,
        mime="video/mp4",
        source="ai",
        created_by="local-user:1",
        source_lecture_id=99,
        video_id="video",
    )
    await execute(
        "INSERT INTO studio_quizzes(id,course_pk,video_id,title,questions_json) VALUES('quiz',1,'video','Quiz','[]')"
    )
    await execute(
        "INSERT INTO studio_video_progress(course_pk,video_id,platform_subject) VALUES(1,'video','student')"
    )
    return media, original


def request(user=1, csrf="valid"):
    return Request(
        {
            "type": "http",
            "method": "DELETE",
            "path": "/studio/console",
            "query_string": b"",
            "headers": [(b"x-csrf-token", csrf.encode())],
            "session": {"user_id": user, "csrf_token": "valid"},
        }
    )


async def test_video_delete_retains_original_and_quiz(library):
    media, original = library
    preview = video_thumbnail_path("1/video.mp4")
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"preview")
    await console.owned_video_delete(request(), 1, "video")
    assert not media.exists() and not preview.exists()
    assert original.read_bytes() == b"original"
    assert not await rows("SELECT * FROM studio_videos")
    assert not await rows("SELECT * FROM studio_video_progress")
    assert (await rows("SELECT video_id FROM studio_quizzes"))[0]["video_id"] is None


@pytest.mark.parametrize(
    "user,course,csrf,status",
    [
        (None, 1, "valid", 401),
        (2, 1, "valid", 404),
        (1, 2, "valid", 404),
        (1, 1, "wrong", 403),
    ],
)
async def test_video_delete_rejects_unowned_or_missing_csrf(
    library, user, course, csrf, status
):
    with pytest.raises(HTTPException) as failure:
        await console.owned_video_delete(request(user, csrf), course, "video")
    assert failure.value.status_code == status
    assert library[0].is_file()
    assert await get_video("video", 1)


@pytest.mark.parametrize("link", ["legacy", "playlist", "quiz-lineitem", "quiz-link"])
async def test_video_delete_protects_canvas_links(library, link):
    if link == "legacy":
        await execute(
            "INSERT INTO studio_video_links(course_pk,resource_link_id,video_id) VALUES(1,'module','video')"
        )
    elif link == "playlist":
        await execute(
            "INSERT INTO studio_video_module_items(course_pk,resource_link_id,video_id) VALUES(1,'module','video')"
        )
    elif link == "quiz-lineitem":
        await execute(
            "UPDATE studio_quizzes SET lineitem_url='https://canvas.example.test/assignment' WHERE id='quiz'"
        )
    else:
        await execute(
            "INSERT INTO studio_quiz_links(course_pk,resource_link_id,quiz_id) VALUES(1,'module','quiz')"
        )
    with pytest.raises(HTTPException) as failure:
        await delete_video("video", 1)
    assert failure.value.status_code == 409
    assert library[0].is_file()
    assert await get_video("video", 1)


async def test_missing_media_entry_can_be_deleted(library):
    library[0].unlink()
    await delete_video("video", 1)
    assert not await rows("SELECT * FROM studio_videos")


async def test_quiz_delete_remains_course_scoped(library):
    with pytest.raises(HTTPException) as failure:
        await delete_quiz(2, "quiz")
    assert failure.value.status_code == 404
    await console.owned_quiz_delete(request(), 1, "quiz")
    assert not await rows("SELECT * FROM studio_quizzes")
    assert library[0].is_file()


@pytest.mark.parametrize("protection", ["assignment", "attempt"])
async def test_quiz_delete_keeps_existing_protections(library, protection):
    if protection == "assignment":
        await execute(
            "UPDATE studio_quizzes SET lineitem_url='https://canvas.example.test/assignment' WHERE id='quiz'"
        )
    else:
        await execute(
            "INSERT INTO studio_quiz_attempts(quiz_id,course_pk,platform_subject,answers_json,score) VALUES('quiz',1,'student','[]',100)"
        )
    with pytest.raises(HTTPException) as failure:
        await console.owned_quiz_delete(request(), 1, "quiz")
    assert failure.value.status_code == 409
    assert await rows("SELECT * FROM studio_quizzes")


async def test_thumbnail_uses_first_slide_and_cache(library, tmp_path, monkeypatch):
    slide = tmp_path / "slide.png"
    Image.new("RGB", (1280, 720), "blue").save(slide)
    calls = []

    async def stage(lecture, name):
        calls.append((lecture, name))
        return {"outputs": {"pngs": [str(slide)]}}

    monkeypatch.setattr(thumbnails, "get_stage", stage)
    result = await console.owned_video_thumbnail(request(), 1, "video")
    assert result.media_type == "image/jpeg"
    assert result.headers["cache-control"] == "private, no-cache"
    with Image.open(result.path) as preview:
        assert preview.size == (480, 270)
    again = await console.owned_video_thumbnail(request(), 1, "video")
    assert Path(again.path) == Path(result.path)
    assert calls == [(99, "slides")]


@pytest.mark.parametrize(
    "user,course,status", [(None, 1, 401), (2, 1, 404), (1, 2, 404)]
)
async def test_thumbnail_checks_owner_and_video_scope(library, user, course, status):
    with pytest.raises(HTTPException) as failure:
        await console.owned_video_thumbnail(request(user), course, "video")
    assert failure.value.status_code == status


async def test_uploaded_video_thumbnail_is_generated_once(library, monkeypatch):
    calls = []

    async def process(command, timeout):
        calls.append(command)
        await asyncio.sleep(0)
        Image.new("RGB", (480, 270), "red").save(command[-1], "JPEG")

    monkeypatch.setattr(thumbnails, "run_process", process)
    monkeypatch.setattr(thumbnails, "_slots", asyncio.Semaphore(2))
    video = await get_video("video", 1)
    video["source_lecture_id"] = None
    first, second = await asyncio.gather(
        thumbnails.video_thumbnail(video), thumbnails.video_thumbnail(video)
    )
    assert first == second and first.is_file()
    assert len(calls) == 1
    assert not list(first.parent.glob(".*.jpg"))


async def test_bad_video_thumbnail_cleans_temporary_file(library, monkeypatch):
    async def process(command, timeout):
        Path(command[-1]).write_bytes(b"incomplete")
        raise RuntimeError("invalid video")

    monkeypatch.setattr(thumbnails, "run_process", process)
    video = await get_video("video", 1)
    video["source_lecture_id"] = None
    with pytest.raises(HTTPException) as failure:
        await thumbnails.video_thumbnail(video)
    assert failure.value.status_code == 404
    preview = video_thumbnail_path("1/video.mp4")
    assert not preview.exists()
    assert not list(preview.parent.glob(".*.jpg"))


@pytest.mark.skipif(
    shutil.which(thumbnails.FFMPEG_BIN) is None, reason="FFmpeg is unavailable"
)
async def test_real_uploaded_video_thumbnail(library):
    subprocess.run(
        [
            thumbnails.FFMPEG_BIN,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=640x360:d=0.3",
            "-c:v",
            "mpeg4",
            "-threads",
            "1",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(library[0]),
        ],
        check=True,
        timeout=15,
    )
    video = await get_video("video", 1)
    video["source_lecture_id"] = None
    result = await thumbnails.video_thumbnail(video)
    with Image.open(result) as preview:
        assert preview.size == (480, 270)
        assert preview.getpixel((240, 135))[2] > 200


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_console_confirmation_preview_and_selection_behaviour():
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        ["node", str(root / "tests/studio_console_management.cjs")],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.parametrize(
    "path,media", [("/studio/console", "'self' blob:"), ("/lectures", "'self'")]
)
async def test_local_file_preview_csp_is_scoped_to_console(path, media):
    middleware = SecurityHeadersMiddleware(lambda scope, receive, send: None)

    async def call_next(request):
        return Response()

    response = await middleware.dispatch(
        Request({"type": "http", "path": path, "headers": []}), call_next
    )
    assert f"media-src {media};" in response.headers["content-security-policy"]
    assert "script-src-attr 'none'" in response.headers["content-security-policy"]


async def test_bad_cache_is_rebuilt_outside_media_directory(library, monkeypatch):
    target = video_thumbnail_path("1/video.mp4")
    target.parent.mkdir(parents=True)
    target.write_bytes(b"broken cached image")
    calls = []

    async def process(command, timeout):
        calls.append(command)
        assert Path(command[-1]).parent == target.parent
        assert Path(command[-1]).parent != library[0].parent
        Image.new("RGB", (480, 270), "blue").save(command[-1], "JPEG")

    monkeypatch.setattr(thumbnails, "run_process", process)
    video = await get_video("video", 1)
    video["source_lecture_id"] = None
    result = await thumbnails.video_thumbnail(video)
    assert result == target and len(calls) == 1
    with Image.open(result) as image:
        image.verify()


async def test_console_http_labels_and_private_thumbnail(library, monkeypatch):
    async def process(command, timeout):
        Image.new("RGB", (480, 270), "blue").save(command[-1], "JPEG")

    monkeypatch.setattr(thumbnails, "run_process", process)
    app = FastAPI()

    @app.middleware("http")
    async def local_session(request, call_next):
        request.scope["session"] = {"user_id": 1, "csrf_token": "valid"}
        return await call_next(request)

    app.include_router(console.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        page = await client.get("/studio/console?course_id=1")
        assert page.status_code == 200
        assert "현재 페이지 선택" in page.text and "선택 삭제" in page.text
        assert (
            "studio.select_all" not in page.text
            and "studio.delete_selected" not in page.text
        )
        assert (
            "brand-theme.css?v=" in page.text
            and "mentorix_console_v8.js?v=" in page.text
        )
        image = await client.get("/studio/console/api/course/1/video/video/thumbnail")
        assert image.status_code == 200
        assert image.headers["content-type"] == "image/jpeg"
        assert image.content.startswith(b"\xff\xd8")
        unowned = await client.get("/studio/console/api/course/2/video/video/thumbnail")
        assert unowned.status_code == 404


@pytest.mark.parametrize("kind", ["video", "quiz"])
async def test_empty_launched_link_sets_console_tabs_from_verified_kind(library, kind):
    from core.lti.sessions import Identity
    from modules.mentorix_studio.repository import record_launched_resource_link

    identity = Identity(
        "https://canvas1.example.test",
        "client",
        "deploy",
        "1",
        "Course",
        "teacher",
        True,
        resource_link_id="empty-module",
        mode=kind,
    )
    await record_launched_resource_link(1, identity, "Empty module")
    page_request = request()
    # An unsigned mode parameter must not override the stored launch kind.
    opposite = "quiz" if kind == "video" else "video"
    page_request.scope["query_string"] = (
        f"resource_link_id=empty-module&mode={opposite}".encode()
    )
    response = await console.console_home(page_request, course_id=1)
    document = html.fromstring(response.body)
    assert document.get_element_by_id("local-studio").get("data-mode") == kind
    visible = document.xpath("//*[@role='tablist']/button[not(@hidden)]/@data-panel")
    assert visible == (
        ["quiz-library", "quizzes", "students"]
        if kind == "quiz"
        else ["videos", "publish", "students"]
    )


async def test_console_kind_fallback_for_legacy_and_unregistered_resources(library):
    await execute(
        "INSERT INTO studio_video_links(course_pk,resource_link_id,video_id) VALUES(1,'old-video','video')"
    )
    await execute(
        "INSERT INTO studio_quiz_links(course_pk,resource_link_id,quiz_id) VALUES(1,'old-quiz','quiz')"
    )
    await execute(
        "INSERT INTO studio_quiz_link_titles(course_pk,resource_link_id,title) VALUES(1,'old-empty-quiz','Empty quiz')"
    )
    await execute(
        "INSERT INTO studio_resource_links(course_pk,resource_link_id,kind) VALUES(1,'old-quiz','video')"
    )
    links = (await console._links_for_courses([1]))[1]
    assert {link["resource_link_id"]: link["kind"] for link in links} == {
        "old-video": "video",
        "old-quiz": "video",
        "old-empty-quiz": "quiz",
    }
    await execute("DELETE FROM studio_resource_links")
    links = (await console._links_for_courses([1]))[1]
    assert (
        next(link["kind"] for link in links if link["resource_link_id"] == "old-quiz")
        == "quiz"
    )
    await execute("DELETE FROM studio_video_links")
    await execute("DELETE FROM studio_quiz_links")
    await execute("DELETE FROM studio_quiz_link_titles")
    response = await console.console_home(request(), course_id=1)
    assert (
        html.fromstring(response.body)
        .get_element_by_id("local-studio")
        .get("data-mode")
        == "video"
    )
