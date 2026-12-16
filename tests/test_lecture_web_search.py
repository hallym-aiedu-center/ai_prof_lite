"""Hosted web-search configuration, pricing, persistence, and actual PPTX links."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware
from PIL import Image
from pptx import Presentation

from core.openai.usage import list_usage_events, responses_create, usage_summary
from core.openai.web_search import response_web_sources
from modules.lecture import planner, routes_create
from modules.lecture.repository import get_lecture
from modules.lecture.slide_rendering import build_pptx_from_images


def search_output():
    return [
        {
            "type": "web_search_call",
            "status": "completed",
            "action": {
                "type": "search",
                "sources": [
                    {
                        "url": "https://docs.example.test/reference",
                        "title": "Official reference",
                    },
                    {
                        "url": "https://research.example.test/paper",
                        "title": "Research paper",
                    },
                    {"url": "javascript:alert(1)", "title": "Not a web source"},
                ],
            },
        },
        {
            "type": "web_search_call",
            "status": "completed",
            "action": {"type": "open_page"},
        },
        {
            "type": "message",
            "content": [
                {
                    "annotations": [
                        {
                            "type": "url_citation",
                            "url": "https://docs.example.test/reference",
                            "title": "Cited reference",
                        }
                    ]
                }
            ],
        },
    ]


async def test_web_search_is_enabled_in_initial_and_format_fallback(monkeypatch, plan):
    from tests.test_planner import Client, error, install_usage_passthrough
    from openai import BadRequestError

    failure = error(
        BadRequestError,
        400,
        {"param": "text.format.type", "message": "json_schema not supported"},
    )
    response = SimpleNamespace(output_text=json.dumps(plan), output=search_output())
    for results in ([response], [failure, response]):
        client = Client(results)
        monkeypatch.setattr(planner, "get_client", lambda **kwargs: client)
        install_usage_passthrough(monkeypatch)
        result = await planner.create_lecture_plan(
            api_key="test",
            title="title",
            topic="topic",
            model="gpt-5.1",
            target_slide_count=4,
            user_id=1,
            reference_context="ATTACHED REFERENCE",
            web_search_enabled=True,
        )
        assert result["slides"] == plan["slides"] and result["quiz"] == plan["quiz"]
        assert result["research"] == {"web_search_enabled": True, "web_search_calls": 1}
        assert result["web_sources"] == [
            {"url": "https://docs.example.test/reference", "title": "Cited reference"},
            {"url": "https://research.example.test/paper", "title": "Research paper"},
        ]
        for call in client.responses.create.call_args_list:
            assert call.kwargs["tools"] == [{"type": "web_search"}]
            assert call.kwargs["include"] == ["web_search_call.action.sources"]
            assert (
                call.kwargs["tool_choice"] == "required"
                and call.kwargs["max_tool_calls"] == 3
            )
            assert "ATTACHED REFERENCE" in call.kwargs["input"]


async def test_disabled_web_search_keeps_original_one_call(monkeypatch, plan):
    from tests.test_planner import Client, install_usage_passthrough

    client = Client([SimpleNamespace(output_text=json.dumps(plan))])
    monkeypatch.setattr(planner, "get_client", lambda **kwargs: client)
    install_usage_passthrough(monkeypatch)
    result = await planner.create_lecture_plan(
        api_key="test",
        title="title",
        topic="topic",
        model="gpt-5.1",
        target_slide_count=4,
        user_id=1,
    )
    assert result == plan and client.responses.create.await_count == 1
    assert "tools" not in client.responses.create.call_args.kwargs


async def test_search_fees_are_included_in_shared_account_usage(database):
    response = SimpleNamespace(
        usage={
            "input_tokens": 1000,
            "output_tokens": 500,
            "input_tokens_details": {"cached_tokens": 100},
        },
        output=search_output(),
    )
    client = SimpleNamespace(
        responses=SimpleNamespace(create=AsyncMock(return_value=response))
    )
    await responses_create(
        client,
        user_id=1,
        model="gpt-5.1",
        input="test",
        tools=[{"type": "web_search"}],
        max_tool_calls=3,
    )
    expected = (900 * 1.25 + 100 * 0.125 + 500 * 10) / 1_000_000 + 0.01
    assert (await usage_summary(1))["spent"] == pytest.approx(expected)
    event = (await list_usage_events(1))[0]
    assert (
        event["metadata"]["web_search_calls"] == 1
        and event["metadata"]["web_search_cost_usd"] == 0.01
    )
    assert event["pricing"]["web_search_per_call"] == 0.01


async def test_existing_creation_api_persists_selected_search(
    database, monkeypatch, portrait_bytes
):
    monkeypatch.setattr(
        routes_create, "require_user_openai_api_key", AsyncMock(return_value="test-key")
    )
    enqueue = AsyncMock()
    monkeypatch.setattr(
        routes_create, "get_queue", lambda: SimpleNamespace(enqueue=enqueue)
    )
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-lecture-search")
    app.include_router(routes_create.router, prefix="/lectures")

    @app.get("/_login")
    async def login(request: Request):
        request.session.update(user_id=1, csrf_token="csrf")
        return {"ok": True}

    client = TestClient(app)
    client.get("/_login")
    for selected in ("true", "false"):
        response = client.post(
            "/lectures?ajax=1",
            data={
                "csrf_token": "csrf",
                "title": "웹 검색 강의",
                "topic": "최신 자료",
                "text_model": "gpt-5.1",
                "image_model": "gpt-image-2",
                "tts_model": "tts-1",
                "web_search_enabled": selected,
            },
            files={"portrait": ("portrait.png", portrait_bytes, "image/png")},
            headers={"Accept": "application/json"},
        )
        assert response.status_code == 202
        assert response.json()["web_search_enabled"] is (selected == "true")
        lecture = await get_lecture(response.json()["id"], user_id=1)
        assert bool(lecture["web_search_enabled"]) is (selected == "true")
    assert enqueue.await_count == 2


def test_pptx_preserves_slide_count_and_links_real_sources(tmp_path):
    image = tmp_path / "slide.png"
    Image.new("RGB", (640, 360), "white").save(image)
    sources = response_web_sources(SimpleNamespace(output=search_output()))
    pptx = build_pptx_from_images(
        output_path=tmp_path / "lecture.pptx",
        slide_image_paths=[image, image],
        web_sources=sources,
    )
    deck = Presentation(pptx)
    assert len(deck.slides) == 2
    last = deck.slides[-1]
    links = [
        run.hyperlink.address
        for shape in last.shapes
        if shape.has_text_frame
        for paragraph in shape.text_frame.paragraphs
        for run in paragraph.runs
        if run.hyperlink.address
    ]
    assert links == [source["url"] for source in sources]
    assert all(
        source["url"] in last.notes_slide.notes_text_frame.text for source in sources
    )


async def test_review_keeps_web_sources_without_researching_again(make_lecture, plan):
    from core.jobs.sqlite import SQLiteJobQueue
    from modules.lecture.checkpoints import save_stage
    from modules.lecture.repository import update_lecture
    from modules.lecture.review import update_review_plan

    lecture_id = await make_lecture(review_before_video=True, web_search_enabled=True)
    queue = SQLiteJobQueue()
    await queue.enqueue(lecture_id)
    job = await queue.claim("search-review")
    researched = {
        **plan,
        "web_sources": response_web_sources(SimpleNamespace(output=search_output())),
        "research": {"web_search_enabled": True, "web_search_calls": 1},
    }
    await save_stage(
        lecture_id,
        "plan",
        "completed",
        {"plan": researched, "files": []},
        run_token=job.token,
    )
    await update_lecture(
        lecture_id,
        run_token=job.token,
        status="awaiting_review",
        review_status="awaiting_review",
        plan_json=researched,
    )
    assert await queue.pause_for_review(job)
    researched["slides"][0]["title"] = "수정한 강의 제목"
    await update_review_plan(lecture_id, researched)
    lecture = await get_lecture(lecture_id)
    assert lecture["plan_json"]["web_sources"] == researched["web_sources"]
    assert lecture["plan_json"]["research"]["web_search_calls"] == 1
    assert lecture["status"] == "queued"


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
def test_search_and_usage_widgets_resolve_translations(language):
    from core.templates import templates
    from starlette.requests import Request

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/lectures/1",
            "query_string": b"",
            "headers": [],
            "session": {"user_id": 1},
            "scheme": "http",
            "server": ("localhost", 8000),
        }
    )
    context = {
        "request": request,
        "user": {"language": language},
        "lecture": {
            "web_search_enabled": True,
            "plan_json": {
                "web_sources": [
                    {
                        "url": "https://docs.example.test/reference",
                        "title": "Official source",
                    }
                ],
                "research": {"web_search_calls": 1},
            },
        },
    }
    rendered = templates.env.get_template("lectures/_web_sources.html").render(context)
    assert (
        'href="https://docs.example.test/reference"' in rendered
        and "lectures.search." not in rendered
    )
    context["event"] = {
        "status": "finalized",
        "metadata": {
            "textbook_job_id": "a" * 32,
            "textbook_topic": "테스트 교재",
            "web_search_calls": 1,
            "web_search_cost_usd": 0.01,
        },
    }
    rendered = templates.env.get_template("settings/_textbook_usage.html").render(
        context
    )
    assert (
        f'href="/textbooks/{"a" * 32}"' in rendered
        and "settings.usage." not in rendered
    )
