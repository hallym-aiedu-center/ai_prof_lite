"""v20 standalone module-playlist regression test; no running LMS required."""

import asyncio
import sqlite3
import sys
import tempfile
import types
from pathlib import Path
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Cursor:
    def __init__(self, cursor):
        self.cursor = cursor

    def __await__(self):
        async def complete():
            return self

        return complete().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *unused):
        self.cursor.close()

    async def fetchone(self):
        return self.cursor.fetchone()

    async def fetchall(self):
        return self.cursor.fetchall()


class DB:
    def __init__(self, filename):
        self.connection = sqlite3.connect(filename)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")

    def execute(self, sql, params=()):
        return Cursor(self.connection.execute(sql, params))

    async def commit(self):
        self.connection.commit()

    async def rollback(self):
        self.connection.rollback()

    async def close(self):
        self.connection.close()


async def checks(videos, get_db, filename):
    # Existing v19 record is preserved as playlist item on migration.
    assert await videos.lookup_linked_videos(5, "module-A") == ["video-A"]
    assert await videos.lookup_linked_videos(5, "module-B") == ["video-C"]
    # Faculty may attach multiple videos to module A, but B is unchanged.
    assert await videos.set_module_video_playlist(
        5, "module-A", ["video-A", "video-B"]
    ) == ["video-A", "video-B"]
    assert await videos.lookup_linked_videos(5, "module-A") == ["video-A", "video-B"]
    assert await videos.lookup_linked_videos(5, "module-B") == ["video-C"]
    await videos.verify_video_resource(5, "video-B", "module-A")
    for vid, rid in [("video-C", "module-A"), ("video-B", "module-B")]:
        try:
            await videos.verify_video_resource(5, vid, rid)
        except HTTPException as e:
            assert e.status_code == 403
        else:
            raise AssertionError("cross-module playback allowed")
    # Same videos can be reused in different modules, with independent lists.
    assert await videos.set_module_video_playlist(
        5, "module-B", ["video-B", "video-C"]
    ) == ["video-B", "video-C"]
    assert await videos.lookup_linked_videos(5, "module-A") == ["video-A", "video-B"]
    assert await videos.lookup_linked_videos(5, "module-B") == ["video-B", "video-C"]
    try:
        await videos.set_module_video_playlist(
            5, "module-A", ["video-B", "nonexistent"]
        )
    except HTTPException as e:
        assert e.status_code == 404
    else:
        raise AssertionError("nonexistent video accepted")
    assert await videos.lookup_linked_videos(5, "module-A") == ["video-A", "video-B"]
    try:
        await videos.set_module_video_playlist(5, "module-A", ["video-A", "video-A"])
    except HTTPException as e:
        assert e.status_code == 422
    else:
        raise AssertionError("duplicate playlist entries accepted")
    try:
        await videos.set_module_video_playlist(5, "module-A", [])
    except HTTPException as e:
        assert e.status_code == 422
    else:
        raise AssertionError("empty playlist accepted")
    # Migration can be re-run, and it won't override an edited playlist.
    db = await get_db()
    await db.execute("""INSERT OR IGNORE INTO studio_video_module_items (course_pk,resource_link_id,video_id,position)
       SELECT l.course_pk,l.resource_link_id,l.video_id,0 FROM studio_video_links l
       WHERE NOT EXISTS (SELECT 1 FROM studio_video_module_items m
         WHERE m.course_pk=l.course_pk AND m.resource_link_id=l.resource_link_id)""")
    await db.commit()
    await db.close()
    assert await videos.lookup_linked_videos(5, "module-A") == ["video-A", "video-B"]
    assert await videos.lookup_linked_videos(5, "module-B") == ["video-B", "video-C"]
    # Faculty menu and report remain in the actual template, and the old
    # video-only sidebar/tab hiding rules are gone.
    html = (ROOT / "modules/mentorix_studio/templates/studio.html").read_text()
    js = (ROOT / "modules/mentorix_studio/static/app.js").read_text()
    css = (ROOT / "modules/mentorix_studio/static/app.css").read_text()
    assert "tab-attendance" in html and "tab-manage" in html
    assert "video-module-choices" in html
    assert "root.classList.add('video-only')" not in js
    assert "#studio.video-only" not in css
    assert "result.available_videos" in js
    print(
        "PASS: legacy migration, multi-video playlists, no module leak, instructor tabs restored"
    )


with tempfile.TemporaryDirectory() as tmp:
    dbfile = str(Path(tmp) / "db.sqlite")
    con = sqlite3.connect(dbfile)
    con.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE studio_courses(id INTEGER PRIMARY KEY);
        CREATE TABLE studio_videos(id TEXT PRIMARY KEY,course_pk INTEGER,
           FOREIGN KEY(course_pk) REFERENCES studio_courses(id));
        CREATE TABLE studio_video_links(course_pk INTEGER,resource_link_id TEXT,video_id TEXT,
           PRIMARY KEY(course_pk,resource_link_id));
        CREATE TABLE studio_video_module_items(course_pk INTEGER,resource_link_id TEXT,
           video_id TEXT,position INTEGER DEFAULT 0,created_at TEXT DEFAULT CURRENT_TIMESTAMP,
           PRIMARY KEY(course_pk,resource_link_id,video_id),
           FOREIGN KEY(video_id) REFERENCES studio_videos(id));
        INSERT INTO studio_courses VALUES(5);
        INSERT INTO studio_videos VALUES('video-A',5),('video-B',5),('video-C',5);
        INSERT INTO studio_video_links VALUES(5,'module-A','video-A'),(5,'module-B','video-C');
        INSERT INTO studio_video_module_items(course_pk,resource_link_id,video_id,position)
           SELECT course_pk,resource_link_id,video_id,0 FROM studio_video_links;
    """)
    con.commit()
    con.close()

    async def get_connection():
        return DB(dbfile)

    dbstub = types.ModuleType("core.database.client")
    dbstub.get_connection = get_connection
    sys.modules["core.database.client"] = dbstub

    async def get_video(video_id, course_pk):
        if course_pk != 5 or video_id not in {"video-A", "video-B", "video-C"}:
            raise HTTPException(404, "Video not found")
        return {"id": video_id}

    repository = types.ModuleType("modules.mentorix_studio.repository")
    repository.get_video = get_video
    sys.modules["modules.mentorix_studio.repository"] = repository
    from modules.mentorix_studio import video_links

    asyncio.run(checks(video_links, get_connection, dbfile))
