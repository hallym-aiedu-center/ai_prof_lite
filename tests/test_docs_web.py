"""API integration tests; paid OpenAI calls are never started."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from modules.docs import web


def _pptx_client(language="en"):
    """Paid providers are stubbed; the resulting PNGs and PPTX are real files."""
    import base64
    from io import BytesIO
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (1536, 864), "navy").save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode()
    image_calls, plan_calls = [], []
    plan = {
        "slides": [
            {
                "title": "기본 개념" if language == "ko" else "Foundations",
                "bullets": [
                    "원고의 기본 개념과 원리를 설명합니다."
                    if language == "ko"
                    else "Original chapter concepts."
                ],
                "visual_brief": "핵심 개념의 관계를 보여주는 교육용 도식입니다."
                if language == "ko"
                else "A coherent educational concept diagram.",
            }
        ]
    }

    class Response:
        status = "completed"
        output_text = json.dumps(plan, ensure_ascii=False)

        def __init__(self, kwargs):
            self.id = "resp-pptx-" + str(len(plan_calls))
            self.model = kwargs["model"]
            request = json.loads(kwargs["input"].split("\n\n", 1)[1])
            count = request.get("exact_slides", 1)
            self.output_text = json.dumps(
                {"slides": [plan["slides"][0].copy() for _ in range(count)]},
                ensure_ascii=False,
            )

        def model_dump(self, **kwargs):
            return {
                "id": self.id,
                "status": self.status,
                "model": self.model,
                "output": [],
                "usage": {"input_tokens": 100, "output_tokens": 100},
            }

    def plan_request(**kwargs):
        plan_calls.append(kwargs)
        return Response(kwargs)

    def image_request(**kwargs):
        image_calls.append(kwargs)
        return SimpleNamespace(
            data=[SimpleNamespace(b64_json=encoded)],
            usage={
                "input_tokens": 100,
                "output_tokens": 100,
                "input_tokens_details": {"text_tokens": 100, "image_tokens": 0},
                "output_tokens_details": {"image_tokens": 100},
            },
        )

    return SimpleNamespace(
        responses=SimpleNamespace(create=plan_request),
        images=SimpleNamespace(generate=image_request),
        image_calls=image_calls,
        plan_calls=plan_calls,
    )


def _client(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "_jobs_root", lambda: tmp_path)
    monkeypatch.setattr(
        web,
        "get_user",
        AsyncMock(return_value={"name": "Tester", "email": "a@example.com"}),
    )
    monkeypatch.setattr(
        web, "require_user_openai_api_key", AsyncMock(return_value="sk-test-secret")
    )
    monkeypatch.setattr(web, "validate_api_key", AsyncMock())
    monkeypatch.setenv("OPENAI_KEY_MODE", "user")
    calls = []

    def fake_popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(pid=123)

    monkeypatch.setattr(web.subprocess, "Popen", fake_popen)
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-session-key")
    app.include_router(web.router)

    @app.get("/_login/{user_id}")
    def _login(request: Request, user_id: int):
        request.session["user_id"] = user_id
        request.session["csrf_token"] = "csrf"
        return {"ok": True}

    client = TestClient(app)
    return client, calls


def _create(client):
    return client.post(
        "/textbooks",
        data={
            "csrf_token": "csrf",
            "confirm_paid": "yes",
            "topic": "테스트 인공지능 교재",
            "language": "ko",
            "chapters": "1",
            "words": "500",
            "edition": "long",
            "layout": "classic",
            "images": "none",
            "research_depth": "quick",
        },
        follow_redirects=False,
    )


def test_textbooks_login_csrf_and_spend_consent(tmp_path, monkeypatch):
    client, calls = _client(monkeypatch, tmp_path)
    assert client.get("/textbooks", follow_redirects=False).status_code == 303
    assert _create(client).status_code == 401
    client.get("/_login/3")
    assert client.get("/textbooks").status_code == 200
    assert (
        client.post(
            "/textbooks", data={"topic": "hello", "csrf_token": "bad"}
        ).status_code
        == 403
    )
    response = client.post("/textbooks", data={"topic": "hello", "csrf_token": "csrf"})
    assert response.status_code == 422
    assert not calls


def test_job_is_private_durable_and_download_is_whitelisted(tmp_path, monkeypatch):
    client, calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    response = _create(client)
    assert response.status_code == 303
    url = response.headers["location"]
    job_id = url.rsplit("/", 1)[1]
    assert len(job_id) == 32
    assert len(calls) == 1
    argv, options = calls[0]
    assert argv[:3] == [web.sys.executable, "-m", "modules.docs.web_worker"]
    assert "sk-test-secret" not in repr(argv)
    assert options["env"]["OPENAI_API_KEY"] == "sk-test-secret"
    folder = tmp_path / "3" / job_id
    assert "sk-test-secret" not in (folder / "job.json").read_text()
    assert client.get(f"/textbooks/api/jobs/{job_id}").json()["status"] == "queued"
    assert _create(client).status_code == 409
    assert client.get(url).status_code == 200
    file = folder / "output" / "textbook_long.docx"
    file.parent.mkdir()
    file.write_bytes(b"fake document")
    (folder / "status.json").write_text(
        json.dumps({"status": "completed", "exit_code": 0})
    )
    response = client.get(f"{url}/download/textbook_long.docx")
    assert response.status_code == 200 and response.content == b"fake document"
    assert client.get(f"{url}/download/job.json").status_code == 404
    assert client.get("/textbooks/api/jobs/not-a-job").status_code == 404
    client.get("/_login/4")
    assert client.get(url).status_code == 404
    assert client.get(f"/textbooks/api/jobs/{job_id}").status_code == 404
    assert client.get(f"{url}/download/textbook_long.docx").status_code == 404


def test_server_key_mode_cannot_bypass_account_budget(tmp_path, monkeypatch):
    client, calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    monkeypatch.setenv("OPENAI_KEY_MODE", "server")
    assert _create(client).status_code == 503
    assert not calls


def test_worker_cli_arguments_and_state(tmp_path, monkeypatch):
    from modules.docs import web_worker

    folder = tmp_path / "task"
    folder.mkdir()
    (folder / "job.json").write_text(
        json.dumps(
            {
                "topic": "Testing",
                "audience": "students",
                "language": "ko",
                "chapters": 1,
                "words": 500,
                "edition": "both",
                "layout": "spread",
                "images": "none",
                "research_depth": "quick",
            }
        )
    )
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(web_worker.subprocess, "run", fake_run)
    assert web_worker.run(folder) == 0
    assert "--output" in calls[0][0]
    assert (folder / "status.json").exists()
    assert json.loads((folder / "status.json").read_text())["status"] == "completed"


def test_textbook_translation_catalog():
    """New feature templates must resolve strings in every existing locale."""
    import re
    import xml.etree.ElementTree as ET

    root = Path(__file__).resolve().parents[1]
    snippets = []
    for path in (root / "templates/docs").glob("*.html"):
        template = path.read_text(encoding="utf-8")
        snippets.append(template)
    keys = set(re.findall(r"""t\(["'](textbooks\.[^"']+)""", "".join(snippets)))
    keys = {key for key in keys if not key.endswith((".", "_"))}
    keys.add("base.nav_textbooks")
    for locale in ("ko", "en", "ja", "zh"):
        # Feature keys live in dedicated locale XML overlays, which the shared
        # core.lang.loader combines with the existing base language XML.
        xml = ET.parse(root / "core/lang/xml" / f"textbooks_{locale}.xml")
        available = {node.attrib["name"] for node in xml.iter("string")}
        assert keys <= available, (locale, keys - available)
    base = (root / "templates/base.html").read_text(encoding="utf-8")
    assert base.count('href="/textbooks"') == 2  # Desktop + mobile menus.
    assert 't("base.nav_textbooks")' in base
    app_source = (root / "app.py").read_text(encoding="utf-8")
    assert "app.include_router(textbooks_router)" in app_source


def test_legacy_list_context_without_stats_renders():
    """A worker running the old Python route can load updated HTML templates."""
    from starlette.requests import Request

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/textbooks",
            "headers": [],
            "session": {},
            "query_string": b"",
            "scheme": "http",
            "server": ("localhost", 8000),
        }
    )
    context = {
        "request": request,
        "user": {"name": "Tester", "email": "tester@example.test"},
        "csrf_token": "csrf",
        "active_page": "textbooks",
        "jobs": [],
        "byok_available": True,
    }
    html = web.templates.env.get_template("docs/index.html").render(context)
    assert "아직 생성한 교재가 없습니다." in html
    assert 'href="/textbooks?view=create"' in html

    request.scope["query_string"] = b"view=create"
    # A fresh Request avoids Starlette's cached query parameters.
    context["request"] = Request(request.scope)
    html = web.templates.env.get_template("docs/index.html").render(context)
    assert 'id="textbook-form"' in html
    assert 'action="/textbooks"' in html
    assert 'name="words" value="1600"' in html
    assert 'name="topic"' in html and "<textarea " in html
    assert 'href="/textbooks/new"' not in html


