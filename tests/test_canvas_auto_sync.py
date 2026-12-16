"""OAuth and real REST-shaped discovery work without any ResourceLink launch."""

from dataclasses import replace
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from fastapi import FastAPI, HTTPException, Request
from lxml import html
from starlette.middleware.sessions import SessionMiddleware

from core.database.client import get_connection
from core.database.secrets import decrypt_secret
from core.lti import canvas_api, canvas_sync
from core.lti.integrations import create_for_user, to_settings
from core.lti.oidc import start_login
from core.lti.routes import router as lti_router
from core.lti.sessions import Identity
from core.lti.settings_routes import router as settings_router
from modules.mentorix_studio.deep_linking import selection_screen
from modules.mentorix_studio.repository import (
    list_launched_courses_for_user,
    upsert_course,
)
from modules.mentorix_studio.schema import ensure_studio_schema
from modules.mentorix_studio.video_links import (
    lookup_linked_videos,
    set_module_video_playlist,
)


async def execute(sql, params=()):
    db = await get_connection()
    try:
        await db.execute(sql, params)
        await db.commit()
    finally:
        await db.close()


async def query(sql, params=()):
    db = await get_connection()
    try:
        async with db.execute(sql, params) as cursor:
            return [dict(r) for r in await cursor.fetchall()]
    finally:
        await db.close()


@pytest.fixture
async def setup(database, monkeypatch, tmp_path):
    await ensure_studio_schema()
    monkeypatch.setenv("LTI_PRIVATE_KEY_PATH", str(tmp_path / "tool.pem"))
    monkeypatch.setenv("LTI_PUBLIC_BASE_URL", "https://studio.example.test")
    await execute(
        "INSERT INTO users(id,email,password_hash) VALUES(2,'other@example.test','unused')"
    )
    data = dict(
        display_name="Canvas",
        issuer="https://canvas.instructure.com",
        client_id="2001",
        deployment_ids="deploy-1",
        auth_url="https://canvas.example.test/auth",
        jwks_url="https://canvas.example.test/jwks",
        launch_url="https://studio.example.test/lti/launch",
        allowed_frame_ancestors="https://canvas.example.test",
        ags_token_url="",
    )
    integration = await create_for_user(1, data)
    other = await create_for_user(2, {**data, "client_id": "2002"})
    identity = Identity(
        data["issuer"],
        data["client_id"],
        "deploy-1",
        "opaque-context",
        "Same course title",
        "teacher",
        True,
    )
    course = await upsert_course(identity)
    foreign_course = await upsert_course(replace(identity, client_id="2002"))
    for video in ("v1", "v2"):
        await execute(
            """INSERT INTO studio_videos(id,course_pk,title,original_name,relative_path,bytes,mime,source,created_by)
            VALUES(?,?,?,?,?,100,'video/mp4','upload','teacher')""",
            (video, course, video, video + ".mp4", video + ".mp4"),
        )
    for quiz, owner in (
        ("q1", course),
        ("q2", course),
        ("foreign-quiz", foreign_course),
    ):
        await execute(
            "INSERT INTO studio_quizzes(id,course_pk,title,questions_json) VALUES(?,?,?,?)",
            (quiz, owner, quiz, "[]"),
        )
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="session-for-test-" + "x" * 40)
    app.include_router(settings_router)
    app.include_router(lti_router)

    @app.get("/test-login/{user_id}")
    async def login(user_id: int, request: Request):
        request.session["user_id"] = user_id
        request.session["csrf_token"] = "csrf-test"
        return {"ok": True}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://studio.example.test"
    ) as client:
        await client.get("/test-login/1")
        yield dict(
            data=data,
            integration=integration,
            other=other,
            identity=identity,
            course=course,
            client=client,
            conf=to_settings(data),
        )


