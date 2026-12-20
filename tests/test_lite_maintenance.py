import asyncio
import shutil
import sqlite3
import stat
import subprocess
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from core.health import liveness, readiness
from core.lang.lecture_status import lecture_status_label, lecture_status_message
from modules.lecture.repository_lectures import get_lecture_statistics
from scripts.backup import backup_database
from scripts.check_translations import check_translations


ROOT = Path(__file__).resolve().parents[1]


def test_online_backup_includes_committed_wal_and_is_private(tmp_path):
    source = tmp_path / "source.db"
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE lecture (id INTEGER)")
        db.execute("INSERT INTO lecture VALUES (42)")
        db.commit()
        assert source.with_name(source.name + "-wal").is_file()
        backup = backup_database(source)
        assert backup.parent == tmp_path / "backups"
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
        with closing(sqlite3.connect(backup)) as copied:
            assert copied.execute("SELECT id FROM lecture").fetchone() == (42,)
            assert copied.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_backup_does_not_create_missing_source(tmp_path):
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        backup_database(missing)
    assert not missing.exists()


@pytest.mark.asyncio
async def test_statistics_count_all_lectures_and_isolate_users(tmp_path, monkeypatch):
    path = tmp_path / "stats.db"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE lectures (user_id INTEGER, status TEXT)")
        statuses = [(1, "completed")] * 12 + [(1, "running"), (1, "queued")]
        db.executemany(
            "INSERT INTO lectures VALUES (?, ?)", statuses + [(2, "completed")]
        )
        db.commit()
    assert await get_lecture_statistics(1) == {
        "completed": 12,
        "running": 1,
        "queued": 1,
    }
    assert await get_lecture_statistics(2) == {"completed": 1}
    assert await get_lecture_statistics(3) == {}


@pytest.mark.asyncio
async def test_health_readiness_checks_worker_and_database(tmp_path, monkeypatch):
    path = tmp_path / "health.db"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    state = SimpleNamespace()
    request = Request({"type": "http", "app": SimpleNamespace(state=state)})
    assert (await liveness()).status_code == 200
    assert (await readiness(request)).status_code == 503
    state.lecture_worker_task = SimpleNamespace(done=lambda: False)
    state.lecture_worker_stop = asyncio.Event()
    assert (await readiness(request)).status_code == 503
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE sample (id INTEGER)")
        db.commit()
    assert (await readiness(request)).status_code == 200
    state.lecture_worker_stop.set()
    assert (await readiness(request)).status_code == 503
    state.lecture_worker_stop.clear()
    state.lecture_worker_task = SimpleNamespace(done=lambda: True)
    assert (await readiness(request)).status_code == 503


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
def test_lecture_status_and_locale_keys(language):
    assert lecture_status_label("queued", language) != "queued"
    assert lecture_status_message("running", "강의 구성과 퀴즈 생성 중", language)
    if language != "ko":
        assert (
            lecture_status_message("running", "강의 구성과 퀴즈 생성 중", language)
            != "강의 구성과 퀴즈 생성 중"
        )
    check_translations(ROOT / "core/lang/xml")


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_artifact_clicks_check_before_navigation():
    subprocess.run(["node", "tests/lecture_artifacts.cjs"], cwd=ROOT, check=True)