def _seed_job(
    root, user_id, job_id, created_at, status="completed", topic="테스트 교재"
):
    folder = root / str(user_id) / job_id
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(
        json.dumps(
            {
                "id": job_id,
                "topic": topic,
                "created_at": created_at,
                "audience": "대학생",
                "language": "ko",
                "chapters": 2,
                "edition": "both",
                "layout": "classic",
                "images": "none",
                "research_depth": "quick",
                "words": 1600,
            }
        )
    )
    (folder / "status.json").write_text(
        json.dumps({"status": status, "updated_at": created_at})
    )
    return folder


def test_list_sort_filter_pagination_and_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "_jobs_root", lambda: tmp_path)
    for i in range(35):
        # IDs intentionally sort in the opposite order to creation time.
        _seed_job(
            tmp_path,
            3,
            f"{1000 - i:032x}",
            f"2026-10-13T07:{i:02d}:25Z",
            "failed" if i % 2 else "completed",
            f"교재 {i:02d} AI",
        )
    _seed_job(tmp_path, 4, "f" * 32, "2026-10-13T09:00:00Z", topic="다른 사용자")
    first = web._list_context(3, "", "", 1, "2026-10-13T08:00:00Z")
    assert len(first["jobs"]) == 10 and first["pages"] == 4
    assert first["jobs"][0]["topic"] == "교재 34 AI"
    assert first["stats"] == {"total": 35, "running": 0, "completed": 18, "failed": 17}
    _seed_job(tmp_path, 3, "a" * 32, "2026-10-13T09:00:00Z", "running")
    second = web._list_context(3, "", "", 2, first["snapshot"])
    assert second["jobs"][0]["topic"] == "교재 24 AI"
    assert not {j["id"] for j in first["jobs"]} & {j["id"] for j in second["jobs"]}
    assert web._list_context(3, "ai", "failed", 1, "")["result_count"] == 17
    assert web._list_context(3, "교재 01", "completed", 1, "")["result_count"] == 0
    assert web._list_context(3, "", "", 999, "")["page"] == 4


