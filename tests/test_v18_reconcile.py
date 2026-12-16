"""Regression for v17 409 submit then 404 result, using sqlite-backed async shim."""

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
        async def self_return():
            return self

        return self_return().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        self.cur.close()

    async def fetchone(self):
        return self.cur.fetchone()

    async def fetchall(self):
        return self.cur.fetchall()


class AsyncDB:
    def __init__(self, p):
        self.con = sqlite3.connect(p)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys=ON")

    def execute(self, s, args=()):
        return AsyncCursor(self.con.execute(s, args))

    async def commit(self):
        self.con.commit()

    async def rollback(self):
        self.con.rollback()

    async def close(self):
        self.con.close()


def db_setup(dbfile):
    c = sqlite3.connect(dbfile)
    c.executescript("""PRAGMA foreign_keys=ON;
    CREATE TABLE studio_courses(id INTEGER PRIMARY KEY);
    CREATE TABLE studio_quizzes(id TEXT PRIMARY KEY, course_pk INTEGER NOT NULL,
      video_id TEXT,title TEXT NOT NULL,questions_json TEXT NOT NULL);
    CREATE TABLE studio_quiz_links(course_pk INT, resource_link_id TEXT, quiz_id TEXT,
      PRIMARY KEY(course_pk,resource_link_id));
    CREATE TABLE studio_course_members(course_pk INT,platform_subject TEXT,
      display_name TEXT,role TEXT);
    CREATE TABLE studio_quiz_link_titles(course_pk INT,resource_link_id TEXT,title TEXT,
      PRIMARY KEY(course_pk,resource_link_id));
    CREATE TABLE studio_quiz_attempts(quiz_id TEXT,course_pk INT,
      platform_subject TEXT,answers_json TEXT,score REAL,graded_at TEXT DEFAULT CURRENT_TIMESTAMP,
      canvas_sync TEXT,feedback_json TEXT,PRIMARY KEY(quiz_id,platform_subject));
    CREATE TABLE studio_quiz_module_attempts(course_pk INT,resource_link_id TEXT,quiz_id TEXT,
      platform_subject TEXT,answers_json TEXT,score REAL,graded_at TEXT DEFAULT CURRENT_TIMESTAMP,
      canvas_sync TEXT,feedback_json TEXT, PRIMARY KEY(course_pk,resource_link_id,platform_subject),
      FOREIGN KEY(course_pk,resource_link_id) REFERENCES studio_quiz_links(course_pk,resource_link_id));
    CREATE TABLE studio_quiz_legacy_resolutions(
      course_pk INT,quiz_id TEXT,platform_subject TEXT,resource_link_id TEXT,
      resolved_by TEXT,resolved_at TEXT DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY(course_pk,quiz_id,platform_subject),
      FOREIGN KEY(course_pk,resource_link_id) REFERENCES studio_quiz_links(course_pk,resource_link_id));
    """)
    c.execute("INSERT INTO studio_courses VALUES(5)")
    questions = [
        {
            "question": "1+1?",
            "choices": ["2", "3", "4", "5"],
            "answer_index": 0,
            "explanation": "2",
        }
    ]
    c.execute(
        "INSERT INTO studio_quizzes VALUES(?,?,?,?,?)",
        ("quiz-X", 5, None, "퀴즈", json.dumps(questions)),
    )
    c.executemany(
        "INSERT INTO studio_quiz_links VALUES(?,?,?)",
        [(5, "link-A", "quiz-X"), (5, "link-B", "quiz-X")],
    )
    c.executemany(
        "INSERT INTO studio_course_members VALUES(?,?,?,?)",
        [(5, "student-1", "홍길동", "learner"), (5, "student-2", "김철수", "learner")],
    )
    c.execute(
        "INSERT INTO studio_quiz_attempts (quiz_id,course_pk,platform_subject,answers_json,score,canvas_sync) VALUES(?,?,?,?,?,?)",
        ("quiz-X", 5, "student-1", "[0]", 100, "pending"),
    )
    c.commit()
    c.close()


