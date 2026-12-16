"""Persist learner resume points and simple viewing history (not exam-grade evidence)."""

from __future__ import annotations

import math

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

from core.database.client import get_connection


class ProgressUpdate(BaseModel):
    position_seconds: float = Field(ge=0, le=86400)
    duration_seconds: float = Field(ge=0, le=86400)
    playing_seconds: float = Field(default=0, ge=0, le=30)
    ended: bool = False

    @field_validator("position_seconds", "duration_seconds", "playing_seconds")
    @classmethod
    def finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Seconds must be finite")
        return value


async def progress_for_user(course_pk: int, subject: str) -> list[dict]:
    db = await get_connection()
    try:
        async with db.execute(
            """
            SELECT p.video_id, v.title, p.position_seconds, p.max_position_seconds, p.duration_seconds,
                   p.watched_seconds, p.completed, p.first_watched_at, p.last_watched_at
            FROM studio_video_progress p
            JOIN studio_videos v ON v.id=p.video_id AND v.course_pk=p.course_pk
            WHERE p.course_pk=? AND p.platform_subject=?
            ORDER BY p.last_watched_at DESC LIMIT 500
        """,
            (course_pk, subject),
        ) as cursor:
            return [dict(r) for r in await cursor.fetchall()]
    finally:
        await db.close()


async def videos_for_user(course_pk: int, subject: str) -> list[dict]:
    db = await get_connection()
    try:
        async with db.execute(
            """
            SELECT v.id,v.title,v.bytes,v.mime,v.source,v.created_at,
                   COALESCE(p.position_seconds,0) AS position_seconds,
                   COALESCE(p.max_position_seconds,0) AS max_position_seconds,
                   COALESCE(p.duration_seconds,0) AS duration_seconds,
                   COALESCE(p.watched_seconds,0) AS watched_seconds,
                   COALESCE(p.completed,0) AS completed,
                   p.last_watched_at
            FROM studio_videos v
            LEFT JOIN studio_video_progress p
              ON p.video_id=v.id AND p.course_pk=v.course_pk AND p.platform_subject=?
            WHERE v.course_pk=?
            ORDER BY v.created_at DESC, v.rowid DESC LIMIT 500
        """,
            (subject, course_pk),
        ) as cursor:
            return [dict(r) for r in await cursor.fetchall()]
    finally:
        await db.close()


async def save_progress(
    course_pk: int, subject: str, video_id: str, payload: ProgressUpdate
) -> dict:
    """Conservatively track playback against server wall time.

    Browser heartbeats can still be forged; not exam-grade proof.
    """
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT 1 FROM studio_videos WHERE id=? AND course_pk=?",
            (video_id, course_pk),
        ) as cur:
            if not await cur.fetchone():
                raise HTTPException(404, "Video not found in this course")
        async with db.execute(
            """SELECT position_seconds,max_position_seconds,duration_seconds,
                   watched_seconds,completed,
                   MAX(0,strftime('%s','now')-strftime('%s',last_watched_at)) AS elapsed
                   FROM studio_video_progress WHERE course_pk=? AND video_id=? AND platform_subject=?""",
            (course_pk, video_id, subject),
        ) as cur:
            prior = await cur.fetchone()
        if prior:
            elapsed = max(0.0, float(prior["elapsed"] or 0))
            accepted = min(payload.playing_seconds, 30.0, elapsed + 2.0)
            furthest = max(
                float(prior["max_position_seconds"]),
                float(prior["position_seconds"]),
                float(prior["duration_seconds"]) if prior["completed"] else 0.0,
            )
            watched = float(prior["watched_seconds"]) + accepted
            duration = payload.duration_seconds or float(prior["duration_seconds"])
            if prior["completed"] and duration > 0:
                furthest = max(furthest, duration)
        else:
            accepted = min(payload.playing_seconds, 10.0)
            furthest = 0.0
            watched = accepted
            duration = payload.duration_seconds

        # A seek into an already unlocked interval needs no added viewing time.
        # Advancing beyond that interval requires plausible playback time.
        # A zero-second heartbeat cannot expand the accessible interval.
        slack = min(0.75, accepted * 0.15)
        allowed_frontier = furthest + accepted + slack
        position = min(payload.position_seconds, allowed_frontier)
        furthest = max(furthest, position)
        if duration > 0:
            position = max(0.0, min(position, duration))
            furthest = max(0.0, min(furthest, duration))
        else:
            position = max(0.0, position)
            furthest = max(0.0, furthest)
        completed = int(
            bool(prior and prior["completed"])
            or (
                duration > 0
                and furthest / duration >= 0.95
                and watched / duration >= 0.90
            )
        )
        await db.execute(
            """INSERT INTO studio_video_progress
                 (course_pk,video_id,platform_subject,position_seconds,max_position_seconds,
                  duration_seconds,watched_seconds,completed)
                 VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(course_pk,video_id,platform_subject) DO UPDATE SET
                   position_seconds=excluded.position_seconds,
                   max_position_seconds=MAX(studio_video_progress.max_position_seconds,excluded.max_position_seconds),
                   duration_seconds=excluded.duration_seconds,
                   watched_seconds=excluded.watched_seconds,
                   completed=excluded.completed,
                   last_watched_at=CURRENT_TIMESTAMP""",
            (
                course_pk,
                video_id,
                subject,
                position,
                furthest,
                duration,
                watched,
                completed,
            ),
        )
        await db.commit()
        async with db.execute(
            """SELECT position_seconds,max_position_seconds,duration_seconds,watched_seconds,completed,last_watched_at
              FROM studio_video_progress WHERE course_pk=? AND video_id=? AND platform_subject=?""",
            (course_pk, video_id, subject),
        ) as cur:
            return dict(await cur.fetchone())
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()
