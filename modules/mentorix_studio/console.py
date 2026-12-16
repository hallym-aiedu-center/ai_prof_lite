"""Local AI Professor Lite login: video/quiz management of owned Canvas integrations."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from core.database.client import get_connection
from core.templates import templates
from modules.auth.session import (
    current_user_id,
    get_csrf_token,
    login_redirect,
    verify_csrf,
)
from modules.users.service import get_user
from modules.mentorix_studio.routes import _upload_from_request
from modules.mentorix_studio.learning import (
    QuizCreate,
    create_quiz,
    list_quizzes,
    course_student_report,
    grades_for_teacher,
)
from modules.mentorix_studio.repository import list_videos, get_video, delete_video
from modules.mentorix_studio.learning import (
    normalize_generated_quiz,
    import_generated_quiz,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/studio/console", tags=["Studio local management"])

# Serve the picker script from this module: no extra static file or inline JS.
# The deployment's CSP uses script-src 'self', so inline scripts cannot run.
_COURSE_LINK_PICKER_JS = r"""
"use strict";
(() => {
  // Runs from the same origin so CSP script-src 'self' permits this script.
  // Own the course picker without modifying the unrelated console application JS.
  const root = document.getElementById("local-studio");
  const input = document.getElementById("select-course");
  const list = document.getElementById("local-course-options");
  const dropdown = document.getElementById("local-course-dropdown");
  const apply = document.getElementById("local-course-apply");
  const toggle = document.getElementById("local-course-toggle");
  const clear = document.getElementById("local-course-clear");
  const empty = document.getElementById("local-course-no-results");
  const status = document.getElementById("local-status");
  const picker = document.getElementById("local-course-picker");
  if (!root || !input || !list || !dropdown || !apply || !picker) return;

  const allOptions = () => Array.from(list.querySelectorAll("[data-course-option]"));
  const normalize = value => String(value ?? "").trim().toLocaleLowerCase();
  const searchValue = option => normalize([
    option.querySelector(".studio-course-title")?.textContent || "",
    option.dataset.contextId || "",
    option.dataset.resourceLinkId || "",
    option.dataset.courseOption || ""
  ].join(" "));
  const currentCourse = root.dataset.course || "";
  const currentLink = root.dataset.resourceLinkId || "";
  let picked = allOptions().find(option =>
    option.dataset.courseOption === currentCourse &&
    (option.dataset.resourceLinkId || "") === currentLink
  ) || null;
  let activeIndex = -1;

  function setOpen(open) {
    dropdown.hidden = !open;
    input.setAttribute("aria-expanded", String(open));
    if (toggle) toggle.setAttribute("aria-expanded", String(open));
  }

  function visibleOptions() {
    return allOptions().filter(option => !option.hidden);
  }

  function filterOptions(open = true) {
    const query = normalize(input.value);
    let matches = 0;
    for (const option of allOptions()) {
      const match = !query || searchValue(option).includes(query);
      option.hidden = !match;
      option.classList.toggle("hidden", !match);
      option.style.display = match ? "" : "none";
      option.setAttribute("aria-hidden", String(!match));
      if (match) matches++;
    }
    if (empty) empty.hidden = matches !== 0;
    activeIndex = -1;
    if (open) setOpen(true);
    return matches;
  }

  function pick(option) {
    if (!option || !list.contains(option)) return;
    picked = option;
    // Display the chosen resource without relying on the legacy course picker state.
    const title = option.querySelector(".studio-course-title")?.textContent?.trim() || "";
    input.value = title;
    for (const item of allOptions()) {
      item.setAttribute("aria-selected", String(item === option));
    }
    if (clear) clear.hidden = false;
    if (status) status.textContent =
      `선택: ${title} · Canvas ID: ${option.dataset.contextId || ""}` +
      (option.dataset.resourceLinkId
        ? ` · Resource Link ID: ${option.dataset.resourceLinkId}`
        : " · Resource Link ID: 미등록") +
      " · 강좌 적용을 눌러 주세요.";
    setOpen(false);
  }

  // Capture the event before the older Canvas-ID-only search handlers run.
  input.addEventListener("input", event => {
    event.stopImmediatePropagation();
    picked = null;
    if (clear) clear.hidden = !input.value;
    filterOptions(true);
  }, true);
  input.addEventListener("focus", () => filterOptions(true), true);
  input.addEventListener("click", event => {
    event.stopImmediatePropagation();
    filterOptions(true);
  }, true);

  input.addEventListener("keydown", event => {
    if (!["ArrowDown", "ArrowUp", "Enter", "Escape"].includes(event.key)) return;
    event.stopImmediatePropagation();
    event.preventDefault();
    if (event.key === "Escape") { setOpen(false); return; }
    const matching = visibleOptions();
    if (event.key === "Enter") {
      if (matching.length === 1) pick(matching[0]);
      else if (activeIndex >= 0 && matching[activeIndex]) pick(matching[activeIndex]);
      else applySelection();
      return;
    }
    if (dropdown.hidden) filterOptions(true);
    if (!matching.length) return;
    const delta = event.key === "ArrowDown" ? 1 : -1;
    activeIndex = (activeIndex + delta + matching.length) % matching.length;
    const active = matching[activeIndex];
    for (const option of allOptions()) option.classList.remove("is-active");
    active.classList.add("is-active");
    active.scrollIntoView({block: "nearest"});
  }, true);

  list.addEventListener("click", event => {
    const option = event.target.closest("[data-course-option]");
    if (!option) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    pick(option);
  }, true);

  list.addEventListener("keydown", event => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const option = event.target.closest("[data-course-option]");
    if (!option) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    pick(option);
  }, true);

  if (toggle) toggle.addEventListener("click", event => {
    event.preventDefault();
    event.stopImmediatePropagation();
    if (dropdown.hidden) filterOptions(true);
    else setOpen(false);
  }, true);

  if (clear) clear.addEventListener("click", event => {
    event.preventDefault();
    event.stopImmediatePropagation();
    input.value = "";
    picked = null;
    clear.hidden = true;
    filterOptions(true);
    input.focus();
  }, true);

  function resolveSelection() {
    if (picked) return picked;
    const query = normalize(input.value);
    if (!query) return null;
    const exact = allOptions().filter(option =>
      normalize(option.dataset.resourceLinkId) === query && Boolean(option.dataset.resourceLinkId) ||
      normalize(option.dataset.contextId) === query ||
      normalize(option.dataset.courseOption) === query ||
      normalize(option.querySelector(".studio-course-title")?.textContent) === query
    );
    if (exact.length === 1) return exact[0];
    const matching = allOptions().filter(option => searchValue(option).includes(query));
    return matching.length === 1 ? matching[0] : null;
  }

  function applySelection() {
    const option = resolveSelection();
    if (!option) {
      if (status) status.textContent =
        "검색 결과에서 Canvas 강좌와 Resource Link ID가 표시된 항목을 선택해 주세요.";
      filterOptions(true);
      input.focus();
      return;
    }
    // Both IDs are applied in a single navigation; the server verifies ownership.
    const url = new URL(window.location.href);
    url.searchParams.set("course_id", option.dataset.courseOption);
    if (option.dataset.resourceLinkId) {
      url.searchParams.set("resource_link_id", option.dataset.resourceLinkId);
    } else {
      url.searchParams.delete("resource_link_id");
    }
    url.searchParams.delete("deployment_id");
    window.location.assign(url.toString());
  }

  apply.addEventListener("click", event => {
    event.preventDefault();
    event.stopImmediatePropagation();
    applySelection();
  }, true);

  document.addEventListener("click", event => {
    if (!picker.contains(event.target)) setOpen(false);
  });

  // Preserve the original console's resource-scoped API behavior.
  // Without this, selecting a link would navigate correctly but video/quiz
  // API calls could silently fall back to course-wide results.
  if (currentLink && currentCourse && typeof window.fetch === "function") {
    const originalFetch = window.fetch.bind(window);
    window.fetch = function(request, init) {
      const raw = typeof request === "string" || request instanceof URL
        ? String(request)
        : request instanceof Request ? request.url : null;
      if (raw) {
        const url = new URL(raw, window.location.href);
        const courseApi = `/studio/console/api/course/${encodeURIComponent(currentCourse)}`;
        if (url.origin === window.location.origin &&
            (url.pathname === courseApi || url.pathname.startsWith(courseApi + "/"))) {
          url.searchParams.set("resource_link_id", currentLink);
          return request instanceof Request
            ? originalFetch(new Request(url.toString(), request), init)
            : originalFetch(url.toString(), init);
        }
      }
      return originalFetch(request, init);
    };
  }

  // Reflect the linked initial selection, while keeping the input empty for new searches.
  filterOptions(false);
})();
"""


@router.get("/course-picker.js", include_in_schema=False)
async def resource_link_course_picker_script():
    return Response(
        content=_COURSE_LINK_PICKER_JS,
        media_type="application/javascript",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


async def _links_for_courses(course_pks: list[int]) -> dict[int, list[dict]]:
    """Return verified-in-DB LTI resource links grouped under their Canvas course.

    Only existing LTI tables are read. No independent console mapping is created.
    Canvas context.id is a course; resource_link.id is an individual placement.
    """
    if not course_pks:
        return {}
    db = await get_connection()
    try:
        # Support older deployments that lack one of the legacy LTI tables.
        async with db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
            "('studio_resource_links','studio_video_module_items','studio_video_links',"
            "'studio_quiz_links','studio_quiz_link_titles')"
        ) as cur:
            tables = {row["name"] for row in await cur.fetchall()}
        sources = [
            f"SELECT course_pk, resource_link_id FROM {table}"
            for table in (
                "studio_resource_links",
                "studio_video_module_items",
                "studio_video_links",
                "studio_quiz_links",
                "studio_quiz_link_titles",
            )
            if table in tables
        ]
        result = {pk: [] for pk in course_pks}
        if not sources:
            return result
        placeholders = ",".join("?" for _ in course_pks)
        # The actual LTI Launch table also includes *empty* resource links.
        resource_join = (
            "LEFT JOIN studio_resource_links r ON "
            "r.course_pk=x.course_pk AND r.resource_link_id=x.resource_link_id"
            if "studio_resource_links" in tables
            else ""
        )
        title_join = (
            "LEFT JOIN studio_quiz_link_titles t ON "
            "t.course_pk=x.course_pk AND t.resource_link_id=x.resource_link_id"
            if "studio_quiz_link_titles" in tables
            else ""
        )
        quiz_join = (
            "LEFT JOIN studio_quiz_links q ON "
            "q.course_pk=x.course_pk AND q.resource_link_id=x.resource_link_id"
            if "studio_quiz_links" in tables
            else ""
        )
        title_parts = []
        if resource_join:
            title_parts.append("NULLIF(r.title,'')")
        if title_join:
            title_parts.append("NULLIF(t.title,'')")
        title_parts.append("''")
        title_expr = (
            "COALESCE(" + ",".join(title_parts) + ")" if len(title_parts) > 1 else "''"
        )
        legacy_quiz = []
        if quiz_join:
            legacy_quiz.append("q.resource_link_id IS NOT NULL")
        if title_join:
            legacy_quiz.append("t.resource_link_id IS NOT NULL")
        fallback_kind = (
            "CASE WHEN " + " OR ".join(legacy_quiz) + " THEN 'quiz' ELSE 'video' END"
            if legacy_quiz
            else "'video'"
        )
        # The launch registry stores the verified custom field, even for empty links.
        # Infer older links from quiz bindings only when no launch kind is recorded.
        kind_expr = (
            f"COALESCE(r.kind,{fallback_kind})" if resource_join else fallback_kind
        )
        sql = f"""SELECT x.course_pk, x.resource_link_id,
                    {title_expr} AS title, {kind_expr} AS kind
            FROM ({" UNION ".join(sources)}) x {resource_join} {title_join} {quiz_join}
            WHERE x.course_pk IN ({placeholders}) AND TRIM(x.resource_link_id) != ''
            GROUP BY x.course_pk, x.resource_link_id
            ORDER BY x.course_pk, title COLLATE NOCASE, x.resource_link_id"""
        async with db.execute(sql, tuple(course_pks)) as cur:
            for row in await cur.fetchall():
                result[row["course_pk"]].append(dict(row))
        return result
    finally:
        await db.close()


async def _course_link(request: Request, course_pk: int) -> dict | None:
    """Validate the browser-selected resource_link.id against this course."""
    link_id = request.query_params.get("resource_link_id", "").strip()
    if not link_id:
        return None
    if len(link_id) > 255:
        raise HTTPException(422, "resource_link.id is too long")
    links = (await _links_for_courses([course_pk]))[course_pk]
    for link in links:
        if link["resource_link_id"] == link_id:
            return link
    raise HTTPException(
        404, "resource_link.id is not registered for this Canvas course"
    )


async def _append_video_to_link(
    course_pk: int, resource_link_id: str, video_id: str
) -> None:
    from modules.mentorix_studio.video_links import (
        lookup_linked_videos,
        set_module_video_playlist,
    )

    current = await lookup_linked_videos(course_pk, resource_link_id)
    if video_id not in current:
        await set_module_video_playlist(
            course_pk, resource_link_id, current + [video_id]
        )


async def _bind_quiz_to_link(
    course_pk: int, resource_link_id: str, quiz_id: str
) -> None:
    from modules.mentorix_studio.quiz_resource import assign_link_to_quiz

    await assign_link_to_quiz(course_pk, resource_link_id, quiz_id)


async def _require_free_quiz_link(course_pk: int, resource_link_id: str) -> None:
    from modules.mentorix_studio.quiz_resource import lookup_linked_quiz

    if await lookup_linked_quiz(course_pk, resource_link_id):
        raise HTTPException(409, "This LTI resource link already contains a quiz")


async def _remove_linked_video(
    course_pk: int, resource_link_id: str, video_id: str
) -> None:
    from modules.mentorix_studio.video_links import verify_video_resource

    await verify_video_resource(course_pk, video_id, resource_link_id)
    db = await get_connection()
    try:
        await db.execute(
            "DELETE FROM studio_video_module_items "
            "WHERE course_pk=? AND resource_link_id=? AND video_id=?",
            (course_pk, resource_link_id, video_id),
        )
        await db.commit()
    finally:
        await db.close()


async def _remove_linked_quiz(
    course_pk: int, resource_link_id: str, quiz_id: str
) -> None:
    from modules.mentorix_studio.quiz_resource import lookup_linked_quiz

    if await lookup_linked_quiz(course_pk, resource_link_id) != quiz_id:
        raise HTTPException(404, "This quiz is not linked to the selected resource")
    db = await get_connection()
    try:
        # Attempts reference the module link; never erase an assessed resource.
        async with db.execute(
            "SELECT 1 FROM studio_quiz_module_attempts "
            "WHERE course_pk=? AND resource_link_id=? LIMIT 1",
            (course_pk, resource_link_id),
        ) as cur:
            if await cur.fetchone():
                raise HTTPException(
                    409, "Cannot unlink a quiz with existing submissions"
                )
        await db.execute(
            "DELETE FROM studio_quiz_links "
            "WHERE course_pk=? AND resource_link_id=? AND quiz_id=?",
            (course_pk, resource_link_id, quiz_id),
        )
        await db.commit()
    finally:
        await db.close()


def _video_id_from_upload(result) -> str:
    if isinstance(result, dict):
        value = result.get("id") or result.get("video_id")
    elif hasattr(result, "body"):
        import json

        try:
            data = json.loads(result.body)
            value = data.get("id") or data.get("video_id")
        except (TypeError, ValueError, AttributeError):
            value = None
    else:
        value = None
    if not value:
        raise HTTPException(502, "Uploaded video has no usable ID")
    return str(value)


def _local_id(request: Request) -> int:
    result = current_user_id(request)
    if result is None:
        raise HTTPException(401, "AI Professor Lite login required")
    return result


async def _owned_course(local_user_id: int, course_pk: int) -> dict:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT c.id,c.title,c.context_id,c.issuer FROM studio_courses c
             JOIN lti_integrations i ON i.issuer=c.issuer AND i.client_id=c.client_id AND i.user_id=?
             WHERE c.id=?""",
            (local_user_id, course_pk),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "This course is not in your Canvas integration")
        return dict(row)
    finally:
        await db.close()


