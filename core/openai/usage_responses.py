import asyncio
import os
from typing import Any

from core.openai.usage_ledger import (
    OpenAIAmbiguousRequestError,
    _field,
    _jsonable,
    _raise_after_provider_error,
    finalize_usage,
    mark_ambiguous_usage,
    reserve_usage,
)
from core.openai.usage_pricing import (
    _bool_env,
    _embedding_rate,
    _number,
    _positive_float_env,
    _text_rate,
)
from core.openai.usage_provider_common import _pricing_snapshot, _request_id


async def _count_response_input_tokens(client, *, model: str, **kwargs) -> int | None:
    if not _bool_env("OPENAI_USE_INPUT_TOKEN_COUNT", True):
        return None
    resource = getattr(getattr(client, "responses", None), "input_tokens", None)
    creator = getattr(resource, "create", None)
    if creator is None:
        return None
    payload = {"model": model}
    for key in (
        "input",
        "instructions",
        "text",
        "tools",
        "reasoning",
        "truncation",
        "conversation",
        "metadata",
        "previous_response_id",
    ):
        if key in kwargs and kwargs[key] is not None:
            payload[key] = kwargs[key]
    try:
        counted = await creator(**payload)
    except Exception:  # noqa: BLE001 - optional token-count fallback
        return None
    value = _field(counted, "input_tokens")
    tokens = int(_number(value))
    return tokens if tokens > 0 else None


def web_search_calls(response: Any) -> int:
    """Bill searches, excluding reasoning-tool page-open/find actions."""
    return sum(
        1
        for item in _field(response, "output", []) or []
        if _field(item, "type", "") == "web_search_call"
        and _field(_field(item, "action", {}), "type", "search") == "search"
        and _field(item, "status", "completed") == "completed"
    )


def _web_search_rate() -> float:
    return _positive_float_env("OPENAI_WEB_SEARCH_CALL_USD", 0.01)


def _response_usage_cost(
    model: str, usage: Any, response: Any = None
) -> tuple[float, dict]:
    if usage is None:
        raise RuntimeError("OpenAI Responses 응답에 provider usage가 없습니다.")
    rate = _text_rate(model)
    if not rate:
        raise RuntimeError(
            f"가격 정보가 없는 OpenAI 텍스트 모델입니다: {model}. "
            "OPENAI_PRICING_JSON에 단가를 등록하세요."
        )
    input_tokens = int(_number(_field(usage, "input_tokens")))
    output_tokens = int(_number(_field(usage, "output_tokens")))
    if input_tokens <= 0 and output_tokens <= 0:
        raise RuntimeError(
            "OpenAI Responses provider usage의 token 수가 비어 있습니다."
        )
    details = _field(usage, "input_tokens_details", {})
    cached = int(_number(_field(details, "cached_tokens")))
    uncached = max(0, input_tokens - cached)
    cost = (
        uncached * rate.input_per_million
        + cached * rate.cached_input_per_million
        + output_tokens * rate.output_per_million
    ) / 1_000_000
    searches = web_search_calls(response)
    search_cost = searches * _web_search_rate()
    return cost + search_cost, {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_input_tokens": cached,
        "usage": _jsonable(usage),
        "pricing": _pricing_snapshot(
            "responses",
            model,
            {"web_search_per_call": _web_search_rate()} if searches else {},
        ),
        "metadata": {
            "billing_basis": "response_usage",
            "usage_source": "provider",
            "web_search_calls": searches,
            "web_search_cost_usd": search_cost,
        },
    }


async def _response_reserve_cost(
    client, model: str, kwargs: dict, *, budget_input_bytes: int = 0
) -> float:
    """Budget hold only. Never invent token counts when the provider cannot count them."""
    rate = _text_rate(model)
    if not rate:
        raise RuntimeError(
            f"가격 정보가 없는 OpenAI 텍스트 모델입니다: {model}. "
            "OPENAI_PRICING_JSON에 단가를 등록하세요."
        )

    floor = _positive_float_env("OPENAI_RESPONSE_RESERVE_MIN_USD", 0.005)
    search_hold = 0.0
    if any(
        _field(tool, "type", "") == "web_search" for tool in kwargs.get("tools", [])
    ):
        search_hold = (
            max(1, int(kwargs.get("max_tool_calls") or 1)) * _web_search_rate()
        )
    input_tokens = await _count_response_input_tokens(client, **kwargs)
    if input_tokens is None:
        # No token estimate: hold a configurable dollar amount instead.
        fallback = _positive_float_env("OPENAI_RESPONSE_RESERVE_FALLBACK_USD", 0.25)
        if int(budget_input_bytes) > 0:
            fallback += _positive_float_env(
                "OPENAI_RESPONSE_RESERVE_FILE_BUFFER_USD", 0.10
            )
        return max(floor, fallback + search_hold)

    max_output_tokens = int(
        kwargs.get("max_output_tokens")
        or os.getenv("OPENAI_RESPONSE_RESERVE_OUTPUT_TOKENS", "32768")
    )
    max_output_tokens = max(1, max_output_tokens)
    hold = (
        input_tokens * rate.input_per_million
        + max_output_tokens * rate.output_per_million
    ) / 1_000_000
    if int(budget_input_bytes) > 0:
        hold += _positive_float_env("OPENAI_RESPONSE_RESERVE_FILE_BUFFER_USD", 0.10)
    return max(floor, hold + search_hold)


