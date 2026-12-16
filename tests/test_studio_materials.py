import asyncio
from dataclasses import replace

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.body_limit import BodyLimitMiddleware
from core.lti.sessions import Identity, issue_token
from core.lti.settings import token_secret
from modules.mentorix_studio.materials import (
    import_lecture_material,
    list_materials,
    material_root,
)
from modules.mentorix_studio.repository import delete_video, upsert_course
from modules.mentorix_studio.routes import router
from modules.mentorix_studio.schema import ensure_studio_schema
from modules.mentorix_studio.storage import video_root
from modules.mentorix_studio.video_links import set_module_video_playlist

MEDIA = b"\x00\x00\x00\x18ftypisom" + b"X" * 128
PDF = b"%PDF-1.7\nlesson notes"


@pytest.fixture
def studio(database, monkeypatch):
    monkeypatch.setenv("LTI_TOKEN_SECRET", "materials-test-secret-" + "x" * 40)
    for name, value in {
        "LTI_ISSUER": "https://canvas.example.com",
        "LTI_CLIENT_ID": "client",
        "LTI_DEPLOYMENT_IDS": "deploy",
        "LTI_AUTH_URL": "https://canvas.example.com/authorize",
        "LTI_JWKS_URL": "https://canvas.example.com/jwks",
        "LTI_LAUNCH_URL": "https://studio.example.com/lti/launch",
        "LTI_ALLOWED_FRAME_ANCESTORS": "https://canvas.example.com",
    }.items():
        monkeypatch.setenv(name, value)
    teacher = Identity(
        "https://canvas.example.com",
        "client",
        "deploy",
        "course",
        "Course",
        "teacher",
        True,
    )
    student = replace(teacher, subject="student", instructor=False)
    other = replace(student, context_id="other")
    asyncio.run(ensure_studio_schema())
    pk = asyncio.run(upsert_course(teacher))
    asyncio.run(upsert_course(other))
    app = FastAPI()
    app.include_router(router)
    app.add_middleware(BodyLimitMiddleware, max_bytes=1024)
    with TestClient(app) as client:
        yield client, teacher, student, other, pk


def auth(identity):
    return {"Authorization": f"Bearer {issue_token(identity)}"}


def upload(client, teacher, materials=None):
    return client.post(
        "/studio/api/videos",
        headers=auth(teacher),
        data={"title": "Lesson"},
        files=[("file", ("lesson.mp4", MEDIA, "video/mp4")), *(materials or [])],
    )


def test_upload_download_and_course_module_isolation(studio):
    client, teacher, student, other, pk = studio
    result = upload(
        client, teacher, [("materials", ("수업자료.pdf", PDF, "application/pdf"))]
    )
    assert result.status_code == 201
    vid = result.json()["id"]
    url = f"/studio/api/videos/{vid}/materials"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=auth(other)).status_code == 404
    materials = client.get(url, headers=auth(student)).json()["materials"]
    assert len(materials) == 1 and materials[0]["name"] == "수업자료.pdf"
    assert "relative_path" not in materials[0]
    mid = materials[0]["id"]
    endpoint = f"{url}/{mid}/download"
    assert client.post(endpoint, headers=auth(other)).status_code == 404
    link = client.post(endpoint, headers=auth(student)).json()["url"]
    downloaded = client.get(link)
    assert downloaded.content == PDF
    assert downloaded.headers["content-disposition"].startswith("attachment;")
    assert downloaded.headers["cache-control"] == "private, no-store"
    assert client.get(link.replace(mid, "wrong-material", 1)).status_code == 401
    module_student = replace(student, resource_link_id="module-A")
    assert client.get(url, headers=auth(module_student)).status_code == 403
    asyncio.run(set_module_video_playlist(pk, "module-A", [vid]))
    assert client.get(url, headers=auth(module_student)).status_code == 200
    module_link = client.post(endpoint, headers=auth(module_student)).json()["url"]
    other_vid = upload(client, teacher).json()["id"]
    asyncio.run(set_module_video_playlist(pk, "module-A", [other_vid]))
    assert client.get(module_link).status_code == 403
    play_link = client.post(
        f"/studio/api/videos/{vid}/play", headers=auth(student)
    ).json()["url"]
    access = play_link.split("access=")[1]
    assert client.get(f"/studio/materials/{mid}?access={access}").status_code == 401
    expired = jwt.decode(link.split("access=")[1], options={"verify_signature": False})
    expired["exp"] = 1
    access = jwt.encode(expired, token_secret(), algorithm="HS256")
    assert client.get(f"/studio/materials/{mid}?access={access}").status_code == 401


def test_attach_limits_and_cleanup(studio, monkeypatch):
    client, teacher, student, other, pk = studio
    vid = upload(client, teacher).json()["id"]
    endpoint = f"/studio/api/videos/{vid}/materials"
    files = [("materials", ("lesson.pdf", PDF, "application/pdf"))]
    assert client.post(endpoint, headers=auth(student), files=files).status_code == 403
    assert client.post(endpoint, headers=auth(other), files=files).status_code == 403
    assert (
        client.post(endpoint, headers=auth(teacher), files=files * 5).status_code == 201
    )
    paths = list(material_root().rglob("*.pdf"))
    assert len(paths) == 5
    assert client.post(endpoint, headers=auth(teacher), files=files).status_code == 422
    assert sorted(material_root().rglob("*.pdf")) == sorted(paths)
    asyncio.run(delete_video(vid, pk))
    assert not list(material_root().rglob("*.pdf"))
    assert not asyncio.run(list_materials(vid))
    monkeypatch.setenv("STUDIO_MAX_MATERIAL_MB", "1")
    oversized = [("materials", ("big.txt", b"X" * (1024 * 1024 + 1), "text/plain"))]
    assert upload(client, teacher, oversized).status_code == 413
    assert not list(video_root().rglob("*.mp4"))
    assert not list(material_root().rglob("*.txt"))


