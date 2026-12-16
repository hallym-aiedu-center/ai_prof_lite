"""Real source documents and editable PowerPoint exports, without paid calls."""

from io import BytesIO
import json
from pathlib import Path

from docx import Document
from PIL import Image
from pptx import Presentation
from pptx.util import Inches
import pytest

from test_docs_web import _client, _pptx_client


@pytest.fixture
def source_documents():
    word = Document()
    word.add_paragraph(
        "Word reference explains retrieval grounded in original documents."
    )
    docx = BytesIO()
    word.save(docx)
    slides = Presentation()
    slide = slides.slides.add_slide(slides.slide_layouts[6])
    slide.shapes.add_textbox(
        0, 0, Inches(5), Inches(1)
    ).text = "Slide reference describes a unique teaching concept."
    table = slide.shapes.add_table(2, 2, 0, Inches(1), Inches(5), Inches(1)).table
    table.cell(0, 0).text = "Reference table"
    table.cell(1, 1).text = "Table evidence"
    pptx = BytesIO()
    slides.save(pptx)
    content = b"BT /F1 12 Tf 72 700 Td (PDF original evidence) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"\nendstream",
    ]
    pdf_bytes, offsets = b"%PDF-1.4\n", []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf_bytes))
        pdf_bytes += f"{number} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(pdf_bytes)
    pdf_bytes += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(
        f"{offset:010d} 00000 n \n".encode() for offset in offsets
    )
    pdf_bytes += (
        f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    )
    return [
        (
            "source.docx",
            docx.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        (
            "source.pptx",
            pptx.getvalue(),
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ),
        ("source.pdf", pdf_bytes, "application/pdf"),
        (
            "source.md",
            b"# Original guide\nMarkdown reference material.",
            "text/markdown",
        ),
        ("source.txt", b"Plain original reference.", "text/plain"),
    ]


def test_documents_reach_private_job_and_worker(
    tmp_path, monkeypatch, source_documents
):
    from modules.docs import web_worker
    from modules.docs.original_sources import collect_originals

    client, calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    fields = {
        "csrf_token": "csrf",
        "confirm_paid": "yes",
        "topic": "Document-based textbook",
        "output_format": "pptx",
        "request_id": "c" * 32,
    }
    response = client.post(
        "/textbooks",
        data=fields,
        files=[("reference_files", source) for source in source_documents],
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 201, response.text
    folder = tmp_path / "3" / response.json()["id"]
    job = json.loads((folder / "job.json").read_text())
    assert job["output_format"] == "pptx" and len(job["references"]) == 5
    files = [
        str(folder / "references" / entry["filename"]) for entry in job["references"]
    ]
    text, manifest = collect_originals(files)
    for expected in (
        "Word reference",
        "Slide reference",
        "Table evidence",
        "PDF original evidence",
        "Markdown reference",
        "Plain original",
    ):
        assert expected in text
    assert len(manifest) == 5 and manifest[2]["pages"] == 1
    launched = []
    monkeypatch.setattr(
        web_worker.subprocess,
        "run",
        lambda args, **kwargs: (
            launched.append(args) or type("Result", (), {"returncode": 0})()
        ),
    )
    assert web_worker.run(folder) == 0
    assert launched[0][launched[0].index("--output-format") + 1] == "pptx"
    assert [
        launched[0][i + 1]
        for i, value in enumerate(launched[0])
        if value == "--source-file"
    ] == files
    repeated = client.post(
        "/textbooks", data=fields, headers={"Accept": "application/json"}
    )
    assert repeated.json()["id"] == folder.name and len(calls) == 1
    assert (
        client.get(
            f"/textbooks/{folder.name}/download/{job['references'][0]['filename']}"
        ).status_code
        == 404
    )
    client.get("/_login/4")
    assert client.get(f"/textbooks/api/jobs/{folder.name}").status_code == 404


@pytest.mark.parametrize(
    "filename,content,mime",
    [
        ("bad.exe", b"executable", "application/octet-stream"),
        (
            "broken.docx",
            b"not a document",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        ("empty.txt", b"", "text/plain"),
        ("blank.txt", b"   ", "text/plain"),
    ],
)
def test_bad_sources_do_not_start_jobs(tmp_path, monkeypatch, filename, content, mime):
    client, calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    response = client.post(
        "/textbooks",
        data={"csrf_token": "csrf", "confirm_paid": "yes", "topic": "Reference test"},
        files={"reference_files": (filename, content, mime)},
    )
    assert response.status_code == 422
    assert not calls and not list(tmp_path.rglob("job.json"))
    assert not list((tmp_path / "data/uploads/references").glob("*/*"))


def test_reference_limits_and_csrf_precede_job_creation(tmp_path, monkeypatch):
    client, calls = _client(monkeypatch, tmp_path)
    client.get("/_login/3")
    fields = {"csrf_token": "csrf", "confirm_paid": "yes", "topic": "Reference limits"}
    monkeypatch.setenv("MAX_REFERENCE_FILE_BYTES", "8")
    response = client.post(
        "/textbooks",
        data=fields,
        files={"reference_files": ("large.txt", b"too much data", "text/plain")},
    )
    assert response.status_code == 413 and not calls
    response = client.post(
        "/textbooks",
        data={**fields, "csrf_token": "bad"},
        files={"reference_files": ("test.txt", b"text", "text/plain")},
    )
    assert response.status_code == 403 and not calls
    response = client.post(
        "/textbooks",
        data=fields,
        files=[
            ("reference_files", (f"{n}.txt", b"text", "text/plain")) for n in range(6)
        ],
    )
    assert response.status_code == 422 and not calls


@pytest.mark.parametrize("output_format", ["docx", "pptx", "both"])
def test_real_editions_obey_output_format(tmp_path, monkeypatch, output_format):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from main import publish_word

    manuscript = "# Test textbook\n\n# Chapter 1 Foundations\n\n## Concepts\n\nOriginal chapter body.\n\n- First point\n- Second point\n"
    (tmp_path / "book.md").write_text(manuscript)
    publish_word(
        tmp_path,
        topic="Test textbook",
        audience="Students",
        author=None,
        image_mode="none",
        image_model="unused",
        client=_pptx_client(),
        language="en",
        edition="both",
        layout="report",
        output_format=output_format,
    )
    for edition in ("long", "short"):
        assert (tmp_path / f"textbook_{edition}.docx").exists() == (
            output_format in {"docx", "both"}
        )
        assert (tmp_path / f"textbook_{edition}.pptx").exists() == (
            output_format in {"pptx", "both"}
        )
        if output_format in {"pptx", "both"}:
            assert len(Presentation(tmp_path / f"textbook_{edition}.pptx").slides) >= 2


def test_pptx_uses_image2_prompts_exact_resolution_and_full_slide_images(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from pptx_export import export_pptx

    manuscript = tmp_path / "book.md"
    manuscript.write_text(
        "# Textbook\n\n# Chapter 1 Theory\n\n## Explanation\n\n"
        "Original chapter evidence.\n\n$$\ny = \\frac{1}{2}\n$$\n\n"
        "| Term | Definition |\n| --- | --- |\n| Retrieval | Evidence |\n\n"
        "```python\nprint('Original code')\n```\n"
    )
    client = _pptx_client()
    output = export_pptx(
        manuscript,
        tmp_path / "textbook.pptx",
        title="Textbook",
        language="en",
        client=client,
    )
    deck = Presentation(output)
    assert len(deck.slides) == len(client.image_calls) == 2
    assert len(client.plan_calls) == 1
    assert client.plan_calls[0]["text"]["format"]["name"] == "textbook_slide_plan"
    assert "Retrieval | Evidence" in client.plan_calls[0]["input"]
    assert "Original code" in client.plan_calls[0]["input"]
    for request in client.image_calls:
        assert request["model"] == "gpt-image-2" and request["size"] == "1536x864"
        assert request["output_format"] == "png" and request["n"] == 1
        assert "including every title, body text and visual" in request["prompt"]
    for slide in deck.slides:
        assert len(slide.shapes) == 1
        shape = slide.shapes[0]
        assert shape.shape_type == 13 and shape.left == shape.top == 0
        assert shape.width == deck.slide_width and shape.height == deck.slide_height
        assert shape.image.size == (1536, 864)
        assert slide.notes_slide.notes_text_frame.text
    manifest = json.loads((tmp_path / "pptx_long_plan.json").read_text())
    assert manifest["model"] == "gpt-image-2" and manifest["size"] == "1536x864"
    assert len(manifest["slides"]) == 2 and all(
        item["prompt"] for item in manifest["slides"]
    )
    export_pptx(manuscript, output, title="Textbook", language="en", client=client)
    assert len(client.image_calls) == 2 and len(client.plan_calls) == 1


def test_source_documents_are_present_in_research_and_writing_prompts(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from main import BookBuilder, TaskConfig
    from types import SimpleNamespace

    paths = []
    for index in range(5):
        source = tmp_path / f"reference-{index}.txt"
        source.write_text(f"UNIQUE-REFERENCE-{index}\n" + "Evidence. " * 4000)
        paths.append(str(source))
    builder = BookBuilder(
        object(),
        TaskConfig(
            topic="Grounded textbook",
            output_dir=tmp_path,
            research_depth="quick",
            source_files=tuple(paths),
        ),
    )
    prompts = []

    def request(stage, prompt, **kwargs):
        prompts.append(prompt)
        return SimpleNamespace(
            output_text="Research based on originals.",
            model_dump=lambda **kwargs: {"output": []},
        )

    monkeypatch.setattr(builder, "request", request)
    research, sources = builder.research()
    builder.chapter(
        1,
        {
            "title": "Evidence",
            "objective": "Learn",
            "sections": ["Principles"],
            "exercise": "Practice",
        },
        research,
        sources,
        "",
    )
    for prompt in prompts:
        for index in range(5):
            assert f"UNIQUE-REFERENCE-{index}" in prompt


def test_pptx_image_failure_is_not_retried_or_replaced_with_local_slides(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from pptx_export import export_pptx

    manuscript = tmp_path / "book.md"
    manuscript.write_text(
        "# Textbook\n\n# Chapter 1 Concepts\n\nOriginal chapter evidence."
    )
    client = _pptx_client()
    attempts = []

    def ambiguous(**kwargs):
        attempts.append(kwargs)
        raise TimeoutError("Provider outcome is unknown")

    client.images.generate = ambiguous
    with pytest.raises(TimeoutError):
        export_pptx(
            manuscript,
            tmp_path / "book.pptx",
            title="Textbook",
            language="en",
            client=client,
        )
    with pytest.raises(RuntimeError, match="자동 재생성"):
        export_pptx(
            manuscript,
            tmp_path / "book.pptx",
            title="Textbook",
            language="en",
            client=client,
        )
    assert len(attempts) == 1 and not (tmp_path / "book.pptx").exists()


def test_pptx_rejects_wrong_image_dimensions(tmp_path, monkeypatch):
    import base64

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from pptx_export import export_pptx
    from types import SimpleNamespace

    manuscript = tmp_path / "book.md"
    manuscript.write_text("# Textbook\n\nChapter content.")
    client = _pptx_client()
    wrong = BytesIO()
    Image.new("RGB", (1536, 1024)).save(wrong, format="PNG")
    client.images.generate = lambda **kwargs: SimpleNamespace(
        data=[SimpleNamespace(b64_json=base64.b64encode(wrong.getvalue()).decode())]
    )
    with pytest.raises(RuntimeError, match="해상도"):
        export_pptx(
            manuscript,
            tmp_path / "book.pptx",
            title="Textbook",
            language="en",
            client=client,
        )
    assert not (tmp_path / "book.pptx").exists()


def test_pptx_planning_and_images_use_shared_usage_ledger(
    database, tmp_path, monkeypatch
):
    import asyncio

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "modules/docs")
    )
    from pptx_export import export_pptx
    from core.openai.usage_textbooks import TextbookUsage
    from core.openai.usage import list_usage_events

    manuscript = tmp_path / "book.md"
    manuscript.write_text(
        "# Textbook\n\n# Chapter 1 Concepts\n\nOriginal chapter evidence."
    )
    client = _pptx_client()
    accounting = TextbookUsage(1, "a" * 32, tmp_path, "Textbook")
    output = tmp_path / "book.pptx"
    export_pptx(
        manuscript,
        output,
        title="Textbook",
        language="en",
        client=client,
        accounting=accounting,
    )
    events = asyncio.run(list_usage_events(1))
    images = [event for event in events if event["kind"] == "images"]
    assert len(images) == 2 and all(event["model"] == "gpt-image-2" for event in images)
    assert all(
        event["operation"] == "textbook_image" and event["cost_usd"] > 0
        for event in images
    )
    assert any(
        event["kind"] == "responses" and event["operation"] == "textbook_generation"
        for event in events
    )
    export_pptx(
        manuscript,
        output,
        title="Textbook",
        language="en",
        client=client,
        accounting=accounting,
    )
    assert len(asyncio.run(list_usage_events(1))) == len(events)
