"""A running server must pick up translation file changes without stale keys."""

import os
from pathlib import Path

import pytest

from core.lang import loader


@pytest.fixture
def messages(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "XML_DIR", tmp_path)
    loader.clear_language_cache()
    yield tmp_path
    loader.clear_language_cache()


def write(path: Path, text: str):
    previous = path.stat().st_mtime_ns if path.exists() else 0
    path.write_text(text, encoding="utf-8")
    stamp = max(path.stat().st_mtime_ns, previous + 1)
    os.utime(path, ns=(stamp, stamp))


def test_new_key_and_changed_text_are_visible_with_warm_cache(messages):
    path = messages / "ko.xml"
    write(path, '<language><string name="studio.quizzes">퀴즈 관리</string></language>')
    assert loader.translate("studio.quizzes", "ko") == "퀴즈 관리"
    assert loader.translate("studio.select_all", "ko") == "studio.select_all"
    write(
        path,
        '<language><string name="studio.quizzes">퀴즈 등록</string>'
        '<string name="studio.select_all">전체 선택</string></language>',
    )
    assert loader.translate("studio.quizzes", "ko") == "퀴즈 등록"
    assert loader.translate("studio.select_all", "ko") == "전체 선택"


def test_default_language_fallback_also_reloads(messages):
    write(messages / "en.xml", "<language></language>")
    write(messages / "ko.xml", "<language></language>")
    assert loader.translate("studio.delete_selected", "en") == "studio.delete_selected"
    write(
        messages / "ko.xml",
        '<language><string name="studio.delete_selected">선택 삭제</string></language>',
    )
    assert loader.translate("studio.delete_selected", "en") == "선택 삭제"


def test_unchanged_file_is_parsed_once_and_clear_still_works(messages, monkeypatch):
    path = messages / "ko.xml"
    write(path, '<language><string name="count">{count}개 선택</string></language>')
    parse = loader.ET.parse
    calls = []

    def read(path):
        calls.append(path)
        return parse(path)

    monkeypatch.setattr(loader.ET, "parse", read)
    for count in range(3):
        assert loader.translate("count", "ko", count=count) == f"{count}개 선택"
    assert len(calls) == 1
    loader.clear_language_cache()
    loader.translate("count", "ko", count=4)
    assert len(calls) == 2
