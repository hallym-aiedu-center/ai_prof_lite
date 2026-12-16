"""Recover this user's historical textbook provider receipts into the usage ledger."""

from __future__ import annotations

import re

from core.config import data_dir
from core.openai.usage_textbooks import TextbookUsage, _read


async def reconcile_textbook_usage(user_id: int) -> int:
    """Recover old completed provider receipts and unsettled crash checkpoints.

    Read only this user's job directory. usage.json estimates are intentionally
    excluded: historical image calls without receipts cannot be reconstructed.
    """
    directory = data_dir() / "textbook_jobs" / str(user_id)
    if not directory.is_dir():
        return 0
    count = 0
    for folder in directory.iterdir():
        if (
            not re.fullmatch(r"[0-9a-f]{32}", folder.name)
            or not (folder / "job.json").is_file()
        ):
            continue
        job = _read(folder / "job.json")
        output = folder / "output"
        account = TextbookUsage(user_id, folder.name, output, str(job.get("topic", "")))
        checkpoints = output / "api_tasks"
        if not checkpoints.is_dir():
            continue
        for path in checkpoints.glob("*.completed.json"):
            saved = _read(path)
            raw = saved.get("response", {})
            if not isinstance(raw, dict):
                continue
            model = raw.get("model") or _read(output / "config.json").get("model")
            if not raw.get("usage") or not model:
                continue
            key = path.name.removesuffix(".completed.json")
            receipt = {"response": {**raw, "model": model}, "stage": key, "key": key}
            try:
                await account.import_receipt(receipt, job.get("created_at"))
                count += 1
            except (RuntimeError, ValueError):
                continue  # Unknown historical pricing must not break the usage page.
        for path in checkpoints.glob("*.provider.json"):
            receipt = _read(path)
            if (
                not isinstance(receipt.get("response"), dict)
                or not receipt.get("key")
                or not receipt.get("stage")
            ):
                continue
            try:
                await account.import_receipt(receipt, job.get("created_at"))
                count += 1
            except (RuntimeError, ValueError):
                continue
    return count
