"""Create a consistent online SQLite backup, including committed WAL data."""

import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

from core.config import PROJECT_ROOT
from core.database.client import get_database_path


def backup_database(source: Path | None = None) -> Path:
    source = (source or get_database_path()).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    backup_dir = source.parent / "backups"
    backup_dir.mkdir(mode=0o700, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    target = backup_dir / f"backup_{timestamp}_{uuid4().hex[:8]}.db"

    # mkstemp creates a private (0600) file; only publish it after verification.
    fd, temporary_name = tempfile.mkstemp(prefix=".backup-", dir=backup_dir)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(temporary)) as dst,
        ):
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("Backup verification failed")
        os.replace(temporary, target)
        return target
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    load_dotenv(PROJECT_ROOT / ".env")
    print(backup_database())
