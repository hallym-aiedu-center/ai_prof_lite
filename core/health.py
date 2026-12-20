"""Minimal unauthenticated probes for the web process and embedded worker."""

import asyncio
import sqlite3
from contextlib import closing

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core.database.client import get_database_path

router = APIRouter(prefix="/health")


def _database_ready() -> bool:
    try:
        path = get_database_path()
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            return (
                db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is not None
            )
    except (OSError, sqlite3.Error):
        return False


@router.get("/live")
async def liveness():
    return JSONResponse({"status": "alive"}, headers={"Cache-Control": "no-store"})


@router.get("/ready")
async def readiness(request: Request):
    worker = getattr(request.app.state, "lecture_worker_task", None)
    stop = getattr(request.app.state, "lecture_worker_stop", None)
    ready = worker is not None and not worker.done() and not (stop and stop.is_set())
    if ready:
        try:
            ready = await asyncio.wait_for(
                asyncio.to_thread(_database_ready), timeout=2
            )
        except asyncio.TimeoutError:
            ready = False
    return JSONResponse(
        {"status": "ready" if ready else "unavailable"},
        status_code=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )
