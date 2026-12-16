"""Student-first LTI UI: only instructors get the management tab."""

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from core.lti.sessions import Identity
from modules.mentorix_studio.views import studio_launch_response


def test_lti_student_and_instructor_templates():
    app = FastAPI()

    @app.get("/render/student")
    def student(request: Request):
        return studio_launch_response(
            request,
            Identity(
                "iss", "client", "deploy", "ctx-123", "영상 강좌", "student", False
            ),
            "signed-session",
        )

    @app.get("/render/teacher")
    def teacher(request: Request):
        return studio_launch_response(
            request,
            Identity(
                "iss", "client", "deploy", "ctx-123", "영상 강좌", "teacher", True
            ),
            "signed-session",
        )

    with TestClient(app) as client:
        learner = client.get("/render/student")
        assert learner.status_code == 200
        assert 'id="tab-watch"' in learner.text
        assert 'id="watch-panel"' in learner.text
        assert 'id="video-player"' in learner.text
        assert 'id="tab-manage"' not in learner.text
        assert 'id="manage-panel"' not in learner.text
        assert 'id="upload-form"' not in learner.text
        assert 'id="ai-form"' not in learner.text
        assert "ctx-123" not in learner.text

        instructor = client.get("/render/teacher")
        assert instructor.status_code == 200
        assert 'id="tab-watch"' in instructor.text
        assert 'id="tab-manage"' in instructor.text
        assert 'id="manage-panel"' in instructor.text
        assert 'role="tabpanel" aria-labelledby="tab-manage" hidden' in instructor.text
        assert 'id="upload-form"' in instructor.text
        assert 'id="ai-form"' not in instructor.text
        assert 'id="ai-jobs"' not in instructor.text
        assert 'data-context="ctx-123"' in instructor.text
        assert 'id="tab-watch" class="tab is-active"' in instructor.text
