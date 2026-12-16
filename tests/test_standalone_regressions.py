"""Execute legacy patch regression scripts in independent Python interpreters.

Never import these scripts into pytest: they install temporary modules in
sys.modules and execute at import time, corrupting other tests.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = (
    "test_v10_multi_canvas_standalone.py",
    "test_v13_patch_standalone.py",
    "test_v13_resource_links.py",
    "test_v17_ags_standalone.py",
    "test_v17_migration_standalone.py",
    "test_v17_module_grades_standalone.py",
    "test_v18_reconcile.py",
    "test_v19_module_isolation.py",
    "test_v20_video_playlists.py",
    "test_v21_seek_playlist.py",
    "test_v22_playlist_tab_history.py",
)


@pytest.mark.parametrize("script_name", SCRIPTS)
def test_standalone_regression_in_isolated_process(script_name: str) -> None:
    script = ROOT / "tests" / script_name
    assert script.is_file(), str(script)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    completed = subprocess.run(
        [sys.executable, str(script)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, (
        f"{script_name} failed (exit={completed.returncode})\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
