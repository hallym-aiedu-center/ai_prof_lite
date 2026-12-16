"""v22: isolated instructor playlist tab and legacy playback entitlements."""

import asyncio
import sqlite3
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Cursor:
    def __init__(self, cur):
        self.cur = cur

    def __await__(self):
        async def result():
            return self

        return result().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        self.cur.close()

    async def fetchone(self):
        return self.cur.fetchone()

    async def fetchall(self):
        return self.cur.fetchall()


class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row

    def execute(self, sql, params=()):
        return Cursor(self.conn.execute(sql, params))

    async def executescript(self, script):
        self.conn.executescript(script)

    async def commit(self):
        self.conn.commit()

    async def rollback(self):
        self.conn.rollback()

    async def close(self):
        self.conn.close()


async def run(path):
    async def get_connection():
        return DB(path)

    mock = types.ModuleType("core.database.client")
    mock.get_connection = get_connection
    sys.modules["core.database.client"] = mock
    integrate = types.ModuleType("core.lti.integrations")

    async def ensure_integration_schema():
        pass

    integrate.ensure_integration_schema = ensure_integration_schema
    sys.modules["core.lti.integrations"] = integrate
    from modules.mentorix_studio.schema import ensure_studio_schema
    from modules.mentorix_studio.progress import (
        save_progress,
        ProgressUpdate,
        videos_for_user,
    )

    # Upgrade a database with the old schema and v21's incorrect frontier.
    conn = sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE studio_video_progress (
        course_pk INTEGER, video_id TEXT, platform_subject TEXT,
        position_seconds REAL, max_position_seconds REAL,
        duration_seconds REAL, watched_seconds REAL, completed INTEGER,
        first_watched_at TEXT DEFAULT CURRENT_TIMESTAMP,
        last_watched_at TEXT DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(course_pk,video_id,platform_subject)
    );
    INSERT INTO studio_video_progress VALUES
      (5,'complete','s1',0,0,100,100,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP),
      (5,'rewound','s1',4,4,100,48,0,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP),
      (5,'partial','s1',30,30,100,15,0,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
    """)
    conn.commit()
    conn.close()

    await ensure_studio_schema()
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO studio_courses(id,issuer,client_id,deployment_id,context_id,title) VALUES(5,'iss','c','d','ctx','Test')"
    )
    for id in ("complete", "rewound", "partial"):
        conn.execute(
            """INSERT INTO studio_videos(id,course_pk,title,original_name,relative_path,bytes,mime,source,created_by)
            VALUES(?,5,?,?,?,?,?,?,?)""",
            (id, id, id, id + ".mp4", 100, "video/mp4", "upload", "teacher"),
        )
    conn.commit()
    rows = {
        r[0]: r
        for r in conn.execute(
            "SELECT video_id,max_position_seconds FROM studio_video_progress"
        )
    }
    assert rows["complete"][1] == 100, rows
    assert rows["rewound"][1] == 48, rows
    assert rows["partial"][1] == 30, rows
    conn.close()

    await ensure_studio_schema()  # idempotent
    catalog = await videos_for_user(5, "s1")
    by_id = {v["id"]: v for v in catalog}
    assert by_id["complete"]["max_position_seconds"] == 100
    assert by_id["rewound"]["max_position_seconds"] == 48

    # Revisiting at 2 sec cannot wipe the already-unlocked 48 sec interval.
    result = await save_progress(
        5,
        "s1",
        "rewound",
        ProgressUpdate(position_seconds=2, duration_seconds=100, playing_seconds=0),
    )
    assert result["position_seconds"] == 2, result
    assert result["max_position_seconds"] == 48, result
    jump = await save_progress(
        5,
        "s1",
        "rewound",
        ProgressUpdate(position_seconds=99, duration_seconds=100, playing_seconds=0),
    )
    assert jump["max_position_seconds"] == 48, jump

    # Completed remains fully seekable even when resuming with old time 0.
    restored = await save_progress(
        5,
        "s1",
        "complete",
        ProgressUpdate(position_seconds=85, duration_seconds=100, playing_seconds=0),
    )
    assert restored["max_position_seconds"] == 100, restored
    assert restored["position_seconds"] == 85, restored

    # Replaying after migration doesn't let repeated watched time expand the cap.
    conn = sqlite3.connect(path)
    conn.execute(
        "UPDATE studio_video_progress SET watched_seconds=1000 WHERE video_id=?",
        ("rewound",),
    )
    conn.commit()
    conn.close()
    await ensure_studio_schema()
    rows = await videos_for_user(5, "s1")
    assert next(r for r in rows if r["id"] == "rewound")["max_position_seconds"] == 48

    html = (ROOT / "modules/mentorix_studio/templates/studio.html").read_text()
    js = (ROOT / "modules/mentorix_studio/static/app.js").read_text()
    assert 'id="tab-playlist"' in html
    assert 'id="playlist-panel"' in html
    assert html.index('id="playlist-panel"') > html.index(
        "</section>\n\n    {% if is_instructor and video_module %}"
    )
    assert "moduleVideo ? ['playlist']" in js
    assert "if (selected === 'playlist')" in js
    assert "loadModulePlaylistChoices()" in js
    assert 'id="tab-attendance"' in html and 'id="tab-manage"' in html
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient
    from core.lti.sessions import Identity
    from modules.mentorix_studio.views import studio_launch_response

    app = FastAPI()

    @app.get("/teacher")
    def teacher(request: Request):
        return studio_launch_response(
            request,
            Identity(
                "iss",
                "client",
                "deploy",
                "context",
                "course",
                "faculty",
                True,
                "resource-A",
            ),
            "test-token",
        )

    @app.get("/student")
    def student(request: Request):
        return studio_launch_response(
            request,
            Identity(
                "iss",
                "client",
                "deploy",
                "context",
                "course",
                "student",
                False,
                "resource-A",
            ),
            "test-token",
        )

    with TestClient(app) as client:
        instructor_html = client.get("/teacher").text
        student_html = client.get("/student").text
        assert (
            'id="tab-playlist"' in instructor_html
            and 'id="playlist-panel"' in instructor_html
        )
        assert instructor_html.index('id="playlist-panel"') > instructor_html.index(
            'id="watch-panel"'
        )
        assert (
            'id="tab-playlist"' not in student_html
            and 'id="playlist-panel"' not in student_html
        )
        assert (
            'id="tab-attendance"' in instructor_html
            and 'id="tab-manage"' in instructor_html
        )
    print(
        "PASS: standalone playlist tab, old completion/rewind recovery, repeated migrations, no new skipping"
    )


with tempfile.TemporaryDirectory() as tmp:
    asyncio.run(run(str(Path(tmp) / "legacy.sqlite")))
