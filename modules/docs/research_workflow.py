"""Auditable reference registry for the iterative, web-backed textbook workflow.

A source occurring in a Responses web-search citation is *discovered*, not
independently verified as supporting every claim attributed to it. The model
must still open and compare the relevant primary texts when possible.
"""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

_TRACKING_KEYS = {"fbclid", "gclid", "ref", "ref_src", "source"}


def canonical_url(url: str) -> str:
    """Deduplicate incidental URL noise without changing path or fragments."""
    value = (url or "").strip()
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    if parts.scheme not in ("https", "http") or not parts.netloc:
        return ""
    query = urlencode(
        [
            (key, val)
            for key, val in parse_qsl(parts.query, keep_blank_values=True)
            if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_KEYS
        ]
    )
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path, query, parts.fragment)
    )


def merge_sources(*collections: list[dict[str, str]]) -> list[dict[str, str]]:
    """Preserve original cited URLs (necessary for per-link allowlists)."""
    merged: list[dict[str, str]] = []
    used: set[str] = set()
    for collection in collections:
        for source in collection:
            url = str(source.get("url", ""))
            key = canonical_url(url)
            if not key or key in used:
                continue
            used.add(key)
            merged.append({"title": str(source.get("title") or url), "url": url})
    return merged


def source_catalog_md(sources: list[dict[str, str]], language: str = "ko") -> str:
    title = "검색으로 발견한 참고 문헌" if language == "ko" else "Discovered references"
    preface = (
        "아래 목록은 실제 웹 검색 응답에 등장한 자료입니다. "
        "검색 결과에 등장했다는 사실만으로 원문 내용의 정확성이나 주장과의 일치를 보증하지 않습니다."
        if language == "ko"
        else "The sources were discovered in web-search responses. Discovery does not prove claim-level fidelity."
    )
    return (
        f"# {title}\n\n{preface}\n\n"
        + "\n".join(
            f"{i}. [{s['title']}]({s['url']})" for i, s in enumerate(sources, 1)
        )
        + "\n"
    )