async def _my_courses(local_user_id: int, *, hidden: bool = False) -> list[dict]:
    """Only courses whose Canvas integration belongs to this account."""
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT DISTINCT c.id,c.title,c.context_id,c.issuer FROM studio_courses c
             JOIN lti_integrations i ON i.issuer=c.issuer AND i.client_id=c.client_id
             LEFT JOIN studio_console_hidden_courses h
               ON h.user_id=i.user_id AND h.course_pk=c.id
             WHERE i.user_id=? AND h.course_pk IS """
            + ("NOT NULL" if hidden else "NULL")
            + " ORDER BY c.title,c.id LIMIT 500",
            (local_user_id,),
        ) as cur:
            courses = [dict(row) for row in await cur.fetchall()]
    finally:
        await db.close()
    links = await _links_for_courses([c["id"] for c in courses])
    for course in courses:
        course["resource_links"] = links.get(course["id"], [])
    return courses


@router.get("")
async def console_home(request: Request, course_id: int | None = None):
    user_id = current_user_id(request)
    if user_id is None:
        return login_redirect()
    courses = await _my_courses(user_id)
    hidden_courses = await _my_courses(user_id, hidden=True)
    chosen = (
        course_id if course_id is not None else (courses[0]["id"] if courses else None)
    )
    selected = next((item for item in courses if item["id"] == chosen), None)
    if chosen is not None and selected is None:
        raise HTTPException(
            404, "이 계정에서 표시 중인 Canvas 강좌를 찾을 수 없습니다."
        )
    links = selected["resource_links"] if selected else []
    requested_link_id = request.query_params.get("resource_link_id", "").strip()
    if requested_link_id:
        selected_link = next(
            (item for item in links if item["resource_link_id"] == requested_link_id),
            None,
        )
        if selected_link is None:
            raise HTTPException(
                404, "이 Canvas 강좌에 존재하지 않는 resource_link.id입니다."
            )
    else:
        # Give paired Canvas + Resource Link a visible default if LTI knows one.
        selected_link = links[0] if links else None
    return templates.TemplateResponse(
        request=request,
        name="studio/console.html",
        context={
            "user": await get_user(user_id),
            "active_page": "studio_console",
            "csrf_token": get_csrf_token(request),
            "courses": courses,
            "selected_course": chosen,
            "selected_course_label": (
                f"{selected['title']} ({selected['context_id']})" if selected else ""
            ),
            "hidden_courses": hidden_courses,
            "selected_resource_link": selected_link,
            "console_mode": "quiz"
            if selected_link and selected_link.get("kind") == "quiz"
            else "video",
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/course/{course_pk}")
async def owned_course_data(request: Request, course_pk: int):
    await _owned_course(_local_id(request), course_pk)
    link = await _course_link(request, course_pk)
    videos = await list_videos(course_pk)
    quizzes = await list_quizzes(course_pk, include_answers=True)
    if link:
        from modules.mentorix_studio.video_links import lookup_linked_videos
        from modules.mentorix_studio.quiz_resource import lookup_linked_quiz

        video_ids = set(await lookup_linked_videos(course_pk, link["resource_link_id"]))
        quiz_id = await lookup_linked_quiz(course_pk, link["resource_link_id"])
        videos = [v for v in videos if v["id"] in video_ids]
        quizzes = [q for q in quizzes if q["id"] == quiz_id]
    return {
        "videos": videos,
        "quizzes": quizzes,
        "learning": await course_student_report(course_pk),
        "grades": await grades_for_teacher(course_pk),
    }


@router.post("/api/course/{course_pk}/video", status_code=201)
async def owned_video_upload(request: Request, course_pk: int):
    user_id = _local_id(request)
    await _owned_course(user_id, course_pk)
    csrf = request.headers.get("X-CSRF-Token", "")
    verify_csrf(request, csrf)
    link = await _course_link(request, course_pk)
    result = await _upload_from_request(
        request, course_pk, f"local-user:{user_id}", "upload"
    )
    if link:
        await _append_video_to_link(
            course_pk, link["resource_link_id"], _video_id_from_upload(result)
        )
    return result


@router.get("/api/course/{course_pk}/video/{video_id}/thumbnail")
async def owned_video_thumbnail(request: Request, course_pk: int, video_id: str):
    await _owned_course(_local_id(request), course_pk)
    link = await _course_link(request, course_pk)
    if link:
        from modules.mentorix_studio.video_links import verify_video_resource

        await verify_video_resource(course_pk, video_id, link["resource_link_id"])
    video = await get_video(video_id, course_pk)
    from modules.mentorix_studio.thumbnails import video_thumbnail

    return FileResponse(
        await video_thumbnail(video),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-cache"},
    )


@router.delete("/api/course/{course_pk}/video/{video_id}", status_code=204)
async def owned_video_delete(request: Request, course_pk: int, video_id: str):
    await _owned_course(_local_id(request), course_pk)
    verify_csrf(request, request.headers.get("X-CSRF-Token", ""))
    link = await _course_link(request, course_pk)
    if link:
        await _remove_linked_video(course_pk, link["resource_link_id"], video_id)
    else:
        await delete_video(video_id, course_pk)


@router.post("/api/course/{course_pk}/quiz", status_code=201)
async def owned_quiz_create(request: Request, course_pk: int, payload: QuizCreate):
    await _owned_course(_local_id(request), course_pk)
    verify_csrf(request, request.headers.get("X-CSRF-Token", ""))
    link = await _course_link(request, course_pk)
    if link:
        await _require_free_quiz_link(course_pk, link["resource_link_id"])
    created = await create_quiz(course_pk, payload)
    if link:
        quiz_id = (
            created.get("id")
            if isinstance(created, dict)
            else getattr(created, "id", None)
        )
        if not quiz_id:
            raise HTTPException(502, "Created quiz has no ID")
        await _bind_quiz_to_link(course_pk, link["resource_link_id"], str(quiz_id))
    return created


@router.post("/api/course/{course_pk}/hide")
async def hide_course_from_console(request: Request, course_pk: int):
    """Hide a course only from this account's console, retaining all LMS data."""
    user_id = _local_id(request)
    await _owned_course(user_id, course_pk)
    verify_csrf(request, request.headers.get("X-CSRF-Token", ""))
    db = await get_connection()
    try:
        await db.execute(
            """INSERT OR IGNORE INTO studio_console_hidden_courses(user_id,course_pk)
               VALUES (?,?)""",
            (user_id, course_pk),
        )
        await db.commit()
    finally:
        await db.close()
    return {"hidden": True}


