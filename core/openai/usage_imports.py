"""Idempotently settle provider receipts recovered from durable textbook jobs."""

from __future__ import annotations

import json
from typing import Any

from core.database.client import get_connection
from core.openai.usage_ledger import _jsonable


async def completed_usage_once(
    *,
    user_id: int,
    kind: str,
    model: str,
    operation: str,
    stage: str,
    item_key: str,
    cost_usd: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    metadata: dict | None = None,
    usage: dict | None = None,
    pricing: dict | None = None,
    request_id: str | None = None,
    created_at: str | None = None,
) -> int:
    """One settled event per job operation, including an existing budget hold.

    This accounts only already-incurred usage. It does not authorize a new paid
    call or reserve further budget. BEGIN IMMEDIATE prevents duplicate imports
    when a worker and the usage page reconcile the same receipt concurrently.
    """
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        row = await (
            await db.execute(
                "SELECT id, status, metadata_json FROM openai_usage_events "
                "WHERE user_id=? AND kind=? AND operation=? AND item_key=? ORDER BY id LIMIT 1",
                (user_id, kind, operation, item_key),
            )
        ).fetchone()
        if row and row["status"] == "finalized":
            await db.commit()
            return int(row["id"])
        existing: dict[str, Any] = {}
        if row and row["metadata_json"]:
            try:
                parsed = json.loads(row["metadata_json"])
                existing = parsed if isinstance(parsed, dict) else {}
            except ValueError:
                existing = {}
        merged = json.dumps(_jsonable(existing | (metadata or {})), ensure_ascii=False)
        values = (
            max(0.0, cost_usd),
            max(0, input_tokens),
            max(0, output_tokens),
            max(0, cached_input_tokens),
            request_id,
            merged,
            json.dumps(_jsonable(usage or {})),
            json.dumps(_jsonable(pricing or {})),
        )
        if row:
            event_id = int(row["id"])
            await db.execute(
                "UPDATE openai_usage_events SET status='finalized', reserved_cost_usd=0, cost_usd=?, "
                "input_tokens=?, output_tokens=?, cached_input_tokens=?, request_id=?, metadata_json=?, "
                "usage_json=?, pricing_json=? WHERE id=?",
                (*values, event_id),
            )
        else:
            cursor = await db.execute(
                "INSERT INTO openai_usage_events (user_id, kind, model, operation, stage, item_key, endpoint, "
                "status, cost_usd, input_tokens, output_tokens, cached_input_tokens, request_id, metadata_json, "
                "usage_json, pricing_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'finalized', ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))",
                (
                    user_id,
                    kind,
                    model,
                    operation,
                    stage,
                    item_key,
                    "images.generate" if kind == "images" else "responses.create",
                    *values,
                    created_at,
                ),
            )
            event_id = int(cursor.lastrowid)
        await db.commit()
        return event_id
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()
