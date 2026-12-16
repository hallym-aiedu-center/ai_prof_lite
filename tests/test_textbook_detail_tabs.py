"""Textbook detail tabs retain results, settings, logs, and progress views."""

from pathlib import Path
import shutil
import subprocess

from lxml import html
import pytest
from starlette.requests import Request

from core.templates import templates


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("language", ["ko", "en", "ja", "zh"])
@pytest.mark.parametrize("status", ["queued", "running", "completed", "failed"])
def test_textbook_detail_panels_and_content(language, status):
    job_id = "b" * 32
    request = Request({"type": "http", "method": "GET", "path": f"/textbooks/{job_id}",
                       "query_string": b"", "headers": [], "session": {"user_id": 1}})
    job = dict(id=job_id, topic="Textbook", status=status, audience="Students", language="en",
               chapters=2, edition="long", output_format="docx", layout="report", images="none",
               research_depth="quick", references=[], progress={}, exit_code=None,
               created_at="2026-10-14T00:00:00Z", updated_at="2026-10-14T01:00:00Z",
               completed_at=None, files=["textbook_long.docx"] if status == "completed" else [])
    document = html.fromstring(templates.env.get_template("docs/detail.html").render(
        request=request, user={"name": "Teacher", "language": language}, active_page="textbooks",
        job=job, csrf_token="csrf-test", log_tail="Log entry <script>alert(1)</script>",
    ))
    root = document.get_element_by_id("tb-job-region")
    tabs = root.xpath("./nav[@role='tablist']/button")
    assert [tab.get("data-job-tab") for tab in tabs] == ["files", "settings", "log"]
    selected = "log" if status == "failed" else "files"
    for tab in tabs:
        active = tab.get("data-job-tab") == selected
        panel = root.get_element_by_id(tab.get("aria-controls"))
        assert panel.get("role") == "tabpanel"
        assert panel.get("aria-labelledby") == tab.get("id")
        assert tab.get("aria-selected") == str(active).lower()
        assert tab.get("tabindex") == ("0" if active else "-1")
        assert (panel.get("hidden") is None) == active
    assert not root.xpath(".//details")
    assert "textbooks." not in root.text_content()
    assert "Students" in root.get_element_by_id("tb-job-settings").text_content()
    log = root.get_element_by_id("tb-job-log")
    assert "Log entry <script>" in log.text_content() and not log.xpath(".//script")
    assert bool(root.xpath(".//*[@id='tb-progress-title']")) == (status in ("queued", "running"))
    links = root.get_element_by_id("tb-files").xpath(".//a[@data-download]/@href")
    assert links == ([f"/textbooks/{job_id}/download/textbook_long.docx"] if status == "completed" else [])


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_textbook_tabs_keep_selection_and_focus_during_polling():
    subprocess.run(["node", "tests/textbook_detail_tabs.cjs"], cwd=ROOT, check=True)
