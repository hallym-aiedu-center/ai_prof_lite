"""Validate the locale key sets, including the separate textbook packs."""

from pathlib import Path
import xml.etree.ElementTree as ET


def check_translations(directory: Path) -> None:
    for prefix in ("", "textbooks_"):
        dictionaries = {}
        for lang in ("ko", "en", "ja", "zh"):
            path = directory / f"{prefix}{lang}.xml"
            elements = ET.parse(path).getroot().findall("string")
            keys = [node.get("name") for node in elements]
            if not keys or any(not key for key in keys) or len(keys) != len(set(keys)):
                raise ValueError(f"Missing or duplicate translation keys: {path}")
            dictionaries[lang] = set(keys)
        expected = set.union(*dictionaries.values())
        for lang, actual in dictionaries.items():
            if actual != expected:
                raise ValueError(
                    f"{prefix}{lang}.xml missing keys: {sorted(expected - actual)}"
                )
        print(f"OK: {prefix or 'base'} translations ({len(expected)} keys)")


if __name__ == "__main__":
    check_translations(Path(__file__).resolve().parents[1] / "core/lang/xml")
