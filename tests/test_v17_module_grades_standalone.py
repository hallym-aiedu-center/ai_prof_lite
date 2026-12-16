"""Run with: python tests/test_v17_module_grades_standalone.py
Does not require aiosqlite; uses a sqlite3-backed async test shim. No network.
"""

import asyncio
import json
import sqlite3
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class AsyncCursor:
    def __init__(self, cur):
        self.cur = cur

    def __await__(self):
        async def run():
            return self

        return run().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        self.cur.close()

    async def fetchone(self):
        return self.cur.fetchone()

    async def fetchall(self):
        return self.cur.fetchall()


class AsyncDB:
    def __init__(self, path):
        self.con = sqlite3.connect(path)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys=ON")

    def execute(self, sql, args=()):
        return AsyncCursor(self.con.execute(sql, args))

    async def commit(self):
        self.con.commit()

    async def rollback(self):
        self.con.rollback()

    async def close(self):
        self.con.close()

    async def executescript(self, s):
        self.con.executescript(s)


def main():
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "course.sqlite3")

        def conn():
            return AsyncDB(path)

        async def fake_get_connection():
            return conn()

        stub = types.ModuleType("core.database.client")
        stub.get_connection = fake_get_connection
        sys.modules["core.database.client"] = stub
        from modules.mentorix_studio import learning

        def setup():
            c = sqlite3.connect(path)
            c.executescript("""PRAGMA foreign_keys=ON;
            CREATE TABLE studio_courses(id INTEGER PRIMARY KEY);
            CREATE TABLE studio_quizzes(id TEXT PRIMARY KEY,course_pk INTEGER NOT NULL,video_id TEXT,title TEXT NOT NULL,questions_json TEXT NOT NULL,source_lecture_id INT,lineitem_url TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE studio_quiz_links(course_pk INT NOT NULL,resource_link_id TEXT NOT NULL,quiz_id TEXT NOT NULL,lineitem_url TEXT, PRIMARY KEY(course_pk,resource_link_id));
            CREATE TABLE studio_quiz_link_titles(course_pk INT,resource_link_id TEXT,title TEXT,PRIMARY KEY(course_pk,resource_link_id));
            CREATE TABLE studio_quiz_attempts(quiz_id TEXT NOT NULL,course_pk INT NOT NULL,platform_subject TEXT NOT NULL,answers_json TEXT NOT NULL,score REAL NOT NULL,canvas_sync TEXT DEFAULT 'pending',feedback_json TEXT, graded_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(quiz_id,platform_subject));
            CREATE TABLE studio_quiz_module_attempts(course_pk INT NOT NULL,resource_link_id TEXT NOT NULL,quiz_id TEXT NOT NULL,platform_subject TEXT NOT NULL,answers_json TEXT NOT NULL,score REAL NOT NULL,canvas_sync TEXT DEFAULT 'pending',feedback_json TEXT,graded_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(course_pk,resource_link_id,platform_subject),FOREIGN KEY(course_pk,resource_link_id) REFERENCES studio_quiz_links(course_pk,resource_link_id));
            CREATE TABLE studio_course_members(course_pk INT,platform_subject TEXT,display_name TEXT,role TEXT);
            """)
            qs = [
                {
                    "question": "Q1",
                    "choices": ["right", "wrong1", "wrong2", "wrong3"],
                    "answer_index": 0,
                    "explanation": "Answer is first",
                }
            ]
            c.execute("INSERT INTO studio_courses VALUES(5)")
            c.execute(
                "INSERT INTO studio_quizzes(id,course_pk,title,questions_json) VALUES(?,?,?,?)",
                ("quiz-X", 5, "클라우드 퀴즈", json.dumps(qs)),
            )
            c.executemany(
                "INSERT INTO studio_quiz_links(course_pk,resource_link_id,quiz_id) VALUES(?,?,?)",
                [(5, "module-A", "quiz-X"), (5, "module-B", "quiz-X")],
            )
            c.executemany(
                "INSERT INTO studio_course_members VALUES(?,?,?,?)",
                [(5, "s1", "학생 하나", "learner"), (5, "s2", "학생 둘", "learner")],
            )
            c.commit()
            c.close()

        setup()

        async def checks():
            a = await learning.submit_quiz(
                5, "s1", "quiz-X", learning.QuizSubmit(answers=[0]), "module-A"
            )
            b = await learning.submit_quiz(
                5, "s1", "quiz-X", learning.QuizSubmit(answers=[1]), "module-B"
            )
            assert a["score"] == 100.0 and b["score"] == 0.0
            assert (await learning.quiz_result_for_user(5, "s1", "quiz-X", "module-A"))[
                "score"
            ] == 100
            assert (await learning.quiz_result_for_user(5, "s1", "quiz-X", "module-B"))[
                "score"
            ] == 0
            assert len(await learning.attempts_for_user(5, "s1", "module-A")) == 1
            retry = await learning.submit_quiz(
                5, "s1", "quiz-X", learning.QuizSubmit(answers=[1]), "module-A"
            )
            assert retry["score"] == 100 and retry["already_submitted"]
            await learning.save_quiz_feedback(
                5, "s1", "quiz-X", [0], {"summary": "nice"}, "module-A"
            )
            assert (await learning.quiz_result_for_user(5, "s1", "quiz-X", "module-A"))[
                "feedback"
            ] == {"summary": "nice"}
            assert (await learning.quiz_result_for_user(5, "s1", "quiz-X", "module-B"))[
                "feedback"
            ] is None
            grades = await learning.grades_for_teacher(5)
            a1 = next(
                g
                for g in grades
                if g["platform_subject"] == "s1" and g["resource_link_id"] == "module-A"
            )
            b1 = next(
                g
                for g in grades
                if g["platform_subject"] == "s1" and g["resource_link_id"] == "module-B"
            )
            a2 = next(
                g
                for g in grades
                if g["platform_subject"] == "s2" and g["resource_link_id"] == "module-A"
            )
            assert (
                a1["score"] == 100
                and b1["score"] == 0
                and a2["score"] is None
                and a2["status"] == "미응시"
            )
            print(
                "PASS module A and B separate grades; retake blocked; feedback scoped; teacher grid includes absent student"
            )
            db = await fake_get_connection()
            await db.execute(
                "INSERT INTO studio_quiz_attempts (quiz_id,course_pk,platform_subject,answers_json,score) VALUES (?,?,?,?,?)",
                ("quiz-X", 5, "s2", "[0]", 100),
            )
            await db.commit()
            await db.close()
            fresh = await learning.submit_quiz(
                5, "s2", "quiz-X", learning.QuizSubmit(answers=[0]), "module-A"
            )
            assert fresh["score"] == 100 and not fresh.get("already_submitted", False)
            print(
                "PASS legacy attempt preserved while a new module gets its own result"
            )

        asyncio.run(checks())


if __name__ == "__main__":
    main()
