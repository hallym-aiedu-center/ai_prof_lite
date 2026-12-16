"""Korean, Chinese, Japanese and English coverage for the Studio/LTI pages."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from jinja2 import Environment, FileSystemLoader
from lxml import html

from core.lang.loader import translate

ROOT = Path(__file__).resolve().parents[1]
LANGS = ("ko", "zh", "ja", "en")


@pytest.mark.parametrize("language", LANGS)
def test_studio_and_lti_strings_are_translated(language):
    assert translate("studio.title", language) != "studio.title"
    assert translate("studio.js.required", language) != "studio.js.required"
    assert translate("lti.title", language) != "lti.title"
    assert translate("lti.guide_help", language) != "lti.guide_help"
    if language != "ko":
        assert translate("studio.title", language) != translate("studio.title", "ko")
        assert translate("lti.title", language) != translate("lti.title", "ko")


@pytest.mark.parametrize("language", LANGS)
def test_studio_page_renders_in_language(language):
    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    env.globals.update(
        t=lambda key, **values: translate(key, language, **values),
        current_language=lambda: language,
        current_language_preference=lambda: language,
        language_options=lambda: [("auto", "Auto")],
    )
    markup = env.get_template("studio/console.html").render(
        request=SimpleNamespace(url=SimpleNamespace(path="/studio/console", query="")),
        user={"name": "Teacher", "email": "teacher@example.test"},
        csrf_token="test",
        active_page="studio_console",
        courses=[],
        hidden_courses=[],
        selected_course=None,
        selected_course_label="",
    )
    document = html.fromstring(markup)
    root = document.get_element_by_id("local-studio")
    assert translate("studio.title", language) in document.text_content()
    assert json.loads(root.get("data-i18n"))["required"] == translate(
        "studio.js.required", language
    )
    for key in ("video_delete_confirm", "quiz_delete_confirm"):
        warning = json.loads(root.get("data-i18n"))[key]
        assert "Canvas" in warning and "{count}" in warning
    assert translate("studio.apply", language) in root.text_content()
    assert document.xpath(
        "//script[starts-with(@src,'/static/mentorix_console_v8.js?v=')]"
    )


@pytest.mark.parametrize("language", LANGS)
def test_lti_page_renders_in_language(language):
    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    env.globals.update(
        t=lambda key: translate(key, language),
        current_language=lambda: language,
        current_language_preference=lambda: language,
        language_options=lambda: [("auto", "Auto")],
    )
    outgoing = dict.fromkeys(
        (
            "oidc_login_url",
            "target_link_uri",
            "redirect_uri",
            "jwk_method",
            "tool_jwks_url",
            "jwk_kid",
        ),
        "test",
    )
    config = dict.fromkeys(
        (
            "display_name",
            "issuer",
            "client_id",
            "deployment_ids",
            "auth_url",
            "jwks_url",
            "launch_url",
            "ags_token_url",
            "allowed_frame_ancestors",
        ),
        "",
    )
    markup = env.get_template("settings/lti.html").render(
        request=SimpleNamespace(url=SimpleNamespace(path="/settings/lti", query="")),
        user={"name": "Teacher", "email": "teacher@example.test"},
        active_page="lti_settings",
        csrf_token="test",
        outgoing=outgoing,
        config=config,
        integrations=[],
        editing=None,
        saved=False,
        deleted=False,
        error=None,
    )
    document = html.fromstring(markup)
    assert translate("lti.title", language) in document.text_content()
    assert (
        translate("lti.heading", language) in document.xpath("//h1")[0].text_content()
    )
    assert (
        translate("lti.guide_action", language)
        in document.get_element_by_id("lti-guide-trigger").text_content()
    )
    assert document.xpath("//button[@data-lti-guide-close]/@aria-label") == [
        translate("lti.close_guide", language)
    ]
    assert translate("lti.guide_help", language) in document.text_content()
    assert document.get_element_by_id("lti-settings").xpath(
        "./nav[@role='tablist']/button"
    )
