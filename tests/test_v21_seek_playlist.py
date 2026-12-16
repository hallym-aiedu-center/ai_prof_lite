"""v21 tests: separate Canvas playlists and persistent seek frontier."""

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
        async def coro():
            return self

        return coro().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.cur.close()

    async def fetchone(self):
        return self.cur.fetchone()

    async def fetchall(self):
        return self.cur.fetchall()


class DB:
    def __init__(self, path):
        self.con = sqlite3.connect(path)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys=ON")

    def execute(self, sql, params=()):
        return Cursor(self.con.execute(sql, params))

    async def commit(self):
        self.con.commit()

    async def rollback(self):
        self.con.rollback()

    async def close(self):
        self.con.close()


async def run(path):
    async def conn():
        return DB(path)

    stub = types.ModuleType("core.database.client")
    stub.get_connection = conn
    sys.modules["core.database.client"] = stub
    repo = types.ModuleType("modules.mentorix_studio.repository")

    async def get_video(video_id, course_pk):
        from fastapi import HTTPException

        if course_pk != 5 or video_id not in {"A", "B", "C"}:
            raise HTTPException(404)
        return {"id": video_id}

    repo.get_video = get_video
    sys.modules["modules.mentorix_studio.repository"] = repo
    from modules.mentorix_studio import progress, video_links

    payload = progress.ProgressUpdate

    assert await video_links.set_module_video_playlist(5, "module1", ["A", "B"]) == [
        "A",
        "B",
    ]
    assert await video_links.set_module_video_playlist(5, "module2", ["C", "A"]) == [
        "C",
        "A",
    ]
    assert await video_links.lookup_linked_videos(5, "module1") == ["A", "B"]
    assert await video_links.lookup_linked_videos(5, "module2") == ["C", "A"]
    assert (await video_links.lookup_linked_videos(5, "module1")) != (
        await video_links.lookup_linked_videos(5, "module2")
    )

    # Watching first 8 seconds unlocks ~8 seconds, irrespective of current
    # resume position after rewinding.
    first = await progress.save_progress(
        5,
        "student1",
        "A",
        payload(position_seconds=8, duration_seconds=100, playing_seconds=8),
    )
    assert 7.9 <= first["max_position_seconds"] <= 8.1, first
    second = await progress.save_progress(
        5,
        "student1",
        "A",
        payload(position_seconds=2, duration_seconds=100, playing_seconds=0),
    )
    assert second["position_seconds"] == 2, second
    assert second["max_position_seconds"] >= 8, second
    # zero watched seconds never unlocks a position jump.
    jump = await progress.save_progress(
        5,
        "student1",
        "A",
        payload(position_seconds=90, duration_seconds=100, playing_seconds=0),
    )
    assert jump["max_position_seconds"] <= 8.1, jump
    assert jump["position_seconds"] <= 8.1, jump
    assert not jump["completed"]
    # Current time 7 sec remains seekable even after saved resume rewinds to 2.
    actual = await progress.progress_for_user(5, "student1")
    assert actual[0]["max_position_seconds"] >= 8
    catalog = await progress.videos_for_user(5, "student1")
    assert next(v for v in catalog if v["id"] == "A")["max_position_seconds"] >= 8
    assert next(v for v in catalog if v["id"] == "B")["max_position_seconds"] == 0

    html = (ROOT / "modules/mentorix_studio/templates/studio.html").read_text()
    js = (ROOT / "modules/mentorix_studio/static/app.js").read_text()
    assert 'id="video-seek"' in html
    assert "maxWatchedPosition" in js
    assert "result.available_videos" in js
    assert "renderVideoModuleChoices" in js
    assert "tab-attendance" in html and "tab-manage" in html
    print(
        "PASS: module-specific playlists, rewind, persisted seeker max, jump blocked, faculty tabs"
    )


with tempfile.TemporaryDirectory() as t:
    path = str(Path(t) / "test.db")
    sql = sqlite3.connect(path)
    sql.executescript("""
     PRAGMA foreign_keys=ON;
     CREATE TABLE studio_courses(id INTEGER PRIMARY KEY);
     CREATE TABLE studio_videos(id TEXT PRIMARY KEY,course_pk INTEGER NOT NULL, title TEXT NOT NULL,bytes INTEGER DEFAULT 0,mime TEXT DEFAULT 'video/mp4',source TEXT DEFAULT 'upload',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
     CREATE TABLE studio_video_progress(course_pk INTEGER NOT NULL,video_id TEXT NOT NULL,platform_subject TEXT NOT NULL,position_seconds REAL DEFAULT 0,max_position_seconds REAL DEFAULT 0,duration_seconds REAL DEFAULT 0,watched_seconds REAL DEFAULT 0,completed INTEGER DEFAULT 0,first_watched_at TEXT DEFAULT CURRENT_TIMESTAMP,last_watched_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(course_pk,video_id,platform_subject));
     CREATE TABLE studio_video_module_items(course_pk INTEGER NOT NULL,resource_link_id TEXT NOT NULL,video_id TEXT NOT NULL,position INTEGER DEFAULT 0,created_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(course_pk,resource_link_id,video_id));
     INSERT INTO studio_courses VALUES(5);
     INSERT INTO studio_videos(id,course_pk,title) VALUES('A',5,'A'),('B',5,'B'),('C',5,'C');
    """)
    sql.commit()
    sql.close()
    asyncio.run(run(path))