def test_korean_time_offsets_and_midnight():
    assert web._kst("2026-10-13T07:30:25Z") == "2026-10-13 16:30:25"
    assert web._kst("2026-10-13T16:30:25+09:00") == "2026-10-13 16:30:25"
    assert web._kst("2026-10-13 07:30:25") == "2026-10-13 16:30:25"
    assert web._kst("2026-10-13T20:30:25+00:00") == "2026-10-14 05:30:25"
    assert web._kst("") == "—"


def test_default_report_long_topic_and_idempotent_creation(tmp_path, monkeypatch):
    client, calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    data = {
        "csrf_token": "csrf",
        "confirm_paid": "yes",
        "topic": "다양한 요구사항\n" * 50,
        "request_id": "a" * 32,
    }
    result = client.post(
        "/textbooks", data=data, headers={"Accept": "application/json"}
    )
    assert result.status_code == 201
    job_id = result.json()["id"]
    job = json.loads((tmp_path / "3" / job_id / "job.json").read_text())
    assert job["words"] == 1600 and job["layout"] == "report" and "\n" in job["topic"]
    repeated = client.post(
        "/textbooks", data=data, headers={"Accept": "application/json"}
    )
    assert repeated.json()["id"] == job_id and len(calls) == 1
    (tmp_path / "3" / job_id / "status.json").write_text('{"status":"completed"}')
    repeated = client.post(
        "/textbooks", data=data, headers={"Accept": "application/json"}
    )
    assert repeated.json()["id"] == job_id and len(calls) == 1


