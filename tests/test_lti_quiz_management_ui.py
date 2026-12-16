"""LTI quiz management: separate grades, verified IDs, role/mode boundaries."""

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import Request
from lxml import html

from core.lti.sessions import Identity
from modules.mentorix_studio.views import studio_launch_response

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("mode", ["quiz", "video"])
@pytest.mark.parametrize("teacher", [True, False])
def test_grades_are_separate_and_keep_instructor_visibility(mode, teacher):
    request = Request(
        {"type": "http", "method": "GET", "path": "/studio", "headers": []}
    )
    identity = Identity(
        "issuer",
        "client",
        'deployment"<&',
        'context"<&',
        "Course",
        "subject",
        teacher,
        resource_link_id='resource"<&',
        mode=mode,
    )
    response = studio_launch_response(request, identity, "signed-session")
    document = html.fromstring(response.body)
    if not teacher:
        assert not document.xpath(
            "//*[@id='quizadmin-panel' or @id='grades-panel' or @id='tab-grades']"
        )
        return
    admin = document.get_element_by_id("quizadmin-panel")
    grades = document.get_element_by_id("grades-panel")
    tab = document.get_element_by_id("tab-grades")
    assert tab.text_content() == "성적 확인"
    assert tab.get("aria-controls") == grades.get("id")
    assert grades.get("aria-labelledby") == tab.get("id")
    assert (tab.get("hidden") is not None) == (mode == "video")
    assert not admin.xpath(
        ".//*[@id='quiz-grade-rows' or @id='legacy-reconcile-panel' or @id='sync-quiz-roster']"
    )
    assert grades.xpath(".//*[@id='quiz-grade-rows']")
    assert grades.xpath(".//*[@id='legacy-reconcile-panel']")
    assert grades.xpath(".//*[@id='sync-quiz-roster']")
    assert grades.xpath(".//h2[text()='퀴즈 성적 확인']")
    assert [
        header.text_content() for header in grades.xpath(".//th[@scope='col']")
    ] == ["학생", "퀴즈", "모듈 링크", "응시 상태", "점수", "응시 시각"]
    assert grades.xpath(".//*[@role='region' and @tabindex='0']")
    codes = admin.xpath(".//dl//code")
    assert [code.text_content() for code in codes] == [
        identity.context_id,
        identity.deployment_id,
        identity.resource_link_id,
    ]
    assert all(code.get("title") == code.text_content() for code in codes)
    assert admin.xpath(".//form[@id='quiz-create-form']")
    assert admin.xpath(".//form[@id='quiz-edit-form']")


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_lti_quiz_tab_state_and_existing_api_actions():
    subprocess.run(
        ["node", str(ROOT / "tests/lti_quiz_management.cjs")],
        cwd=ROOT,
        check=True,
        timeout=15,
    )
