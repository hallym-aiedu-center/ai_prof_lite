from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from core.lti.sessions import Identity
from modules.mentorix_studio.views import studio_launch_response


def test_student_history_and_instructor_upload_tabs():
    app = FastAPI()

    @app.get("/{kind}")
    def render(request: Request, kind: str):
        request.state.lti_frame_ancestors = ("https://canvas-lms.mentorix.kr",)
        return studio_launch_response(
            request,
            Identity(
                "iss",
                "client",
                "deploy",
                "course",
                "알고리즘",
                "sub",
                kind == "teacher",
            ),
            "signed",
        )

    with TestClient(app) as client:
        student = client.get("/student")
        assert student.status_code == 200
        assert 'id="tab-history"' in student.text
        assert 'id="history-panel"' in student.text
        assert 'id="tab-manage"' not in student.text
        assert 'id="ai-form"' not in student.text
        assert 'data-parent-origin="https://canvas-lms.mentorix.kr"' in student.text
        teacher = client.get("/teacher")
        assert 'id="tab-history"' in teacher.text
        assert 'id="tab-manage"' in teacher.text
        assert "영상 업로드" in teacher.text
        assert 'id="upload-form"' in teacher.text
        assert 'id="ai-form"' not in teacher.text


def test_view_history_progress_and_resize_code_present():
    root = Path(__file__).resolve().parents[1]
    js = (root / "modules/mentorix_studio/static/app.js").read_text()
    routes = (root / "modules/mentorix_studio/routes.py").read_text()
    schema = (root / "modules/mentorix_studio/schema.py").read_text()
    for token in (
        "lti.frameResize",
        "ResizeObserver",
        "MutationObserver",
        "/studio/api/history",
        "/progress",
        "playing_seconds",
        "player.currentTime",
        "parent.postMessage",
    ):
        assert token in js
    assert '@router.put("/studio/api/videos/{video_id}/progress")' in routes
    assert "studio_video_progress" in schema