@pytest.fixture
def remote(monkeypatch):
    class Remote:
        courses = [42]
        resources = {42: []}
        calls = []
        key_id = 2001
        deployment = "deploy-1"
        status = 200
        pagination = False
        malicious_next = False

        def handle(self, request):
            path = request.url.path
            self.calls.append(request)
            if path == "/login/oauth2/token":
                form = parse_qs(request.content.decode())
                assert form["client_id"] == ["9001"] and form["client_secret"] == [
                    "secret-example"
                ]
                assert form["redirect_uri"] == [
                    "https://studio.example.test/settings/lti/canvas/callback"
                ]
                if form["grant_type"] == ["refresh_token"]:
                    assert form["refresh_token"] == ["refresh-example"]
                    return httpx.Response(
                        200,
                        json=dict(
                            access_token="access-refreshed",
                            expires_in=3600,
                            token_type="Bearer",
                        ),
                    )
                return httpx.Response(
                    200,
                    json=dict(
                        access_token="access-example",
                        refresh_token="refresh-example",
                        expires_in=3600,
                        token_type="Bearer",
                        user={"id": 7, "name": "Teacher"},
                    ),
                )
            assert request.headers["authorization"] in (
                "Bearer access-example",
                "Bearer access-refreshed",
            )
            assert request.url.host == "canvas.example.test"
            if path == "/api/v1/courses":
                return httpx.Response(
                    200,
                    json=[{"id": i, "name": "Same course title"} for i in self.courses],
                )
            course = int(path.split("/")[4])
            if path.endswith("/external_tools"):
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": 37,
                            "developer_key_id": self.key_id,
                            "deployment_id": self.deployment,
                        }
                    ],
                )
            assert path.endswith("/lti_resource_links")
            if self.status != 200:
                return httpx.Response(self.status, json={"error": "test error"})
            values = self.resources.get(course, [])
            if self.pagination and "page" not in request.url.params:
                next_url = (
                    "https://attacker.example.test/api/v1/secret"
                    if self.malicious_next
                    else str(request.url) + "&page=2"
                )
                return httpx.Response(
                    200, json=values[:1], headers={"Link": f'<{next_url}>; rel="next"'}
                )
            return httpx.Response(200, json=values[1:] if self.pagination else values)

    server = Remote()
    server.courses = [42]
    server.resources = {42: []}
    server.calls = []

    def client():
        return httpx.AsyncClient(
            transport=httpx.MockTransport(server.handle), follow_redirects=False
        )

    monkeypatch.setattr(canvas_api, "api_client", client)
    monkeypatch.setattr(canvas_sync, "api_client", client)
    return server


async def connect(setup):
    client = setup["client"]
    url = f"/settings/lti/{setup['integration']}/canvas"
    response = await client.post(
        url + "/configure",
        data=dict(
            csrf_token="csrf-test",
            canvas_origin="https://canvas.example.test",
            oauth_client_id="9001",
            oauth_client_secret="secret-example",
        ),
    )
    assert response.status_code == 303
    response = await client.post(url + "/connect", data={"csrf_token": "csrf-test"})
    assert response.status_code == 303
    params = parse_qs(urlsplit(response.headers["location"]).query)
    assert set(params["scope"][0].split()) == set(canvas_api.SCOPES)
    response = await client.get(
        "/settings/lti/canvas/callback",
        params={"state": params["state"][0], "code": "test-code"},
    )
    assert response.status_code == 303
    return params["state"][0]


async def choose(setup, kind="video", item="v1", *, mapped=True):
    identity = replace(setup["identity"], mode=kind)
    claims = {
        "https://purl.imsglobal.org/spec/lti/claim/message_type": "LtiDeepLinkingRequest",
        "https://purl.imsglobal.org/spec/lti-dl/claim/deep_linking_settings": {
            "deep_link_return_url": "https://canvas.example.test/courses/42/deep_linking_response?data=opaque"
            if mapped
            else "https://canvas.example.test/return",
            "accept_types": ["ltiResourceLink"],
        },
    }
    await canvas_api.record_verified_course_map(setup["course"], claims, setup["conf"])
    picker = await selection_screen(identity, setup["course"], claims, setup["conf"])
    state = html.fromstring(picker.body).xpath("//input[@name='state']/@value")[0]
    response = await setup["client"].post(
        "/lti/deep-link/submit", data={"state": state, "item_id": item}
    )
    assert response.status_code == 200
    token = html.fromstring(response.text).xpath("//input[@name='JWT']/@value")[0]
    from core.lti.jwks import public_jwk
    import json

    key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(public_jwk()))
    payload = jwt.decode(
        token, key, algorithms=["RS256"], audience=setup["data"]["issuer"]
    )
    content = payload["https://purl.imsglobal.org/spec/lti-dl/claim/content_items"][0]
    marker = canvas_api.launch_marker(content["url"], setup["data"]["launch_url"])
    assert marker and content["custom"][canvas_api.MARKER] == marker
    assert content["custom"]["canvas_course_id"] == "$Canvas.course.id"
    # A canceled selection is not a saved resource yet.
    assert not await query("SELECT * FROM studio_resource_links")
    return content


