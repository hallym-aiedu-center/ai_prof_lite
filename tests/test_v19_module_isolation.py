"""Self-contained regressions: legacy vs module attempts, idempotency, video binding."""

import asyncio
import json
import sqlite3
import sys
import tempfile
import types
from pathlib import Path
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class AsyncCursor:
    def __init__(self, cur):
        self.cur = cur

    def __await__(self):
        async def go():
            return self

        return go().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.cur.close()

    async def fetchone(self):
        return self.cur.fetchone()

    async def fetchall(self):
        return self.cur.fetchall()


class AsyncDB:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")

    def execute(self, query, args=()):
        return AsyncCursor(self.conn.execute(query, args))

    async def commit(self):
        self.conn.commit()

    async def rollback(self):
        self.conn.rollback()

    async def close(self):
        self.conn.close()


def setup(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
      PRAGMA foreign_keys=ON;
      CREATE TABLE studio_courses(id INTEGER PRIMARY KEY);
      CREATE TABLE studio_quizzes(id TEXT PRIMARY KEY, course_pk INT,video_id TEXT,title TEXT,questions_json TEXT);
      CREATE TABLE studio_quiz_links(course_pk INT,resource_link_id TEXT,quiz_id TEXT,
        PRIMARY KEY(course_pk,resource_link_id));
      CREATE TABLE studio_quiz_attempts(quiz_id TEXT,course_pk INT,platform_subject TEXT,
        answers_json TEXT,score REAL,graded_at TEXT DEFAULT CURRENT_TIMESTAMP,canvas_sync TEXT,
        feedback_json TEXT,PRIMARY KEY(quiz_id,platform_subject));
      CREATE TABLE studio_quiz_module_attempts(course_pk INT,resource_link_id TEXT,
        quiz_id TEXT,platform_subject TEXT,answers_json TEXT,score REAL,
        graded_at TEXT DEFAULT CURRENT_TIMESTAMP,canvas_sync TEXT,feedback_json TEXT,
        PRIMARY KEY(course_pk,resource_link_id,platform_subject),
        FOREIGN KEY(course_pk,resource_link_id) REFERENCES studio_quiz_links(course_pk,resource_link_id));
      CREATE TABLE studio_video_links(course_pk INT,resource_link_id TEXT,video_id TEXT,
        PRIMARY KEY(course_pk,resource_link_id));
      CREATE TABLE studio_video_module_items(course_pk INT,resource_link_id TEXT,video_id TEXT,
        position INT NOT NULL DEFAULT 0,created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(course_pk,resource_link_id,video_id));
    """)
    conn.execute("INSERT INTO studio_courses VALUES(5)")
    q = [
        {
            "question": "1+1",
            "choices": ["2", "3", "4", "5"],
            "answer_index": 0,
            "explanation": "2",
        }
    ]
    conn.execute(
        "INSERT INTO studio_quizzes VALUES(?,?,?,?,?)",
        ("quiz-X", 5, None, "퀴즈", json.dumps(q)),
    )
    conn.executemany(
        "INSERT INTO studio_quiz_links VALUES(?,?,?)",
        [(5, "quiz-link-A", "quiz-X"), (5, "quiz-link-B", "quiz-X")],
    )
    conn.execute(
        "INSERT INTO studio_quiz_attempts (quiz_id,course_pk,platform_subject,answers_json,score,canvas_sync) VALUES(?,?,?,?,?,?)",
        ("quiz-X", 5, "learner-1", "[0]", 100, "pending"),
    )
    conn.commit()
    conn.close()


async def verify(learning, videos):
    # Legacy history with unclear origin must never prevent each NEW module attempt.
    a = await learning.submit_quiz(
        5, "learner-1", "quiz-X", learning.QuizSubmit(answers=[0]), "quiz-link-A"
    )
    b = await learning.submit_quiz(
        5, "learner-1", "quiz-X", learning.QuizSubmit(answers=[1]), "quiz-link-B"
    )
    assert a["score"] == 100 and b["score"] == 0
    assert (
        await learning.quiz_result_for_user(5, "learner-1", "quiz-X", "quiz-link-A")
    )["score"] == 100
    assert (
        await learning.quiz_result_for_user(5, "learner-1", "quiz-X", "quiz-link-B")
    )["score"] == 0
    # Attempt to tamper by submitting another answer never changes first score.
    retry = await learning.submit_quiz(
        5, "learner-1", "quiz-X", learning.QuizSubmit(answers=[1]), "quiz-link-A"
    )
    assert retry["already_submitted"] and retry["score"] == 100
    # Historical unscoped record is NOT deleted or attached to random module.
    db = await sys.modules["core.database.client"].get_connection()
    async with db.execute(
        "SELECT score FROM studio_quiz_attempts WHERE quiz_id=? AND platform_subject=?",
        ("quiz-X", "learner-1"),
    ) as cur:
        historical = await cur.fetchone()
    await db.close()
    assert historical["score"] == 100
    # Video selections isolated despite shared course, app and Client ID.
    await videos.bind_video_resource(5, "video-A", "video-link-A")
    await videos.bind_video_resource(5, "video-B", "video-link-B")
    assert await videos.lookup_linked_video(5, "video-link-A") == "video-A"
    assert await videos.lookup_linked_video(5, "video-link-B") == "video-B"
    await videos.verify_video_resource(5, "video-A", "video-link-A")
    try:
        await videos.verify_video_resource(5, "video-B", "video-link-A")
        raise AssertionError("cross-module video access succeeded")
    except HTTPException as exc:
        assert exc.status_code == 403
    try:
        await videos.bind_video_resource(5, "video-B", "video-link-A")
        raise AssertionError("rebound video link")
    except HTTPException as exc:
        assert exc.status_code == 409
    assert await videos.lookup_linked_video(5, "video-link-A") == "video-A"
    print(
        "PASS: legacy 409 escape, independent module grades, immutable retake, separate videos and cross-module denial"
    )


with tempfile.TemporaryDirectory() as tmp:
    dbfile = str(Path(tmp) / "db.sqlite")
    setup(dbfile)
    stub = types.ModuleType("core.database.client")

    async def get_connection():
        return AsyncDB(dbfile)

    stub.get_connection = get_connection
    sys.modules["core.database.client"] = stub
    rep = types.ModuleType("modules.mentorix_studio.repository")

    async def get_video(video_id, course_pk):
        if course_pk != 5 or video_id not in ("video-A", "video-B"):
            raise HTTPException(404)
        return {"id": video_id, "course_pk": 5}

    rep.get_video = get_video
    sys.modules["modules.mentorix_studio.repository"] = rep
    from modules.mentorix_studio import learning, video_links

    asyncio.run(verify(learning, video_links))