@router.post("/api/course/{course_pk}/restore")
async def restore_course_in_console(request: Request, course_pk: int):
    user_id = _local_id(request)
    await _owned_course(user_id, course_pk)
    verify_csrf(request, request.headers.get("X-CSRF-Token", ""))
    db = await get_connection()
    try:
        await db.execute(
            "DELETE FROM studio_console_hidden_courses WHERE user_id=? AND course_pk=?",
            (user_id, course_pk),
        )
        await db.commit()
    finally:
        await db.close()
    return {"restored": True}


@router.get("/api/local-quizzes")
async def my_generated_quizzes(request: Request):
    """List only valid generated quizzes from lectures owned by this user."""
    user_id = _local_id(request)
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT id,title,quiz_json FROM lectures
               WHERE user_id=? AND quiz_json IS NOT NULL AND TRIM(quiz_json)!=''
               ORDER BY id DESC LIMIT 300""",
            (user_id,),
        ) as cur:
            lectures = await cur.fetchall()
    finally:
        await db.close()
    quizzes = []
    for lecture in lectures:
        questions = normalize_generated_quiz(lecture["quiz_json"])
        if questions:
            quizzes.append(
                {
                    "lecture_id": lecture["id"],
                    "title": lecture["title"],
                    "question_count": len(questions),
                }
            )
    return {"quizzes": quizzes}


@router.post("/api/course/{course_pk}/import-quiz/{lecture_id}")
async def import_owned_lecture_quiz(request: Request, course_pk: int, lecture_id: int):
    user_id = _local_id(request)
    await _owned_course(user_id, course_pk)
    verify_csrf(request, request.headers.get("X-CSRF-Token", ""))
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT title,quiz_json FROM lectures WHERE id=? AND user_id=?",
            (lecture_id, user_id),
        ) as cur:
            lecture = await cur.fetchone()
        if not lecture:
            raise HTTPException(404, "내 AI 강의에서 퀴즈를 찾지 못했습니다.")
        if not normalize_generated_quiz(lecture["quiz_json"]):
            raise HTTPException(
                422, "이 AI 강의에 가져올 수 있는 퀴즈 문항이 없습니다."
            )
        async with db.execute(
            "SELECT id FROM studio_videos WHERE course_pk=? AND source_lecture_id=?",
            (course_pk, lecture_id),
        ) as cur:
            video = await cur.fetchone()
    finally:
        await db.close()
    link = await _course_link(request, course_pk)
    if link:
        await _require_free_quiz_link(course_pk, link["resource_link_id"])
    quiz_id = await import_generated_quiz(
        course_pk=course_pk,
        video_id=video["id"] if video else None,
        lecture_id=lecture_id,
        title=lecture["title"],
        raw_quiz=lecture["quiz_json"],
    )
    if not quiz_id:
        raise HTTPException(422, "가져올 수 있는 퀴즈 문항이 없습니다.")
    if link:
        await _bind_quiz_to_link(course_pk, link["resource_link_id"], quiz_id)
    return {"id": quiz_id, "lecture_id": lecture_id}


@router.get("/api/local-lectures")
async def my_completed_ai_lectures(request: Request):
    user_id = _local_id(request)
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT id,title,created_at FROM lectures
             WHERE user_id=? AND status='completed' AND final_video_path IS NOT NULL
             ORDER BY id DESC LIMIT 200""",
            (user_id,),
        ) as cur:
            return {"lectures": [dict(r) for r in await cur.fetchall()]}
    finally:
        await db.close()