async def responses_create(
    client,
    *,
    user_id: int,
    lecture_id: int | None = None,
    budget_input_bytes: int = 0,
    usage_context: dict | None = None,
    **kwargs,
):
    model = str(kwargs.get("model") or "")
    context = usage_context or {}
    event = await reserve_usage(
        user_id=user_id,
        lecture_id=lecture_id,
        kind="responses",
        endpoint="responses.create",
        operation=context.get("operation"),
        stage=context.get("stage"),
        item_key=context.get("item_key"),
        item_index=context.get("item_index"),
        metadata=context.get("metadata") or {},
        model=model,
        reserve_usd=await _response_reserve_cost(
            client, model, kwargs, budget_input_bytes=budget_input_bytes
        ),
    )
    try:
        response = await client.responses.create(**kwargs)
    except asyncio.CancelledError as exc:
        await mark_ambiguous_usage(event, exc)
        raise
    except Exception as exc:  # noqa: BLE001 - provider boundary
        await _raise_after_provider_error(event, exc)
    try:
        cost, values = _response_usage_cost(
            model, getattr(response, "usage", None), response
        )
        await finalize_usage(
            event, request_id=_request_id(response), **values, cost_usd=cost
        )
    except asyncio.CancelledError as exc:
        await mark_ambiguous_usage(event, exc)
        raise
    except Exception as exc:
        await mark_ambiguous_usage(event, exc)
        raise OpenAIAmbiguousRequestError(
            "OpenAI 요청은 완료됐지만 비용 기록을 확정하지 못해 자동 재시도하지 않습니다."
        ) from exc
    return response


async def embeddings_create(
    client,
    *,
    user_id: int,
    lecture_id: int | None = None,
    usage_context: dict | None = None,
    **kwargs,
):
    model = str(kwargs.get("model") or "text-embedding-3-small")
    rate = _embedding_rate(model)
    if rate is None:
        raise RuntimeError(f"가격 정보가 없는 OpenAI 임베딩 모델입니다: {model}")
    context = usage_context or {}
    event = await reserve_usage(
        user_id=user_id,
        lecture_id=lecture_id,
        kind="embeddings",
        endpoint="embeddings.create",
        operation=context.get("operation"),
        stage=context.get("stage"),
        item_key=context.get("item_key"),
        item_index=context.get("item_index"),
        metadata=context.get("metadata") or {},
        model=model,
        reserve_usd=_positive_float_env("OPENAI_EMBEDDING_RESERVE_USD", 0.01),
    )
    try:
        response = await client.embeddings.create(**kwargs)
    except asyncio.CancelledError as exc:
        await mark_ambiguous_usage(event, exc)
        raise
    except Exception as exc:  # noqa: BLE001 - provider boundary
        await _raise_after_provider_error(event, exc)
    try:
        usage = getattr(response, "usage", None)
        if usage is None:
            raise RuntimeError("OpenAI Embeddings 응답에 provider usage가 없습니다.")
        tokens = int(
            _number(_field(usage, "prompt_tokens", _field(usage, "total_tokens", 0)))
        )
        if tokens <= 0:
            raise RuntimeError(
                "OpenAI Embeddings provider usage의 token 수가 비어 있습니다."
            )
        await finalize_usage(
            event,
            cost_usd=tokens * float(rate) / 1_000_000,
            input_tokens=tokens,
            request_id=_request_id(response),
            usage=_jsonable(usage),
            pricing=_pricing_snapshot("embeddings", model),
            metadata={"billing_basis": "embedding_usage", "usage_source": "provider"},
        )
    except asyncio.CancelledError as exc:
        await mark_ambiguous_usage(event, exc)
        raise
    except Exception as exc:
        await mark_ambiguous_usage(event, exc)
        raise OpenAIAmbiguousRequestError(
            "OpenAI 요청은 완료됐지만 비용 기록을 확정하지 못해 자동 재시도하지 않습니다."
        ) from exc
    return response
