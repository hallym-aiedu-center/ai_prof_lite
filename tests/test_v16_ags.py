"""Run with `python -m pytest tests/test_v16_ags.py -q` after merging the patch.

Isolated from the product's database so these regression tests run without a
Canvas server or installed aiosqlite.
"""

import importlib.util
import logging
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


class FakeDB:
    def __init__(self):
        self.statements = []

    async def execute(self, sql, params=()):
        self.statements.append((sql, params))

    async def commit(self):
        pass

    async def close(self):
        pass


def load_modules(monkeypatch):
    base = Path(__file__).resolve().parents[1] / "modules" / "mentorix_studio"
    db = FakeDB()

    def fake_module(name, **attrs):
        mod = types.ModuleType(name)
        for key, value in attrs.items():
            setattr(mod, key, value)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    async def connection():
        return db

    async def get_quiz(_course, _quiz):
        return {"id": _quiz, "title": "1주차 퀴즈", "lineitem_url": None}

    fake_module("core.database.client", get_connection=connection)
    fake_module("core.lti.jwks", sign_tool_jwt=lambda _: "signed-test-jwt")
    fake_module("modules.mentorix_studio.learning", quiz_for_course=get_quiz)

    def load(name):
        spec = importlib.util.spec_from_file_location(
            name, base / (name.rsplit(".", 1)[-1] + ".py")
        )
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        return module

    ags = load("modules.mentorix_studio.ags")
    links = load("modules.mentorix_studio.ags_links")
    return db, ags, links


@pytest.mark.asyncio
async def test_module_link_uses_standalone_quiz_lineitem(monkeypatch):
    """Canvas module entry creates its own AGS item, not the quiz-wide item."""
    import hashlib
    import json

    db, ags, links = load_modules(monkeypatch)
    url = "https://canvas.test/api/lti/courses/5/line_items/21"
    requests = []

    async def existing_link(*_args):
        return {"lineitem_url": None}

    async def ags_config(_course_pk):
        return {
            "scopes_json": json.dumps([ags.LINE]),
            "lineitems_url": "https://canvas.test/api/lti/courses/5/line_items",
        }

    async def access_token(_config, _scopes):
        return "fake-access-token"

    monkeypatch.setattr(links, "get_quiz_link", existing_link)
    monkeypatch.setattr(links, "_ags_for_course", ags_config)
    monkeypatch.setattr(links, "_get_access_token", access_token)

    original_client = httpx.AsyncClient

    def dispatch(request):
        assert request.url.path == "/api/lti/courses/5/line_items"
        payload = json.loads(request.content)
        requests.append(payload)
        assert "resourceLinkId" not in payload
        expected = hashlib.sha256("9:module-rid".encode()).hexdigest()[:24]
        assert payload["resourceId"] == f"mentorix-module-{expected}"
        assert payload["scoreMaximum"] == 100
        return httpx.Response(201, json={"id": url})

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original_client(
            transport=httpx.MockTransport(dispatch), **kwargs
        ),
    )
    result = await links.ensure_quiz_link_lineitem(9, "quiz-a", "module-rid")
    assert result == url
    assert len(requests) == 1
    assert len(db.statements) == 1
    statement, params = db.statements[0]
    assert "UPDATE studio_quiz_links" in statement
    assert params == (url, 9, "quiz-a", "module-rid")


@pytest.mark.asyncio
async def test_existing_assignment_lineitem_reused(monkeypatch):
    """A module-specific link may be reused only if no other module shares it."""
    db, _ags, links = load_modules(monkeypatch)
    url = "https://canvas.test/api/lti/courses/5/line_items/11"

    async def existing_link(*_args):
        return {"lineitem_url": url}

    class SingleAssignmentCursor:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def fetchone(self):
            return {"copies": 1}

    class SingleAssignmentDB:
        def execute(self, statement, params=()):
            assert "COUNT(*) AS copies" in statement
            assert params == (9, url)
            return SingleAssignmentCursor()

        async def close(self):
            return None

    async def single_assignment_connection():
        return SingleAssignmentDB()

    async def must_not_create(*_args):
        pytest.fail("A unique module line item should be reused, not recreated")

    monkeypatch.setattr(links, "get_quiz_link", existing_link)
    monkeypatch.setattr(links, "get_connection", single_assignment_connection)
    monkeypatch.setattr(links, "_ags_for_course", must_not_create)
    assert await links.ensure_quiz_link_lineitem(9, "quiz-a", "rid") == url
    assert not db.statements


@pytest.mark.asyncio
async def test_create_omits_resource_link_id(monkeypatch):
    db, ags, links = load_modules(monkeypatch)

    async def ags_cfg(_):
        return {
            "scopes_json": '["https://purl.imsglobal.org/spec/lti-ags/scope/lineitem"]',
            "lineitems_url": "https://canvas.test/api/lti/courses/5/line_items",
        }

    async def token(*_):
        return "secret-token"

    monkeypatch.setattr(ags, "_ags_for_course", ags_cfg)
    monkeypatch.setattr(ags, "_get_access_token", token)

    original_client = httpx.AsyncClient

    def dispatch(request):
        assert request.url.path == "/api/lti/courses/5/line_items"
        assert "resourceLinkId" not in request.content.decode()
        return httpx.Response(
            201, json={"id": "https://canvas.test/api/lti/courses/5/line_items/98"}
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original_client(transport=httpx.MockTransport(dispatch), **kw),
    )
    assert (await ags.ensure_lineitem(9, "quiz-a")).endswith("/98")
    assert len(db.statements) == 1


@pytest.mark.asyncio
async def test_404_canvas_reason_is_logged(monkeypatch, caplog):
    db, ags, links = load_modules(monkeypatch)

    async def ags_cfg(_):
        return {
            "scopes_json": '["https://purl.imsglobal.org/spec/lti-ags/scope/lineitem"]',
            "lineitems_url": "https://canvas.test/api/lti/courses/5/line_items",
        }

    async def token(*_):
        return "secret-token"

    monkeypatch.setattr(ags, "_ags_for_course", ags_cfg)
    monkeypatch.setattr(ags, "_get_access_token", token)
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    404, json={"errors": [{"message": "Context not found"}]}
                )
            ),
            **kw,
        ),
    )
    with caplog.at_level(logging.ERROR):
        with pytest.raises(httpx.HTTPStatusError):
            await ags.ensure_lineitem(9, "quiz-a")
    assert "Context not found" in caplog.text
    assert "secret-token" not in caplog.text
    assert not db.statements


@pytest.mark.asyncio
async def test_single_item_url_not_used_as_collection(monkeypatch):
    db, ags, links = load_modules(monkeypatch)
    claims = {
        ags.CLAIM: {
            "scope": [ags.SCORE],
            "lineitem": "https://canvas.test/api/lti/courses/5/line_items/21",
        }
    }
    config = SimpleNamespace(frame_ancestors=["https://canvas.test"], ags_token_url="")
    await ags.record_ags_claim(9, claims, config)
    assert not db.statements  # no overwrite with an individual lineitem URL