def resource(content, rid="uuid-link-1", number=100, kind="video", course=42):
    # Canvas REST doesn't expose custom params: correlation must use its URL.
    value = dict(
        id=number,
        context_id=course if kind == "video" else 321,
        context_type="Course" if kind == "video" else "Assignment",
        context_external_tool_id=37,
        resource_link_uuid=rid,
        url=content["url"],
        title="Canvas title <script>",
        workflow_state="active",
    )
    if kind == "video":
        value.update(associated_content_type="ModuleItem", associated_content_id=654)
    return value


async def due(setup):
    await execute(
        "UPDATE canvas_api_connections SET next_sync_at=0 WHERE integration_id=?",
        (setup["integration"],),
    )


@pytest.mark.parametrize("kind,item", [("video", "v1"), ("quiz", "q1")])
async def test_content_added_to_canvas_binds_before_any_launch(
    setup, remote, kind, item
):
    state = await connect(setup)
    content = await choose(setup, kind, item)
    remote.resources[42] = [resource(content, kind=kind)]
    assert await canvas_sync.run_once()
    courses = await list_launched_courses_for_user(1)
    link = courses[0]["resource_links"][0]
    assert link["resource_link_id"] == "uuid-link-1" and link["contents"] == [
        {"id": item, "title": item}
    ]
    assert link["canvas_course_id"] == "42" and link["canvas_resource_id"] == "100"
    assert link["canvas_module_item_id"] == ("654" if kind == "video" else None)
    assert link["canvas_assignment_id"] == ("321" if kind == "quiz" else None)
    others = await list_launched_courses_for_user(2)
    assert not others[0]["resource_links"]
    response = await setup["client"].get("/settings/lti/canvas/status")
    assert "uuid-link-1" in response.text and "&lt;script&gt;" in response.text
    assert "Canvas Course ID" in response.text and "lti.sync_title" not in response.text
    assert (
        "access-example" not in response.text and "secret-example" not in response.text
    )
    connection = (await query("SELECT * FROM canvas_api_connections"))[0]
    assert connection["last_sync_at"] and not connection["last_error"]
    assert decrypt_secret(connection["encrypted_access_token"]) == "access-example"
    assert b"access-example" not in connection["encrypted_access_token"]
    assert (
        await setup["client"].get(
            "/settings/lti/canvas/callback",
            params={"state": state, "code": "test-code"},
        )
    ).status_code == 400


async def test_cancellation_does_not_create_a_fake_link(setup, remote):
    await connect(setup)
    await choose(setup)
    assert await canvas_sync.run_once()
    assert not await query("SELECT * FROM studio_resource_links")
    assert not await query("SELECT * FROM studio_video_module_items")
    assert (await query("SELECT next_sync_at FROM canvas_api_connections"))[0][
        "next_sync_at"
    ] <= int(time.time()) + 2


async def test_assignment_draft_saved_days_after_selection_still_auto_binds(
    setup, remote
):
    await connect(setup)
    content = await choose(setup, "quiz", "q1")
    await execute(
        "UPDATE canvas_content_selections SET created_at=?",
        (int(time.time()) - 3 * 86400,),
    )
    remote.resources[42] = [resource(content, kind="quiz")]
    await canvas_sync.run_once()
    assert (await query("SELECT * FROM studio_quiz_links"))[0]["quiz_id"] == "q1"
    assert (await query("SELECT * FROM canvas_content_selections"))[0][
        "confirmed_at"
    ] is not None


