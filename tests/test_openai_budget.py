import base64
import io
import json
import wave
from types import SimpleNamespace

import pytest

from core.database.client import get_connection
from core.openai.usage import (
    OpenAIBudgetExceeded,
    embeddings_create,
    finalize_usage,
    images_generate,
    reserve_usage,
    responses_create,
    speech_create_bytes,
    usage_summary,
)


async def _set_budget(user_id: int, amount: float | None):
    db = await get_connection()
    try:
        await db.execute(
            "INSERT OR REPLACE INTO user_settings(user_id, language, openai_budget_usd) VALUES(?, 'ko', ?)",
            (user_id, amount),
        )
        await db.commit()
    finally:
        await db.close()


async def _events(user_id: int):
    db = await get_connection()
    try:
        return await (
            await db.execute(
                "SELECT * FROM openai_usage_events WHERE user_id=? ORDER BY id",
                (user_id,),
            )
        ).fetchall()
    finally:
        await db.close()


async def test_stale_reservation_is_preserved_and_can_still_finalize(
    database, monkeypatch
):
    monkeypatch.setenv("OPENAI_USAGE_RESERVATION_TTL_MINUTES", "15")
    await _set_budget(1, 1.00)
    event_id = await reserve_usage(
        user_id=1, kind="responses", model="gpt-5.1", reserve_usd=0.40
    )
    db = await get_connection()
    try:
        await db.execute(
            "UPDATE openai_usage_events SET created_at=datetime('now', '-20 minutes') "
            "WHERE id=?",
            (event_id,),
        )
        await db.commit()
    finally:
        await db.close()

    summary = await usage_summary(1)
    assert summary["reserved"] == pytest.approx(0.40)
    row = (await _events(1))[-1]
    assert row["status"] == "ambiguous"

    await finalize_usage(event_id, cost_usd=0.25)
    summary = await usage_summary(1)
    assert summary["spent"] == pytest.approx(0.25)
    assert summary["reserved"] == pytest.approx(0.0)


async def test_finalize_usage_rejects_missing_reservation(database):
    with pytest.raises(RuntimeError, match="could not be finalized"):
        await finalize_usage(999999, cost_usd=0.10)


async def test_user_budget_blocks_concurrent_reserved_spend(database):
    await _set_budget(1, 1.00)
    first = await reserve_usage(
        user_id=1, kind="responses", model="gpt-5.1", reserve_usd=0.70
    )
    with pytest.raises(OpenAIBudgetExceeded):
        await reserve_usage(
            user_id=1, kind="images", model="gpt-image-2", reserve_usd=0.31
        )
    await finalize_usage(first, cost_usd=0.40)
    second = await reserve_usage(
        user_id=1, kind="images", model="gpt-image-2", reserve_usd=0.50
    )
    assert second > first
    summary = await usage_summary(1)
    assert summary["spent"] == pytest.approx(0.40)
    assert summary["reserved"] == pytest.approx(0.50)
    assert summary["remaining"] == pytest.approx(0.10)


@pytest.mark.parametrize(
    ("model", "input_rate", "cached_rate", "output_rate"),
    [
        ("gpt-5.1", 1.25, 0.125, 10.0),
        ("gpt-5.6", 4.0, 0.40, 20.0),
        ("gpt-5.6-sol", 4.0, 0.40, 20.0),
        ("gpt-5.6-sol-2026-10-13", 4.0, 0.40, 20.0),
    ],
)
async def test_response_cost_uses_selected_model_and_actual_usage(
    database, monkeypatch, model, input_rate, cached_rate, output_rate
):
    monkeypatch.delenv("OPENAI_PRICING_JSON", raising=False)
    await _set_budget(1, 2.00)
    monkeypatch.setenv("OPENAI_RESPONSE_RESERVE_MIN_USD", "0.000001")
    response = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=1000,
            output_tokens=500,
            input_tokens_details=SimpleNamespace(cached_tokens=200),
        ),
        output_text="ok",
        _request_id="req_resp_123",
    )

    class InputTokens:
        async def create(self, **kwargs):
            return SimpleNamespace(input_tokens=321)

    class Responses:
        def __init__(self):
            self.input_tokens = InputTokens()

        async def create(self, **kwargs):
            assert kwargs["model"] == model
            return response

    client = SimpleNamespace(responses=Responses())
    await responses_create(
        client,
        user_id=1,
        model=model,
        input="x",
        max_output_tokens=500,
        usage_context={
            "operation": "unit_response",
            "stage": "tests",
            "item_key": "response_case",
            "item_index": 1,
        },
    )

    summary = await usage_summary(1)
    expected = (800 * input_rate + 200 * cached_rate + 500 * output_rate) / 1_000_000
    assert summary["spent"] == pytest.approx(expected)
    assert summary["reserved"] == 0
    rows = await _events(1)
    assert rows[-1]["model"] == model
    assert rows[-1]["input_tokens"] == 1000
    assert rows[-1]["cached_input_tokens"] == 200
    assert rows[-1]["output_tokens"] == 500
    assert rows[-1]["operation"] == "unit_response"
    assert rows[-1]["stage"] == "tests"
    assert rows[-1]["item_key"] == "response_case"
    assert rows[-1]["request_id"] == "req_resp_123"