def test_list_wizard_and_job_views_use_original_paths(tmp_path, monkeypatch):
    client, _calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    home = client.get("/textbooks")
    assert home.status_code == 200 and 'data-page="list"' in home.text
    assert 'id="textbook-form"' not in home.text
    wizard = client.get("/textbooks?view=create")
    assert wizard.status_code == 200 and 'data-page="wizard"' in wizard.text
    assert 'data-panel="2"' in wizard.text and 'id="tb-key-dialog"' in wizard.text
    assert (
        client.get("/textbooks/new", follow_redirects=False).headers["location"]
        == "/textbooks?view=create"
    )
    folder = _seed_job(tmp_path, 3, "b" * 32, "2026-10-13T07:30:25Z", "running")
    progress = {
        "steps": [
            {"key": "research", "state": "completed"},
            {"key": "writing", "state": "running"},
        ],
        "current": "writing",
        "chapter": 1,
        "activity": "review",
        "updated_at": "2026-10-13T07:31:00Z",
    }
    (folder / "output").mkdir()
    (folder / "output" / "progress.json").write_text(json.dumps(progress))
    page = client.get("/textbooks/" + "b" * 32)
    assert page.status_code == 200 and "챕터 1 · 원고 검수" in page.text
    assert "2026-10-13 16:30:25" in page.text and "Refresh" not in page.headers
    fragment = client.get(
        "/textbooks/" + "b" * 32, headers={"X-Textbooks-Fragment": "job"}
    )
    assert fragment.status_code == 200 and "<!DOCTYPE" not in fragment.text
    status = client.get("/textbooks/api/jobs/" + "b" * 32)
    assert (
        status.json()["progress"] == progress
        and "no-store" in status.headers["cache-control"]
    )
    (folder / "status.json").write_text('{"status":"completed"}')
    (folder / "output" / "book.md").write_text("Generated manuscript")
    page = client.get("/textbooks/" + "b" * 32)
    assert page.status_code == 200 and "교재 생성이 완료되었습니다." in page.text
    assert 'data-download="book.md"' in page.text and "교재 생성 진행" not in page.text


