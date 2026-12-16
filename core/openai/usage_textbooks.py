"""Bridge the standalone synchronous generator to the application's usage ledger."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

from core.database.client import get_connection
from core.openai.usage import images_generate
from core.openai.usage_imports import completed_usage_once
from core.openai.usage_ledger import (
    OpenAIAmbiguousRequestError,
    _field,
    _jsonable,
    _raise_after_provider_error,
    cancel_reservation,
    reserve_usage,
    mark_ambiguous_usage,
)
from core.openai.usage_provider_common import _request_id
from core.openai.usage_responses import _response_reserve_cost, _response_usage_cost
from core.openai.usage_standalone import (
    generate_standalone_image as generate_standalone_image,
)


def _slug(stage: str) -> str:
    return (
        re.sub(r"[^\w가-힣-]+", "-", stage, flags=re.UNICODE).strip("-")[:42]
        or "textbook"
    )


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(_jsonable(value), ensure_ascii=False), encoding="utf-8"
    )
    temporary.replace(path)


class _AsyncResource:
    """Awaitable adapter; the existing SDK call and retry policy stay unchanged."""

    def __init__(self, resource):
        self.resource = resource

    def __getattr__(self, name):
        method = getattr(self.resource, name)

        async def invoke(**kwargs):
            return method(**kwargs)

        return invoke


class TextbookUsage:
    def __init__(self, user_id: int, job_id: str, output: Path, topic: str = ""):
        if user_id < 1 or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise ValueError("Invalid textbook accounting identity")
        self.user_id, self.job_id, self.output, self.topic = (
            user_id,
            job_id,
            Path(output),
            topic,
        )

    @classmethod
    def from_environment(cls, output: Path, topic: str):
        if os.getenv("TEXTBOOK_WEB_USAGE") != "1":
            return None
        return cls(
            int(os.environ["TEXTBOOK_USAGE_USER_ID"]),
            os.environ["TEXTBOOK_USAGE_JOB_ID"],
            output,
            topic,
        )

    def context(
        self, stage: str, key: str, operation: str = "textbook_generation"
    ) -> dict:
        return {
            "operation": operation,
            "stage": stage,
            "item_key": f"{self.job_id}:{key}",
            "metadata": {
                "textbook_job_id": self.job_id,
                "textbook_topic": self.topic[:260],
            },
        }

    def create_response(
        self, stage: str, client, kwargs: dict, *, key: str | None = None
    ):
        key = key or _slug(stage)
        marker = self.output / "api_tasks" / f"{key}.ledger.json"
        previous = _read(marker)
        if previous:
            if previous.get("response_id"):
                response = client.responses.retrieve(previous["response_id"])
                if _field(response, "status", "completed") not in {
                    "queued",
                    "in_progress",
                }:
                    self.settle(stage, response, key=key)
                return response
            raise OpenAIAmbiguousRequestError(
                "기존 교재 요청의 과금 여부가 불명확합니다. 자동 재호출하지 않습니다."
            )
        context = self.context(stage, key)
        token_counter = getattr(client.responses, "input_tokens", None)
        proxy = SimpleNamespace(
            responses=SimpleNamespace(
                input_tokens=_AsyncResource(token_counter) if token_counter else None
            )
        )
        model = str(kwargs["model"])
        hold = asyncio.run(_response_reserve_cost(proxy, model, kwargs))
        event = asyncio.run(
            reserve_usage(
                user_id=self.user_id,
                kind="responses",
                model=model,
                endpoint="responses.create",
                reserve_usd=hold,
                **context,
            )
        )
        try:
            _save(marker, {"event_id": event, "model": model, "stage": stage})
        except BaseException:
            asyncio.run(cancel_reservation(event))
            raise
        try:
            response = client.responses.create(**kwargs)
        except BaseException as exc:
            if not isinstance(exc, Exception):
                asyncio.run(mark_ambiguous_usage(event, exc))
                raise
            try:
                asyncio.run(_raise_after_provider_error(event, exc))
            except OpenAIAmbiguousRequestError:
                raise
            except BaseException:
                marker.unlink(
                    missing_ok=True
                )  # A definitively rejected request may be corrected and retried.
                raise
        _save(
            marker,
            {
                "event_id": event,
                "model": model,
                "stage": stage,
                "response_id": _field(response, "id", None),
                "request_id": _request_id(response),
            },
        )
        if _field(response, "status", "completed") not in {"queued", "in_progress"}:
            self.settle(stage, response, key=key)
        return response

    def settle(self, stage: str, response, *, key: str | None = None):
        key = key or _slug(stage)
        raw = _jsonable(response)
        marker = _read(self.output / "api_tasks" / f"{key}.ledger.json")
        model = str(
            _field(raw, "model", None)
            or marker.get("model")
            or _read(self.output / "config.json").get("model")
            or ""
        )
        receipt = {
            "response": {
                "id": _field(raw, "id", None),
                "model": model,
                "status": _field(raw, "status", "completed"),
                "usage": _field(raw, "usage", None),
                "output": [
                    item
                    for item in _field(raw, "output", []) or []
                    if _field(item, "type", "") == "web_search_call"
                ],
            },
            "request_id": marker.get("request_id") or _request_id(response),
            "stage": stage,
            "key": key,
        }
        # Persist provider evidence before settlement so a crash can reconcile it.
        _save(self.output / "api_tasks" / f"{key}.provider.json", receipt)
        return asyncio.run(self.import_receipt(receipt))

    async def import_receipt(self, receipt: dict, created_at: str | None = None):
        raw = receipt["response"]
        if not raw.get("usage") or not raw.get("model"):
            # The caller must retain any existing hold; absent provider usage
            # cannot be converted into a fabricated zero-cost completion.
            return None  # No fabricated token counts or guessed aggregate charges.
        cost, values = _response_usage_cost(raw["model"], raw["usage"], raw)
        context = self.context(receipt["stage"], receipt["key"])
        values["metadata"].update(
            context.pop("metadata"), provider_response_id=raw.get("id")
        )
        return await completed_usage_once(
            user_id=self.user_id,
            kind="responses",
            model=raw["model"],
            cost_usd=cost,
            request_id=receipt.get("request_id"),
            created_at=created_at,
            **context,
            **values,
        )

    def generate_image(self, client, dest: Path, **kwargs):
        key = "image-" + dest.stem
        context = self.context("이미지 구성", key, "textbook_image")

        async def invoke():
            db = await get_connection()
            try:
                row = await (
                    await db.execute(
                        "SELECT id FROM openai_usage_events WHERE user_id=? AND operation=? AND item_key=? LIMIT 1",
                        (self.user_id, context["operation"], context["item_key"]),
                    )
                ).fetchone()
            finally:
                await db.close()
            if row:
                raise OpenAIAmbiguousRequestError(
                    "이미 요청한 교재 이미지입니다. 비용 중복을 막기 위해 자동 재생성하지 않습니다."
                )
            proxy = SimpleNamespace(images=_AsyncResource(client.images))
            return await images_generate(
                proxy, user_id=self.user_id, usage_context=context, **kwargs
            )

        return asyncio.run(invoke())

    def write_usage_summary(self):
        """Keep the downloadable usage report consistent with the account ledger."""

        async def summary():
            db = await get_connection()
            try:
                rows = await (
                    await db.execute(
                        "SELECT kind, model, status, cost_usd, input_tokens, output_tokens, metadata_json "
                        "FROM openai_usage_events WHERE user_id=? AND item_key LIKE ? "
                        "AND operation IN ('textbook_generation', 'textbook_image') ORDER BY id",
                        (self.user_id, self.job_id + ":%"),
                    )
                ).fetchall()
            finally:
                await db.close()
            costs = {}
            searches = 0
            for row in rows:
                if row["status"] != "finalized":
                    continue
                costs[row["kind"]] = costs.get(row["kind"], 0.0) + row["cost_usd"]
                searches += json.loads(row["metadata_json"] or "{}").get(
                    "web_search_calls", 0
                )
            return {
                "estimated_cost_usd": sum(costs.values()),
                "cost_by_kind": costs,
                "web_search_calls": searches,
                "usage_events": len(rows),
            }

        report = _read(self.output / "usage.json")
        report["account_usage"] = asyncio.run(summary())
        report["rough_cost_usd"] = report["account_usage"]["estimated_cost_usd"]
        report["note"] = (
            "계정 사용 내역과 동일한 실측 토큰 기반 추정 비용입니다. 웹 검색과 이미지 호출을 포함하며 실제 청구액은 OpenAI 대시보드에서 확인하세요."
        )
        _save(self.output / "usage.json", report)