@pytest.mark.parametrize("override_model", ["gpt-5.6", "gpt-5.6-sol"])
def test_gpt_56_price_override_takes_precedence(monkeypatch, override_model):
    from core.openai.usage_responses import _response_usage_cost

    monkeypatch.setenv(
        "OPENAI_PRICING_JSON",
        json.dumps(
            {
                "text": {
                    override_model: {
                        "input": 5.0,
                        "cached_input": 0.5,
                        "output": 30.0,
                    }
                }
            }
        ),
    )
    cost, values = _response_usage_cost(
        "gpt-5.6",
        {
            "input_tokens": 1000,
            "output_tokens": 500,
            "input_tokens_details": {"cached_tokens": 200},
        },
    )
    assert cost == pytest.approx((800 * 5 + 200 * 0.5 + 500 * 30) / 1_000_000)
    assert values["pricing"]["rates"]["input_per_million"] == 5.0


def test_unknown_gpt_56_variant_does_not_inherit_sol_price(monkeypatch):
    from core.openai.usage_responses import _response_usage_cost

    monkeypatch.delenv("OPENAI_PRICING_JSON", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_PRICING_JSON"):
        _response_usage_cost(
            "gpt-5.6-custom",
            {
                "input_tokens": 1000,
                "output_tokens": 500,
            },
        )


async def test_embedding_usage_is_added_to_same_account_ledger(database):
    await _set_budget(1, 1.00)
    response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=250, total_tokens=250),
        data=[SimpleNamespace(embedding=[1.0, 0.0])],
        _request_id="req_embed_123",
    )

    class Embeddings:
        async def create(self, **kwargs):
            return response

    client = SimpleNamespace(embeddings=Embeddings())
    result = await embeddings_create(
        client,
        user_id=1,
        model="text-embedding-3-small",
        input=["semantic reference"],
        usage_context={
            "operation": "unit_embedding",
            "stage": "tests",
            "item_key": "embed_1",
        },
    )
    assert result is response
    summary = await usage_summary(1)
    assert summary["spent"] == pytest.approx(250 * 0.02 / 1_000_000)
    row = (await _events(1))[-1]
    assert row["kind"] == "embeddings"
    assert row["model"] == "text-embedding-3-small"
    assert row["input_tokens"] == 250
    assert row["operation"] == "unit_embedding"
    assert row["request_id"] == "req_embed_123"


async def test_image_generation_uses_provider_usage(database):
    await _set_budget(1, 1.00)
    response = SimpleNamespace(
        data=[SimpleNamespace(b64_json="unused")],
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=400,
            input_tokens_details=SimpleNamespace(text_tokens=10, image_tokens=0),
            output_tokens_details=SimpleNamespace(image_tokens=400),
        ),
        _request_id="req_img_123",
    )

    class Images:
        async def generate(self, **kwargs):
            return response

    client = SimpleNamespace(images=Images())
    await images_generate(
        client,
        user_id=1,
        model="gpt-image-2",
        prompt="diagram",
        quality="low",
        size="1024x1024",
        usage_context={
            "operation": "unit_image",
            "stage": "tests",
            "item_key": "image_1",
        },
    )
    summary = await usage_summary(1)
    expected = (10 * 2.5 + 400 * 15.0) / 1_000_000
    assert summary["spent"] == pytest.approx(expected)
    row = (await _events(1))[-1]
    assert row["kind"] == "images"
    assert row["model"] == "gpt-image-2"
    assert row["input_tokens"] == 10
    assert row["output_tokens"] == 400
    assert row["operation"] == "unit_image"
    assert row["request_id"] == "req_img_123"


