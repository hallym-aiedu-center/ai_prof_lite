"""Self-contained regression checks; run from the extracted v10 patch directory.

Uses sqlite3 via a minimal async adapter so the migration and lookup can be
checked even when aiosqlite is unavailable in the patch-building environment.
The production application still uses its original aiosqlite implementation.
"""

import asyncio
import sqlite3
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class AsyncCursor:
    def __init__(self, cursor):
        self._cur = cursor
        self.lastrowid = cursor.lastrowid
        self.rowcount = cursor.rowcount

    async def fetchall(self):
        return self._cur.fetchall()

    async def fetchone(self):
        return self._cur.fetchone()


class Query:
    def __init__(self, conn, sql, params):
        self.result = AsyncCursor(conn.execute(sql, params))

    async def __aenter__(self):
        return self.result

    async def __aexit__(self, *_args):
        return None

    def __await__(self):
        async def result():
            return self.result

        return result().__await__()


class AsyncDb:
    def __init__(self, filename):
        self._conn = sqlite3.connect(filename)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")

    def execute(self, statement, params=()):
        return Query(self._conn, statement, params)

    async def commit(self):
        self._conn.commit()

    async def rollback(self):
        self._conn.rollback()

    async def close(self):
        self._conn.close()


async def run():
    with tempfile.TemporaryDirectory() as d:
        dbfile = Path(d) / "multi.sqlite"
        conn = sqlite3.connect(dbfile)
        conn.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY);
            INSERT INTO users VALUES(1),(2);
            CREATE TABLE lti_login_states (
                state TEXT PRIMARY KEY, nonce TEXT, expires_at INTEGER
            );
            CREATE TABLE lti_integrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                issuer TEXT NOT NULL, client_id TEXT NOT NULL,
                deployment_ids TEXT NOT NULL, auth_url TEXT NOT NULL,
                jwks_url TEXT NOT NULL, launch_url TEXT NOT NULL,
                allowed_frame_ancestors TEXT NOT NULL,
                ags_token_url TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(issuer, client_id)
            );
            INSERT INTO lti_integrations
                (id,user_id,issuer,client_id,deployment_ids,auth_url,jwks_url,
                 launch_url,allowed_frame_ancestors,ags_token_url)
            VALUES(17,1,'https://canvas.instructure.com','client1','dep1',
                   'https://sso.canvaslms.com/auth', 'https://sso.canvaslms.com/jwks',
                   'https://studio.example.org/lti/launch', 'https://canvas.example.org',
                   'https://canvas.example.org/login/oauth2/token');
        """)
        conn.commit()
        conn.close()
        db_mod = types.ModuleType("core.database.client")
        db_mod.get_connection = lambda: asyncio.sleep(0, result=AsyncDb(str(dbfile)))
        sys.modules["core.database"] = types.ModuleType("core.database")
        sys.modules["core.database.client"] = db_mod
        settings = types.ModuleType("core.lti.settings")
        from dataclasses import dataclass

        @dataclass
        class LTISettings:
            issuer: str
            client_id: str
            auth_url: str
            jwks_url: str
            launch_url: str
            deployments: frozenset
            frame_ancestors: tuple
            token_secret: str
            ags_token_url: str = ""

        settings.LTISettings = LTISettings
        settings.token_secret = lambda: "secure-test-token"
        sys.modules["core.lti.settings"] = settings
        from core.lti import integrations as m

        await m.ensure_integration_schema()
        old = await m.get_by_id_for_user(1, 17)
        assert old and old["client_id"] == "client1" and old["ags_token_url"]
        assert old["display_name"] == ""
        sample = dict(
            issuer="https://canvas.instructure.com",
            client_id="client2",
            deployment_ids="dep2,dep3",
            auth_url="https://sso.canvaslms.com/auth",
            jwks_url="https://sso.canvaslms.com/jwks",
            launch_url="https://studio.example.org/lti/launch",
            allowed_frame_ancestors="https://canvas.example.org",
            ags_token_url="https://canvas.example.org/login/oauth2/token",
            display_name="두번째 Canvas",
        )
        id2 = await m.create_for_user(1, m.validate_input(**sample))
        assert id2 != 17
        assert len(await m.list_for_user(1)) == 2
        assert (await m.get_by_id_for_user(1, id2))["display_name"] == "두번째 Canvas"
        assert await m.get_by_id_for_user(2, id2) is None
        assert not await m.update_for_user(2, id2, m.validate_input(**sample))
        assert not await m.delete_for_user(2, id2)
        platform_id, conf = await m.resolve_platform(sample["issuer"], "client2")
        assert platform_id == id2 and conf.deployments == frozenset({"dep2", "dep3"})
        import fastapi

        try:
            await m.resolve_platform(sample["issuer"], None)
        except fastapi.HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError("Ambiguous issuer incorrectly accepted")
        sample["display_name"] = "수정됨"
        sample["deployment_ids"] = "dep2,dep3,dep4"
        assert await m.update_for_user(1, id2, m.validate_input(**sample))
        assert (await m.get_by_id_for_user(1, id2))[
            "deployment_ids"
        ] == "dep2,dep3,dep4"
        assert await m.delete_for_user(1, id2)
        assert len(await m.list_for_user(1)) == 1
        await m.ensure_integration_schema()  # idempotent
        assert (await m.get_by_id_for_user(1, 17))["client_id"] == "client1"
        with sqlite3.connect(dbfile) as raw:
            assert (
                raw.execute("SELECT COUNT(*) FROM lti_integrations").fetchone()[0] == 1
            )
        print(
            "PASS: migrate legacy, preserve settings/IDs, multi-add, edit, delete, tenant separation, issuer lookup"
        )


if __name__ == "__main__":
    asyncio.run(run())