async def test_pagination_duplicate_placements_and_managed_playlist_preserved(
    setup, remote
):
    await connect(setup)
    content = await choose(setup)
    remote.resources[42] = [resource(content), resource(content, "uuid-link-2", 101)]
    remote.pagination = True
    assert await canvas_sync.run_once()
    assert await lookup_linked_videos(setup["course"], "uuid-link-1") == ["v1"]
    assert await lookup_linked_videos(setup["course"], "uuid-link-2") == ["v1"]
    await set_module_video_playlist(setup["course"], "uuid-link-1", ["v2", "v1"])
    await due(setup)
    assert await canvas_sync.run_once()
    assert await lookup_linked_videos(setup["course"], "uuid-link-1") == ["v2", "v1"]
    assert len(await query("SELECT * FROM studio_resource_links")) == 2
    assert len(await query("SELECT * FROM canvas_course_maps")) == 1
    # Signed course identity means no course-list access is needed.
    assert not any(r.url.path == "/api/v1/courses" for r in remote.calls)
    await ensure_studio_schema()
    assert len(await query("SELECT * FROM canvas_resource_metadata")) == 2


@pytest.mark.parametrize("mismatch", ["client", "deployment", "url", "deleted"])
async def test_unrelated_resources_are_not_imported(setup, remote, mismatch):
    await connect(setup)
    content = await choose(setup)
    saved = resource(content)
    if mismatch == "client":
        remote.key_id = 2002
    if mismatch == "deployment":
        remote.deployment = "other-deployment"
    if mismatch == "url":
        saved["url"] = saved["url"].replace("studio.example.test", "other.example.test")
    if mismatch == "deleted":
        saved["workflow_state"] = "deleted"
    remote.resources[42] = [saved]
    await canvas_sync.run_once()
    assert not await query("SELECT * FROM studio_resource_links")


@pytest.mark.parametrize("canvas_courses", [[42, 43], [43]])
async def test_copied_url_cannot_establish_an_unverified_course_map(
    setup, remote, canvas_courses
):
    await connect(setup)
    content = await choose(setup, mapped=False)
    remote.courses = canvas_courses
    remote.resources = {
        42: [resource(content)],
        43: [resource(content, "uuid-copy", 101, course=43)],
    }
    await canvas_sync.run_once()
    assert not await query("SELECT * FROM studio_resource_links")
    assert (await query("SELECT last_error FROM canvas_api_connections"))[0][
        "last_error"
    ] == "lti.sync_error_course"


async def test_signed_course_map_rejects_copy_and_updates_before_launch(setup, remote):
    await connect(setup)
    await canvas_api.record_verified_course_map(
        setup["course"],
        {
            "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint": {
                "lineitems": "https://canvas.example.test/api/lti/courses/42/line_items"
            }
        },
        setup["conf"],
    )
    content = await choose(setup)
    remote.courses = [42, 43]
    remote.resources = {
        42: [resource(content)],
        43: [resource(content, "uuid-copy", 101, course=43)],
    }
    await canvas_sync.run_once()
    assert {
        r["resource_link_id"]
        for r in await query("SELECT * FROM studio_resource_links")
    } == {"uuid-link-1"}
    assert not any(r.url.path == "/api/v1/courses" for r in remote.calls)


async def test_expired_access_token_refreshes_without_user_action(setup, remote):
    await connect(setup)
    content = await choose(setup)
    remote.resources[42] = [resource(content)]
    await execute("UPDATE canvas_api_connections SET expires_at=0")
    await canvas_sync.run_once()
    assert await query("SELECT * FROM studio_resource_links")
    connection = (await query("SELECT * FROM canvas_api_connections"))[0]
    assert decrypt_secret(connection["encrypted_access_token"]) == "access-refreshed"
    assert decrypt_secret(connection["encrypted_refresh_token"]) == "refresh-example"


