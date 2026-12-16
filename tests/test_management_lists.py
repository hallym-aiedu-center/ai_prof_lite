"""Management list behavior with actual JS and translated, real page templates."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from test_studio_console_tabs import render_console
from test_lti_settings_tabs import render_settings


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_management_lists_and_canvas_refresh():
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        ["node", str(root / "tests/management_lists.cjs")],
        cwd=root,
        check=True,
        timeout=15,
    )


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
def test_console_management_controls_are_translated_and_labelled(language):
    document = render_console([], None, language=language)
    root = document.get_element_by_id("local-studio")
    assert "mg-app" in root.get("class")
    assert root.xpath(".//header//button[@data-console-open='publish']")
    assert root.xpath(".//header//button[@data-console-open='quizzes']")
    for prefix in ("local-video", "local-quiz"):
        manager = root.get_element_by_id(prefix + "-manager")
        translations = json.loads(manager.get("data-list-i18n"))
        assert all(
            not value.startswith("management.") for value in translations.values()
        )
        for field in ("search", "filter"):
            assert manager.xpath(f".//label[@for='{prefix}-{field}']")
        assert manager.get_element_by_id(prefix + "-loading").get("role") == "status"
        assert manager.get_element_by_id(prefix + "-no-results") is not None
        assert manager.get_element_by_id(prefix + "-pagination").get("aria-label")
    assert "management." not in root.text_content()


def test_canvas_list_retains_lti_actions_without_api_settings_and_hides_details():
    integrations = [
        {
            "id": index,
            "display_name": f"Campus {index}",
            "issuer": "https://canvas.example.test",
            "client_id": f"client-{index}",
            "deployment_ids": "one,two",
            "updated_at": "2026-10-13 07:30:25",
            "allowed_frame_ancestors": "https://canvas.example.test",
        }
        for index in range(1, 13)
    ]
    document = render_settings(integrations=integrations)
    rows = document.get_element_by_id("lti-connection-list").xpath("./article")
    assert len(rows) == 12
    for row in rows:
        identity = row.get("data-connection-id")
        details = row.xpath("./details[contains(@class, 'mg-connection-details')]")[0]
        assert details.get("open") is None
        assert not details.xpath(".//form")
        assert row.xpath(f".//a[@href='/settings/lti?edit={identity}#lti-edit-form']")
        assert row.xpath(
            f".//form[@action='/settings/lti/{identity}/delete']//input[@name='csrf_token']"
        )
        assert not row.xpath(
            ".//input[@name='oauth_client_secret' or @name='oauth_client_id']"
        )
        assert row.xpath(".//time[@data-management-kst and @datetime]")
    assert document.get_element_by_id("lti-panel-connections").get("hidden") is None
    assert document.get_element_by_id("lti-edit-form").get("hidden") is not None
