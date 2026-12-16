"""Lecture detail tabs preserve output links and slide-review controls."""

from pathlib import Path
import shutil
import subprocess

from lxml import html
import pytest
from starlette.requests import Request

from core.templates import templates


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
@pytest.mark.parametrize("status", ["queued", "completed", "awaiting_review"])
@pytest.mark.parametrize("web_search", [False, True])
def test_detail_tabs_have_one_visible_panel_and_keep_content(language, status, web_search):
    request = Request({
        "type": "http", "method": "GET", "path": "/lectures/19",
        "query_string": b"", "headers": [], "scheme": "http",
        "server": ("localhost", 8000), "session": {"user_id": 1},
    })
    request.state.csp_nonce = "test-nonce"
    plan = None if status == "queued" else {
        "slides": [{"title": "Slide title", "bullets": ["First", "Second"], "narration": "Narration"}],
        "web_sources": [{"title": "Source", "url": "https://example.test/source"}],
        "research": {"web_search_calls": 1},
    }
    markup = templates.env.get_template("lectures/detail.html").render(
        request=request, user={"name": "Teacher", "language": language},
        active_page="lectures", csrf_token="csrf-test",
        openai_usage={"spent": 1.25, "budget": None},
        lecture={"id": 19, "title": "Lecture", "topic": "Topic", "status": status,
                 "progress": 50, "text_model": "text-model", "image_model": "image-model",
                 "tts_model": "tts-model", "tts_voice": "nova", "plan_json": plan,
                 "web_search_enabled": web_search, "source_files_json": [],
                 "review_before_video": True},
    )
    document = html.fromstring(markup)
    root = document.get_element_by_id("lecture-detail")
    tabs = root.xpath("./nav[@role='tablist']/button")
    assert [tab.get("data-lecture-tab") for tab in tabs] == ["artifacts", "sources", "slides"]
    expected = "slides" if status == "awaiting_review" else "artifacts"
    for tab in tabs:
        active = tab.get("data-lecture-tab") == expected
        panel = root.get_element_by_id(tab.get("aria-controls"))
        assert panel.get("role") == "tabpanel"
        assert panel.get("aria-labelledby") == tab.get("id")
        assert tab.get("aria-selected") == str(active).lower()
        assert tab.get("tabindex") == ("0" if active else "-1")
        assert (panel.get("hidden") is None) == active
    assert root.get_element_by_id("artifactSection").xpath(".//a/@href") == [
        "/lectures/19/download/pptx", "/lectures/19/download/video",
        "/lectures/19/download/audio", "/lectures/19/quiz.json",
    ]
    sources = root.get_element_by_id("lecture-web-sources")
    assert bool(sources.xpath(".//a[@href='https://example.test/source']")) == bool(web_search and plan)
    if not plan:
        assert root.get_element_by_id("lecture-slide-section").xpath(".//p")
    if status == "awaiting_review":
        slides = root.get_element_by_id("lecture-slide-section")
        assert slides.xpath(".//form[@action='/lectures/19/review/approve']")
        editor = slides.xpath(".//form[@action='/lectures/19/review/update']")[0]
        assert editor.xpath(".//input[@name='csrf_token']/@value") == ["csrf-test"]
        assert editor.xpath(".//textarea[@name='slide_1_bullets']/text()") == ["First\nSecond"]
    assert "lectures.detail." not in root.text_content()
    assert "lectures.search." not in root.text_content()


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_detail_tab_clicks_keyboard_links_and_unsaved_edits():
    subprocess.run(["node", "tests/lecture_detail_tabs.cjs"], cwd=ROOT, check=True)
