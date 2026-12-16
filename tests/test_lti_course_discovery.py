"""Verified launch contexts are displayed only under their owner's connection."""

from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from lxml import html

from core.database.client import get_connection
from core.lang.loader import translate
from core.lti.integrations import create_for_user, ensure_integration_schema
from core.lti import routes as launch_routes
from core.lti.settings import LTISettings
from core.lti.sessions import Identity
from core.lti.settings_routes import router
from modules.mentorix_studio.repository import (
    list_launched_courses_for_user,
    record_launched_resource_link,
    upsert_course,
)
from modules.mentorix_studio.schema import ensure_studio_schema


@pytest.fixture
async def discovered(database):
    await ensure_studio_schema()
    await ensure_integration_schema()
    db = await get_connection()
    try:
        await db.execute(
            "INSERT INTO users(id,email,password_hash) VALUES(2,'other@example.test','unused')"
        )
        await db.commit()
    finally:
        await db.close()
    common = dict(
        display_name="Canvas",
        issuer="https://canvas.instructure.com",
        deployment_ids="deploy-1,deploy-2",
        auth_url="https://canvas.example.test/auth",
        jwks_url="https://canvas.example.test/jwks",
        launch_url="https://studio.example.test/lti/launch",
        allowed_frame_ancestors="https://canvas.example.test",
        ags_token_url="",
    )
    first = await create_for_user(1, {**common, "client_id": "client-a"})
    second = await create_for_user(1, {**common, "client_id": "client-b"})
    other = await create_for_user(2, {**common, "client_id": "client-c"})
    empty = await create_for_user(1, {**common, "client_id": "client-empty"})
    identity = Identity(
        common["issuer"],
        "client-a",
        "deploy-1",
        "context-42",
        "Course A",
        "teacher",
        True,
    )
    course = await upsert_course(identity)
    await upsert_course(
        replace(
            identity,
            client_id="client-b",
            context_id="context-43",
            context_title="Course B",
        )
    )
    await upsert_course(
        replace(
            identity, client_id="client-c", context_title="Other account secret course"
        )
    )
    await upsert_course(
        replace(
            identity,
            context_id="removed-deployment",
            deployment_id="removed",
            context_title="Removed course",
        )
    )
    await upsert_course(
        replace(identity, client_id="unregistered", context_id="unregistered-course")
    )
    db = await get_connection()
    try:
        await db.execute(
            "INSERT INTO studio_console_hidden_courses(user_id,course_pk) VALUES(1,?)",
            (course,),
        )
        await db.commit()
    finally:
        await db.close()
    return dict(
        first=first,
        second=second,
        other=other,
        empty=empty,
        identity=identity,
        course=course,
    )


async def test_contexts_are_scoped_to_owner_client_and_active_deployment(discovered):
    courses = await list_launched_courses_for_user(1)
    assert {course["integration_id"] for course in courses} == {
        discovered["first"],
        discovered["second"],
    }
    assert {course["context_id"] for course in courses} == {"context-42", "context-43"}
    # Hiding a course in the content console must not erase its LTI identity.
    assert discovered["course"] in {course["id"] for course in courses}
    others = await list_launched_courses_for_user(2)
    assert len(others) == 1 and others[0]["integration_id"] == discovered["other"]
    assert not await list_launched_courses_for_user(999)


async def test_repeat_launch_updates_name_without_duplicate_identifiers(discovered):
    updated = await upsert_course(
        replace(discovered["identity"], context_title="Updated Course A")
    )
    assert updated == discovered["course"]
    courses = await list_launched_courses_for_user(1)
    same = [
        course for course in courses if course["integration_id"] == discovered["first"]
    ]
    assert len(same) == 1 and same[0]["title"] == "Updated Course A"


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
async def test_settings_page_automatically_displays_verified_courses(
    discovered, language
):
    app = FastAPI()

    @app.middleware("http")
    async def session(request, call_next):
        request.scope["session"] = {"user_id": 1, "csrf_token": "test"}
        return await call_next(request)

    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get(
            "/settings/lti", headers={"Accept-Language": language}
        )
    assert response.status_code == 200
    document = html.fromstring(response.text)
    assert document.xpath(
        "//*[@data-lti-course-id]/span[@class='lti-linked-course-title']/text()"
    ) == ["Course A", "Course B"]
    assert document.xpath(
        "//*[@data-lti-course-id]/span[@class='lti-linked-course-context']/code/text()"
    ) == ["context-42", "context-43"]
    assert "Other account secret course" not in response.text
    assert (
        "Removed course" not in response.text
        and "unregistered-course" not in response.text
    )
    assert translate("lti.linked_courses", language) in response.text
    assert translate("lti.linked_courses_empty", language) in response.text
    assert "lti.linked_courses" not in response.text
    # Existing setup fields remain unchanged; context.id is read-only metadata.
    assert not document.xpath("//form//*[@name='context_id']")


