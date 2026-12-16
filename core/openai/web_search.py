"""Extract real hosted web-search sources; never trust model-authored URLs."""

from urllib.parse import urlsplit

from core.openai.usage_ledger import _field


def response_web_sources(response) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(source):
        url = str(_field(source, "url", "") or "").strip()
        if any(ord(char) < 32 for char in url):
            return
        try:
            parsed = urlsplit(url)
        except ValueError:
            return
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return
        if url in seen:
            return
        seen.add(url)
        title = str(_field(source, "title", "") or parsed.hostname)
        sources.append({"url": url, "title": " ".join(title.split())[:240]})

    output = _field(response, "output", []) or []
    # Prefer cited sources, followed by the full list returned by the search tool.
    for item in output:
        for content in _field(item, "content", []) or []:
            for annotation in _field(content, "annotations", []) or []:
                if _field(annotation, "type", "") == "url_citation":
                    add(annotation)
    for item in output:
        if _field(item, "type", "") == "web_search_call":
            for source in _field(_field(item, "action", {}), "sources", []) or []:
                add(source)
    return sources[:30]
