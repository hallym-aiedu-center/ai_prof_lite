"""Smoke migration on SQLite without aiosqlite. No network calls."""

import asyncio
import sqlite3
import sys
import types
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Cursor:
    def __init__(self, c):
        self.c = c

    def __await__(self):
        async def v():
            return self

        return v().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        self.c.close()

    async def fetchone(self):
        return self.c.fetchone()

    async def fetchall(self):
        return self.c.fetchall()


class DB:
    def __init__(self, p):
        self.c = sqlite3.connect(p)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")

    def execute(self, s, a=()):
        return Cursor(self.c.execute(s, a))

    async def executescript(self, s):
        self.c.executescript(s)

    async def commit(self):
        self.c.commit()

    async def close(self):
        self.c.close()


with tempfile.TemporaryDirectory() as t:
    fn = str(Path(t) / "test.db")
    c = sqlite3.connect(fn)
    c.executescript("""CREATE TABLE studio_courses (id INTEGER PRIMARY KEY,issuer TEXT NOT NULL,client_id TEXT NOT NULL,deployment_id TEXT NOT NULL,context_id TEXT NOT NULL,title TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(issuer,client_id,deployment_id,context_id));
    CREATE TABLE studio_quizzes(id TEXT PRIMARY KEY,course_pk INTEGER,video_id TEXT,source_lecture_id INT,title TEXT NOT NULL,questions_json TEXT NOT NULL,lineitem_url TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP,UNIQUE(course_pk,source_lecture_id));
    CREATE TABLE studio_quiz_attempts(quiz_id TEXT NOT NULL,course_pk INTEGER NOT NULL,platform_subject TEXT NOT NULL,answers_json TEXT NOT NULL,score REAL NOT NULL,canvas_sync TEXT DEFAULT 'pending',feedback_json TEXT,graded_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(quiz_id,platform_subject));
    CREATE TABLE studio_quiz_links(course_pk INTEGER NOT NULL,resource_link_id TEXT NOT NULL,quiz_id TEXT NOT NULL,lineitem_url TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(course_pk,resource_link_id));""")
    c.execute(
        "INSERT INTO studio_courses(id,issuer,client_id,deployment_id,context_id,title) VALUES(1,?,?,?,?,?)",
        ("issuer", "client", "deployment", "course", "Course"),
    )
    c.execute(
        "INSERT INTO studio_quizzes(id,course_pk,title,questions_json) VALUES(?,?,?,?)",
        ("q1", 1, "Quiz 1", "[]"),
    )
    c.execute(
        "INSERT INTO studio_quiz_attempts(quiz_id,course_pk,platform_subject,answers_json,score,canvas_sync) VALUES(?,?,?,?,?,?)",
        ("q1", 1, "s1", "[0]", 85, "synced"),
    )
    c.execute(
        "INSERT INTO studio_quiz_links(course_pk,resource_link_id,quiz_id) VALUES(?,?,?)",
        (1, "unique-link", "q1"),
    )
    c.commit()
    c.close()

    async def conn():
        return DB(fn)

    stub = types.ModuleType("core.database.client")
    stub.get_connection = conn
    sys.modules["core.database.client"] = stub
    stub2 = types.ModuleType("core.lti.integrations")

    async def ensure_integration_schema():
        pass

    stub2.ensure_integration_schema = ensure_integration_schema
    sys.modules["core.lti.integrations"] = stub2
    from modules.mentorix_studio.schema import ensure_studio_schema

    asyncio.run(ensure_studio_schema())
    asyncio.run(ensure_studio_schema())
    c = sqlite3.connect(fn)
    rows = c.execute(
        "SELECT resource_link_id,score,canvas_sync FROM studio_quiz_module_attempts"
    ).fetchall()
    assert rows == [("unique-link", 85, "pending")], rows
    legacy = c.execute(
        "SELECT quiz_id,score,canvas_sync FROM studio_quiz_attempts"
    ).fetchall()
    assert legacy == [("q1", 85, "synced")], legacy
    c.close()
    print(
        "PASS v16 DB -> v17 idempotent migration: unique link scoped, legacy preserved, score sync marked pending"
    )
