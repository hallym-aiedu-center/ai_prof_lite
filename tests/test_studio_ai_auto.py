"""Automated course binding + publish test (requires project deps)."""

import asyncio
import sqlite3
import sys
import types

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.lti.sessions import Identity, issue_token
from modules.mentorix_studio.repository import upsert_course, list_videos
from modules.mentorix_studio.schema import ensure_studio_schema
from modules.mentorix_studio.ai_jobs import get_or_create_lti_user
from modules.mentorix_studio.routes import router


def test_studio_ai_provision_and_publish(monkeypatch, tmp_path):
    env = {
        "DATABASE_PATH": str(tmp_path / "app.db"),
        "DATA_DIR": str(tmp_path / "data"),
        "LTI_ISSUER": "https://canvas.instructure.com",
        "LTI_CLIENT_ID": "client-1",
        "LTI_DEPLOYMENT_IDS": "deploy-1",
        "LTI_AUTH_URL": "https://sso.canvaslms.com/api/lti/authorize_redirect",
        "LTI_JWKS_URL": "https://sso.canvaslms.com/api/lti/security/jwks",
        "LTI_LAUNCH_URL": "https://studio.example.com/lti/launch",
        "LTI_ALLOWED_FRAME_ANCESTORS": "https://canvas.example.com",
        "LTI_TOKEN_SECRET": "TEST_SECRET__SUPER_LONG_RANDOM_TEST_SECRET_012345",
        "OPENAI_KEY_MODE": "server",
        "SERVER_OPENAI_API_KEY": "dummy-test-key",
        "STUDIO_AI_JOBS_PER_COURSE_DAY": "1",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with sqlite3.connect(env["DATABASE_PATH"]) as db:
        db.executescript("""
            CREATE TABLE users(id INTEGER PRIMARY KEY,email TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL,
                email_verified INTEGER,status TEXT);
            CREATE TABLE user_profiles(user_id INTEGER PRIMARY KEY,name TEXT);
            CREATE TABLE user_settings(user_id INTEGER PRIMARY KEY,language TEXT);
            CREATE TABLE lectures(id INTEGER PRIMARY KEY,user_id INTEGER,status TEXT,progress INTEGER,
                title TEXT,final_video_path TEXT, status_message TEXT,error_message TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
    asyncio.run(ensure_studio_schema())
    teacher = Identity(
        env["LTI_ISSUER"],
        "client-1",
        "deploy-1",
        "course-abc",
        "Course A",
        "prof-1",
        True,
    )
    student = Identity(
        env["LTI_ISSUER"],
        "client-1",
        "deploy-1",
        "course-abc",
        "Course A",
        "student-1",
        False,
    )
    teacher_b = Identity(
        env["LTI_ISSUER"],
        "client-1",
        "deploy-1",
        "course-def",
        "Course B",
        "prof-1",
        True,
    )
    pk_a = asyncio.run(upsert_course(teacher))
    pk_b = asyncio.run(upsert_course(teacher_b))
    uid = asyncio.run(get_or_create_lti_user(teacher))
    assert uid == asyncio.run(get_or_create_lti_user(teacher))
    with sqlite3.connect(env["DATABASE_PATH"]) as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1

    # Avoid expensive AI/media processing in the route smoke test. Prove that
    # route/service fixes the target BEFORE queueing, and that the existing
    # completed-video hook moves the file to exactly that target.
    fake = types.ModuleType("modules.lecture.submission")
    fake.validate_lecture_submission = lambda **kwargs: types.SimpleNamespace(
        title=kwargs["title"]
    )

    async def persist(*, user_id, submission, portrait, reference_files):
        from core.database.client import get_connection

        db = await get_connection()
        try:
            cur = await db.execute(
                "INSERT INTO lectures(user_id,title,status,progress) VALUES(?,?,'queued',0)",
                (user_id, submission.title),
            )
            await db.commit()
            return cur.lastrowid
        finally:
            await db.close()

    fake.persist_lecture_submission = persist
    monkeypatch.setitem(sys.modules, "modules.lecture.submission", fake)

    from modules.mentorix_studio import ai_jobs

    queued = []

    class Queue:
        async def enqueue(self, lecture_id):
            with sqlite3.connect(env["DATABASE_PATH"]) as db:
                assert (
                    db.execute(
                        "SELECT course_pk FROM studio_lecture_targets WHERE lecture_id=?",
                        (lecture_id,),
                    ).fetchone()[0]
                    == pk_a
                )
            queued.append(lecture_id)

    monkeypatch.setattr(ai_jobs, "get_queue", lambda: Queue())

    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        sh = {"Authorization": "Bearer " + issue_token(student)}
        th = {"Authorization": "Bearer " + issue_token(teacher)}
        data = {
            "title": "AI 1주차",
            "topic": "AI foundations",
            "target_duration_minutes": "40",
        }
        files = {"portrait": ("teacher.png", b"dummy portrait", "image/png")}
        assert (
            client.post(
                "/studio/api/ai-jobs", headers=sh, data=data, files=files
            ).status_code
            == 403
        )
        created = client.post("/studio/api/ai-jobs", headers=th, data=data, files=files)
        assert created.status_code == 202, created.text
        lid = created.json()["lecture_id"]
        assert queued == [lid]
        assert (
            client.post(
                "/studio/api/ai-jobs", headers=th, data=data, files=files
            ).status_code
            == 429
        )
        assert (
            client.get("/studio/api/ai-jobs", headers=th).json()["jobs"][0][
                "lecture_id"
            ]
            == lid
        )

    video = tmp_path / "final.mp4"
    video.write_bytes(b"\0\0\0\x18ftypisom" + b"X" * 128)
    with sqlite3.connect(env["DATABASE_PATH"]) as db:
        db.execute(
            "UPDATE lectures SET status='completed', progress=100, final_video_path=? WHERE id=?",
            (str(video), lid),
        )

    from modules.mentorix_studio.auto_publish import publish_finished_lecture

    first_video_id = asyncio.run(publish_finished_lecture(lid))
    assert first_video_id
    assert len(asyncio.run(list_videos(pk_a))) == 1
    assert asyncio.run(list_videos(pk_b)) == []
    assert asyncio.run(publish_finished_lecture(lid)) == first_video_id
    assert len(asyncio.run(list_videos(pk_a))) == 1
