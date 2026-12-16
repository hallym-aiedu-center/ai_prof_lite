"""LMS address helpers preserve the existing registration and credential forms."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import subprocess

import pytest
import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from jinja2 import Environment, FileSystemLoader
from lxml import html

from core.lang.loader import translate
from core.lti.integrations import validate_input
from core.lti.oidc import validate_id_token
from core.lti.sessions import parse_identity
from core.lti.settings import LTISettings
from test_lti_settings_tabs import CONFIG, render_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def preset_payloads():
    if shutil.which("node") is None:
        pytest.skip("Node is unavailable")
    result = subprocess.run(
        ["node", str(ROOT / "tests/lti_address_presets.cjs"), "--payloads"],
        cwd=ROOT,
        check=True,
        timeout=15,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def test_address_preset_actions(preset_payloads):
    assert len(preset_payloads) == 7
    for payload in preset_payloads:
        # Validate values produced by the actual JS against the existing API.
        validated = validate_input(**payload)
        assert validated["issuer"] == payload["issuer"]
        assert validated["ags_token_url"] == payload["ags_token_url"]
        assert validated["launch_url"] == "https://studio.example.edu/lti/launch"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preset_index", [0, 5, 6], ids=["canvas", "moodle", "blackboard"]
)
@pytest.mark.parametrize("message", ["LtiResourceLinkRequest", "LtiDeepLinkingRequest"])
async def test_existing_lti_verifies_each_lms_with_generated_settings(
    preset_payloads, preset_index, message, monkeypatch
):
    values = validate_input(**preset_payloads[preset_index])
    conf = LTISettings(
        issuer=values["issuer"],
        client_id=values["client_id"],
        auth_url=values["auth_url"],
        jwks_url=values["jwks_url"],
        launch_url=values["launch_url"],
        deployments=frozenset(values["deployment_ids"].split(",")),
        frame_ancestors=tuple(values["allowed_frame_ancestors"].split()),
        token_secret="test-only-session-secret-32-characters",
        ags_token_url=values["ags_token_url"],
    )
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    jwk["kid"] = "test-lms-key"
    now = datetime.now(timezone.utc)
    prefix = "https://purl.imsglobal.org/spec/lti/claim/"
    claims = {
        "iss": conf.issuer,
        "aud": conf.client_id,
        "sub": "instructor-1",
        "nonce": "expected-nonce",
        "iat": now,
        "exp": now + timedelta(minutes=5),
        prefix + "message_type": message,
        prefix + "version": "1.3.0",
        prefix + "deployment_id": "one",
        prefix + "context": {"id": "opaque-course-1", "title": "Course"},
        prefix + "roles": [
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"
        ],
        prefix + "resource_link": {"id": "opaque-resource-1"},
    }
    requested = []

    def respond(request):
        requested.append(str(request.url))
        return httpx.Response(200, json={"keys": [jwk]})

    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: original_client(
            *args, transport=httpx.MockTransport(respond), **kwargs
        ),
    )
    token = jwt.encode(claims, private, algorithm="RS256", headers={"kid": jwk["kid"]})
    verified = await validate_id_token(token, "expected-nonce", conf)
    identity = parse_identity(verified, conf)
    assert identity.issuer == conf.issuer and identity.client_id == conf.client_id
    assert identity.context_id == "opaque-course-1" and identity.instructor
    assert requested == [conf.jwks_url]
    with pytest.raises(HTTPException) as rejected:
        await validate_id_token(token, "wrong-nonce", conf)
    assert rejected.value.status_code == 401


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
def test_preset_controls_are_translated_labelled_and_excluded_from_submission(language):
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=True)
    env.globals["t"] = lambda key: translate(key, language)
    config = {
        **CONFIG,
        "allowed_frame_ancestors": "https://one.example.edu https://two.example.edu",
    }
    document = html.fromstring(
        env.get_template("settings/_lti_address_presets.html").render(config=config)
    )
    assert "lti.preset." not in document.text_content()
    controls = document.xpath(".//button[@data-lti-lms]")
    assert [control.get("data-lti-lms") for control in controls] == [
        "canvas",
        "moodle",
        "blackboard",
    ]
    assert all(
        button.get("type") == "button" and button.get("aria-pressed")
        for button in controls
    )
    site = document.get_element_by_id("lti-lms-site-url")
    assert site.get("value") == "https://one.example.edu"
    assert site.get("name") is None and site.get("required") is None
    assert document.xpath(".//label[@for='lti-lms-site-url']")
    assert document.get_element_by_id("lti-preset-error").get("role") == "alert"
    assert document.xpath(".//*[@data-lti-preset-status and @role='status']")
    assert all(
        not value.startswith("lti.preset.")
        for value in json.loads(document.get("data-preset-i18n")).values()
    )


@pytest.mark.parametrize(
    "platform,issuer,auth_url",
    [
        (
            "canvas",
            "https://canvas.instructure.com",
            "https://sso.canvaslms.com/api/lti/authorize_redirect",
        ),
        (
            "moodle",
            "https://moodle.example.edu/moodle",
            "https://moodle.example.edu/moodle/mod/lti/auth.php",
        ),
        (
            "blackboard",
            "https://blackboard.com",
            "https://developer.blackboard.com/api/v1/gateway/oidcauth",
        ),
    ],
)
def test_list_identifies_lms_without_canvas_api_settings(platform, issuer, auth_url):
    item = {
        **CONFIG,
        "id": 3,
        "display_name": "Campus",
        "issuer": issuer,
        "auth_url": auth_url,
        "deployment_ids": "one",
        "updated_at": "2026-10-13",
    }
    document = render_settings(integrations=[item], editing=item)
    row = document.xpath("//article[@data-connection-id='3']")[0]
    assert row.get("data-connection-platform") == platform
    assert not row.xpath(".//form[contains(@action, '/canvas/')]")
    assert not row.xpath(
        ".//input[@name='oauth_client_secret' or @name='oauth_client_id']"
    )
    assert not row.xpath(".//*[@data-connection-badge]")
    assert "management.api_" not in row.text_content()
    assert "lti.sync_" not in row.text_content()
    assert all(
        node.get("hidden") is not None and not node.text_content()
        for node in row.xpath(".//*[@data-canvas-sync-status]")
    )
    assert document.xpath("//select[@id='lti-connection-filter']/option/@value") == [
        "",
        "canvas",
        "moodle",
        "blackboard",
    ]
    assert not document.xpath("//*[@id='lti-summary-connected']")
    if platform != "canvas":
        assert not row.xpath(".//*[@data-canvas-sync-status]")
    if platform == "moodle":
        assert document.get_element_by_id("lti-lms-site-url").get("value") == issuer
    assert document.xpath(
        "//select[@id='lti-connection-filter']//option[@value='" + platform + "']"
    )
    assert document.xpath("//form[@action='/settings/lti/3/delete']")


@pytest.mark.parametrize(
    "editing", [None, {"id": 7, "display_name": "Existing campus"}]
)
def test_helper_lives_inside_existing_add_or_edit_form(editing):
    document = render_settings(editing=editing)
    helper = document.xpath("//*[@data-lti-presets]")[0]
    form = helper.getparent()
    assert form.tag == "form" and form.get("method") == "post"
    assert form.get("action") == (
        "/settings/lti/7/update" if editing else "/settings/lti/add"
    )
    assert form.xpath(".//input[@name='csrf_token']/@value") == ["csrf-test"]
    assert form.xpath(".//input[@name='launch_url']/@value") == [CONFIG["launch_url"]]
    assert not helper.xpath(".//*[@name]")
    assert document.xpath(
        "//script[starts-with(@src, '/static/lti-address-presets.js?v=')]"
    )
