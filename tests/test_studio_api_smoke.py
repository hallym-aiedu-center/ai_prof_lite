"""Course-scoped API smoke test with isolated SQLite database."""

import asyncio
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.lti.sessions import Identity, issue_token
from modules.mentorix_studio.repository import upsert_course
from modules.mentorix_studio.routes import router
from modules.mentorix_studio.schema import ensure_studio_schema


def test_course_scope_upload_play_and_revocation(monkeypatch, tmp_path):
    config = {
        "DATABASE_PATH": str(tmp_path / "smoke.db"),
        "DATA_DIR": str(tmp_path / "video_data"),
        "LTI_ISSUER": "https://canvas.instructure.com",
        "LTI_CLIENT_ID": "client-1",
        "LTI_DEPLOYMENT_IDS": "deploy-1",
        "LTI_AUTH_URL": "https://sso.canvaslms.com/api/lti/authorize_redirect",
        "LTI_JWKS_URL": "https://sso.canvaslms.com/api/lti/security/jwks",
        "LTI_LAUNCH_URL": "https://studio.example.com/lti/launch",
        "LTI_ALLOWED_FRAME_ANCESTORS": "https://canvas.example.com",
        "LTI_TOKEN_SECRET": "A_TEST_SECRET_LONGER_THAN_THIRTY_TWO_CHARACTERS_ONLY",
    }
    for key, value in config.items():
        monkeypatch.setenv(key, value)
    with sqlite3.connect(config["DATABASE_PATH"]) as db:
        db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        db.execute(
            "CREATE TABLE lectures (id INTEGER PRIMARY KEY, user_id INTEGER, status TEXT, final_video_path TEXT, title TEXT)"
        )
    asyncio.run(ensure_studio_schema())
    instructor = Identity(
        config["LTI_ISSUER"],
        "client-1",
        "deploy-1",
        "context-123",
        "AI 개론",
        "teacher-1",
        True,
    )
    student = Identity(
        config["LTI_ISSUER"],
        "client-1",
        "deploy-1",
        "context-123",
        "AI 개론",
        "student-1",
        False,
    )
    other = Identity(
        config["LTI_ISSUER"],
        "client-1",
        "deploy-1",
        "context-999",
        "다른 강좌",
        "teacher-1",
        True,
    )
    asyncio.run(upsert_course(instructor))
    asyncio.run(upsert_course(other))
    app = FastAPI()
    app.include_router(router)
    media = b"\x00\x00\x00\x18ftypisom" + b"X" * 128
    with TestClient(app) as client:
        th = {"Authorization": f"Bearer {issue_token(instructor)}"}
        sh = {"Authorization": f"Bearer {issue_token(student)}"}
        created = client.post("/studio/api/keys", headers=th, json={"label": "테스트"})
        assert created.status_code == 201
        key, key_id = created.json()["token"], created.json()["id"]
        forbidden = client.post(
            "/studio/api/videos",
            headers=sh,
            files={"file": ("video.mp4", media, "video/mp4")},
        )
        assert forbidden.status_code == 403
        wrong_course = client.post(
            "/api/studio/v1/courses/context-999/videos",
            headers={"Authorization": f"Bearer {key}"},
            files={"file": ("video.mp4", media, "video/mp4")},
        )
        assert wrong_course.status_code == 401
        created = client.post(
            "/api/studio/v1/courses/context-123/videos",
            headers={"Authorization": f"Bearer {key}"},
            files={"file": ("video.mp4", media, "video/mp4")},
            data={"title": "01강"},
        )
        assert created.status_code == 201
        video_id = created.json()["id"]
        assert len(client.get("/studio/api/videos", headers=sh).json()["videos"]) == 1
        playback = client.post(f"/studio/api/videos/{video_id}/play", headers=sh)
        assert playback.status_code == 200
        stream = client.get(playback.json()["url"], headers={"Range": "bytes=0-15"})
        assert stream.status_code == 206 and stream.content == media[:16]
        assert (
            client.delete(f"/studio/api/keys/{key_id}", headers=th).status_code == 204
        )
        revoked = client.post(
            "/api/studio/v1/courses/context-123/videos",
            headers={"Authorization": f"Bearer {key}"},
            files={"file": ("video.mp4", media, "video/mp4")},
        )
        assert revoked.status_code == 401