@router.post("/api/course/{course_pk}/publish-ai/{lecture_id}")
async def publish_existing_ai_lecture(
    request: Request, course_pk: int, lecture_id: int
):
    """Copy a user's completed lecture independently into each owned Canvas course."""
    user_id = _local_id(request)
    await _owned_course(user_id, course_pk)
    verify_csrf(request, request.headers.get("X-CSRF-Token", ""))
    link = await _course_link(request, course_pk)
    from modules.lecture.repository import get_lecture
    from modules.mentorix_studio.storage import import_generated

    lecture = await get_lecture(lecture_id)
    if (
        not lecture
        or int(lecture["user_id"]) != user_id
        or lecture["status"] != "completed"
        or not lecture.get("final_video_path")
    ):
        raise HTTPException(404, "Completed AI lecture not found for your login")
    if link and lecture.get("quiz_json"):
        await _require_free_quiz_link(course_pk, link["resource_link_id"])
    video_id = await import_generated(
        source_file=lecture["final_video_path"],
        lecture_id=lecture_id,
        course_pk=course_pk,
        title=lecture["title"],
        created_by=f"local-user:{user_id}",
    )
    if video_id == "already-imported":
        db = await get_connection()
        try:
            async with db.execute(
                """SELECT id FROM studio_videos
                   WHERE course_pk=? AND source_lecture_id=?""",
                (course_pk, lecture_id),
            ) as cur:
                existing = await cur.fetchone()
                video_id = existing["id"] if existing else None
        finally:
            await db.close()
    if not video_id:
        raise HTTPException(409, "AI lecture media import did not finish")
    if link:
        await _append_video_to_link(course_pk, link["resource_link_id"], str(video_id))
    from modules.mentorix_studio.materials import import_lecture_material

    await import_lecture_material(video_id, course_pk, lecture)
    quiz_id = None
    if lecture.get("quiz_json"):
        quiz_id = await import_generated_quiz(
            course_pk=course_pk,
            video_id=video_id,
            lecture_id=lecture_id,
            title=lecture["title"],
            raw_quiz=lecture["quiz_json"],
        )
        if quiz_id:
            if link:
                await _bind_quiz_to_link(course_pk, link["resource_link_id"], quiz_id)
            try:
                from modules.mentorix_studio.ags import ensure_lineitem

                await ensure_lineitem(course_pk, quiz_id)
            except Exception:
                # Canvas AGS may be unavailable before an instructor LTI launch.
                logger.info(
                    "Canvas AGS column pending for lecture %s",
                    lecture_id,
                    exc_info=True,
                )
    return {"video_id": video_id, "lecture_id": lecture_id, "quiz_id": quiz_id}