async def test_settings_course_info_requires_local_login(database):
    app = FastAPI()

    @app.middleware("http")
    async def session(request, call_next):
        request.scope["session"] = {}
        return await call_next(request)

    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/settings/lti", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login"


@pytest.fixture
async def linked_resources(discovered):
    course = discovered["course"]
    db = await get_connection()
    try:
        for video_id, title in [
            ("video-a", "First video"),
            ("video-b", "Second video"),
        ]:
            await db.execute(
                """INSERT INTO studio_videos(id,course_pk,title,original_name,relative_path,bytes,mime,source,created_by)
                   VALUES(?,?,?,'video.mp4',?,10,'video/mp4','upload','teacher')""",
                (video_id, course, title, video_id + ".mp4"),
            )
        await db.execute(
            "INSERT INTO studio_quizzes(id,course_pk,title,questions_json) VALUES('quiz-a',?,'First quiz','[]')",
            (course,),
        )
        # Pre-feature data must appear without launching again or migrating it.
        await db.executemany(
            "INSERT INTO studio_video_links(course_pk,resource_link_id,video_id) VALUES(?,?,'video-a')",
            [(course, "playlist-link"), (course, "legacy-video-link")],
        )
        await db.executemany(
            "INSERT INTO studio_video_module_items(course_pk,resource_link_id,video_id,position) VALUES(?,'playlist-link',?,?)",
            [(course, "video-a", 1), (course, "video-b", 0)],
        )
        await db.executemany(
            "INSERT INTO studio_quiz_links(course_pk,resource_link_id,quiz_id) VALUES(?,?,'quiz-a')",
            [(course, "quiz-link-a"), (course, "quiz-link-b")],
        )
        await db.execute(
            "INSERT INTO studio_quiz_link_titles(course_pk,resource_link_id,title) VALUES(?,'unbound-quiz-link','Empty quiz module')",
            (course,),
        )
        await db.commit()
    finally:
        await db.close()
    return discovered


async def test_existing_links_and_playlist_contents_are_not_duplicated(
    linked_resources,
):
    courses = await list_launched_courses_for_user(1)
    course = next(c for c in courses if c["id"] == linked_resources["course"])
    links = {link["resource_link_id"]: link for link in course["resource_links"]}
    assert len(links) == len(course["resource_links"]) == 5
    assert [c["title"] for c in links["playlist-link"]["contents"]] == [
        "Second video",
        "First video",
    ]
    assert links["legacy-video-link"]["contents"] == [
        {"id": "video-a", "title": "First video"}
    ]
    assert (
        links["quiz-link-a"]["contents"]
        == links["quiz-link-b"]["contents"]
        == [{"id": "quiz-a", "title": "First quiz"}]
    )
    assert links["unbound-quiz-link"]["kind"] == "quiz"
    assert links["unbound-quiz-link"]["contents"] == []


async def test_schema_upgrade_is_repeatable_and_preserves_registered_links(
    linked_resources,
):
    identity = replace(linked_resources["identity"], resource_link_id="playlist-link")
    await record_launched_resource_link(
        linked_resources["course"], identity, "Canvas playlist"
    )
    before = await list_launched_courses_for_user(1)
    await ensure_studio_schema()
    await ensure_studio_schema()
    assert await list_launched_courses_for_user(1) == before


async def test_resource_identity_is_retained_and_registration_is_idempotent(
    linked_resources,
):
    identity = replace(linked_resources["identity"], resource_link_id="playlist-link")
    course_pk = linked_resources["course"]
    await record_launched_resource_link(course_pk, identity, " Canvas playlist ")
    await record_launched_resource_link(course_pk, identity, "Renamed Canvas playlist")
    await record_launched_resource_link(course_pk, identity, None)
    # Clearing a playlist must not remove the identity of its Canvas module.
    db = await get_connection()
    try:
        await db.execute(
            "DELETE FROM studio_video_module_items WHERE course_pk=? AND resource_link_id='playlist-link'",
            (course_pk,),
        )
        await db.execute(
            "DELETE FROM studio_video_links WHERE course_pk=? AND resource_link_id='playlist-link'",
            (course_pk,),
        )
        await db.commit()
        async with db.execute(
            "SELECT * FROM studio_resource_links WHERE course_pk=?", (course_pk,)
        ) as cursor:
            records = await cursor.fetchall()
        assert len(records) == 1
        assert records[0]["title"] == "Renamed Canvas playlist"
    finally:
        await db.close()
    course = next(
        c for c in await list_launched_courses_for_user(1) if c["id"] == course_pk
    )
    link = next(
        link
        for link in course["resource_links"]
        if link["resource_link_id"] == "playlist-link"
    )
    assert link["title"] == "Renamed Canvas playlist" and link["contents"] == []