async def test(learning):
    submit = learning.QuizSubmit(answers=[1])
    # Existing quiz-wide record blocks ambiguous retake.
    try:
        await learning.quiz_result_for_user(5, "student-1", "quiz-X", "link-A")
        raise AssertionError("legacy grade was incorrectly mapped to module A")
    except HTTPException as exc:
        assert exc.status_code == 404
    # Important regression: no longer a misleading 404 Not Found.
    rows = await learning.list_unassigned_legacy_attempts(5)
    assert (
        len(rows) == 1
        and len(rows[0]["modules"]) == 2
        and rows[0]["student_name"] == "홍길동"
    )
    # Only professor-selected module inherits the old grade, no duplicating it.
    result = await learning.reconcile_legacy_attempt(
        course_pk=5,
        quiz_id="quiz-X",
        subject="student-1",
        resource_link_id="link-A",
        instructor_subject="instructor",
    )
    assert result["status"] == "reconciled"
    again = await learning.reconcile_legacy_attempt(
        course_pk=5,
        quiz_id="quiz-X",
        subject="student-1",
        resource_link_id="link-A",
        instructor_subject="instructor",
    )
    assert again["status"] == "already_reconciled"
    assert not await learning.list_unassigned_legacy_attempts(5)
    saved = await learning.quiz_result_for_user(5, "student-1", "quiz-X", "link-A")
    assert saved["score"] == 100 and saved["already_submitted"]
    try:
        await learning.quiz_result_for_user(5, "student-1", "quiz-X", "link-B")
        raise AssertionError("old grade erroneously shown under module B")
    except HTTPException as e:
        assert e.status_code == 404
    second = await learning.submit_quiz(5, "student-1", "quiz-X", submit, "link-B")
    assert second["score"] == 0
    assert (await learning.quiz_result_for_user(5, "student-1", "quiz-X", "link-B"))[
        "score"
    ] == 0
    retry = await learning.submit_quiz(5, "student-1", "quiz-X", submit, "link-A")
    assert retry["score"] == 100 and retry["already_submitted"]
    try:
        await learning.reconcile_legacy_attempt(
            course_pk=5,
            quiz_id="quiz-X",
            subject="student-1",
            resource_link_id="link-B",
            instructor_subject="instructor",
        )
        raise AssertionError("reconciliation changed target module")
    except HTTPException as e:
        assert e.status_code == 409
    assert (
        await learning.submit_quiz(
            5, "student-2", "quiz-X", learning.QuizSubmit(answers=[0]), "link-B"
        )
    )["score"] == 100
    # v17 already migrated an old attempt when only one module existed,
    # then a second module was added later: it must not become ambiguous.
    db = await sys.modules["core.database.client"].get_connection()
    await db.execute(
        """INSERT INTO studio_quiz_attempts
      (quiz_id,course_pk,platform_subject,answers_json,score,canvas_sync,graded_at)
      VALUES(?,?,?,?,?,?,?)""",
        ("quiz-X", 5, "student-3", "[0]", 100, "pending", "2026-09-09 10:10:10"),
    )
    await db.execute(
        """INSERT INTO studio_quiz_module_attempts
      (course_pk,resource_link_id,quiz_id,platform_subject,answers_json,score,canvas_sync,graded_at)
      VALUES(?,?,?,?,?,?,?,?)""",
        (
            5,
            "link-A",
            "quiz-X",
            "student-3",
            "[0]",
            100,
            "pending",
            "2026-09-09 10:10:10",
        ),
    )
    await db.commit()
    await db.close()
    assert (await learning.submit_quiz(5, "student-3", "quiz-X", submit, "link-B"))[
        "score"
    ] == 0
    db = await sys.modules["core.database.client"].get_connection()
    async with db.execute(
        "SELECT score FROM studio_quiz_attempts WHERE quiz_id=? AND platform_subject=?",
        ("quiz-X", "student-1"),
    ) as cur:
        original = await cur.fetchone()
    await db.close()
    assert original["score"] == 100, "original evidence was altered or deleted"
    grades = await learning.grades_for_teacher(5)
    a = [
        r
        for r in grades
        if r["platform_subject"] == "student-1" and r["resource_link_id"] == "link-A"
    ]
    b = [
        r
        for r in grades
        if r["platform_subject"] == "student-1" and r["resource_link_id"] == "link-B"
    ]
    assert a[0]["score"] == 100 and b[0]["score"] == 0
    print(
        "PASS v19+: 404 for unassigned legacy grades, explicit migration, scoped grades and immutable retry"
    )


with tempfile.TemporaryDirectory() as d:
    dbfile = str(Path(d) / "test.sqlite3")
    db_setup(dbfile)
    stub = types.ModuleType("core.database.client")

    async def get_connection():
        return AsyncDB(dbfile)

    stub.get_connection = get_connection
    sys.modules["core.database.client"] = stub
    from modules.mentorix_studio import learning

    asyncio.run(test(learning))