@pytest.mark.asyncio
async def test_credentials_modal_verifies_encrypts_and_never_returns_secrets(
    database, tmp_path, monkeypatch
):
    from modules.credentials.service import get_credential

    client, _calls = _client(monkeypatch, tmp_path)
    client.get("/_login/1")
    assert client.get("/textbooks/api/credentials").json()["configured"] is False
    data = {"csrf_token": "csrf", "secret": "sk-modal-new-secret", "action": "test"}
    result = client.post("/textbooks/api/credentials", data=data)
    assert result.status_code == 200 and result.json()["tested"] is True
    assert (
        result.json()["configured"] is False
        and "sk-modal-new-secret" not in result.text
    )
    data["action"] = "save"
    result = client.post("/textbooks/api/credentials", data=data)
    assert (
        result.status_code == 200 and result.json()["validation_status"] == "verified"
    )
    assert (
        result.json()["checked_at"] != "—" and "sk-modal-new-secret" not in result.text
    )
    credential = await get_credential(
        user_id=1, provider="openai", credential_type="api_key"
    )
    assert credential["secret"] == "sk-modal-new-secret"
    assert b"sk-modal-new-secret" not in (tmp_path / "test.db").read_bytes()
    assert (
        client.post(
            "/textbooks/api/credentials", data={**data, "csrf_token": "bad"}
        ).status_code
        == 403
    )
    monkeypatch.setattr(
        web, "validate_api_key", AsyncMock(side_effect=RuntimeError("sk-failed-secret"))
    )
    result = client.post(
        "/textbooks/api/credentials", data={**data, "secret": "sk-failed-secret"}
    )
    assert result.status_code == 422 and "sk-failed-secret" not in result.text
    credential = await get_credential(
        user_id=1, provider="openai", credential_type="api_key"
    )
    assert credential["secret"] == "sk-modal-new-secret"
    result = client.post(
        "/textbooks/api/credentials", data={"csrf_token": "csrf", "action": "test"}
    )
    assert result.status_code == 422
    assert (
        client.get("/textbooks/api/credentials").json()["validation_status"] == "failed"
    )
    client.get("/_login/2")
    assert client.get("/textbooks/api/credentials").json()["configured"] is False


def test_real_report_docx_and_existing_coursepack(tmp_path, monkeypatch):
    """Export actual DOCX archives without an OpenAI request."""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Cm

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from word_export import export_docx

    manuscript = tmp_path / "book.md"
    manuscript.write_text(
        "# 테스트 교재\n\n# 제1장 기본 개념\n\n## 1.1 학습 주제\n\n본문을 설명하는 전문 교재입니다.\n\n| 항목 | 설명 |\n| --- | --- |\n| 원리 | 기본 개념 |\n",
        encoding="utf-8",
    )
    for layout in ("report", "classic", "coursepack"):
        dest = tmp_path / f"{layout}.docx"
        export_docx(
            manuscript, dest, title="테스트 교재", audience="대학생", layout=layout
        )
        doc = Document(dest)
        assert "기본 개념" in "\n".join(p.text for p in doc.paragraphs)
        if layout == "report":
            assert abs(doc.sections[0].page_width - Cm(21)) < 500
            assert abs(doc.sections[0].page_height - Cm(29.7)) < 500
            assert doc.sections[0].left_margin == doc.sections[0].right_margin
            assert doc.sections[0]._sectPr.find(qn("w:cols")).get(qn("w:num")) == "1"
            assert not doc.settings.odd_and_even_pages_header_footer
            assert doc.paragraphs[0].text == "테스트 교재"
        elif layout == "classic":
            assert abs(doc.sections[0].page_width - Cm(18.8)) < 500
            assert doc.settings.odd_and_even_pages_header_footer
        else:
            assert abs(doc.sections[0].page_width - Cm(21)) < 500
            assert "학습" in "\n".join(p.text for p in doc.paragraphs)


def test_progress_records_real_stages_and_respects_cli_mode(tmp_path, monkeypatch):
    from modules.docs.web_progress import record_progress

    path = tmp_path / "progress.json"
    path.write_text(
        json.dumps(
            {
                "steps": [
                    {"key": "research", "state": "pending"},
                    {"key": "writing", "state": "pending"},
                ]
            }
        )
    )
    record_progress(tmp_path, "research")
    assert json.loads(path.read_text())["steps"][0]["state"] == "pending"
    monkeypatch.setenv("TEXTBOOK_WEB_PROGRESS", "1")
    record_progress(tmp_path, "research", "completed")
    record_progress(tmp_path, "writing", chapter=2, activity="review")
    result = json.loads(path.read_text())
    assert result["steps"] == [
        {"key": "research", "state": "completed"},
        {"key": "writing", "state": "running"},
    ]
    assert result["chapter"] == 2 and result["activity"] == "review"
    record_progress(tmp_path, "unknown")
    assert json.loads(path.read_text()) == result


