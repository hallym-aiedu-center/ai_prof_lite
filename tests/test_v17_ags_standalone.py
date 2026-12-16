"""Run with: python tests/test_v17_ags_standalone.py; all Canvas HTTP mocked."""

import asyncio
import json
import sqlite3
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Cursor:
    def __init__(self, c):
        self.c = c

    def __await__(self):
        async def value():
            return self

        return value().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.c.close()

    async def fetchone(self):
        return self.c.fetchone()


class DB:
    def __init__(self, path):
        self.c = sqlite3.connect(path)
        self.c.row_factory = sqlite3.Row

    def execute(self, sql, args=()):
        return Cursor(self.c.execute(sql, args))

    async def close(self):
        self.c.close()

    async def commit(self):
        self.c.commit()


with tempfile.TemporaryDirectory() as temp:
    path = str(Path(temp) / "ags.db")
    c = sqlite3.connect(path)
    c.executescript("""CREATE TABLE studio_quizzes(id TEXT PRIMARY KEY,course_pk INT, title TEXT,lineitem_url TEXT);
      CREATE TABLE studio_quiz_links(course_pk INT,resource_link_id TEXT,quiz_id TEXT,lineitem_url TEXT,PRIMARY KEY(course_pk,resource_link_id));
      CREATE TABLE studio_quiz_module_attempts(course_pk INT,resource_link_id TEXT,quiz_id TEXT,platform_subject TEXT,score REAL,canvas_sync TEXT,PRIMARY KEY(course_pk,resource_link_id,platform_subject));""")
    c.execute(
        "INSERT INTO studio_quizzes VALUES(?,?,?,?)",
        (
            "q",
            5,
            "Test quiz",
            "https://canvas-lms.mentorix.kr/api/lti/courses/5/line_items/old",
        ),
    )
    c.executemany(
        "INSERT INTO studio_quiz_links VALUES(?,?,?,?)",
        [
            (
                5,
                "link-A",
                "q",
                "https://canvas-lms.mentorix.kr/api/lti/courses/5/line_items/old",
            ),
            (
                5,
                "link-B",
                "q",
                "https://canvas-lms.mentorix.kr/api/lti/courses/5/line_items/old",
            ),
        ],
    )
    c.executemany(
        "INSERT INTO studio_quiz_module_attempts VALUES(?,?,?,?,?,?)",
        [
            (5, "link-A", "q", "student", 100, "pending"),
            (5, "link-B", "q", "student", 20, "pending"),
        ],
    )
    c.commit()
    c.close()

    async def get_conn():
        return DB(path)

    stub = types.ModuleType("core.database.client")
    stub.get_connection = get_conn
    sys.modules["core.database.client"] = stub
    from modules.mentorix_studio import ags_links

    async def config(course_pk):
        return {
            "lineitems_url": "https://canvas-lms.mentorix.kr/api/lti/courses/5/line_items",
            "scopes_json": json.dumps([ags_links.LINE, ags_links.SCORE]),
        }

    async def token(config, scopes):
        return "fake-token"

    ags_links._ags_for_course = config
    ags_links._get_access_token = token
    import httpx

    calls = []

    class Response:
        def __init__(self, method, body):
            self.method = method
            self.body = body

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "id": f"https://canvas-lms.mentorix.kr/api/lti/courses/5/line_items/{len([x for x in calls if x[0] == 'post-lineitem'])}"
            }

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def post(self, url, json=None, headers=None):
            calls.append(
                (
                    "post-lineitem" if url.endswith("line_items") else "post-score",
                    url,
                    json,
                )
            )
            return Response("POST", json)

    httpx.AsyncClient = Client

    async def checks():
        url_a = await ags_links.ensure_quiz_link_lineitem(5, "q", "link-A")
        url_b = await ags_links.ensure_quiz_link_lineitem(5, "q", "link-B")
        assert url_a != url_b
        items = [x[2]["resourceId"] for x in calls if x[0] == "post-lineitem"]
        assert items[0] != items[1], items
        await ags_links.send_quiz_link_score(5, "q", "link-A", "student")
        await ags_links.send_quiz_link_score(5, "q", "link-B", "student")
        scores = [x[2]["scoreGiven"] for x in calls if x[0] == "post-score"]
        assert scores == [100, 20], scores
        print(
            "PASS per-module distinct AGS resourceId + lineitem URL and score body 100 vs 20"
        )

    asyncio.run(checks())
