#!/usr/bin/env python3
"""Textbook CLI entry point and historical public API.

Run as ``python modules/docs/main.py`` or ``python -m modules.docs.main``.
Legacy ``from main import BookBuilder, TaskConfig, publish_word`` stays valid
when the docs directory is on the import path. Implementations live in the
package so all entry points use the same engine and configuration classes.
"""

from __future__ import annotations

import sys
from pathlib import Path


def _load_modules():
    # Only the legacy file/bare-module entry point needs a repository bootstrap.
    # Package imports never change sys.path.
    if not __package__:
        project = str(Path(__file__).resolve().parents[2])
        if project not in sys.path:
            sys.path.insert(0, project)

    from modules.docs import cli, config, engine, publishing, storage

    return cli, config, engine, publishing, storage


_cli, _config, _engine, _publishing, _storage = _load_modules()

TaskConfig = _config.TaskConfig
BookBuilder = _engine.BookBuilder
CachedResponse = _engine.CachedResponse
LanguageAdjustedResponse = _engine.LanguageAdjustedResponse
MODEL_PRICES_USD_PER_M = _engine.MODEL_PRICES_USD_PER_M
SEARCH_PRICE_PER_CALL = _engine.SEARCH_PRICE_PER_CALL
OUTLINE_FORMAT = _engine.OUTLINE_FORMAT
SYSTEM_RULES = _engine.SYSTEM_RULES
model_data = _engine.model_data
extract_sources = _engine.extract_sources
get_usage = _engine.get_usage
get_web_search_count = _engine.get_web_search_count
correct_existing_book = _engine.correct_existing_book
publish_word = _publishing.publish_word
recover_book_from_saved_chapters = _publishing.recover_book_from_saved_chapters
save_text = _storage.save_text
save_json = _storage.save_json
safe_slug = _storage.safe_slug
parse_args = _cli.parse_args

# Helpers historically available from main remain importable for existing callers.
collect_originals = _engine.collect_originals
scan_manuscript = _engine.scan_manuscript
scan_citation_warnings = _engine.scan_citation_warnings
new_equations = _engine.new_equations
protect_formulas = _engine.protect_formulas
restore_formulas = _engine.restore_formulas
MathProtectionError = _engine.MathProtectionError
merge_sources = _engine.merge_sources
source_catalog_md = _engine.source_catalog_md
record_progress = _engine.record_progress
UI = _engine.UI
NAMES = _engine.NAMES
DEFAULT_AUDIENCES = _cli.DEFAULT_AUDIENCES
resolve_language = _cli.resolve_language
language_instruction = _engine.language_instruction
find_mixed_language = _engine.find_mixed_language

# Preserve legacy polling patches such as main.time.sleep.
time = _engine.time
APIConnectionError = _engine.APIConnectionError
APITimeoutError = _engine.APITimeoutError

__all__ = [
    "BookBuilder",
    "TaskConfig",
    "CachedResponse",
    "LanguageAdjustedResponse",
    "MODEL_PRICES_USD_PER_M",
    "SEARCH_PRICE_PER_CALL",
    "OUTLINE_FORMAT",
    "SYSTEM_RULES",
    "model_data",
    "extract_sources",
    "get_usage",
    "get_web_search_count",
    "correct_existing_book",
    "publish_word",
    "recover_book_from_saved_chapters",
    "save_text",
    "save_json",
    "safe_slug",
    "parse_args",
    "main",
    "collect_originals",
    "scan_manuscript",
    "scan_citation_warnings",
    "new_equations",
    "protect_formulas",
    "restore_formulas",
    "MathProtectionError",
    "merge_sources",
    "source_catalog_md",
    "record_progress",
    "UI",
    "NAMES",
    "DEFAULT_AUDIENCES",
    "resolve_language",
    "language_instruction",
    "find_mixed_language",
]


def main() -> int:
    return _cli.main(parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