@pytest.mark.parametrize(
    "filename,data,status",
    [
        ("bad.html", b"<script>bad</script>", 415),
        ("bad.pdf", b"fake pdf", 415),
        ("empty.txt", b"", 422),
    ],
)
def test_invalid_materials_do_not_create_video(studio, filename, data, status):
    client, teacher, student, _, _ = studio
    files = [
        ("materials", ("good.pdf", PDF, "application/pdf")),
        ("materials", (filename, data, "application/octet-stream")),
    ]
    assert upload(client, teacher, files).status_code == status
    assert (
        client.get("/studio/api/videos", headers=auth(student)).json()["videos"] == []
    )
    assert not list(video_root().rglob("*.mp4"))
    assert not list(material_root().rglob("*.*"))


def test_generated_ppt_is_copied_once(studio, tmp_path):
    client, teacher, _, _, pk = studio
    vid = upload(client, teacher).json()["id"]
    src = tmp_path / "lecture.pptx"
    src.write_bytes(b"PK\x03\x04slides")
    lecture = {"pptx_path": str(src)}
    asyncio.run(import_lecture_material(vid, pk, lecture))
    asyncio.run(import_lecture_material(vid, pk, lecture))
    assert len(asyncio.run(list_materials(vid))) == 1
    src.unlink()
    material = next(material_root().rglob("*.pptx"))
    assert material.read_bytes() == b"PK\x03\x04slides"


def test_video_insert_failure_cleans_materials(studio, monkeypatch):
    from modules.mentorix_studio import storage

    client, teacher, _, _, _ = studio

    async def fail(**kwargs):
        raise RuntimeError("database failure")

    monkeypatch.setattr(storage, "insert_video", fail)
    with pytest.raises(RuntimeError, match="database failure"):
        upload(client, teacher, [("materials", ("notes.pdf", PDF, "application/pdf"))])
    assert not list(video_root().rglob("*.mp4"))
    assert not list(material_root().rglob("*.pdf"))


def test_body_budget_includes_video_and_materials(monkeypatch):
    monkeypatch.setenv("STUDIO_MAX_VIDEO_MB", "10")
    monkeypatch.setenv("STUDIO_MAX_MATERIAL_MB", "2")
    middleware = BodyLimitMiddleware(None, max_bytes=1)
    for path in ("/studio/api/videos", "/api/studio/v1/courses/course/videos"):
        assert middleware._max_bytes_for({"path": path}) == 21 * 1024 * 1024
    assert (
        middleware._max_bytes_for({"path": "/studio/api/videos/id/materials"})
        == 11 * 1024 * 1024
    )


@pytest.mark.parametrize("registration", ["console", "worker"])
def test_registered_ai_lecture_automatically_includes_ppt(
    studio, make_lecture, tmp_path, monkeypatch, registration
):
    from modules.lecture.repository import update_lecture
    from modules.mentorix_studio import console
    from modules.mentorix_studio.auto_publish import publish_finished_lecture
    from modules.mentorix_studio.repository import set_lecture_target

    client, _, student, _, pk = studio
    lecture_id = asyncio.run(make_lecture())
    source_video = tmp_path / "generated.mp4"
    source_ppt = tmp_path / "generated.pptx"
    source_video.write_bytes(MEDIA)
    source_ppt.write_bytes(b"PK\x03\x04generated slides")
    asyncio.run(
        update_lecture(
            lecture_id,
            status="completed",
            final_video_path=str(source_video),
            pptx_path=str(source_ppt),
        )
    )

    if registration == "worker":
        asyncio.run(set_lecture_target(lecture_id, pk, 1))

        def register():
            return asyncio.run(publish_finished_lecture(lecture_id))
    else:

        async def owned(user_id, course_pk):
            assert user_id == 1 and course_pk == pk

        monkeypatch.setattr(console, "_local_id", lambda request: 1)
        monkeypatch.setattr(console, "_owned_course", owned)
        monkeypatch.setattr(console, "verify_csrf", lambda request, token: None)
        client.app.include_router(console.router)

        def register():
            response = client.post(
                f"/studio/console/api/course/{pk}/publish-ai/{lecture_id}"
            )
            assert response.status_code == 200, response.text
            return response.json()["video_id"]

    video_id = register()
    # Check registration itself, before any student list request can backfill PPT.
    materials = asyncio.run(list_materials(video_id))
    assert len(materials) == 1
    assert register() == video_id
    assert len(asyncio.run(list_materials(video_id))) == 1
    source_ppt.unlink()
    material_id = materials[0]["id"]
    endpoint = f"/studio/api/videos/{video_id}/materials/{material_id}/download"
    download = client.post(endpoint, headers=auth(student))
    assert download.status_code == 200
    assert client.get(download.json()["url"]).content == b"PK\x03\x04generated slides"