@router.put("/api/course/{course_pk}/quiz/{quiz_id}")
async def owned_quiz_update(
    request: Request, course_pk: int, quiz_id: str, payload: QuizCreate
):
    await _owned_course(_local_id(request), course_pk)
    verify_csrf(request, request.headers.get("X-CSRF-Token", ""))
    from modules.mentorix_studio.learning import update_quiz

    link = await _course_link(request, course_pk)
    if link:
        from modules.mentorix_studio.quiz_resource import lookup_linked_quiz

        if await lookup_linked_quiz(course_pk, link["resource_link_id"]) != quiz_id:
            raise HTTPException(404, "Quiz not in this Canvas resource")
    return await update_quiz(course_pk, quiz_id, payload)


@router.delete("/api/course/{course_pk}/quiz/{quiz_id}", status_code=204)
async def owned_quiz_delete(request: Request, course_pk: int, quiz_id: str):
    await _owned_course(_local_id(request), course_pk)
    verify_csrf(request, request.headers.get("X-CSRF-Token", ""))
    from modules.mentorix_studio.learning import delete_quiz

    link = await _course_link(request, course_pk)
    if link:
        await _remove_linked_quiz(course_pk, link["resource_link_id"], quiz_id)
    else:
        await delete_quiz(course_pk, quiz_id)
