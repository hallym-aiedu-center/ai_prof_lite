from __future__ import annotations

import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from core.lang.config import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES

XML_DIR = Path(__file__).resolve().parent / "xml"


@lru_cache(maxsize=24)
def _read_language(path: Path, version: tuple[int, int]) -> dict[str, str]:
    tree = ET.parse(path)
    root = tree.getroot()
    return {
        str(node.get("name")): node.text or ""
        for node in root.findall("string")
        if node.get("name")
    }


def _resource(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    stat = path.stat()
    return _read_language(path, (stat.st_mtime_ns, stat.st_size))


def load_language(language: str) -> dict[str, str]:
    code = language if language in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE
    # Keep the existing locale dictionaries intact; load the textbook UI keys
    # from a dedicated XML file with the same t() translation mechanism.
    return {
        **_resource(XML_DIR / f"{code}.xml"),
        **_resource(XML_DIR / f"textbooks_{code}.xml"),
    }


def translate(key: str, language: str, **values: object) -> str:
    messages = load_language(language)
    text = messages.get(key)
    if text is None and language != DEFAULT_LANGUAGE:
        text = load_language(DEFAULT_LANGUAGE).get(key)
    if text is None:
        text = key

    if values:
        try:
            text = text.format(**values)
        except (KeyError, ValueError, IndexError):
            return text
    return text


def clear_language_cache() -> None:
    _read_language.cache_clear()