def test_generation_export_and_download_with_paid_calls_stubbed(tmp_path, monkeypatch):
    """Run the real publishing pipeline and download the actual exported DOCX."""
    from io import BytesIO
    from docx import Document
    from modules.docs.web_worker import _save_state

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from main import BookBuilder, TaskConfig, publish_word

    client, calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    result = client.post(
        "/textbooks",
        data={
            "csrf_token": "csrf",
            "confirm_paid": "yes",
            "topic": "각 챕터를 900어절로 작성해 주세요.",
            "edition": "long",
            "images": "none",
        },
        headers={"Accept": "application/json"},
    )
    assert result.status_code == 201 and len(calls) == 1
    job_id = result.json()["id"]
    folder = tmp_path / "3" / job_id
    output = folder / "output"
    output.mkdir()
    (output / "progress.json").write_text(
        json.dumps(
            {
                "steps": [
                    {"key": key, "state": "pending"}
                    for key in ("research", "outline", "writing", "export")
                ]
            }
        )
    )
    monkeypatch.setenv("TEXTBOOK_WEB_PROGRESS", "1")
    _save_state(folder, "running")
    cfg = TaskConfig(
        topic="각 챕터를 900어절로 작성해 주세요.",
        edition="long",
        research_depth="quick",
        output_dir=output,
    )
    builder = BookBuilder(object(), cfg)
    chapter = {
        "title": "기본 개념",
        "objective": "기본 학습",
        "sections": ["1.1 원리"],
        "exercise": "학습 점검",
    }
    text = (
        "# 제1장 기본 개념\n\n## 1.1 원리\n\n개념과 원리를 설명하는 학습 본문입니다.\n"
    )
    monkeypatch.setattr(builder, "research", lambda: ("조사 자료", []))
    monkeypatch.setattr(
        builder,
        "outline",
        lambda report: {"title": "검증용 교재", "chapters": [chapter]},
    )
    prompts = []

    def request(stage, prompt, **kwargs):
        prompts.append(prompt)
        return SimpleNamespace(output_text=text)

    monkeypatch.setattr(builder, "request", request)
    monkeypatch.setattr(
        builder,
        "review_chapter",
        lambda index, draft, sources: ("검수 기록", draft, []),
    )
    builder.run()
    assert (
        cfg.words == 1600
        and "기본 권장 분량" in prompts[0]
        and "우선 적용" in prompts[0]
    )
    assert "900어절" in prompts[0]
    publish_word(
        output,
        topic=cfg.topic,
        audience=cfg.audience,
        author=None,
        image_mode="none",
        image_model="unused",
        client=_pptx_client("ko"),
        language="ko",
        edition="long",
        layout="report",
        output_format="both",
    )
    _save_state(folder, "completed", 0)
    status = client.get(f"/textbooks/api/jobs/{job_id}").json()
    assert all(step["state"] == "completed" for step in status["progress"]["steps"])
    assert status["started_at"] and status["completed_at"]
    for filename in ("book.md", "textbook_long.docx", "textbook_long.pptx"):
        downloaded = client.get(f"/textbooks/{job_id}/download/{filename}")
        assert (
            downloaded.status_code == 200
            and downloaded.content == (output / filename).read_bytes()
        )
    doc = Document(
        BytesIO(client.get(f"/textbooks/{job_id}/download/textbook_long.docx").content)
    )
    assert doc.paragraphs[0].text == "검증용 교재"
    from pptx import Presentation

    deck = Presentation(
        BytesIO(client.get(f"/textbooks/{job_id}/download/textbook_long.pptx").content)
    )
    assert len(deck.slides) >= 2