def _wav_bytes(seconds: float = 1.0, sample_rate: int = 8000) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x00\x00" * int(sample_rate * seconds))
    return output.getvalue()


async def test_tts_usage_is_added_to_same_account_ledger(database):
    await _set_budget(1, 1.00)
    audio = _wav_bytes(1.0)
    encoded = base64.b64encode(audio).decode("ascii")
    sse = (
        "data: "
        + json.dumps({"type": "speech.audio.delta", "audio": encoded})
        + "\n\n"
        + "data: "
        + json.dumps(
            {
                "type": "speech.audio.done",
                "usage": {
                    "input_tokens": 40,
                    "output_tokens": 20,
                    "input_tokens_details": {"cached_tokens": 0},
                },
            }
        )
        + "\n\n"
    ).encode("utf-8")

    class Speech:
        async def create(self, **kwargs):
            assert kwargs["stream_format"] == "sse"
            assert kwargs["extra_headers"]["Accept"] == "text/event-stream"
            return SimpleNamespace(content=sse, _request_id="req_tts_123")

    client = SimpleNamespace(audio=SimpleNamespace(speech=Speech()))
    result = await speech_create_bytes(
        client,
        user_id=1,
        model="gpt-4o-mini-tts",
        voice="alloy",
        input="테스트 음성",
        response_format="wav",
        usage_context={"operation": "unit_tts", "stage": "tests", "item_key": "tts_1"},
    )
    assert result == audio
    summary = await usage_summary(1)
    expected = (40 * 0.60 + 20 * 12.0) / 1_000_000
    assert summary["spent"] == pytest.approx(expected)
    row = (await _events(1))[-1]
    assert row["kind"] == "tts"
    assert row["model"] == "gpt-4o-mini-tts"
    assert row["status"] == "finalized"
    assert row["input_tokens"] == 40
    assert row["output_tokens"] == 20
    assert row["operation"] == "unit_tts"
    assert row["request_id"] == "req_tts_123"


async def test_budget_gate_stops_provider_call_before_spend(database):
    await _set_budget(1, 0.001)

    class Responses:
        def __init__(self):
            self.called = False

        async def create(self, **kwargs):
            self.called = True
            raise AssertionError("provider must not be called after budget rejection")

    responses = Responses()
    client = SimpleNamespace(responses=responses)
    with pytest.raises(OpenAIBudgetExceeded):
        await responses_create(
            client,
            user_id=1,
            model="gpt-5.1",
            input="large operation",
            max_output_tokens=1000,
        )
    assert responses.called is False


async def test_text_model_selection_changes_accounted_cost(database, monkeypatch):
    await _set_budget(1, 5.00)
    monkeypatch.setenv("OPENAI_RESPONSE_RESERVE_MIN_USD", "0.000001")

    class Responses:
        async def create(self, **kwargs):
            return SimpleNamespace(
                output_text="ok",
                usage=SimpleNamespace(
                    input_tokens=1000,
                    output_tokens=1000,
                    input_tokens_details=SimpleNamespace(cached_tokens=0),
                ),
            )

    client = SimpleNamespace(responses=Responses())
    await responses_create(
        client, user_id=1, model="gpt-5.1", input="x", max_output_tokens=1000
    )
    await responses_create(
        client, user_id=1, model="gpt-4.1", input="x", max_output_tokens=1000
    )

    rows = await _events(1)
    by_model = {
        row["model"]: row["cost_usd"] for row in rows if row["kind"] == "responses"
    }
    assert by_model["gpt-5.1"] == pytest.approx((1.25 + 10.0) / 1000)
    assert by_model["gpt-4.1"] == pytest.approx((2.0 + 8.0) / 1000)
    assert by_model["gpt-5.1"] != by_model["gpt-4.1"]