async def test_identical_resource_ids_are_scoped_to_active_owned_courses(discovered):
    base = replace(discovered["identity"], resource_link_id="same-resource-id")
    cases = [
        base,
        replace(base, context_id="another-context"),
        replace(base, deployment_id="deploy-2"),
        replace(base, client_id="client-b"),
        replace(base, client_id="client-c"),
        replace(base, deployment_id="removed"),
        replace(base, client_id="unregistered"),
    ]
    for index, identity in enumerate(cases):
        course_pk = await upsert_course(identity)
        await record_launched_resource_link(course_pk, identity, f"Resource {index}")
    courses = await list_launched_courses_for_user(1)
    links = [link for course in courses for link in course["resource_links"]]
    assert {link["title"] for link in links} == {
        "Resource 0",
        "Resource 1",
        "Resource 2",
        "Resource 3",
    }
    assert len(links) == 4 and all(
        link["resource_link_id"] == "same-resource-id" for link in links
    )
    other = await list_launched_courses_for_user(2)
    assert [link["title"] for course in other for link in course["resource_links"]] == [
        "Resource 4"
    ]
    assert await list_launched_courses_for_user(999) == []


@pytest.fixture
async def canvas_launch_client(discovered, monkeypatch):
    identity = discovered["identity"]
    config = LTISettings(
        identity.issuer,
        identity.client_id,
        "https://canvas.example.test/auth",
        "https://canvas.example.test/jwks",
        "https://studio.example.test/lti/launch",
        frozenset({"deploy-1", "deploy-2"}),
        ("https://canvas.example.test",),
        "test-secret-" + "x" * 40,
    )
    tokens = {}

    async def consume(state):
        if state != "valid-state":
            raise HTTPException(401, "Invalid launch state")
        return "expected-nonce", config

    async def verify(token, nonce, conf):
        assert nonce == "expected-nonce" and conf == config
        if token not in tokens:
            raise HTTPException(401, "Invalid Canvas signature")
        return tokens[token]

    monkeypatch.setattr(launch_routes, "consume_state", consume)
    monkeypatch.setattr(launch_routes, "validate_id_token", verify)
    app = FastAPI()

    @app.middleware("http")
    async def session(request, call_next):
        request.scope["session"] = {"user_id": 1, "csrf_token": "test"}
        return await call_next(request)

    app.include_router(launch_routes.router)
    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client, tokens


def resource_claims(
    discovered, *, mode="video", resource_id="new-canvas-link", teacher=True
):
    identity = discovered["identity"]
    return {
        "iss": identity.issuer,
        "sub": "teacher" if teacher else "learner",
        "https://purl.imsglobal.org/spec/lti/claim/message_type": "LtiResourceLinkRequest",
        "https://purl.imsglobal.org/spec/lti/claim/version": "1.3.0",
        "https://purl.imsglobal.org/spec/lti/claim/deployment_id": identity.deployment_id,
        "https://purl.imsglobal.org/spec/lti/claim/context": {
            "id": identity.context_id,
            "title": identity.context_title,
        },
        "https://purl.imsglobal.org/spec/lti/claim/roles": [
            "http://purl.imsglobal.org/vocab/lis/v2/membership#"
            + ("Instructor" if teacher else "Learner")
        ],
        "https://purl.imsglobal.org/spec/lti/claim/resource_link": {
            "id": resource_id,
            "title": 'Canvas module <script>"&',
        },
        "https://purl.imsglobal.org/spec/lti/claim/custom": {"mentorix_picker": mode},
    }


