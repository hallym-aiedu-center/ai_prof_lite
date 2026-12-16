"""Run from integrated project root: python -m pytest tests/test_v11_custom_mode.py -q"""

from pathlib import Path
import pytest
from core.lti.settings import LTISettings
from core.lti.sessions import parse_identity, issue_token, decode_session
from jinja2 import Environment, FileSystemLoader

CUSTOM = "https://purl.imsglobal.org/spec/lti/claim/custom"
CONFIG = LTISettings(
    "https://canvas.instructure.com",
    "10006",
    "https://canvas.example.edu/authorize",
    "https://canvas.example.edu/jwks",
    "https://studio.example.edu/lti/launch",
    frozenset({"deploy-1"}),
    ("https://canvas.example.edu",),
    "A_VERY_LONG_RANDOM_SIGNING_SECRET_ABCDEF1234567890",
)


def claims(custom=None):
    c = {
        "iss": CONFIG.issuer,
        "sub": "stu-1",
        "https://purl.imsglobal.org/spec/lti/claim/message_type": "LtiResourceLinkRequest",
        "https://purl.imsglobal.org/spec/lti/claim/version": "1.3.0",
        "https://purl.imsglobal.org/spec/lti/claim/deployment_id": "deploy-1",
        "https://purl.imsglobal.org/spec/lti/claim/context": {"id": "course-11"},
        "https://purl.imsglobal.org/spec/lti/claim/roles": [
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"
        ],
    }
    if custom is not None:
        c[CUSTOM] = custom
    return c


def test_custom_mode_defaults_to_video():
    assert parse_identity(claims(), CONFIG).mode == "video"
    assert parse_identity(claims({}), CONFIG).mode == "video"
    assert parse_identity(claims({"mentorix_picker": "video"}), CONFIG).mode == "video"
    assert parse_identity(claims({"mentorix_picker": ""}), CONFIG).mode == "video"
    assert parse_identity(claims({"mentorix_picker": None}), CONFIG).mode == "video"


def test_custom_quiz_mode_and_signed_session(monkeypatch):
    monkeypatch.setenv(
        "LTI_TOKEN_SECRET", "A_VERY_LONG_RANDOM_SIGNING_SECRET_ABCDEF1234567890"
    )
    person = parse_identity(claims({"mentorix_picker": "quiz"}), CONFIG)
    assert person.mode == "quiz"
    assert decode_session(issue_token(person)).mode == "quiz"


def test_invalid_custom_modes_rejected():
    for val in ["mixed", "other", 3, True, [], {}]:
        with pytest.raises(ValueError):
            parse_identity(claims({"mentorix_picker": val}), CONFIG)


def test_resource_link_must_match_mode():
    c = claims({"mentorix_picker": "quiz", "mentorix_video_id": "video-1"})
    c["https://purl.imsglobal.org/spec/lti/claim/resource_link"] = {"id": "rl-1"}
    with pytest.raises(ValueError):
        parse_identity(c, CONFIG)
    c = claims({"mentorix_picker": "quiz", "mentorix_quiz_id": "quiz-1"})
    c["https://purl.imsglobal.org/spec/lti/claim/resource_link"] = {"id": "rl-1"}
    assert parse_identity(c, CONFIG).quiz_id == "quiz-1"


def test_rendered_tab_modes():
    # Test the actual Jinja template, independent from database/Canvas network.
    path = Path(__file__).parents[1] / "modules/mentorix_studio/templates"
    template = Environment(
        loader=FileSystemLoader(str(path)), autoescape=True
    ).get_template("studio.html")
    for mode in ("video", "quiz"):
        html = template.render(
            course_title="test",
            studio_session="fake",
            is_instructor=False,
            canvas_parent_origin="https://canvas.example.edu",
            launch_quiz_id="",
            launch_video_id="",
            lti_mode=mode,
        )
        assert 'data-mode="' + mode + '"' in html
        if mode == "quiz":
            assert 'id="tab-watch" class="tab" hidden' in html
            assert 'id="tab-quiz" class="tab is-active"' in html
        else:
            assert 'id="tab-watch" class="tab is-active"' in html
            assert 'id="tab-quiz" class="tab" hidden' in html
