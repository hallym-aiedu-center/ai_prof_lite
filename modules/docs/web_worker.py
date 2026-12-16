"""Detached runner for the shared textbook CLI and generation engine."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def _save_state(folder: Path, status: str, exit_code: int | None = None) -> None:
    previous = (
        json.loads((folder / "status.json").read_text())
        if (folder / "status.json").is_file()
        else {}
    )
    now = datetime.now(timezone.utc).isoformat()
    info = {**previous, "status": status, "updated_at": now, "exit_code": exit_code}
    if status == "running":
        info["started_at"] = now
    elif status in {"completed", "failed"}:
        info["completed_at"] = now
    staging = folder / "status.json.tmp"
    staging.write_text(json.dumps(info), encoding="utf-8")
    staging.replace(folder / "status.json")


def run(folder: Path) -> int:
    folder = folder.resolve()
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    docs_dir = Path(__file__).resolve().parent
    project_root = docs_dir.parents[1]
    output = folder / "output"
    output.mkdir(mode=0o700, exist_ok=True)
    stages = ["research", "outline", "writing"]
    if job["edition"] in {"short", "both"}:
        stages.append("summary")
    output_format = job.get("output_format", "docx")
    if job["images"] != "none" and output_format in {"docx", "both"}:
        stages.append("images")
    if output_format in {"pptx", "both"}:
        stages.append("pptx")
    stages.append("export")
    (output / "progress.json").write_text(
        json.dumps(
            {
                "steps": [{"key": key, "state": "pending"} for key in stages],
            }
        ),
        encoding="utf-8",
    )
    args = [
        sys.executable,
        "-u",
        "-m",
        "modules.docs.main",
        "--topic",
        job["topic"],
        "--audience",
        job["audience"],
        "--language",
        job["language"],
        "--chapters",
        str(job["chapters"]),
        "--words",
        str(job["words"]),
        "--edition",
        job["edition"],
        "--output-format",
        job.get("output_format", "docx"),
        "--layout",
        job["layout"],
        "--images",
        job["images"],
        "--research-depth",
        job["research_depth"],
        "--output",
        str(output),
    ]
    _save_state(folder, "running")
    result = 1
    try:
        if (
            output_format in {"pptx", "both"}
            and job.get("pptx_slide_count") is not None
        ):
            args.extend(["--pptx-slide-count", str(job["pptx_slide_count"])])
        for reference in job.get("references", []):
            source = (folder / "references" / reference["filename"]).resolve()
            if (
                source.parent != (folder / "references").resolve()
                or not source.is_file()
            ):
                raise ValueError("참고 문서를 찾을 수 없습니다")
            args.extend(["--source-file", str(source)])
        env = os.environ.copy()
        env["TEXTBOOK_WEB_PROGRESS"] = "1"
        owner = job.get("user_id") or (
            int(folder.parent.name) if folder.parent.name.isdigit() else None
        )
        if owner and re.fullmatch(r"[0-9a-f]{32}", folder.name):
            env["TEXTBOOK_WEB_USAGE"] = "1"
            env["TEXTBOOK_USAGE_USER_ID"] = str(owner)
            env["TEXTBOOK_USAGE_JOB_ID"] = folder.name
        with (folder / "job.log").open("ab") as log:
            result = subprocess.run(
                args,
                cwd=str(project_root),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=False,
            ).returncode
    except Exception as exc:
        with (folder / "job.log").open("a", encoding="utf-8") as log:
            log.write(f"작업 실행 실패: {type(exc).__name__}\n")
    finally:
        _save_state(folder, "completed" if result == 0 else "failed", result)
    return result


if __name__ == "__main__":
    raise SystemExit(run(Path(sys.argv[1])))