async def test_response_reservation_uses_input_token_counter_when_available(
    database, monkeypatch
):
    await _set_budget(1, 1.00)
    monkeypatch.setenv("OPENAI_RESPONSE_RESERVE_MIN_USD", "0.000001")

    class InputTokens:
        def __init__(self):
            self.calls = []

        async def create(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(input_tokens=777)

    class Responses:
        def __init__(self):
            self.input_tokens = InputTokens()

        async def create(self, **kwargs):
            return SimpleNamespace(
                output_text="ok",
                usage=SimpleNamespace(
                    input_tokens=777,
                    output_tokens=50,
                    input_tokens_details=SimpleNamespace(cached_tokens=0),
                ),
            )

    responses = Responses()
    client = SimpleNamespace(responses=responses)
    await responses_create(
        client, user_id=1, model="gpt-5.1", input="hello", max_output_tokens=50
    )
    assert len(responses.input_tokens.calls) == 1
    assert responses.input_tokens.calls[0]["model"] == "gpt-5.1"
    assert responses.input_tokens.calls[0]["input"] == "hello"


def test_paid_openai_calls_are_centralized_in_usage_layer():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    direct_patterns = (
        ".responses.create(",
        ".embeddings.create(",
        ".images.generate(",
        ".audio.speech.create(",
        ".chat.completions.create(",
        ".completions.create(",
    )
    offenders = []
    for package in (root / "modules",):
        for path in package.rglob("*.py"):
            relative = str(path.relative_to(root))
            # Standalone textbook CLI with separately supplied API credentials.
            if relative in {
                "modules/docs/main.py",
                "modules/docs/image_assets.py",
            }:
                continue
            text = path.read_text(encoding="utf-8")
            if any(pattern in text for pattern in direct_patterns):
                offenders.append(relative)
    assert offenders == []


async def test_server_mode_applies_same_budget_independently_per_account(
    database, monkeypatch
):
    db = await get_connection()
    try:
        await db.execute(
            "INSERT INTO users(id,email,password_hash) VALUES(2,'second@example.test','unused')"
        )
        await db.commit()
    finally:
        await db.close()

    monkeypatch.setenv("OPENAI_KEY_MODE", "server")
    monkeypatch.setenv("SERVER_OPENAI_ACCOUNT_BUDGET_USD", "1.00")

    first = await reserve_usage(
        user_id=1, kind="responses", model="gpt-5.1", reserve_usd=0.80
    )
    second = await reserve_usage(
        user_id=2, kind="responses", model="gpt-5.1", reserve_usd=0.80
    )
    assert first != second

    with pytest.raises(OpenAIBudgetExceeded):
        await reserve_usage(
            user_id=1, kind="images", model="gpt-image-2", reserve_usd=0.21
        )
    with pytest.raises(OpenAIBudgetExceeded):
        await reserve_usage(
            user_id=2, kind="images", model="gpt-image-2", reserve_usd=0.21
        )

    summary1 = await usage_summary(1)
    summary2 = await usage_summary(2)
    assert summary1["budget"] == pytest.approx(1.0)
    assert summary2["budget"] == pytest.approx(1.0)
    assert summary1["reserved"] == pytest.approx(0.8)
    assert summary2["reserved"] == pytest.approx(0.8)


async def test_ambiguous_openai_failure_preserves_reservation_and_is_not_retryable(
    database,
):
    import httpx

    from core.jobs.errors import retryable
    from core.openai.usage import OpenAIAmbiguousRequestError

    await _set_budget(1, 1.00)

    class Responses:
        async def create(self, **kwargs):
            request = httpx.Request("POST", "https://api.openai.com/v1/responses")
            raise httpx.ReadTimeout("response timed out", request=request)

    client = SimpleNamespace(responses=Responses())
    with pytest.raises(OpenAIAmbiguousRequestError) as caught:
        await responses_create(
            client,
            user_id=1,
            model="gpt-5.1",
            input="ambiguous",
            max_output_tokens=100,
        )

    assert retryable(caught.value) is False
    rows = await _events(1)
    assert rows[-1]["status"] == "ambiguous"
    assert rows[-1]["reserved_cost_usd"] > 0
    summary = await usage_summary(1)
    assert summary["reserved"] == pytest.approx(rows[-1]["reserved_cost_usd"])
