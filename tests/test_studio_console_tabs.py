"""Studio console regression: accessible tabs, owned-course search, and actions."""

from pathlib import Path
from types import SimpleNamespace
import json
import pytest
from jinja2 import Environment, FileSystemLoader
from lxml import html

ROOT = Path(__file__).resolve().parents[1]
TABS = ("videos", "publish", "quiz-library", "quizzes", "students")


def render_console(courses, selected, hidden_courses=None, language="ko", mode=None):
    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    env.globals.update(
        t=lambda key, **values: __import__(
            "core.lang.loader", fromlist=["translate"]
        ).translate(key, language, **values),
        current_language=lambda: language,
        current_language_preference=lambda: language,
        language_options=lambda: [("auto", "Auto"), ("ko", "한국어")],
    )
    selected_item = next((x for x in courses if x["id"] == selected), None)
    result = env.get_template("studio/console.html").render(
        request=SimpleNamespace(url=SimpleNamespace(path="/studio/console", query="")),
        user={"name": "Instructor", "email": "teacher@example.test"},
        csrf_token="csrf-test-token",
        active_page="studio_console",
        courses=courses,
        selected_course=selected,
        selected_course_label=(
            f"{selected_item['title']} ({selected_item['context_id']})"
            if selected_item
            else ""
        ),
        hidden_courses=hidden_courses or [],
        console_mode=mode,
    )
    return html.fromstring(result)


def test_console_tabs_width_and_existing_actions():
    document = render_console(
        [{"id": 7, "title": "Canvas Course", "context_id": "context-7"}], 7
    )
    root = document.get_element_by_id("local-studio")
    assert {"mx-auto", "w-full", "max-w-6xl", "min-w-0"} <= set(
        root.get("class", "").split()
    )
    assert root.get("data-course") == "7"
    assert root.get("data-csrf") == "csrf-test-token"
    selected_course = root.get_element_by_id("local-selected-course")
    assert selected_course.get("data-selected") == "true"
    assert "Canvas Course · Canvas ID: context-7" in selected_course.text_content()
    selector = root.get_element_by_id("select-course")
    assert selector.tag == "input"
    assert selector.get("type") == "text"
    assert selector.get("value") == ""
    assert selector.get("role") == "combobox"
    assert selector.get("aria-expanded") == "false"
    assert selector.get("aria-controls") == "local-course-options"
    assert selector.get("readonly") is None
    options = root.get_element_by_id("local-course-options")
    assert options.get("role") == "listbox"
    assert options.xpath("./li[@role='option' and @data-course-option='7']")
    assert selector.get("aria-describedby") == "local-course-help"
    assert root.xpath(".//*[@id='local-course-apply']")
    assert root.xpath(".//*[@id='local-course-hide']")
    tabs = root.xpath("./nav[@role='tablist']/button[@role='tab']")
    assert [t.get("data-panel") for t in tabs] == list(TABS)
    for index, (tab, name) in enumerate(zip(tabs, TABS)):
        panel = root.get_element_by_id("local-" + name)
        assert panel.get("role") == "tabpanel"
        assert panel.get("aria-labelledby") == tab.get("id")
        assert tab.get("aria-controls") == panel.get("id")
        assert tab.get("aria-selected") == ("true" if index == 0 else "false")
        assert (panel.get("hidden") is not None) == (index != 0)
    publish = root.get_element_by_id("local-publish")
    lecture_selector = publish.get_element_by_id("local-lecture-select")
    assert lecture_selector.tag == "input"
    assert lecture_selector.get("role") == "combobox"
    assert lecture_selector.get("value") == ""
    assert lecture_selector.get("aria-controls") == "local-lecture-options"
    assert publish.get_element_by_id("local-lecture-options").get("role") == "listbox"
    assert publish.xpath(".//button[@id='local-ai-publish']")
    assert publish.xpath(".//form[@id='local-upload-form']//*[@name='file']")
    quizzes = root.get_element_by_id("local-quizzes")
    quiz_selector = quizzes.get_element_by_id("local-generated-quiz-select")
    assert quiz_selector.tag == "input"
    assert quiz_selector.get("role") == "combobox"
    assert quiz_selector.get("value") == ""
    assert quiz_selector.get("aria-controls") == "local-quiz-options"
    assert quizzes.get_element_by_id("local-quiz-options").get("role") == "listbox"
    assert quizzes.xpath(".//button[@id='local-import-quiz']")
    assert quizzes.xpath(".//form[@id='local-quiz-form']//*[@name='questions']")
    assert not quizzes.xpath(".//*[@id='local-quiz-list']")
    assert root.get_element_by_id("local-quiz-library").xpath(
        ".//*[@id='local-quiz-list']"
    )
    assert root.get_element_by_id("local-tab-quizzes").text_content() == "퀴즈 등록"
    assert publish.get_element_by_id("local-lecture-preview").get("hidden") is not None
    assert publish.get_element_by_id("local-upload-preview").get("hidden") is not None
    for kind in ("video", "quiz"):
        assert (
            root.get_element_by_id("local-" + kind + "-delete").get("disabled")
            is not None
        )
        assert (
            root.get_element_by_id("local-" + kind + "-select-all").get("disabled")
            is not None
        )
    assert root.get_element_by_id("local-students").xpath(
        ".//tbody[@id='local-student-list']"
    )
    assert root.get_element_by_id("local-students").xpath(
        ".//tbody[@id='local-grades']"
    )
    assert document.xpath(
        "//script[starts-with(@src,'/static/mentorix_console_v8.js?v=')]"
    )
    js = (ROOT / "static" / "mentorix_console_v8.js").read_text(encoding="utf-8")
    assert "ArrowRight" in js and "ArrowLeft" in js and "aria-selected" in js
    for endpoint in (
        "/api/local-quizzes",
        "/import-quiz/",
        "/hide",
        "/restore",
        "/publish-ai/",
    ):
        assert endpoint in js
    css = (ROOT / "static" / "brand-theme.css").read_text(encoding="utf-8")
    assert "#local-studio .local-panel[hidden] { display: none !important; }" in css


