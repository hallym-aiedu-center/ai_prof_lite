"""A requested count controls total PPTX pages and only the selected edition."""

import json
from pathlib import Path

from pptx import Presentation
import pytest

from test_docs_web import _client, _pptx_client


@pytest.mark.parametrize(
    "edition,expected",
    [
        ("long", {"long": 6}),
        ("short", {"short": 6}),
        ("both", {"long": 6, "short": 2}),
    ],
)
def test_requested_count_applies_to_the_right_edition(
    tmp_path, monkeypatch, edition, expected
):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from main import publish_word

    manuscript = "# Textbook\n\n# Chapter 1 Concepts\n\nOriginal textbook evidence.\n"
    (tmp_path / "book.md").write_text(manuscript)
    (tmp_path / "book_short.md").write_text(manuscript)
    client = _pptx_client()
    publish_word(
        tmp_path,
        topic="Textbook",
        audience="Students",
        author=None,
        image_mode="none",
        image_model="unused",
        client=client,
        language="en",
        edition=edition,
        output_format="pptx",
        pptx_slide_count=6,
    )
    for label, count in expected.items():
        assert len(Presentation(tmp_path / f"textbook_{label}.pptx").slides) == count
        manifest = json.loads((tmp_path / f"pptx_{label}_plan.json").read_text())
        assert manifest["slide_count"] == count
        assert manifest["requested_slide_count"] == (
            6 if label == "long" or edition == "short" else None
        )
    assert len(client.image_calls) == sum(expected.values())


@pytest.mark.parametrize("count", [2, 4, 9])
def test_total_count_includes_cover_and_preserves_all_chapters(
    tmp_path, monkeypatch, count
):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from pptx_export import export_pptx

    manuscript = tmp_path / "book.md"
    manuscript.write_text(
        "# Textbook\n\n"
        + "\n\n".join(
            f"# Chapter {n} Concepts\n\nUNIQUE_EVIDENCE_{n}." for n in range(1, 5)
        )
    )
    client = _pptx_client()
    output = export_pptx(
        manuscript,
        tmp_path / "book.pptx",
        title="Textbook",
        language="en",
        client=client,
        slide_count=count,
    )
    assert len(Presentation(output).slides) == count
    assert len(client.image_calls) == count
    prompts = "\n".join(call["input"] for call in client.plan_calls)
    assert all(f"UNIQUE_EVIDENCE_{n}" in prompts for n in range(1, 5))


def test_changing_count_replans_with_the_new_total(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from pptx_export import export_pptx

    manuscript = tmp_path / "book.md"
    manuscript.write_text("# Textbook\n\n# Chapter 1 Concepts\n\nOriginal evidence.")
    client = _pptx_client()
    output = tmp_path / "book.pptx"
    for count in (4, 6, 6):
        export_pptx(
            manuscript,
            output,
            title="Textbook",
            language="en",
            client=client,
            slide_count=count,
        )
        assert len(Presentation(output).slides) == count
    assert len(client.plan_calls) == 2 and len(client.image_calls) == 10


def test_wrong_planned_count_stops_before_image_generation(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from pptx_export import export_pptx

    manuscript = tmp_path / "book.md"
    manuscript.write_text("# Textbook\n\nOriginal evidence.")
    client = _pptx_client()
    original = client.responses.create

    def wrong_count(**kwargs):
        result = original(**kwargs)
        result.output_text = json.dumps(
            {"slides": json.loads(result.output_text)["slides"][:1]}
        )
        return result

    client.responses.create = wrong_count
    with pytest.raises(ValueError, match="슬라이드 수와 다릅니다"):
        export_pptx(
            manuscript,
            tmp_path / "book.pptx",
            title="Textbook",
            language="en",
            client=client,
            slide_count=6,
        )
    assert not client.image_calls and not (tmp_path / "book.pptx").exists()


@pytest.mark.parametrize("edition", ["long", "short", "both"])
@pytest.mark.parametrize("output_format", ["pptx", "both"])
def test_api_saves_slide_count_and_worker_passes_it(
    tmp_path, monkeypatch, edition, output_format
):
    from modules.docs import web_worker
    from types import SimpleNamespace

    client, _calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    response = client.post(
        "/textbooks",
        data={
            "csrf_token": "csrf",
            "confirm_paid": "yes",
            "topic": "Slide count test",
            "edition": edition,
            "output_format": output_format,
            "pptx_slide_count": "6",
        },
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 201
    folder = tmp_path / "3" / response.json()["id"]
    assert json.loads((folder / "job.json").read_text())["pptx_slide_count"] == 6
    runs = []
    monkeypatch.setattr(
        web_worker.subprocess,
        "run",
        lambda args, **kwargs: runs.append(args) or SimpleNamespace(returncode=0),
    )
    assert web_worker.run(folder) == 0
    assert runs[0][runs[0].index("--pptx-slide-count") + 1] == "6"


@pytest.mark.parametrize("count", ["1", "101", "2.5", "invalid"])
def test_api_rejects_invalid_slide_counts_before_launch(tmp_path, monkeypatch, count):
    client, calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    response = client.post(
        "/textbooks",
        data={
            "csrf_token": "csrf",
            "confirm_paid": "yes",
            "topic": "Invalid slide count",
            "output_format": "pptx",
            "pptx_slide_count": count,
        },
    )
    assert response.status_code == 422 and not calls


def test_word_only_ignores_slide_count(tmp_path, monkeypatch):
    client, _calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    response = client.post(
        "/textbooks",
        data={
            "csrf_token": "csrf",
            "confirm_paid": "yes",
            "topic": "Word document",
            "output_format": "docx",
            "pptx_slide_count": "invalid",
        },
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 201
    job = json.loads((tmp_path / "3" / response.json()["id"] / "job.json").read_text())
    assert job["pptx_slide_count"] is None
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from main import publish_word

    output = tmp_path / "word"
    output.mkdir()
    (output / "book.md").write_text("# Textbook\n\nOriginal body.")
    publish_word(
        output,
        topic="Textbook",
        audience="Students",
        author=None,
        image_mode="none",
        image_model="unused",
        client=None,
        language="en",
        edition="long",
        output_format="docx",
        pptx_slide_count=1,
    )
    assert (output / "textbook_long.docx").is_file() and not list(output.glob("*.pptx"))