@pytest.mark.parametrize(
    "status,error",
    [
        (401, "auth"),
        (403, "permissions"),
        (404, "unsupported"),
        (429, "network"),
        (500, "network"),
    ],
)
async def test_remote_failure_preserves_links_and_displays_specific_error(
    setup, remote, status, error
):
    await connect(setup)
    content = await choose(setup)
    remote.resources[42] = [resource(content)]
    await canvas_sync.run_once()
    remote.status = status
    await due(setup)
    await canvas_sync.run_once()
    assert await lookup_linked_videos(setup["course"], "uuid-link-1") == ["v1"]
    assert (await query("SELECT last_error FROM canvas_api_connections"))[0][
        "last_error"
    ] == "lti.sync_error_" + error


async def test_malicious_pagination_never_receives_credentials(setup, remote):
    await connect(setup)
    content = await choose(setup)
    remote.resources[42] = [resource(content), resource(content, "uuid-second", 101)]
    remote.pagination = remote.malicious_next = True
    await canvas_sync.run_once()
    assert all(r.url.host == "canvas.example.test" for r in remote.calls)
    assert not await query("SELECT * FROM studio_resource_links")
    assert (await query("SELECT last_error FROM canvas_api_connections"))[0][
        "last_error"
    ] == "lti.sync_error_response"


async def test_stale_worker_cannot_commit_after_disconnect_and_lease_is_exclusive(
    setup, remote
):
    await connect(setup)
    content = await choose(setup)
    remote.resources[42] = [resource(content)]
    row = await canvas_sync._claim_due()
    assert row and not await canvas_sync._claim_due()
    response = await setup["client"].post(
        f"/settings/lti/{setup['integration']}/canvas/disconnect",
        data={"csrf_token": "csrf-test"},
    )
    assert response.status_code == 303
    with pytest.raises(canvas_api.CanvasAPIError):
        await canvas_sync.synchronize(row)
    assert not await query("SELECT * FROM studio_resource_links")
    assert not await canvas_sync.run_once()


async def test_config_and_oauth_are_owner_csrf_and_session_scoped(setup, remote):
    client = setup["client"]
    url = f"/settings/lti/{setup['integration']}/canvas"
    data = dict(
        csrf_token="bad",
        canvas_origin="https://canvas.example.test",
        oauth_client_id="9001",
        oauth_client_secret="secret-example",
    )
    assert (await client.post(url + "/configure", data=data)).status_code == 403
    data["csrf_token"] = "csrf-test"
    assert (
        await client.post(f"/settings/lti/{setup['other']}/canvas/configure", data=data)
    ).status_code == 404
    data["canvas_origin"] = "https://attacker.example.test"
    assert (await client.post(url + "/configure", data=data)).status_code == 422
    await canvas_api.configure(
        1, setup["integration"], "https://canvas.example.test", "9001", "secret-example"
    )
    target = await canvas_api.begin_authorization(
        1,
        setup["integration"],
        "session-a",
        "https://studio.example.test/settings/lti/canvas/callback",
    )
    state = parse_qs(urlsplit(target).query)["state"][0]
    for user, nonce in [(2, "session-a"), (1, "session-b")]:
        with pytest.raises(HTTPException):
            await canvas_api.consume_authorization(user, state, nonce)
    row = await canvas_api.consume_authorization(1, state, "session-a")
    assert row["integration_id"] == setup["integration"]
    await connect(setup)
    before = (await query("SELECT * FROM canvas_api_connections"))[0]
    await canvas_api.configure(
        1, setup["integration"], "https://canvas.example.test", "9001", ""
    )
    after = (await query("SELECT * FROM canvas_api_connections"))[0]
    assert before == after
    page = await client.get("/settings/lti")
    assert (
        "secret-example" not in page.text
        and "refresh-example" not in page.text
        and "access-example" not in page.text
    )


