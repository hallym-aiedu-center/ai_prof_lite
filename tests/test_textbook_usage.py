"""Real usage-ledger integration; OpenAI SDK calls are stubbed and never billed."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from core.database.client import get_connection
from core.openai.usage import (
    OpenAIAmbiguousRequestError,
    OpenAIBudgetExceeded,
    list_usage_events,
    usage_summary,
)
from core.openai.usage_textbooks import TextbookUsage
from modules.docs.web_usage import reconcile_textbook_usage


class Response:
    def __init__(self, status="completed", usage=True):
        self.id = "resp_textbook_one"
        self.model = "gpt-6.1-sol"
        self.status = status
        self.output_text = "완료된 교재 원고입니다."
        self.usage = (
            {
                "input_tokens": 1000,
                "output_tokens": 500,
                "input_tokens_details": {"cached_tokens": 100},
            }
            if usage
            else None
        )
        self.output = [
            {
                "type": "web_search_call",
                "status": "completed",
                "action": {"type": "search"},
            },
            {
                "type": "web_search_call",
                "status": "completed",
                "action": {"type": "open_page"},
            },
        ]
        self._request_id = "req_textbook_one"

    def model_dump(self, **kwargs):
        return {
            key: value for key, value in vars(self).items() if not key.startswith("_")
        }


def account(tmp_path, job_id="a" * 32):
    output = tmp_path / "data" / "textbook_jobs" / "1" / job_id / "output"
    output.mkdir(parents=True)
    return TextbookUsage(1, job_id, output, "회계 검증용 교재")


def test_background_call_and_cached_resume_are_accounted_once(
    database, tmp_path, monkeypatch
):
    tracking = account(tmp_path)
    final = Response()
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return Response("in_progress", usage=False)

    client = SimpleNamespace(
        responses=SimpleNamespace(create=create, retrieve=lambda identifier: final)
    )
    response = tracking.create_response(
        "제1장 집필",
        client,
        {"model": "gpt-6.1-sol", "input": "test", "background": True},
    )
    before = asyncio.run(usage_summary(1))
    assert (
        response.status == "in_progress"
        and before["spent"] == 0
        and before["reserved"] > 0
    )
    tracking.settle("제1장 집필", final)
    tracking.settle("제1장 집필", final)
    tracking.create_response(
        "제1장 집필", client, {"model": "gpt-6.1-sol", "input": "test"}
    )
    summary = asyncio.run(usage_summary(1))
    expected = (900 * 2.0 + 100 * 0.10 + 500 * 10.0) / 1_000_000 + 0.01
    assert summary["spent"] == pytest.approx(expected) and summary["reserved"] == 0
    events = asyncio.run(list_usage_events(1))
    assert len(calls) == len(events) == 1
    assert events[0]["metadata"]["web_search_calls"] == 1
    assert events[0]["metadata"]["textbook_job_id"] == "a" * 32
    assert (
        events[0]["cached_input_tokens"] == 100
        and events[0]["request_id"] == "req_textbook_one"
    )


@pytest.mark.parametrize("model", ["gpt-6.1-sol", "gpt-5.6"])
def test_actual_bookbuilder_polling_and_cache_use_shared_ledger(
    database, tmp_path, monkeypatch, model
):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from main import BookBuilder, TaskConfig

    tracking = account(tmp_path)
    calls = []
    final = Response()
    final.model = model
    final.output = []
    client = SimpleNamespace(
        responses=SimpleNamespace(
            create=lambda **kwargs: (
                calls.append(kwargs) or Response("in_progress", False)
            ),
            retrieve=lambda identifier: final,
        )
    )
    monkeypatch.setattr("main.time.sleep", lambda _: None)
    builder = BookBuilder(
        client,
        TaskConfig(topic="테스트 교재", model=model, output_dir=tracking.output),
        accounting=tracking,
    )
    assert (
        builder.request("집필", "테스트", check_language=False).output_text
        == final.output_text
    )
    assert (
        builder.request("집필", "테스트", check_language=False).output_text
        == final.output_text
    )
    assert len(calls) == 1 and len(asyncio.run(list_usage_events(1))) == 1
    assert calls[0]["model"] == model
    input_rate, cached_rate, output_rate = (
        (4.0, 0.40, 20.0) if model == "gpt-5.6" else (2.0, 0.10, 10.0)
    )
    assert asyncio.run(usage_summary(1))["spent"] == pytest.approx(
        (900 * input_rate + 100 * cached_rate + 500 * output_rate) / 1_000_000
    )


def test_textbook_budget_rejects_before_provider_call(database, tmp_path):
    async def set_budget():
        db = await get_connection()
        try:
            await db.execute(
                "INSERT INTO user_settings(user_id, openai_budget_usd) VALUES(1, 0.001)"
            )
            await db.commit()
        finally:
            await db.close()

    asyncio.run(set_budget())
    tracking = account(tmp_path)
    calls = []
    client = SimpleNamespace(
        responses=SimpleNamespace(create=lambda **kwargs: calls.append(kwargs))
    )
    with pytest.raises(OpenAIBudgetExceeded):
        tracking.create_response(
            "조사", client, {"model": "gpt-6.1-sol", "input": "test"}
        )
    assert calls == [] and asyncio.run(list_usage_events(1)) == []


def test_ambiguous_textbook_request_is_not_replayed(database, tmp_path):
    tracking = account(tmp_path)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        raise httpx.ReadTimeout("Network response was lost")

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    for _ in range(2):
        with pytest.raises(OpenAIAmbiguousRequestError):
            tracking.create_response(
                "조사", client, {"model": "gpt-6.1-sol", "input": "test"}
            )
    assert len(calls) == 1
    events = asyncio.run(list_usage_events(1))
    assert len(events) == 1 and events[0]["status"] == "ambiguous"
    assert asyncio.run(usage_summary(1))["reserved"] > 0


def test_textbook_image_usage_and_duplicate_guard(database, tmp_path):
    tracking = account(tmp_path)
    result = SimpleNamespace(
        usage={
            "input_tokens": 10,
            "output_tokens": 400,
            "input_tokens_details": {"text_tokens": 10, "image_tokens": 0},
        },
        data=[SimpleNamespace(b64_json="not-an-actual-image")],
        _request_id="req_image",
    )
    calls = []
    client = SimpleNamespace(
        images=SimpleNamespace(generate=lambda **kwargs: calls.append(kwargs) or result)
    )
    dest = tracking.output / "chapter_01_ai.png"
    assert (
        tracking.generate_image(
            client, dest, model="gpt-image-2.5-flare", prompt="test", quality="high"
        )
        is result
    )
    with pytest.raises(OpenAIAmbiguousRequestError):
        tracking.generate_image(
            client, dest, model="gpt-image-2.5-flare", prompt="test", quality="high"
        )
    assert len(calls) == 1
    events = asyncio.run(list_usage_events(1))
    assert (
        events[0]["kind"] == "images"
        and events[0]["metadata"]["textbook_job_id"] == "a" * 32
    )
    assert asyncio.run(usage_summary(1))["spent"] == pytest.approx(
        (10 * 5.0 + 400 * 30.0) / 1_000_000
    )
    tracking.write_usage_summary()
    report = json.loads((tracking.output / "usage.json").read_text())
    assert report["rough_cost_usd"] == pytest.approx(
        asyncio.run(usage_summary(1))["spent"]
    )
    assert report["account_usage"]["cost_by_kind"]["images"] > 0


async def test_existing_checkpoint_backfill_is_private_and_idempotent(
    database, tmp_path
):
    tracking = account(tmp_path)
    folder = tracking.output.parent
    (folder / "job.json").write_text(
        json.dumps({"topic": "기존 교재", "created_at": "2026-10-13T07:30:25+00:00"})
    )
    (tracking.output / "config.json").write_text('{"model":"gpt-6.1-sol"}')
    tasks = tracking.output / "api_tasks"
    tasks.mkdir()
    (tasks / "집필.completed.json").write_text(
        json.dumps({"output_text": "완료", "response": Response().model_dump()})
    )
    await reconcile_textbook_usage(1)
    first = await usage_summary(1)
    await reconcile_textbook_usage(1)
    assert await usage_summary(1) == first and len(await list_usage_events(1)) == 1
    assert first["spent"] > 0
    await reconcile_textbook_usage(2)
    assert await list_usage_events(2) == []
    assert (await list_usage_events(1))[0]["metadata"]["textbook_topic"] == "기존 교재"


def test_incomplete_paid_response_still_appears_in_usage(database, tmp_path):
    tracking = account(tmp_path)
    response = Response("incomplete")
    client = SimpleNamespace(
        responses=SimpleNamespace(create=lambda **kwargs: response)
    )
    tracking.create_response("집필", client, {"model": "gpt-6.1-sol", "input": "test"})
    assert asyncio.run(usage_summary(1))["spent"] > 0
    events = asyncio.run(list_usage_events(1))
    assert len(events) == 1 and events[0]["status"] == "finalized"
