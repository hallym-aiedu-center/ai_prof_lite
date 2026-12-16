"""Regression coverage for package imports, entry points and accounting boundaries."""

import asyncio
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from core.openai.usage import list_usage_events, usage_summary
from core.openai.usage_textbooks import TextbookUsage
from modules.docs import cli, config, engine, main, publishing, storage, web_worker
from test_textbook_usage import Response, account

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = PROJECT_ROOT / "modules" / "docs"


def _run(args, *, cwd=PROJECT_ROOT):
    return subprocess.run(
        [sys.executable, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_main_preserves_public_api_with_shared_implementations(monkeypatch):
    assert main.TaskConfig is config.TaskConfig
    for name in (
        "BookBuilder",
        "CachedResponse",
        "LanguageAdjustedResponse",
        "model_data",
        "extract_sources",
        "get_usage",
        "get_web_search_count",
        "correct_existing_book",
        "MODEL_PRICES_USD_PER_M",
        "SEARCH_PRICE_PER_CALL",
        "OUTLINE_FORMAT",
        "SYSTEM_RULES",
    ):
        assert getattr(main, name) is getattr(engine, name)
    for name in ("publish_word", "recover_book_from_saved_chapters"):
        assert getattr(main, name) is getattr(publishing, name)
    for name in ("save_text", "save_json", "safe_slug"):
        assert getattr(main, name) is getattr(storage, name)
    assert main.time is engine.time
    monkeypatch.syspath_prepend(str(DOCS_DIR))
    import main as legacy

    for name in main.__all__:
        if name != "main":
            assert getattr(legacy, name) is getattr(main, name)


@pytest.mark.parametrize(
    "modules",
    [
        ["pptx_export", "word_export", "publishing", "engine", "original_sources"],
        ["original_sources", "engine", "publishing", "word_export", "pptx_export"],
    ],
)
def test_domain_modules_import_without_cli_or_path_mutation(modules):
    result = _run(
        [
            "-c",
            f"""
import importlib
import sys
before = list(sys.path)
for name in {modules!r}:
    importlib.import_module('modules.docs.' + name)
assert sys.path == before
assert 'main' not in sys.modules and 'modules.docs.main' not in sys.modules
assert 'modules.docs.cli' not in sys.modules
for name in ('word_export', 'pptx_export', 'language_control', 'original_sources', 'bibliography'):
    assert name not in sys.modules
""",
        ]
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "invocation,cwd",
    [
        ([str(DOCS_DIR / "main.py")], PROJECT_ROOT),
        (["main.py"], DOCS_DIR),
        ([str(DOCS_DIR / "main.py")], Path("/tmp")),
        (["-m", "modules.docs.main"], PROJECT_ROOT),
    ],
)
def test_cli_invocations_keep_dry_run_contract(tmp_path, invocation, cwd):
    output = tmp_path / "unused-output"
    result = _run(
        [
            *invocation,
            "--dry-run",
            "--topic",
            "Compatibility textbook",
            "--language",
            "en",
            "--audience",
            "Students",
            "--model",
            "test-model",
            "--chapters",
            "2",
            "--words",
            "700",
            "--edition",
            "long",
            "--source-url",
            "https://example.test/source",
            "--output",
            str(output),
        ],
        cwd=cwd,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("DRY RUN: API 호출 없음\n")
    payload = json.loads(result.stdout.split("\n", 1)[1])
    assert payload == {
        "topic": "Compatibility textbook",
        "language": "en",
        "audience": "Students",
        "chapters": 2,
        "words": 700,
        "edition": "long",
        "model": "test-model",
        "max_search_calls": 8,
        "research_depth": "deep",
        "review": True,
        "research_only": False,
        "source_urls": ["https://example.test/source"],
        "source_files": [],
        "output": str(output),
    }
    assert not output.exists()


def test_dry_run_remains_available_without_sdk_or_usage_database(tmp_path):
    result = _run(
        [
            "-c",
            f"""
import importlib.abc
import runpy
import sys
class BlockAPI(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in ('openai', 'dotenv', 'core.database.client', 'core.openai.usage_textbooks'):
            raise ImportError('API dependencies deliberately unavailable')
sys.meta_path.insert(0, BlockAPI())
sys.argv = ['main.py', '--dry-run', '--output', {str(tmp_path / "output")!r}]
runpy.run_module('modules.docs.main', run_name='__main__')
""",
        ]
    )
    assert result.returncode == 0, result.stderr
    assert "DRY RUN: API 호출 없음" in result.stdout
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("web_accounting", [False, True])
def test_cli_injects_web_accounting_only_for_web_jobs(
    tmp_path, monkeypatch, web_accounting
):
    output = tmp_path / "output"
    usage = object()
    clients, built, accounts = [], [], []

    def client(**kwargs):
        clients.append(kwargs)
        return SimpleNamespace()

    def from_environment(path, topic):
        accounts.append((path, topic))
        return usage

    class Builder:
        def __init__(self, client, cfg, *, accounting):
            built.append((cfg, accounting))

        def run(self):
            return output

    monkeypatch.setattr("openai.OpenAI", client)
    monkeypatch.setattr(TextbookUsage, "from_environment", from_environment)
    monkeypatch.setattr(cli, "BookBuilder", Builder)
    monkeypatch.setenv("TEXTBOOK_WEB_USAGE", "1" if web_accounting else "0")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "main.py",
            "--topic",
            "Accounting",
            "--research-only",
            "--output",
            str(output),
        ],
    )
    assert main.main() == 0
    assert clients == [{"api_key": "test-no-network", "timeout": 600, "max_retries": 0}]
    assert built[0][0].output_dir == output
    assert built[0][1] is (usage if web_accounting else None)
    assert accounts == ([(output, "Accounting")] if web_accounting else [])


def test_word_only_retains_offline_standalone_policy(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setenv("TEXTBOOK_WEB_USAGE", "1")
    monkeypatch.setattr(
        cli, "publish_word", lambda folder, **kwargs: calls.append((folder, kwargs))
    )

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "Offline publishing must not create an API client or accounting"
        )

    monkeypatch.setattr("openai.OpenAI", forbidden)
    monkeypatch.setattr(TextbookUsage, "from_environment", forbidden)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "main.py",
            "--word-only",
            str(tmp_path),
            "--images",
            "none",
            "--edition",
            "long",
        ],
    )
    assert main.main() == 0
    assert calls[0][0] == tmp_path
    assert calls[0][1]["client"] is None and "accounting" not in calls[0][1]