async def test_selected_tracking_url_keeps_oidc_redirect_and_rejects_other_urls(setup):
    marker = await canvas_sync.record_selection(setup["course"], "video", "v1")
    url = setup["data"]["launch_url"] + "?mentorix_binding=" + marker
    base = dict(iss=setup["data"]["issuer"], client_id="2001", login_hint="teacher")
    target = await start_login({**base, "target_link_uri": url})
    assert parse_qs(urlsplit(target).query)["redirect_uri"] == [
        setup["data"]["launch_url"]
    ]
    for invalid in [
        url + "&other=value",
        url.replace("studio.example.test", "attacker.example.test"),
        url + "#fragment",
        url.replace("mentorix_binding", "access_token"),
    ]:
        with pytest.raises(HTTPException):
            await start_login({**base, "target_link_uri": invalid})


@pytest.mark.parametrize(
    "claims",
    [
        {
            "https://purl.imsglobal.org/spec/lti/claim/custom": {
                "canvas_course_id": "$Canvas.course.id"
            }
        },
        {
            "https://purl.imsglobal.org/spec/lti/claim/custom": {
                "canvas_course_id": True
            }
        },
        {
            "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint": {
                "lineitems": "https://attacker.example.test/api/lti/courses/42/line_items"
            }
        },
        {
            "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint": {
                "lineitems": "https://canvas.example.test/api/lti/courses/42/line_items"
            },
            "https://purl.imsglobal.org/spec/lti/claim/custom": {
                "canvas_course_id": "43"
            },
        },
    ],
)
async def test_unresolved_untrusted_and_conflicting_course_ids_are_ignored(
    setup, claims
):
    await canvas_api.record_verified_course_map(setup["course"], claims, setup["conf"])
    assert not await query("SELECT * FROM canvas_course_maps")


async def test_existing_quiz_binding_is_discovered_without_rebinding(setup, remote):
    await connect(setup)
    await canvas_api.record_verified_course_map(
        setup["course"],
        {
            "https://purl.imsglobal.org/spec/lti/claim/custom": {
                "canvas_course_id": "42"
            }
        },
        setup["conf"],
    )
    await execute(
        "INSERT INTO studio_quiz_links(course_pk,resource_link_id,quiz_id) VALUES(?,?,?)",
        (setup["course"], "legacy-quiz-link", "q2"),
    )
    remote.resources[42] = [
        resource({"url": setup["data"]["launch_url"]}, "legacy-quiz-link", 11, "quiz")
    ]
    await canvas_sync.run_once()
    assert (await query("SELECT * FROM studio_quiz_links"))[0]["quiz_id"] == "q2"
    assert (await query("SELECT * FROM canvas_resource_metadata"))[0][
        "canvas_assignment_id"
    ] == "321"
    assert not await query("SELECT * FROM canvas_content_selections")


async def test_revoked_deployment_blocks_stale_inflight_sync(setup, remote):
    await connect(setup)
    content = await choose(setup)
    remote.resources[42] = [resource(content)]
    row = await canvas_sync._claim_due()
    await execute(
        "UPDATE lti_integrations SET deployment_ids='replacement' WHERE id=?",
        (setup["integration"],),
    )
    with pytest.raises(canvas_api.CanvasAPIError):
        await canvas_sync.synchronize(row)
    assert not await query("SELECT * FROM studio_resource_links")
    assert not await query("SELECT * FROM studio_video_module_items")


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
async def test_api_setup_ui_is_translated_and_never_returns_saved_secrets(
    setup, remote, language
):
    from core.lang import translate

    await connect(setup)
    response = await setup["client"].get(
        "/settings/lti", headers={"Accept-Language": language}
    )
    assert response.status_code == 200
    document = html.fromstring(response.text)
    assert translate("lti.sync_title", language) in response.text
    assert translate("lti.sync_config_help", language) in response.text
    assert "lti.sync_" not in response.text
    assert document.xpath("//input[@name='oauth_client_secret']/@value") == []
    assert not document.xpath(
        "//input[@name='access_token' or @name='refresh_token' or @name='resource_link_id']"
    )
    assert set(
        document.xpath(
            "//details[contains(@class,'lti-canvas-sync-scopes')]//code/text()"
        )
    ) == set(canvas_api.SCOPES)
    assert all(
        secret not in response.text
        for secret in ("secret-example", "access-example", "refresh-example")
    )
