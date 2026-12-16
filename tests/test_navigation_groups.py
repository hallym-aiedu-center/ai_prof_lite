"""Regression checks for desktop/mobile navigation grouping and translations."""

from pathlib import Path
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest
from jinja2 import Environment, FileSystemLoader
from lxml import html


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_GROUPS = [
    ("/dashboard",),
    ("/lectures", "/textbooks", "/studio/console"),
    ("/moodle/courses", "/settings/lti"),
    ("/settings/profile",),
]
GROUP_KEYS = ("nav_home", "nav_content", "nav_lms", "nav_account_settings")
MENU_KEYS = GROUP_KEYS + ("nav_ai_lectures", "nav_studio", "nav_moodle", "nav_canvas")


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
def test_navigation_groups_and_translations(language):
    xml_path = ROOT / "core" / "lang" / "xml" / f"{language}.xml"
    translations = {
        element.attrib["name"]: element.text
        for element in ET.parse(xml_path).getroot().findall("string")
    }
    for key in MENU_KEYS:
        assert translations.get(f"base.{key}"), (language, key)

    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    env.globals.update(
        t=lambda key: translations.get(key, key),
        current_language=lambda: language,
        current_language_preference=lambda: language,
        language_options=lambda: [
            ("auto", "Auto"),
            ("ko", "한국어"),
            ("en", "English"),
        ],
    )
    rendered = env.get_template("base.html").render(
        user={"name": "Teacher", "email": "teacher@example.test"},
        request=SimpleNamespace(url=SimpleNamespace(path="/studio/console", query="")),
        csrf_token="test-only-token",
        active_page="studio_console",
    )
    root = html.fromstring(rendered)
    desktop = root.xpath("//aside/nav")[0]
    mobile = root.xpath(
        "//div[contains(concat(' ', normalize-space(@class), ' '), ' mobile-menu-scroll ')]"
    )[0]
    desktop_groups = desktop.xpath("./div")
    mobile_groups = mobile.xpath(
        "./div[contains(concat(' ', normalize-space(@class), ' '), ' mt-5 ')]"
    )
    assert len(desktop_groups) == len(mobile_groups) == 4

    for idx, (key, expected_hrefs) in enumerate(zip(GROUP_KEYS, EXPECTED_GROUPS)):
        for group in (desktop_groups[idx], mobile_groups[idx]):
            assert translations[f"base.{key}"] in " ".join(
                group.xpath("./div[1]//text()")
            )
            assert group.xpath(".//a/@href") == list(expected_hrefs)

    studio_desktop = desktop.xpath(".//a[@href='/studio/console']")[0]
    studio_mobile = mobile.xpath(".//a[@href='/studio/console']")[0]
    assert "is-current" in studio_desktop.get("class", "")
    assert "mobile-menu-row" in studio_mobile.get("class", "")
    assert "is-active" in studio_mobile.get("class", "")

    more = root.xpath("//*[@id='mobile-menu-trigger']")[0]
    assert "text-indigo-600" in more.get("class", "")