@pytest.mark.parametrize("tracked", [False, True])
def test_worker_uses_package_entry_point_and_preserves_account_policy(
    tmp_path, monkeypatch, tracked
):
    folder = (
        tmp_path / ("1" if tracked else "anonymous") / ("a" * 32 if tracked else "task")
    )
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(
        json.dumps(
            {
                "topic": "Worker",
                "audience": "Students",
                "language": "en",
                "chapters": 1,
                "words": 500,
                "edition": "long",
                "layout": "report",
                "images": "none",
                "research_depth": "quick",
                "output_format": "both",
                "pptx_slide_count": 6,
            }
        )
    )
    monkeypatch.setenv("PYTHONPATH", "/tmp/existing-import-path")
    for name in (
        "TEXTBOOK_WEB_USAGE",
        "TEXTBOOK_USAGE_USER_ID",
        "TEXTBOOK_USAGE_JOB_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    calls = []
    monkeypatch.setattr(
        web_worker.subprocess,
        "run",
        lambda args, **kwargs: (
            calls.append((args, kwargs)) or SimpleNamespace(returncode=0)
        ),
    )
    assert web_worker.run(folder) == 0
    args, kwargs = calls[0]
    assert args[:4] == [sys.executable, "-u", "-m", "modules.docs.main"]
    assert kwargs["cwd"] == str(PROJECT_ROOT)
    assert kwargs["env"]["PYTHONPATH"] == "/tmp/existing-import-path"
    assert kwargs["env"]["TEXTBOOK_WEB_PROGRESS"] == "1"
    assert args[args.index("--output") + 1] == str(folder / "output")
    assert args[args.index("--pptx-slide-count") + 1] == "6"
    if tracked:
        assert kwargs["env"]["TEXTBOOK_WEB_USAGE"] == "1"
        assert kwargs["env"]["TEXTBOOK_USAGE_USER_ID"] == "1"
        assert kwargs["env"]["TEXTBOOK_USAGE_JOB_ID"] == "a" * 32
    else:
        assert "TEXTBOOK_WEB_USAGE" not in kwargs["env"]
    assert json.loads((folder / "status.json").read_text())["status"] == "completed"


def test_engine_resumes_ledger_receipt_before_local_response_id(
    database, tmp_path, monkeypatch
):
    tracking = account(tmp_path)
    calls, retrieves = [], []
    final = Response()
    final.output = []

    def retrieve(identifier):
        retrieves.append(identifier)
        return final

    client = SimpleNamespace(
        responses=SimpleNamespace(
            create=lambda **kwargs: (
                calls.append(kwargs) or Response("in_progress", usage=False)
            ),
            retrieve=retrieve,
        )
    )
    # Simulate interruption after the ledger saves an ID, before the engine does.
    tracking.create_response(
        "집필", client, {"model": final.model, "input": "Original", "background": True}
    )
    assert asyncio.run(usage_summary(1))["reserved"] > 0
    assert not list((tracking.output / "api_tasks").glob("*.response_id.txt"))
    builder = engine.BookBuilder(
        client,
        config.TaskConfig(topic="Resume", output_dir=tracking.output),
        accounting=tracking,
    )
    for _ in range(2):
        assert (
            builder.request("집필", "Original", check_language=False).output_text
            == final.output_text
        )
    assert len(calls) == len(retrieves) == 1
    assert len(asyncio.run(list_usage_events(1))) == 1
    summary = asyncio.run(usage_summary(1))
    assert summary["spent"] == pytest.approx(
        (900 * 2 + 100 * 0.10 + 500 * 10) / 1_000_000
    )
    assert summary["reserved"] == 0
    assert (tracking.output / "api_tasks" / "집필.completed.json").is_file()


def test_engine_retains_partial_response_and_cost_without_recreating_request(
    database, tmp_path
):
    tracking = account(tmp_path)
    calls = []
    final = Response("incomplete")
    client = SimpleNamespace(
        responses=SimpleNamespace(
            create=lambda **kwargs: calls.append(kwargs) or final,
            retrieve=lambda identifier: final,
        )
    )
    builder = engine.BookBuilder(
        client,
        config.TaskConfig(topic="Partial", output_dir=tracking.output),
        accounting=tracking,
    )
    for _ in range(2):
        with pytest.raises(RuntimeError, match="API 응답 미완료"):
            builder.request("집필", "Original", check_language=False)
    assert len(calls) == len(asyncio.run(list_usage_events(1))) == 1
    assert asyncio.run(usage_summary(1))["spent"] > 0
    assert (
        tracking.output / "last_partial.md"
    ).read_text().strip() == final.output_text
    assert (
        json.loads((tracking.output / "last_incomplete.json").read_text())["status"]
        == "incomplete"
    )
    assert not (tracking.output / "api_tasks" / "집필.completed.json").exists()


def test_publishing_recovery_preserves_paid_drafts_and_existing_book(tmp_path):
    draft = tmp_path / "chapter_01_draft.md"
    draft.write_text("# Chapter 1\n\nSaved draft.\n")
    finished = tmp_path / "chapter_02.md"
    finished.write_text("# Chapter 2\n\nReviewed chapter.\n")
    recovered = publishing.recover_book_from_saved_chapters(tmp_path, "Textbook")
    original = recovered.read_text()
    report = json.loads((tmp_path / "recovery_from_saved_chapters.json").read_text())
    assert "Saved draft." in original and "Reviewed chapter." in original
    assert report["files"] == [draft.name, finished.name]
    assert report["draft_files"] == [draft.name] and report["additional_api_calls"] == 0
    assert (
        publishing.recover_book_from_saved_chapters(tmp_path, "Different topic")
        == recovered
    )
    assert recovered.read_text() == original
    assert draft.read_text() == "# Chapter 1\n\nSaved draft.\n"
