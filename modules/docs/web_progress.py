"""Atomic web-job progress records, emitted only by the detached web runner."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


def record_progress(
    output: Path,
    stage: str,
    state: str = "running",
    *,
    chapter: int | None = None,
    activity: str = "",
) -> None:
    if os.getenv("TEXTBOOK_WEB_PROGRESS") != "1":
        return
    path = output / "progress.json"
    try:
        progress = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    entry = next(
        (item for item in progress.get("steps", []) if item["key"] == stage), None
    )
    if entry is None:
        return
    entry["state"] = state
    progress.update(
        current=stage,
        chapter=chapter,
        activity=activity,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )
    staging = path.with_suffix(".json.tmp")
    staging.write_text(json.dumps(progress, ensure_ascii=False), encoding="utf-8")
    staging.replace(path)
