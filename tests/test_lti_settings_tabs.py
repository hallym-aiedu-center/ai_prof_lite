"""Connection navigation integrates list/creation tabs and keeps the setup drawer."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from jinja2 import Environment, FileSystemLoader
from lxml import html


ROOT = Path(__file__).resolve().parents[1]
OUTGOING = {
    "oidc_login_url": "https://studio.example.test/lti/login",
    "target_link_uri": "https://studio.example.test/lti/launch",
    "redirect_uri": "https://studio.example.test/lti/launch",
    "jwk_method": "Public JWK URL",
    "tool_jwks_url": "https://studio.example.test/lti/jwks",
    "jwk_kid": "test-key",
}
CONFIG = {
    "display_name": "",
    "issuer": "https://canvas.instructure.com",
    "client_id": "",
    "deployment_ids": "",
    "auth_url": "https://sso.canvaslms.com/api/lti/authorize_redirect",
    "jwks_url": "https://sso.canvaslms.com/api/lti/security/jwks",
    "launch_url": "https://studio.example.test/lti/launch",
    "ags_token_url": "",
    "allowed_frame_ancestors": "https://canvas.example.test",
}
FIELDS = {
    "display_name",
    "issuer",
    "client_id",
    "deployment_ids",
    "auth_url",
    "jwks_url",
    "launch_url",
    "ags_token_url",
    "allowed_frame_ancestors",
}


def render_settings(
    *, integrations=(), editing=None, saved=False, deleted=False, error=None
):
    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    env.globals.update(
        t=lambda key: key,
        current_language=lambda: "ko",
        current_language_preference=lambda: "ko",
        language_options=lambda: [("auto", "Auto"), ("ko", "한국어")],
    )
    markup = env.get_template("settings/lti.html").render(
        request=SimpleNamespace(url=SimpleNamespace(path="/settings/lti", query="")),
        user={"name": "Test", "email": "test@example.test"},
        active_page="lti_settings",
        csrf_token="csrf-test",
        outgoing=OUTGOING,
        config={**CONFIG, **(editing or {})},
        integrations=integrations,
        editing=editing,
        saved=saved,
        deleted=deleted,
        error=error,
    )
    return html.fromstring(markup)


@pytest.mark.parametrize(
    ("integrations", "editing", "saved", "deleted", "error", "initial"),
    [
        ([], None, False, False, None, "connections"),
        (
            [
                {
                    "id": 4,
                    "display_name": "Campus Canvas",
                    "issuer": "https://canvas.instructure.com",
                    "client_id": "key",
                    "deployment_ids": "dep1,dep2",
                    "updated_at": "2026-10-10",
                }
            ],
            None,
            False,
            False,
            None,
            "connections",
        ),
        ([], None, True, False, None, "connections"),
        ([], None, False, True, None, "connections"),
        ([], None, False, False, "입력 오류", "editor"),
        ([], {"id": 4, "display_name": "Campus Canvas"}, False, False, None, "editor"),
    ],
)
def test_canvas_settings_navigation_and_existing_forms(
    integrations, editing, saved, deleted, error, initial
):
    document = render_settings(
        integrations=integrations,
        editing=editing,
        saved=saved,
        deleted=deleted,
        error=error,
    )
    root = document.get_element_by_id("lti-settings")
    classes = root.get("class", "").split()
    assert {"mx-auto", "max-w-6xl", "w-full"} <= set(classes)
    assert root.get("data-initial-tab") == initial

    tabs = root.xpath("./nav[@role='tablist']/*[@role='tab']")
    assert [tab.get("data-lti-tab") for tab in tabs] == ["connections", "editor"]
    for tab in tabs:
        target = root.get_element_by_id(tab.get("aria-controls"))
        assert target.get("role") == "tabpanel"
        assert target.get("aria-labelledby") == tab.get("id")
        assert target.get("data-lti-panel") == tab.get("data-lti-tab")
        if tab.get("data-lti-tab") == "connections":
            assert f"({len(integrations)})" in tab.text_content()
        active = initial == tab.get("data-lti-tab")
        assert tab.get("aria-selected") == str(active).lower()
        assert tab.get("tabindex") == ("0" if active else "-1")
    assert tabs[1].get("href") == "/settings/lti#lti-edit-form"

    header = root.xpath("./header")[0]
    guide_trigger = header.get_element_by_id("lti-guide-trigger")
    assert guide_trigger.get("type") == "button"
    assert guide_trigger.get("role") != "tab"
    assert guide_trigger.get("aria-haspopup") == "dialog"
    assert guide_trigger.get("aria-controls") == "lti-guide-drawer"
    create = header.xpath(
        ".//a[@href='/settings/lti#lti-edit-form' and @data-lti-create]"
    )[0]
    assert "mg-button-primary" in create.get("class")
    drawer = root.get_element_by_id("lti-guide-drawer")
    assert drawer.tag == "dialog"
    assert drawer.get("open") is None
    assert drawer.get("aria-labelledby") == "lti-guide-title"
    assert drawer.xpath(
        ".//button[@data-lti-guide-close and @type='button' and @aria-label]"
    )
    assert drawer.get_element_by_id("lti-panel-guide") is not None

    editor = root.get_element_by_id("lti-edit-form")
    form = editor.xpath(".//form[@method='post']")[0]
    expected = (
        f"/settings/lti/{editing['id']}/update" if editing else "/settings/lti/add"
    )
    assert form.get("action") == expected
    assert FIELDS <= set(form.xpath(".//input[@name]/@name"))
    assert form.xpath(".//input[@name='csrf_token']/@value") == ["csrf-test"]
    assert root.xpath(".//a[@href='/settings/lti#lti-edit-form']")
    assert editor.get("role") == "tabpanel"
    breadcrumb = editor.xpath(".//nav[@aria-label='lti.breadcrumb']")[0]
    assert breadcrumb.xpath("./a[@href='#lti-panel-connections']")
    current = breadcrumb.xpath("./span[@aria-current='page']")[0]
    assert current.text == ("lti.edit_tab" if editing else "lti.add_tab")

    for field in ("out_login", "out_target", "out_redirect", "out_jwks"):
        assert root.get_element_by_id(field).get("readonly") is not None
    assert document.xpath(
        "//script[starts-with(@src,'/static/lti-settings-tabs.js?v=')]"
    )

    if editing:
        assert (
            editor.get_element_by_id("display_name").get("value")
            == editing["display_name"]
        )
    if error:
        assert root.xpath(".//*[@role='alert']")


def test_connection_count_and_existing_edit_delete_links():
    integrations = [
        {
            "id": index,
            "display_name": f"Campus {index}",
            "issuer": "https://canvas.instructure.com",
            "client_id": f"key-{index}",
            "deployment_ids": "dep",
            "updated_at": "2026-10-11",
        }
        for index in range(1, 4)
    ]
    document = render_settings(integrations=integrations)
    assert (
        document.get_element_by_id("lti-tab-connections").text_content()
        == "lti.connections_tab (3)"
    )
    connections = document.get_element_by_id("lti-panel-connections")
    for item in integrations:
        assert connections.xpath(
            f".//a[@href='/settings/lti?edit={item['id']}#lti-edit-form']"
        )
        delete_form = connections.xpath(
            f".//form[@action='/settings/lti/{item['id']}/delete']"
        )[0]
        assert delete_form.get("method") == "post"
        assert delete_form.xpath(".//input[@name='csrf_token']/@value") == ["csrf-test"]
