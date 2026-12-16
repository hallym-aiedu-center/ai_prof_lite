"""Rendering and API-contract checks for the existing lecture creation route."""

from __future__ import annotations

from lxml import html
import pytest
from starlette.requests import Request

from core.templates import templates


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
def test_lecture_wizard_keeps_submission_fields_labels_and_translations(language):
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/lectures/new",
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("localhost", 8000),
            "session": {"user_id": 1},
        }
    )
    rendered = templates.env.get_template("lectures/new.html").render(
        request=request,
        user={"name": "Tester", "email": "a@example.test", "language": language},
        active_page="lectures",
        csrf_token="csrf",
        requested_course_id="17",
        defaults={
            "text_model": "custom-text-model",
            "image_model": "gpt-image-2",
            "tts_model": "tts-1",
            "tts_voice": "nova",
            "target_duration_minutes": 50,
            "target_slide_count": 12,
        },
        openai_usage={"spent": 1.25, "budget": 20, "remaining": 18.75},
    )
    root = html.fromstring(rendered)
    form = root.get_element_by_id("lectureForm")
    assert form.get("action") == "/lectures" and form.get("method") == "post"
    assert form.get("enctype") == "multipart/form-data"
    assert {node.get("name") for node in form.xpath(".//*[@name]")} == {
        "csrf_token",
        "title",
        "topic",
        "target_duration_minutes",
        "target_slide_count",
        "reference_files",
        "reference_mode",
        "portrait",
        "text_model",
        "image_model",
        "tts_model",
        "tts_voice",
        "generate_images",
        "review_before_video",
        "upload_to_moodle",
        "moodle_course_id",
        "moodle_section_num",
        "moodle_deploy_mode",
        "moodle_videotracker_cmid",
        "web_search_enabled",
    }
    panels = form.xpath(".//*[@data-lecture-panel]")
    assert len(panels) == 3 and panels[0].get("hidden") is None
    assert all(panel.get("hidden") is not None for panel in panels[1:])
    assert form.xpath(".//select[@name='text_model']/option[@selected]/@value") == [
        "custom-text-model"
    ]
    assert form.xpath(
        ".//select[@name='target_duration_minutes']/option[@selected]/@value"
    ) == ["50"]
    assert form.xpath(
        ".//select[@name='target_slide_count']/option[@selected]/@value"
    ) == ["12"]
    for node in form.xpath(
        ".//input[not(@type='hidden') and not(@type='radio') and not(@type='checkbox')] | .//select | .//textarea"
    ):
        assert node.get("id")
        assert form.xpath(".//label[@for=$identifier]", identifier=node.get("id")), (
            node.get("id")
        )
    text = root.text_content()
    assert "lectures.wizard." not in text and "textbooks." not in text
    assert not root.xpath("//script[not(@src)]")
    assert root.xpath("//*[@data-requested-course='17']")