@pytest.mark.parametrize(
    "mode,expected",
    [
        (None, ["videos", "publish", "students"]),
        ("video", ["videos", "publish", "students"]),
        ("quiz", ["quiz-library", "quizzes", "students"]),
    ],
)
def test_console_tabs_follow_resource_kind_with_video_default(mode, expected):
    document = render_console([], None, mode=mode)
    root = document.get_element_by_id("local-studio")
    assert root.get("data-mode") == (mode or "video")
    tabs = root.xpath("./nav[@role='tablist']/button[not(@hidden)]")
    assert [tab.get("data-panel") for tab in tabs] == expected
    active = root.xpath("./nav/button[@aria-selected='true']")
    assert active == [tabs[0]]
    assert active[0].get("tabindex") == "0"
    panels = root.xpath("./section[@role='tabpanel' and not(@hidden)]")
    assert [panel.get("id") for panel in panels] == ["local-" + expected[0]]
    actions = root.xpath("./header//*[@data-console-open and not(@hidden)]")
    assert [action.get("data-console-open") for action in actions] == [expected[1]]


def test_console_without_courses_keeps_onboarding_message():
    document = render_console([], None)
    root = document.get_element_by_id("local-studio")
    assert root.get("data-course") == ""
    selected_course = root.get_element_by_id("local-selected-course")
    assert selected_course.get("data-selected") == "false"
    assert "현재 적용된 Canvas 강좌가 없습니다" in selected_course.text_content()
    assert "등록된 Canvas 강좌가 없습니다" in root.text_content()
    assert root.get_element_by_id("select-course").get("disabled") is None
    assert root.get_element_by_id("local-course-apply").get("disabled") is not None
    assert root.get_element_by_id("local-course-hide").get("disabled") is not None


def test_console_hidden_course_restore_is_available():
    document = render_console(
        [], None, [{"id": 8, "title": "Hidden", "context_id": "x"}]
    )
    assert document.xpath(
        "//*[@data-course-id='8' and contains(@class,'local-course-restore')]"
    )


def test_course_dropdown_uses_ids_for_duplicate_titles():
    document = render_console(
        [
            {"id": 7, "title": "Same course", "context_id": "context-7"},
            {"id": 8, "title": "Same course", "context_id": "context-8"},
        ],
        8,
    )
    selector = document.get_element_by_id("select-course")
    options = document.get_element_by_id("local-course-options")
    assert options.xpath("./li/@data-course-option") == ["7", "8"]
    assert options.xpath("./li[@aria-selected='true']/@data-course-option") == ["8"]
    assert selector.get("value") == ""
    assert (
        "context-7" in options.text_content() and "context-8" in options.text_content()
    )
    assert (
        "Same course · Canvas ID: context-8"
        in document.get_element_by_id("local-selected-course").text_content()
    )
    assert selector.get("disabled") is None


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
def test_student_dashboard_has_translated_summary_and_accessible_tables(language):
    document = render_console(
        [{"id": 7, "title": "Canvas Course", "context_id": "context-7"}],
        7,
        language=language,
    )
    panel = document.get_element_by_id("local-students")
    translations = json.loads(panel.get("data-i18n"))
    assert all(
        value and not value.startswith("studio.") for value in translations.values()
    )
    assert "studio.learning." not in panel.text_content()
    assert (
        len(
            panel.xpath(
                ".//*[contains(concat(' ', @class, ' '), ' studio-learning-stat ')]"
            )
        )
        == 4
    )
    tables = panel.xpath(".//table")
    assert len(tables) == 2
    for table in tables:
        assert table.get("aria-labelledby")
        assert document.get_element_by_id(table.get("aria-labelledby")).tag == "h3"
        assert len(table.xpath(".//thead/tr/th[@scope='col']")) == 4
        assert table.xpath(".//tbody/tr/td[@colspan='4']")
    if language == "ko":
        assert [header.text_content() for header in tables[0].xpath(".//th")] == [
            "학생 ID",
            "시청한 영상",
            "완료 영상",
            "시청 시간",
        ]
        assert [header.text_content() for header in tables[1].xpath(".//th")] == [
            "퀴즈명",
            "학생",
            "점수",
            "상태",
        ]
        assert "100점 만점" in panel.text_content()
