"""Portable Pandoc discovery and per-user bootstrap for editable Word math.

Most Windows users install only Python dependencies.  A system Pandoc program
is *not* required: pypandoc_binary contains the real Pandoc executable.
When absent, install its wheel in the current user's cache rather than changing
PATH or installing an OS-wide application.  The manuscript/API cache is untouched.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

PANDOC_WHEEL = "pypandoc_binary==1.17"


class PandocSetupError(RuntimeError):
    pass


def _cache_dir() -> Path:
    parent = os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    if parent:
        return Path(parent) / "textbook_generator" / "pandoc_1_17"
    return Path.home() / ".cache" / "textbook_generator" / "pandoc_1_17"


def _find_exe(folder: Path) -> Path | None:
    """Look only in known wheel layout; don't accidentally execute a random file."""
    for name in ("pandoc.exe", "pandoc"):
        for location in (
            folder / "pypandoc" / "files" / name,
            folder / "pypandoc" / name,
            folder / "bin" / name,
        ):
            if location.is_file():
                return location
    return None


def _explicit_exe() -> str | None:
    for env in ("TEXTBOOK_PANDOC", "PANDOC_PATH"):
        configured = os.environ.get(env, "").strip().strip('"')
        if configured:
            path = Path(configured)
            if path.is_dir():
                path = path / ("pandoc.exe" if os.name == "nt" else "pandoc")
            if path.is_file():
                return str(path.resolve())
            raise PandocSetupError(
                f"{env}에 지정된 Pandoc을 찾을 수 없습니다: {configured}"
            )
    return None


def find_pandoc(*, auto_install: bool = True) -> str:
    """Resolve Pandoc path, self-provision only if really missing.

    Does not invoke OpenAI, mutate user output folders or run a global installer.
    An existing system executable or a normal pypandoc_binary install is used
    without any download.
    """
    specific = _explicit_exe()
    if specific:
        return specific
    system = shutil.which("pandoc")
    if system:
        return system
    try:
        import pypandoc

        binary = pypandoc.get_pandoc_path()
        if binary and Path(binary).is_file():
            return str(Path(binary).resolve())
    except (ImportError, OSError, RuntimeError):
        pass
    cache_dir = _cache_dir()
    cached = _find_exe(cache_dir)
    if cached:
        return str(cached.resolve())
    if not auto_install:
        raise PandocSetupError("Pandoc을 찾을 수 없습니다")
    if os.environ.get("TEXTBOOK_DISABLE_AUTO_INSTALL", "").lower() in {
        "1",
        "yes",
        "true",
    }:
        raise PandocSetupError(
            "수식 엔진 자동 설치가 비활성화되어 있습니다. "
            "py -m pip install pypandoc_binary==1.17 명령을 실행하세요."
        )
    print(
        "[수식 엔진] Pandoc이 없어 사용자 전용 폴더에 자동 설치합니다. "
        "(처음 한 번, 약 40MB 다운로드 / OpenAI API 과금 없음)",
        flush=True,
    )
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-input",
                "--only-binary=:all:",
                "--no-deps",
                "--target",
                str(cache_dir),
                PANDOC_WHEEL,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PandocSetupError(
            "수식 엔진 자동 설치에 실패했습니다. 인터넷 연결을 확인하고 "
            "'py -m pip install pypandoc_binary==1.17'을 실행하세요. "
            f"상세: {exc}"
        ) from exc
    installed = _find_exe(cache_dir)
    if proc.returncode != 0 or not installed:
        tail = (proc.stdout or "")[-1200:]
        raise PandocSetupError(
            "Word 편집형 수식 엔진을 설치하지 못했습니다. "
            "인터넷 연결/저장 공간을 확인하고 "
            "'py -m pip install pypandoc_binary==1.17'을 실행하세요. "
            f"설치 로그: {tail}"
        )
    print("[수식 엔진] 설치 완료. 이후에는 다운로드 없이 재사용합니다.", flush=True)
    return str(installed.resolve())
