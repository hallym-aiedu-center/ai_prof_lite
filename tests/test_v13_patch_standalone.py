import asyncio
import json
import sqlite3
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
raw = sqlite3.connect(":memory:")
raw.row_factory = sqlite3.Row


class Exec:
    def __init__(self, sql, args):
        self.sql = sql
        self.args = args
        self.cur = None

    def _do(self):
        if self.cur is None:
            self.cur = raw.execute(self.sql, self.args)
        return self

    def __await__(self):
        async def go():
            return self._do()

        return go().__await__()

    async def __aenter__(self):
        return self._do()

    async def __aexit__(self, *args):
        return None

    async def fetchone(self):
        return self.cur.fetchone()

    async def fetchall(self):
        return self.cur.fetchall()


class DB:
    def execute(self, sql, args=()):
        return Exec(sql, args)

    async def executescript(self, sql):
        raw.executescript(sql)

    async def commit(self):
        raw.commit()

    async def rollback(self):
        raw.rollback()

    async def close(self):
        pass


async def get_connection():
    return DB()


client = types.ModuleType("core.database.client")
client.get_connection = get_connection
sys.modules["core.database.client"] = client
integration = types.ModuleType("core.lti.integrations")


async def ensure_integration_schema():
    pass


integration.ensure_integration_schema = ensure_integration_schema
sys.modules["core.lti.integrations"] = integration
from fastapi import HTTPException  # noqa: E402
from modules.mentorix_studio import schema, learning  # noqa: E402
from modules.mentorix_studio.learning import QuizCreate, QuizSubmit  # noqa: E402


async def test():
    await schema.ensure_studio_schema()
    raw.execute(
        "INSERT INTO studio_courses(id,issuer,client_id,deployment_id,context_id,title) VALUES(1,'iss','c','d','ctx','강좌')"
    )
    raw.execute(
        "INSERT INTO studio_videos(id,course_pk,title,original_name,relative_path,bytes,mime,source,created_by,source_lecture_id) VALUES ('v1',1,'AI 1주차','a.mp4','p1',100,'video/mp4','ai','t',501)"
    )
    raw.execute(
        "INSERT INTO studio_videos(id,course_pk,title,original_name,relative_path,bytes,mime,source,created_by,source_lecture_id) VALUES ('v2',1,'AI 2주차','b.mp4','p2',100,'video/mp4','ai','t',502)"
    )
    raw.commit()
    qdata = [
        {
            "question": "객관식",
            "choices": ["A", "B", "C", "D"],
            "answer_index": 1,
            "explanation": "B입니다",
        }
    ]
    qid = await learning.import_generated_quiz(
        course_pk=1, video_id="v1", lecture_id=501, title="1주차", raw_quiz=qdata
    )
    standalone = (
        await learning.create_quiz(1, QuizCreate(title="단독 퀴즈", questions=qdata))
    )["id"]
    _second = (
        await learning.create_quiz(
            1, QuizCreate(title="2주차 퀴즈", video_id="v2", questions=qdata)
        )
    )["id"]
    quizzes = await learning.list_quizzes(1)
    assert {x["module_key"] for x in quizzes} == {"v1", "v2", f"quiz:{standalone}"}
    assert next(x for x in quizzes if x["id"] == qid)["module_key"] == "v1"
    assert all("answer_index" not in item for q in quizzes for item in q["questions"])
    r = await learning.submit_quiz(1, "student1", qid, QuizSubmit(answers=[1]))
    assert r["score"] == 100 and r["correct"] == 1
    retry = await learning.submit_quiz(1, "student1", qid, QuizSubmit(answers=[0]))
    assert retry["score"] == 100 and retry["already_submitted"]
    saved = await learning.quiz_result_for_user(1, "student1", qid)
    assert saved["score"] == 100 and saved["review"][0]["is_correct"] is True
    rawrow = raw.execute(
        "SELECT answers_json,score FROM studio_quiz_attempts WHERE quiz_id=?", (qid,)
    ).fetchone()
    assert json.loads(rawrow["answers_json"]) == [1] and rawrow["score"] == 100
    try:
        await learning.quiz_result_for_user(1, "another-student", qid)
    except HTTPException as e:
        assert e.status_code == 404
    else:
        raise AssertionError("Other learner result leaked")
    assert (await learning.attempts_for_user(1, "student1"))[0]["video_id"] == "v1"
    print(
        "PASS: 3 independent modules, linked quiz, standalone quiz, no leaked answers, 1 attempt, stored result, user isolation"
    )


asyncio.run(test())
