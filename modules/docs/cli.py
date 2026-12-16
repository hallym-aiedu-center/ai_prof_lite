"""CLI argument parsing, credentials, preflight checks and exit-code policy."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from modules.docs.config import TaskConfig
from modules.docs.engine import BookBuilder, correct_existing_book
from modules.docs.language_control import (
    DEFAULT_AUDIENCES,
    resolve_language,
    find_mixed_language,
)
from modules.docs.publishing import publish_word
from modules.docs.storage import save_json, safe_slug


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="OpenAI API 기반 조사·집필·검수형 교재 생성기"
    )
    parser.add_argument(
        "--topic", default="RAG 기반 AI 에이전트 구현 실습", help="교재 주제"
    )
    parser.add_argument(
        "--audience",
        default=None,
        help="독자 수준(선택한 교재 언어로 입력, 기본값은 언어별 자동 적용)",
    )
    parser.add_argument(
        "--language",
        default=None,
        help="교재 언어: ko(기본)/en/zh/ja/es/fr/de 또는 한국어/영어/중국어 등",
    )
    parser.add_argument("--chapters", type=int, default=1, help="장 수 (1~8)")
    parser.add_argument(
        "--words", type=int, default=1600, help="상세판 장당 목표 단어/어절 (400~4000)"
    )
    parser.add_argument(
        "--edition",
        choices=("short", "long", "both"),
        default="both",
        help="short=요약판, long=상세판, both=두 가지 모두 (기본값)",
    )
    parser.add_argument(
        "--output-format",
        choices=("docx", "pptx", "both"),
        default="docx",
        help="docx=Word, pptx=Image 2.0 슬라이드 PowerPoint, both=두 형식 모두 (PPTX는 이미지 API 사용)",
    )
    parser.add_argument(
        "--pptx-slide-count",
        type=int,
        default=None,
        help="표지를 포함한 PPTX 전체 슬라이드 수 (2~100). 상세+복습은 상세판에만 적용; 생략하면 자동 구성",
    )
    parser.add_argument(
        "--model", default=None, help="기본값: .env의 OPENAI_MODEL 또는 gpt-6.1-sol"
    )
    parser.add_argument(
        "--max-search-calls",
        type=int,
        default=8,
        help="웹 조사 각 단계별 최대 검색 도구 호출 횟수",
    )
    parser.add_argument(
        "--research-depth",
        choices=("quick", "deep"),
        default="deep",
        help="quick=주제 조사 1회, deep=교차 검색+장별 원전 조사+웹 기반 검수 (기본값)",
    )
    parser.add_argument(
        "--skip-review", action="store_true", help="검수·교정 API 호출 생략 (비용 절약)"
    )
    parser.add_argument(
        "--research-only",
        action="store_true",
        help="집필 없이 조사 보고서와 출처만 저장",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="API를 호출하지 않고 설정만 확인"
    )
    parser.add_argument(
        "--source-url",
        action="append",
        default=[],
        help="반드시 참조할 논문·원서·표준 원전 URL (여러 번 지정 가능)",
    )
    parser.add_argument(
        "--source-file",
        action="append",
        type=Path,
        default=[],
        help="제공한 원문 PDF/DOCX/PPTX/TXT/MD 파일 경로 (여러 번 지정 가능)",
    )
    parser.add_argument(
        "--images",
        choices=("none", "diagrams", "ai", "both"),
        default="diagrams",
        help="Word 그림: none / diagrams(무료 도식) / ai(유료 API 삽화) / both",
    )
    parser.add_argument(
        "--image-model",
        default="gpt-image-2.5-flare",
        help="이미지 API 모델 (AI 이미지 모드에서만 사용)",
    )
    parser.add_argument("--author", default=None, help="저자/발행자")
    parser.add_argument(
        "--layout",
        choices=("report", "spread", "classic", "coursepack"),
        default="spread",
        help="report=A4 단일단 보고서, spread=2쪽 펼침(기본), classic=흑백 단일단, coursepack=기존 강의자료형",
    )
    parser.add_argument(
        "--word-only",
        type=Path,
        default=None,
        help="기존 outputs 폴더의 원고로 출력 (PPTX·AI 이미지·언어 교정은 API 사용)",
    )
    parser.add_argument(
        "--fix-language",
        action="store_true",
        help="--word-only와 함께 사용: 혼합된 외국어만 교정(추가 텍스트 API 비용 가능)",
    )
    parser.add_argument(
        "--ask-key",
        action="store_true",
        help="실행할 때 API 키를 직접 입력 (.env 키가 있어도 직접 입력)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="저장/재개에 사용할 출력 폴더 (기존 폴더이면 응답 ID/완료 결과 재사용)",
    )
    return parser.parse_args()


def main(args: argparse.Namespace | None = None) -> int:
    if args is None:
        args = parse_args()
    if args.output_format in ("pptx", "both"):
        from modules.docs.pptx_options import validate_slide_count

        try:
            validate_slide_count(args.pptx_slide_count)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    # --word-only converts existing book.md without repeating the paid research/writing calls.
    if args.word_only is not None:
        try:
            out = args.word_only
            if not out.is_dir():
                raise NotADirectoryError(f"출력 폴더를 찾을 수 없습니다: {out}")
            saved_cfg = (
                json.loads((out / "config.json").read_text(encoding="utf-8"))
                if (out / "config.json").exists()
                else {}
            )
            topic = saved_cfg.get("topic", args.topic)
            saved_language = resolve_language(saved_cfg.get("language", "ko"))
            target_language = resolve_language(args.language or saved_language)
            audience = args.audience or saved_cfg.get(
                "audience", DEFAULT_AUDIENCES[target_language]
            )
            if (
                target_language != saved_language
                and audience == DEFAULT_AUDIENCES[saved_language]
            ):
                audience = DEFAULT_AUDIENCES[target_language]
            translating = target_language != saved_language
            if translating and not args.fix_language:
                raise ValueError(
                    "기존 교재의 언어를 변경하려면 --fix-language 옵션도 지정하세요."
                )
            if args.fix_language and not (out / "book.md").exists():
                raise FileNotFoundError("언어 교정에 필요한 book.md가 없습니다.")
            client = None
            if (
                args.output_format in ("pptx", "both")
                or args.images in ("ai", "both")
                or (
                    args.fix_language
                    and (
                        translating
                        or find_mixed_language(
                            (out / "book.md").read_text(encoding="utf-8"),
                            target_language,
                        )
                    )
                )
            ):
                from dotenv import load_dotenv

                load_dotenv()
                from openai import OpenAI

                key = None if args.ask_key else os.getenv("OPENAI_API_KEY")
                if not key:
                    key = getpass.getpass(
                        "OpenAI API 키 입력 (표시되지 않음): "
                    ).strip()
                if not key:
                    raise ValueError(
                        "PPTX·언어 교정·AI 이미지 생성에는 API 키가 필요합니다."
                    )
                client = OpenAI(api_key=key, timeout=600, max_retries=0)
            if args.fix_language:
                task = TaskConfig(
                    topic=topic,
                    language=target_language,
                    output_dir=out,
                    model=saved_cfg.get("model", "gpt-6.1-sol"),
                )
                task_builder = BookBuilder(client, task)
                adjusted = correct_existing_book(out, task_builder, force=translating)
                if adjusted:
                    # The saved short edition may now be in the old language.
                    prior_short = out / "book_short.md"
                    if prior_short.exists():
                        import shutil

                        shutil.copy2(
                            prior_short, out / "book_short.before_language_fix.md"
                        )
                        prior_short.unlink()
                    print("[완료] 기존 book.md 언어 교정/번역 (이전 원본 백업 완료)")
                    if task_builder.calls:
                        save_json(
                            out / "language_fix_usage.json",
                            {
                                "model": task.model,
                                "calls": task_builder.calls,
                                "note": "언어 교정에 사용한 별도의 API 토큰 수. 금액은 API 대시보드에서 확인하세요.",
                            },
                        )
                    if translating and (out / "config.json").exists():
                        saved_cfg["language"] = target_language
                        saved_cfg["audience"] = audience
                        save_json(out / "config.json", saved_cfg)
                else:
                    print(
                        "[확인] 보이는 문자 체계 혼입 없음 (언어 검출은 완전하지 않음)"
                    )
            publish_word(
                out,
                topic=topic,
                audience=audience,
                author=args.author,
                image_mode=args.images,
                image_model=args.image_model,
                client=client,
                language=target_language,
                edition=args.edition,
                layout=args.layout,
                output_format=args.output_format,
                pptx_slide_count=args.pptx_slide_count,
            )
            return 0
        except Exception as exc:
            print(f"Word 생성 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
    # A dry-run can work without installing API dependencies.
    if not args.dry_run:
        try:
            from dotenv import load_dotenv
        except ImportError:
            print(
                "오류: 먼저 pip install -r requirements.txt를 실행하세요.",
                file=sys.stderr,
            )
            return 2
        load_dotenv()
    if not (
        1 <= args.chapters <= 8
        and 400 <= args.words <= 4000
        and 1 <= args.max_search_calls <= 30
    ):
        print(
            "오류: chapters 1~8, words 400~4000, max-search-calls 1~30 범위로 지정하세요.",
            file=sys.stderr,
        )
        return 2
    path = (
        args.output
        or Path("outputs")
        / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_slug(args.topic)}"
    )
    cfg = TaskConfig(
        topic=args.topic,
        language=resolve_language(args.language),
        audience=args.audience or DEFAULT_AUDIENCES[resolve_language(args.language)],
        chapters=args.chapters,
        words=args.words,
        edition=args.edition,
        model=args.model or os.getenv("OPENAI_MODEL", "gpt-6.1-sol"),
        max_search_calls=args.max_search_calls,
        research_depth=args.research_depth,
        review=not args.skip_review,
        research_only=args.research_only,
        output_dir=path,
        source_urls=tuple(args.source_url),
        source_files=tuple(str(p.expanduser().resolve()) for p in args.source_file),
    )
    if args.dry_run:
        print("DRY RUN: API 호출 없음")
        print(
            json.dumps(
                {
                    "topic": cfg.topic,
                    "language": cfg.language,
                    "audience": cfg.audience,
                    "chapters": cfg.chapters,
                    "words": cfg.words,
                    "edition": cfg.edition,
                    "model": cfg.model,
                    "max_search_calls": cfg.max_search_calls,
                    "research_depth": cfg.research_depth,
                    "review": cfg.review,
                    "research_only": cfg.research_only,
                    "source_urls": list(cfg.source_urls),
                    "source_files": list(cfg.source_files),
                    "output": str(cfg.output_dir),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    # Preflight Word math BEFORE any potentially billable research or writing.
    # The user's previous run did costly work only to fail on missing Pandoc.
    if not cfg.research_only and args.output_format in ("docx", "both"):
        try:
            from modules.docs.pandoc_runtime import find_pandoc

            executable = find_pandoc()
            status = subprocess.run(
                [executable, "--version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=15,
            )
            if status.returncode != 0:
                raise RuntimeError((status.stderr or "알 수 없는 오류")[:250])
        except Exception as exc:
            print(
                f"수식 엔진 사전 점검 실패 (API 호출 전 중단): {exc}", file=sys.stderr
            )
            return 2
    api_key = None if args.ask_key else os.getenv("OPENAI_API_KEY")
    if not api_key:
        if not sys.stdin.isatty():
            print(
                "오류: 입력 가능한 터미널이 아닙니다. OPENAI_API_KEY 또는 .env를 설정하세요.",
                file=sys.stderr,
            )
            return 2
        try:
            api_key = getpass.getpass(
                "OpenAI API 키를 붙여넣고 Enter (화면에는 표시되지 않음): "
            ).strip()
        except (KeyboardInterrupt, EOFError):
            print("\nAPI 키 입력이 취소되었습니다.", file=sys.stderr)
            return 130
        if not api_key:
            print("오류: API 키가 비어 있습니다.", file=sys.stderr)
            return 2
    try:
        from openai import OpenAI

        # 600s per HTTP request; disable automatic POST retries to avoid
        # accidentally creating multiple paid jobs after a network timeout.
        client = OpenAI(api_key=api_key, timeout=600, max_retries=0)
        accounting = None
        if os.getenv("TEXTBOOK_WEB_USAGE") == "1":
            from core.openai.usage_textbooks import TextbookUsage

            accounting = TextbookUsage.from_environment(cfg.output_dir, cfg.topic)
        out = BookBuilder(client, cfg, accounting=accounting).run()
        if not cfg.research_only:
            publish_word(
                out,
                topic=cfg.topic,
                audience=cfg.audience,
                author=args.author,
                image_mode=args.images,
                image_model=args.image_model,
                client=client,
                language=cfg.language,
                edition=cfg.edition,
                layout=args.layout,
                output_format=args.output_format,
                pptx_slide_count=args.pptx_slide_count,
                accounting=accounting,
            )
        print(f"\n교재 생성 완료: {out.resolve()}")
        print(
            "교재: textbook_long / textbook_short (선택한 판형과 출력 형식) / 출처: sources.md"
        )
        return 0
    except KeyboardInterrupt:
        print(
            "\n사용자 중단. 이미 저장된 작업 파일은 그대로 유지됩니다.", file=sys.stderr
        )
        return 130
    except Exception as e:
        print(f"\n실행 실패: {type(e).__name__}: {e}", file=sys.stderr)
        print(
            f"기존 결과가 있다면 {path}에서 확인하세요. 이미 실행된 API 호출에는 비용이 발생할 수 있습니다.",
            file=sys.stderr,
        )
        return 1