@pytest.mark.parametrize("mode", ["video", "quiz"])
@pytest.mark.parametrize("teacher", [True, False])
async def test_verified_launch_automatically_registers_unbound_link_in_settings(
    discovered, canvas_launch_client, mode, teacher
):
    client, tokens = canvas_launch_client
    tokens["signed"] = resource_claims(
        discovered, mode=mode, teacher=teacher, resource_id='resource-id"<&'
    )
    for _ in range(2):
        response = await client.post(
            "/lti/launch", data={"state": "valid-state", "id_token": "signed"}
        )
        assert response.status_code == 200
    response = await client.get("/settings/lti")
    document = html.fromstring(response.text)
    links = document.xpath("//*[@data-lti-resource-id]")
    assert len(links) == 1 and links[0].get("data-lti-resource-id") == 'resource-id"<&'
    assert links[0].xpath(".//code/text()") == ['resource-id"<&']
    assert links[0].xpath(".//span[@class='lti-resource-title']/text()") == [
        'Canvas module <script>"&'
    ]
    assert not links[0].xpath(".//script")
    assert links[0].xpath(".//span[@class='lti-resource-kind']/text()") == [
        "퀴즈" if mode == "quiz" else "영상"
    ]
    assert links[0].xpath(".//span[@class='lti-resource-unbound']")


@pytest.mark.parametrize("mode", ["video", "quiz"])
async def test_deep_linked_content_binding_is_preserved_and_displayed(
    linked_resources, canvas_launch_client, mode
):
    client, tokens = canvas_launch_client
    tokens["signed"] = resource_claims(linked_resources, mode=mode)
    key = "mentorix_video_id" if mode == "video" else "mentorix_quiz_id"
    tokens["signed"]["https://purl.imsglobal.org/spec/lti/claim/custom"][key] = (
        "video-a" if mode == "video" else "quiz-a"
    )
    response = await client.post(
        "/lti/launch", data={"state": "valid-state", "id_token": "signed"}
    )
    assert response.status_code == 200
    courses = await list_launched_courses_for_user(1)
    link = next(
        link
        for course in courses
        for link in course["resource_links"]
        if link["resource_link_id"] == "new-canvas-link"
    )
    assert link["kind"] == mode
    expected_content = (
        {"id": "video-a", "title": "First video"}
        if mode == "video"
        else {"id": "quiz-a", "title": "First quiz"}
    )
    assert link["contents"] == [expected_content]


@pytest.mark.parametrize(
    "failure", ["state", "signature", "deployment", "resource_type", "resource_length"]
)
async def test_rejected_launch_cannot_register_resource_id(
    discovered, canvas_launch_client, failure
):
    client, tokens = canvas_launch_client
    tokens["signed"] = resource_claims(discovered)
    if failure == "deployment":
        tokens["signed"]["https://purl.imsglobal.org/spec/lti/claim/deployment_id"] = (
            "removed"
        )
    elif failure.startswith("resource_"):
        tokens["signed"]["https://purl.imsglobal.org/spec/lti/claim/resource_link"][
            "id"
        ] = 12 if failure == "resource_type" else "r" * 256
    response = await client.post(
        "/lti/launch",
        data={
            "state": "invalid" if failure == "state" else "valid-state",
            "id_token": "invalid" if failure == "signature" else "signed",
        },
    )
    assert response.status_code == 401
    assert not any(
        course["resource_links"] for course in await list_launched_courses_for_user(1)
    )


async def test_deep_link_picker_and_missing_id_do_not_register_fake_resources(
    discovered, canvas_launch_client, monkeypatch
):
    from modules.mentorix_studio import deep_linking

    async def selection(*args):
        return HTMLResponse("picker")

    monkeypatch.setattr(deep_linking, "selection_screen", selection)
    client, tokens = canvas_launch_client
    tokens["picker"] = resource_claims(
        discovered, resource_id="picker-is-not-a-content-link"
    )
    tokens["picker"]["https://purl.imsglobal.org/spec/lti/claim/message_type"] = (
        "LtiDeepLinkingRequest"
    )
    tokens["no-id"] = resource_claims(discovered, resource_id="")
    for token in ["picker", "no-id"]:
        response = await client.post(
            "/lti/launch",
            data={
                "state": "valid-state",
                "id_token": token,
                "resource_link_id": "unsigned-browser-value",
            },
        )
        assert response.status_code == 200
    assert not any(
        course["resource_links"] for course in await list_launched_courses_for_user(1)
    )


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
async def test_resource_ui_translations_and_existing_links(
    linked_resources, canvas_launch_client, language
):
    client, _ = canvas_launch_client
    response = await client.get("/settings/lti", headers={"Accept-Language": language})
    assert response.status_code == 200
    document = html.fromstring(response.text)
    assert len(document.xpath("//*[@data-lti-resource-id]")) == 5
    assert translate("lti.linked_resources", language) in response.text
    assert translate("lti.resource_video", language) in response.text
    assert translate("lti.resource_quiz", language) in response.text
    assert "lti.linked_resources" not in response.text
    assert not document.xpath("//form//*[@name='resource_link_id']")
