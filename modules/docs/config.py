"""Textbook generation settings shared by CLI and web jobs."""

from dataclasses import dataclass
from pathlib import Path


@dataclass
class TaskConfig:
    topic: str
    language: str = "ko"
    audience: str = "Python 기초를 아는 개발자 및 대학원생"
    chapters: int = 1
    words: int = 1600
    edition: str = "both"  # short, long, both
    model: str = "gpt-6.1-sol"
    max_search_calls: int = 8
    research_depth: str = (
        "deep"  # quick: one search, deep: repeated stage/section searches
    )
    review: bool = True
    research_only: bool = False
    source_urls: tuple[str, ...] = ()
    source_files: tuple[str, ...] = ()
    output_dir: Path = Path("outputs")
