"""Isolated SQLite test: one client, distinct Canvas Module resource links."""

import asyncio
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
        pass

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
from modules.mentorix_studio import schema, video_links  # noqa: E402


async def test():
    await schema.ensure_studio_schema()
    raw.execute(
        "INSERT INTO studio_courses(id,issuer,client_id,deployment_id,context_id,title) VALUES (1,'iss','one-client','d','ctx','강좌')"
    )
    for i in ("v1", "v2"):
        raw.execute(
            "INSERT INTO studio_videos(id,course_pk,title,original_name,relative_path,bytes,mime,source,created_by) VALUES(?,1,?,'x.mp4',?,100,'video/mp4','ai','prof')",
            (i, i, "storage/" + i),
        )
    raw.commit()
    await video_links.bind_video_resource(1, "v1", "module-link-1")
    await video_links.bind_video_resource(1, "v2", "module-link-2")
    await video_links.bind_video_resource(1, "v1", "module-link-1")  # idempotent
    await video_links.verify_video_resource(1, "v1", "module-link-1")
    await video_links.verify_video_resource(1, "v2", "module-link-2")
    for fn, args, status in [
        (video_links.bind_video_resource, (1, "v2", "module-link-1"), 409),
        (video_links.verify_video_resource, (1, "v1", "module-link-2"), 403),
        (video_links.bind_video_resource, (1, "missing", "module-link-3"), 404),
    ]:
        try:
            await fn(*args)
        except HTTPException as e:
            assert e.status_code == status, (e.status_code, status)
        else:
            raise AssertionError("Wrong video/module allowed")
    assert (
        raw.execute("SELECT COUNT(*) FROM studio_video_module_items").fetchone()[0] == 2
    )
    print("PASS: same Client ID, two different Module links/videos, immutable mapping")


asyncio.run(test())
