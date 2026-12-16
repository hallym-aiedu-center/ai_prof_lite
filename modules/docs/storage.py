"""Existing checkpoint serialization and stage filenames."""

import json
import re
from pathlib import Path
from typing import Any


def save_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value.strip() + "\n", encoding="utf-8")


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def safe_slug(text: str) -> str:
    slug = re.sub(r"[^\w가-힣-]+", "-", text, flags=re.UNICODE).strip("-")
    return slug[:42] or "textbook"
