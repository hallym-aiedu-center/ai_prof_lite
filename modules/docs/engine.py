"""Shared textbook generation engine, including resumable API requests.

An injected accounting adapter enables web account budgets and settlement.
Standalone callers retain their separately supplied credentials and checkpoints.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.openai.usage_standalone import generate_standalone_response
from modules.docs.config import TaskConfig
from modules.docs.storage import save_text, save_json, safe_slug
from modules.docs.original_sources import collect_originals
from modules.docs.publication_checks import scan_manuscript, scan_citation_warnings
from modules.docs.math_integrity import (
    new_equations,
    protect_formulas,
    restore_formulas,
    MathProtectionError,
)
from modules.docs.research_workflow import merge_sources, source_catalog_md
from modules.docs.web_progress import record_progress
from modules.docs.language_control import (
    UI,
    NAMES,
    language_instruction,
    find_mixed_language,
)

# The fallback permits mock-only unit tests without installing the SDK.
# Real execution imports the OpenAI SDK before constructing a client.
try:
    from openai import APIConnectionError, APITimeoutError
except ImportError:
    APIConnectionError, APITimeoutError = ConnectionError, TimeoutError

MODEL_PRICES_USD_PER_M = {
    "gpt-6.1-sol": (2.0, 10.0),
    "gpt-6-astra": (10.0, 50.0),
    "gpt-6-luna": (0.1, 0.5),
    "gpt-5.6": (4.0, 20.0),
    "gpt-5.6-sol": (4.0, 20.0),
}
SEARCH_PRICE_PER_CALL = 0.01  # Pricing page: $10 / 1,000 searches, Oct 2026
OUTLINE_FORMAT = {
    "type": "json_schema",
    "name": "textbook_outline",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "chapters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "objective": {"type": "string"},
                        "sections": {"type": "array", "items": {"type": "string"}},
                        "exercise": {"type": "string"},
                    },
                    "required": ["title", "objective", "sections", "exercise"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["title", "chapters"],
        "additionalProperties": False,
    },
}
SYSTEM_RULES = """당신은 엄격한 대학 수준 교재 저자이자 기술 편집자다.
모든 결과는 사용자가 지정한 목표 언어로만 작성한다. 학습자 수준에 맞춘다.
실재하지 않는 논문, URL, 도서, 법규, 버전, API를 만들어내지 않는다.
자료가 불충분하거나 서로 충돌하면 해당 내용을 본문에 넣지 않는다. 추정 사실을 단정하지 않는다.
수학적 정의, 원문 수식, 변수 정의, 지표 정의, 가정, 정리는 1차 문헌과 충실히 일치해야 한다.
원전에서 확인할 수 없는 공식이나 결과를 창작하지 않는다. 임의의 수식 변형을 금지한다.
온라인 자료/원서의 저작권 보호 장문을 복제하지 않고, 한국어 해설은 독자적으로 작성한다.
교재 본문에 [검증 필요], [수식 확인 필요], TODO 등의 검수 문구를 절대 포함하지 않는다.
과장, 불필요한 홍보성 문구, 근거 없는 수치 사용을 피한다."""


def model_data(resp: Any) -> dict[str, Any]:
    if isinstance(resp, dict):
        return resp
    if hasattr(resp, "model_dump"):
        return resp.model_dump(exclude_none=True)
    raise TypeError("응답 데이터를 사전으로 변환할 수 없습니다.")


def extract_sources(resp: Any) -> list[dict[str, str]]:
    """Pull URL citations and tool source lists from the real Responses structure."""
    record = model_data(resp)
    found: dict[str, dict[str, str]] = {}

    def add(url: Any, title: Any = "") -> None:
        if not isinstance(url, str):
            return
        parsed = urlparse(url)
        if parsed.scheme not in {"https", "http"} or not parsed.netloc:
            return
        title = str(title or parsed.netloc).strip()
        if url not in found:
            found[url] = {"title": title, "url": url}

    for item in record.get("output", []):
        if item.get("type") == "message":
            for piece in item.get("content", []):
                for annotation in piece.get("annotations", []) or []:
                    if annotation.get("type") == "url_citation":
                        add(annotation.get("url"), annotation.get("title"))
        if item.get("type") == "web_search_call":
            action = item.get("action", {}) or {}
            for source in action.get("sources", []) or []:
                add(source.get("url"), source.get("title"))
    return list(found.values())


def get_usage(resp: Any) -> dict[str, int]:
    usage = model_data(resp).get("usage") or {}
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
    }


def get_web_search_count(resp: Any) -> int:
    return sum(
        1
        for item in model_data(resp).get("output", [])
        if item.get("type") == "web_search_call"
    )


class CachedResponse:
    """A completed API response loaded from a local checkpoint, with no API call."""

    def __init__(self, saved: dict[str, Any]):
        self.output_text = saved["output_text"]
        self.status = "completed"
        self.id = saved["response"].get("id")
        self._response = saved["response"]

    def model_dump(self, exclude_none: bool = True) -> dict[str, Any]:
        return self._response


class LanguageAdjustedResponse:
    """Keep original API metadata/citations; replace only the user-facing text."""

    def __init__(self, response: Any, output_text: str):
        self._response = response
        self.output_text = output_text

    def model_dump(self, exclude_none: bool = True) -> dict[str, Any]:
        return model_data(self._response)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._response, name)


class BookBuilder:
    def __init__(
        self, client: Any, cfg: TaskConfig, progress=print, *, accounting=None
    ):
        self.client = client
        self.cfg = cfg
        self.progress = progress
        self.calls: list[dict[str, Any]] = []
        self.accounting = accounting

    def request(
        self,
        stage: str,
        prompt: str,
        *,
        web: bool = False,
        effort: str = "medium",
        output_tokens: int | None = None,
        background: bool = True,
        json_outline: bool = False,
        json_schema: dict | None = None,
        check_language: bool = True,
    ) -> Any:
        # All stages run in background so the server can continue even if a local
        # network connection drops. A saved response ID allows resuming safely.
        checkpoint_dir = self.cfg.output_dir / "api_tasks"
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        name = safe_slug(stage)
        id_file = checkpoint_dir / f"{name}.response_id.txt"
        completed_file = checkpoint_dir / f"{name}.completed.json"

        if completed_file.exists():
            saved = json.loads(completed_file.read_text(encoding="utf-8"))
            self.progress(f"[재사용] {stage}: 저장된 완료 결과 사용 (API 과금 없음)")
            resp = CachedResponse(saved)
            if self.accounting:
                self.accounting.settle(stage, resp)
            self.track_usage(stage, resp)
            return self.ensure_language(
                stage,
                resp,
                json_outline=json_outline or json_schema is not None,
                enforce=check_language,
            )

        kwargs: dict[str, Any] = {
            "model": self.cfg.model,
            "reasoning": {"effort": effort},
            "instructions": SYSTEM_RULES
            + "\n\n"
            + language_instruction(self.cfg.language),
            "input": prompt,
            "background": True,
        }
        if output_tokens is not None:
            kwargs["max_output_tokens"] = output_tokens
        if json_outline or json_schema is not None:
            kwargs["text"] = {"format": json_schema or OUTLINE_FORMAT}
        if web:
            kwargs.update(
                tools=[
                    {
                        "type": "web_search",
                        "search_context_size": "high"
                        if self.cfg.research_depth == "deep"
                        else "medium",
                    }
                ],
                tool_choice="required",
                include=["web_search_call.action.sources"],
                max_tool_calls=self.cfg.max_search_calls,
            )

        # Compatibility with the older project's saved research task ID.
        legacy_id = self.cfg.output_dir / "research_response_id.txt"
        if not id_file.exists() and stage == "자료 조사" and legacy_id.exists():
            existing_id = legacy_id.read_text(encoding="utf-8").strip()
            if existing_id:
                save_text(id_file, existing_id)

        if id_file.exists():
            identifier = id_file.read_text(encoding="utf-8").strip()
            if not identifier:
                raise RuntimeError(f"빈 응답 ID 파일: {id_file}")
            self.progress(f"[재개] {stage}: 기존 API 응답 {identifier} 조회")
            resp = self.retrieve_with_retries(identifier, stage)
        else:
            self.progress(f"[진행] {stage}: 백그라운드 요청 생성 ({self.cfg.model})")
            try:
                resp = (
                    self.accounting.create_response(stage, self.client, kwargs)
                    if self.accounting
                    else generate_standalone_response(self.client, **kwargs)
                )
            except (APIConnectionError, APITimeoutError) as exc:
                raise RuntimeError(
                    f"{stage} 요청 생성 중 통신이 끊겼습니다. 응답 ID를 받지 못해 "
                    "서버에서 작업이 시작됐는지 확인할 수 없습니다. "
                    "추가 과금 가능성이 있으므로 자동 재호출하지 않습니다. "
                    "API 대시보드에서 확인하세요."
                ) from exc
            identifier = getattr(resp, "id", None)
            if not identifier:
                raise RuntimeError(
                    f"{stage}: 백그라운드 응답 ID가 없습니다. 상태를 확인하세요."
                )
            save_text(id_file, identifier)
            if stage == "자료 조사":
                save_text(legacy_id, identifier)
            self.progress(f"[접수] {stage}: response_id={identifier}")

        deadline = time.monotonic() + 3600
        previous_status = None
        while getattr(resp, "status", None) in ("queued", "in_progress"):
            status = getattr(resp, "status", None)
            if status != previous_status:
                self.progress(f"[대기] {stage}: {status}, ID={identifier}")
                previous_status = status
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"{stage}는 아직 처리 중입니다. 저장된 ID={identifier}. "
                    f"동일 출력 폴더로 다시 실행하면 이어서 조회합니다: {self.cfg.output_dir}"
                )
            time.sleep(5)
            resp = self.retrieve_with_retries(identifier, stage)

        status = getattr(resp, "status", "completed")
        if self.accounting:
            self.accounting.settle(stage, resp)
        if status != "completed":
            detail = model_data(resp).get("error") or model_data(resp).get(
                "incomplete_details"
            )
            save_json(
                self.cfg.output_dir / "last_incomplete.json",
                {
                    "stage": stage,
                    "status": status,
                    "details": detail,
                    "usage": get_usage(resp),
                    "web_search_calls": get_web_search_count(resp),
                    "response_id": identifier,
                },
            )
            partial = getattr(resp, "output_text", None)
            if isinstance(partial, str) and partial.strip():
                save_text(self.cfg.output_dir / "last_partial.md", partial)
            raise RuntimeError(f"{stage} API 응답 미완료: {status}; {detail}")
        result = getattr(resp, "output_text", None)
        if not isinstance(result, str) or not result.strip():
            raise RuntimeError(f"{stage}: 빈 결과입니다. response_id={identifier}")
        save_json(completed_file, {"output_text": result, "response": model_data(resp)})
        self.track_usage(stage, resp)
        return self.ensure_language(
            stage,
            resp,
            json_outline=json_outline or json_schema is not None,
            enforce=check_language,
        )

    def ensure_language(
        self, stage: str, resp: Any, *, json_outline: bool, enforce: bool
    ) -> Any:
        """Fix obvious language intrusions without repeating web research/other stages."""
        if not enforce:
            return resp
        check_dir = self.cfg.output_dir / "language_checks"
        check_dir.mkdir(parents=True, exist_ok=True)
        name = safe_slug(stage)
        corrected_file = check_dir / f"{name}.{self.cfg.language}.txt"
        if corrected_file.exists():
            corrected = corrected_file.read_text(encoding="utf-8")
            return LanguageAdjustedResponse(resp, corrected)
        original = resp.output_text
        problems = find_mixed_language(original, self.cfg.language)
        if not problems:
            return resp
        save_json(
            check_dir / f"{name}.issues.json",
            {
                "language": self.cfg.language,
                "stage": stage,
                "suspicious_passages": problems,
            },
        )
        save_text(check_dir / f"{name}.original.txt", original)
        self.progress(f"[언어 검수] {stage}: 목표 언어 외 문장 감지, 별도 교정 요청")
        format_note = (
            "Preserve the exact JSON keys, arrays and schema; output valid JSON only."
            if json_outline
            else "Preserve the exact Markdown headings, fenced code, hyperlinks, and structure."
        )
        repair_prompt = (
            f"Edit the following text to be consistently in {NAMES[self.cfg.language]}. "
            "Translate only accidental foreign-language prose. Do not abridge, expand, "
            "change factual statements, modify code, alter URLs, or invent sources. "
            "Leave original bibliography titles and proper names unchanged. "
            f"{format_note}\n\nORIGINAL TEXT:\n{original}"
        )
        repaired = self.request(
            f"{stage} 언어 교정",
            repair_prompt,
            effort="low",
            json_outline=json_outline,
            check_language=False,
        ).output_text
        remaining = find_mixed_language(repaired, self.cfg.language)
        if remaining:
            save_json(check_dir / f"{name}.still_mixed.json", {"passages": remaining})
            raise RuntimeError(
                f"{stage}: 언어 교정 뒤에도 목표 언어 외 문장이 감지되었습니다. "
                f"{check_dir}의 진단 파일을 확인하세요. 교재를 그대로 출판하지 않습니다."
            )
        if json_outline:
            try:
                json.loads(repaired)
            except json.JSONDecodeError as err:
                raise RuntimeError(f"{stage}: 언어 교정 후 JSON 구문 오류") from err
        save_text(corrected_file, repaired)
        return LanguageAdjustedResponse(resp, repaired)

    def retrieve_with_retries(self, identifier: str, stage: str) -> Any:
        """Retry ONLY safe GET/poll requests, never automatically resubmit POST."""
        for attempt in range(3):
            try:
                return self.client.responses.retrieve(identifier)
            except (APITimeoutError, APIConnectionError) as exc:
                if attempt == 2:
                    raise RuntimeError(
                        f"{stage} 상태 조회 통신 실패. 서버 작업은 계속될 수 있습니다. "
                        f"response_id={identifier}. 동일 --output 폴더로 재실행하세요."
                    ) from exc
                self.progress(
                    f"[재시도] {stage}: 상태 조회 연결 오류 ({attempt + 1}/3)"
                )
                time.sleep(3 * (attempt + 1))

    def track_usage(self, stage: str, resp: Any) -> None:
        self.calls.append(
            {
                "stage": stage,
                "usage": get_usage(resp),
                "web_search_calls": get_web_search_count(resp),
            }
        )

    def research(self) -> tuple[str, list[dict[str, str]]]:
        c = self.cfg
        original_text, manifest = collect_originals(
            list(c.source_files),
            chars_per_file=min(33000, 60000 // max(1, len(c.source_files))),
        )
        if manifest:
            save_json(c.output_dir / "original_source_manifest.json", manifest)
        provided_urls = "\n".join("- " + url for url in c.source_urls)
        prompt = f"""다음 교재의 근거 자료를 찾아 상세한 '집필용 조사 보고서'를 작성한다.
주제: {c.topic}
독자: {c.audience}
목표: {c.chapters}개 챕터로 구성된 체계적인 {NAMES[c.language]} 기술 교재
사용자가 지정한 원전 URL (먼저 방문하여 원문이 실제로 접근 가능한지 확인):
{provided_urls or "별도로 지정되지 않음"}

사용자가 제공한 로컬 1차 자료 발췌 (PDF는 수식 추출이 부정확할 수 있으므로 정확한 수식을 추정하지 말 것):
{original_text[:66000] or "별도로 제공되지 않음"}

반드시 웹에서 실제로 자료를 검색하고, 공식 문서·학술 원문·표준 문서 등 1차 자료를 우선한다.
- 핵심 개념, 선행 지식, 주요 정의, 최근 변경점, 잘못 알려진 사실을 구분
- 독자가 실습할 수 있는 예제 제안; 버전/명령어는 출처가 확인될 때만 언급
- 각 주요 사실 옆에 실제 URL 인용
- 서로 다른 주장은 차이를 설명하고 본문에 사용할 수 없는 근거 부족 주장은 조사보고서에서만 분리
- 조사한 자료의 발표일/개정일이 확인되는 경우 표기
- 출처별 권위, 접근 가능성, 한계를 간단히 설명
교재에 그대로 포함할 원문 장문 인용은 피한다. 조사 보고서는 지정된 목표 언어의 Markdown 형식으로 작성한다."""
        # API-level max_output_tokens is intentionally omitted.
        # GPT-6.1 Sol still has a model-level output limit (128K tokens).
        resp = self.request(
            "자료 조사",
            prompt,
            web=True,
            effort="high" if c.research_depth == "deep" else "medium",
            background=True,
        )
        known = extract_sources(resp)
        # Do not manufacture a researched web citation from a user-provided URL:
        # only include explicitly requested URLs that the research text cited.
        found = {x["url"]: x for x in known}
        for url in c.source_urls:
            if url in resp.output_text and url not in found:
                found[url] = {
                    "title": "사용자 지정 1차 원전 (접근 여부 별도 확인)",
                    "url": url,
                }
        sources = merge_sources(list(found.values()))
        if c.research_depth == "deep":
            self.progress("[딥리서치] 전체 주제의 논문·원서·공식 문서에 대한 교차 검색")
            follow_up_prompt = f"""학술 교재의 1차 조사에 이어 두 번째 독립 검색·원전 확인을 수행하라.
주제: {c.topic}
독자: {c.audience}

앞서 작성한 1차 조사 결과:
{resp.output_text[:18000]}

현재 검색에서 발견된 출처(이 중 원문을 직접 확인할 수 있는 자료 우선):
{chr(10).join(s["url"] for s in sources[:35]) or "없음"}

반드시 웹에서 추가 검색과 원문 열람을 수행한다.
- 원저 논문·학술 저널·학회 정식 공개본·전공 서적 원출판처·표준·공식 문서 위주로 찾는다.
- 1차 조사 결과에서 핵심 정의·수식·정리를 뒷받침하는 원문 대목을 식 번호·절 번호와 함께 찾아라.
- 처음 검색과 다른 출처/상충하는 결과를 찾고 해당 주장의 조건·적용 범위를 비교한다.
- PDF 추출이나 초록만으로 수식을 재구성하면 안 된다. 확인할 수 없는 정량적 결과는 집필 근거에서 제외한다.
- 저자, 연도, 자료 제목, URL, 열람 가능 여부를 기록하고 광고/블로그만 있는 주장은 별도로 제외하라.
- 조사 보고서는 {NAMES[c.language]}으로, 실제 출처 URL과 함께 작성하라.
"""
            second = self.request(
                "자료 조사 교차 검증", follow_up_prompt, web=True, effort="high"
            )
            sources = merge_sources(sources, extract_sources(second))
            save_text(c.output_dir / "research_crosscheck.md", second.output_text)
            research_text = (
                resp.output_text
                + "\n\n---\n\n# 추가 원전 교차 검색\n\n"
                + second.output_text
            )
        else:
            research_text = resp.output_text
        if not sources and not manifest:
            raise RuntimeError(
                "자동 검색에서 인용 가능한 자료를 발견하지 못했습니다. "
                "주제 또는 검색 호출 한도를 변경하세요. PDF를 직접 제공할 필요는 없습니다."
            )
        return research_text, sources

    def research_chapter(
        self,
        index: int,
        chapter: dict[str, Any],
        overview: str,
        sources: list[dict[str, str]],
    ) -> tuple[str, list[dict[str, str]]]:
        """Repeat web search against the *specific* chapter plan before drafting."""
        c = self.cfg
        prompt = f"""대학 수준 교재 {index}장에 필요한 원전을 신규 검색하고 원문을 확인한다.
전체 주제: {c.topic}
이 장의 제목·절·목표: {json.dumps(chapter, ensure_ascii=False)}
기존 조사 요약: {overview[:11500]}
앞서 발견된 출처:
{chr(10).join(item["url"] for item in sources[:40])}

웹 도구를 사용해 장의 각 절을 위한 원 논문, 원서 발행처, 공식 명세, 최신 학술 1차 자료를 찾아라.
검색→원문 열기→정의와 가정 대조→상충하는 자료 재검색을 반복한다.
기초 공식과 지표의 정의를 확인 가능한 원전 서지정보, 표기법, 절/식 번호와 함께 정리한다.
문헌의 실제 수식을 확인하지 못했으면 수식 자체를 만들지 말고 "조사 제외 목록"에 넣는다.
각 절의 1차 근거를 구분하고 원문이 무료 접근 가능한지/초록만 접근 가능한지 구분한다.
원문 장문을 베끼지 말고, 객관적 조사의 결과만 {NAMES[c.language]}으로 서술하라.
"""
        result = self.request(
            f"{index}장 원전 심층 조사", prompt, web=True, effort="high"
        )
        found = extract_sources(result)
        if not found and not sources and not c.source_files:
            raise RuntimeError(
                f"{index}장 자동 원전 조사에서 유효한 검색 출처가 없습니다."
            )
        return result.output_text, found

    def outline(self, research: str) -> dict[str, Any]:
        c = self.cfg
        prompt = f"""아래 조사 결과로 정확히 {c.chapters}개 챕터의 교재 목차를 설계하라.
주제: {c.topic}
대상: {c.audience}
각 장에는 측정 가능한 학습 목표, 3~6개 절, 선수 지식, 풀이 예제, 재현 가능한 실습과 학습 평가를 포함한다.
교육 목표는 한국 대학 학부 2~3학년 컴퓨터공학 전공과 Python 개발자 재교육 수준으로 설계하되, 독자가 지정된 경우 그 수준을 우선한다.
실습 아이디어에는 실습의 입력 조건, 환경 요구사항, 제출물, 판정 기준이 구분되도록 한다.
필수: 개념이 쉬운 내용부터 어려운 내용으로 발전하도록 조직한다.
각 chapter 항목은 정확히 title, objective, sections, exercise라는 키를 갖는 JSON 객체다.
다른 설명 없이 JSON 객체만 반환한다. 최상위 키는 title과 chapters이다.

조사 내용:
{research[:26000]}"""
        resp = self.request("목차", prompt, effort="medium", json_outline=True)
        try:
            raw = resp.output_text.strip()
            # Some models wrap JSON in ```json ... ``` despite instructions.
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
            parsed = json.loads(raw)
            chapters = parsed["chapters"]
            if not isinstance(chapters, list) or len(chapters) != c.chapters:
                raise ValueError(f"요청한 장 수 {c.chapters}와 다른 장 수 반환")
            for ch in chapters:
                if not all(
                    k in ch for k in ("title", "objective", "sections", "exercise")
                ):
                    raise ValueError("목차에 필수 항목이 없습니다")
            return parsed
        except (ValueError, KeyError, TypeError) as ex:
            save_text(c.output_dir / "outline_unparsed.txt", resp.output_text)
            raise RuntimeError(
                "목차 JSON 파싱에 실패했습니다. outline_unparsed.txt를 확인하세요."
            ) from ex

    def chapter(
        self,
        index: int,
        chapter: dict[str, Any],
        research: str,
        sources: list[dict[str, str]],
        prior: str,
        chapter_research: str = "",
    ) -> str:
        c = self.cfg
        source_list = "\n".join(f"- [{s['title']}]({s['url']})" for s in sources[:50])
        prompt = f"""{NAMES[c.language]} 기술 교재의 {index}장을 집필하라. Markdown 본문만 반환한다.
교재 주제: {c.topic}
독자: {c.audience}
분량: 목표 언어로 챕터당 약 {c.words}단어/어절을 기본 권장 분량으로 삼는다. 절대적인 상한이나 하한이 아니다.
교재 주제와 추가 요구사항에 사용자가 명시한 분량 조건이 있으면 기본 권장 분량보다 우선 적용한다.
이번 장의 설계: {json.dumps(chapter, ensure_ascii=False)}
이전 장과의 연결 정보: {prior[:5500] or "첫 장"}

집필 요구사항:
1. '# {UI[c.language]["chapter"].format(n=index)} ...'으로 시작한다. 교과서의 장처럼 큰 제목 다음에 개요와 본문 절을 배치하고, 장마다 별도 표지·목차·보고서식 요약문은 넣지 않는다. 학습 목표는 간결하게 제시한다.
2. 본문에는 개념 정의와 원리 해설을 먼저 배치하고, 그림·표·공식·단계별 풀이 예제를 필요할 때 자연스럽게 끼워 넣는다. 실습은 주요 개념의 끝에서 "실습 예제"로 제시하고 실행 조건, 입력, 출력 및 해석을 설명한다. 실습의 채점 루브릭·100점 배점표·제출물 관리 안내는 본문에서 반복하지 않는다.
3. 학습 점검 문제 최소 4개(개념 2개, 적용 1개, 오류 분석 1개)를 장말 연습문제에 배치한다. 학생에게 제공하는 원고에 정답, 모범 답안, 오답 이유, 풀이 해설을 절대로 작성하지 않는다. 정답·풀이·채점 기준은 필요하다면 별도의 교수자용 원고에서만 작성한다.
4. 중요한 정량적 사실과 원전 정의는 실제 확인 가능한 출처에 근거한다. 다만 설명 문장마다 '근거:', '검증:', '[원문 확인]' 같은 보고서식 문단을 쓰지 않는다. URL은 필요한 인용과 장 끝 참고문헌에 자연스럽게 배치한다.
5. 출처 없는 특정 수치·버전·정책·공식은 절대 작성하지 말고 삭제; 교재에 경고 문구를 쓰지 않음
6. 절 사이에 난이도 급상승 없도록 선행 개념 연결
7. 원전의 정의, 조건, 수식, 기호(첨자 포함), 논리 방향과 단위를 변경하지 않는다. 장문은 인용하지 말고 정확히 풀이한다.
7-1. 핵심 공식은 확인한 원전과 일치하도록 정확히 제시하고 필요한 경우 문헌 식별자와 절·식 번호를 참고문헌에 정리한다. 근거가 없으면 공식을 쓰지 않는다.
7-2. 인용할 수 있는 실제 출처가 없다면 임의로 설명을 채우지 말고 누락 사실을 별도의 집필 검수단계에서 탐지할 수 있도록 해당 주장을 제외한다.
8-1. 전공 교과서의 장으로 구성한다: 짧은 학습 안내 → 1.1, 1.2처럼 번호를 단 절 → 해당 절과 함께 나오는 예제·그림·표 → 장 요약 → 장말 연습문제 → 참고문헌. 개념마다 "근거·적용·검증"을 기계적으로 구분한 보고서 형태는 금지한다.
8-2. 한국어 용어의 첫 등장에서는 (English term)을 병기한 뒤 한글 표기를 일관되게 사용한다. Linux 전용 실습은 Windows WSL 안내와 운영체제 의존성, Python 버전 의존성을 구분하되 지원하지 않는 플랫폼은 억지로 호환된다고 쓰지 않는다.
8. 강의자료가 아니라 학생이 연속해서 읽는 교과서 서술문으로 작성한다. 정의·예제·실습을 별도 템플릿처럼 끊임없이 반복하지 않고 필요한 곳에만 배치한다.
9. 수식은 블록일 때 `$$`로, 문장 안에서는 `$...$`로 감싼 유효한 LaTeX만 작성한다. 분수는 `\\frac{{분자}}{{분모}}`, 첨자는 `_{{...}}`를 사용하고, HTML 엔터티 `&#x20;`, 수식 안의 Markdown 헤더 구분선 `====`를 삽입하지 않는다.
10. 동일 용어를 일관되게 정의하며, 그림·표·수식마다 의미를 해석하는 설명 문장을 포함한다.

허용 출처 URL 목록:
{source_list or "웹 검색 출처가 없음. 제공한 로컬 원전만 근거로 사용할 것."}

로컬 원전 정보 (PDF 추출은 수식·표 구조에 손실이 발생할 수 있음. 원문에서 확인되지 않는 수식은 생성하지 말 것):
{collect_originals(list(c.source_files), chars_per_file=min(12000, 24000 // len(c.source_files)))[0][:28000] if c.source_files else "없음"}

전체 조사 보고서 발췌:
{research[:15000]}

이 장을 위한 추가 원전 검색(가장 우선적으로 사용):
{chapter_research[:22000] or "빠른 검색 모드에서는 별도 조사 없음"}"""
        resp = self.request(f"{index}장 집필", prompt, effort="medium")
        return resp.output_text

    def short_chapter(self, index: int, full_text: str) -> str:
        """Condense the reviewed chapter without letting the model rewrite equations.

        The model selects opaque equation IDs; original LaTeX is restored
        deterministically. A bad answer will be handled by the offline
        source-only fallback in run(), without another paid generation call.
        """
        c = self.cfg
        masked, ledger = protect_formulas(full_text)
        equation_ledger = "\n".join(
            f"{token} ({'블록' if display else '인라인'}): {latex}"
            for token, (latex, display) in ledger.items()
        )
        prompt = rf"""아래 상세판 교재의 제{index}장을 학습자용 '핵심 요약판'으로 재편집하라.
목표 언어: {NAMES[c.language]}
목표 분량: 원문 대비 약 30~45%. 설명을 압축하되 교재처럼 자연스럽게 작성한다.
필수 구성: 원본 장 제목(#), "## 학습 목표", "## 핵심 개념", "## 핵심 공식", "## 1분 풀이 예제", "## 실습 복습 체크리스트", "## 자가 점검". 학생용 복습 노트에는 정답·풀이·오답 이유를 절대 작성하지 않는다.
이 자료는 본교재와 별개의 새로운 주장이나 증명을 담지 않는 학생용 복습 노트다. 핵심 수식의 변수 의미는 상세판에서 확인되는 내용만 사용한다.
상세판에 없는 실습 결과 또는 과제 정답을 창작하지 않는다. 개념 확인/짧은 계산/함정 판별 문제를 2~3개 제시한다.
상세판의 전체 실습 코드 및 긴 설명을 그대로 복제하지 말고 핵심 실행 절차와 관찰 포인트만 발췌한다.
중요: 본문에 적힌 ⟦MATH00001⟧ 같은 수식 식별자를 필요한 위치에 **그대로 복사**하라.
- 직접 $...$, $$...$$, \( ... \) 또는 \[...\] 수식을 작성하지 말 것.
- 기존 식별자 외의 식별자를 만들거나 식별자 안의 숫자를 수정하지 말 것.
- 블록 수식 식별자는 반드시 별도의 단독 행에만 배치할 것.
- 핵심 공식을 새로 유도하거나 변형하지 말고 원문 식별자로 재사용할 것.
- 표 안에서는 인라인 수식 식별자만 사용하고 블록 수식 식별자는 사용하지 말 것.
기존의 정확한 출처 링크와 원문 인용정보만 사용할 것. 새로운 URL·주장·수치 생성 금지.
검수 경고·TODO·자리표시자를 교재에 남기지 않는다.
Markdown 텍스트만 출력하라. 상세판 자체에 관한 메타 설명은 쓰지 않는다.

보호된 상세판 제{index}장:
{masked[:45000]}

사용 가능한 수식 식별자 목록 (원문 확인 전용, 출력 시 식 자체를 다시 쓰지 말 것):
{equation_ledger[:20000] or "없음"}"""
        response = self.request(f"{index}장 요약판", prompt, effort="medium")
        short = response.output_text.strip()
        if not short.startswith("#"):
            raise MathProtectionError(f"{index}장 요약판에 Markdown 장 제목이 없습니다")
        return restore_formulas(short, ledger)

    def review_chapter(
        self, index: int, draft: str, sources: list[dict[str, str]]
    ) -> tuple[str, str, list[dict[str, str]]]:
        source_list = "\n".join(s["url"] for s in sources[:50])
        review = self.request(
            f"{index}장 검수",
            """교재 품질 검수 보고서를 지정된 목표 언어의 Markdown으로 작성한다.
검토 항목: 기술적 정확성, 논리 순서, 용어 일관성, 실습 재현 가능성,
문항의 명확성과 학습목표와의 연결성, 출처 URL 목록 이탈, 원문 장문 복제 의심, 근거 없는 주장.
각 문제를 '중요도 / 문제 위치 / 수정 지시'로 구체적으로 제시한다.
웹에서 원문을 직접 열어 주요 수식·정의·정량 주장에 대한 독립 근거를 대조한다.
교재 검수 보고서에서만 확인되지 않은 내용을 제거하도록 표시하라. 본문에는 메모를 넣지 않는다.
페이지·수식 번호 확인 불가능한 경우 검증했다고 허위 주장하지 마라.

허용 URL:\n"""
            + source_list
            + "\n\n교재 초안:\n"
            + draft[:48000],
            effort="high",
            web=self.cfg.research_depth == "deep",
        )
        review_sources = extract_sources(review)
        source_list = "\n".join(
            s["url"] for s in merge_sources(sources, review_sources)[:100]
        )
        revised = self.request(
            f"{index}장 교정",
            """주어진 장을 검수 지시에 맞게 교정해 완전한 Markdown 장 본문만 반환하라.
목차/학습 목표/실습/문제를 유지한다. 학생용 본문에 정답, 모범 답안, 해설, 오답 이유를 넣지 않는다. 그러한 내용이 존재하면 제거한다.
검증되지 않은 주장이나 URL은 완전히 삭제한다. 검수 필요, 수정 필요, TODO 등 완성되지 않은 출판 표시는 금지한다.
원전 수식의 항, 부호, 아래첨자, 합 기호를 임의로 바꾸지 않는다. 수식 하나하나를 확인 가능한 원문과 대조한다.
수정한 사항을 마지막에 길게 나열하지 않는다.

검수 과정에서 확인한 자료 URL (이 목록 바깥의 새 출처를 만들지 말 것):\n"""
            + source_list
            + "\n\n검수 보고서:\n"
            + review.output_text[:16000]
            + "\n\n초안:\n"
            + draft[:45000],
            effort="medium",
        ).output_text
        return review.output_text, revised, review_sources

    def run(self) -> Path:
        cfg = self.cfg
        out = cfg.output_dir
        out.mkdir(parents=True, exist_ok=True)
        current_config = {
            "topic": cfg.topic,
            "language": cfg.language,
            "audience": cfg.audience,
            "chapters": cfg.chapters,
            "words": cfg.words,
            "edition": cfg.edition,
            "model": cfg.model,
            "max_search_calls": cfg.max_search_calls,
            "review": cfg.review,
            "research_only": cfg.research_only,
            "research_depth": cfg.research_depth,
            "source_urls": list(cfg.source_urls),
            "source_files": list(cfg.source_files),
        }
        config_file = out / "config.json"
        if config_file.exists():
            previous_config = json.loads(config_file.read_text(encoding="utf-8"))
            previous_config.setdefault(
                "language", "ko"
            )  # previous versions were Korean-only
            if previous_config != current_config:
                raise ValueError(
                    "--output에 기존 작업과 다른 설정이 있습니다. "
                    "기존 설정으로 재개하거나 새 출력 폴더를 지정하세요."
                )
        save_json(config_file, current_config)
        record_progress(out, "research")
        research, sources = self.research()
        save_text(out / "research.md", research)
        save_json(out / "sources.json", sources)
        record_progress(out, "research", "completed")

        def save_catalog() -> None:
            save_json(out / "sources.json", sources)
            catalog = source_catalog_md(sources, cfg.language)
            if cfg.source_files:
                catalog += "\n## 사용자 제공 원문\n\n" + "\n".join(
                    f"- {Path(file).name} (original_source_manifest.json 참조)"
                    for file in cfg.source_files
                )
            save_text(out / "sources.md", catalog)

        save_catalog()
        record_progress(out, "outline")
        outline = self.outline(research)
        save_json(out / "outline.json", outline)
        record_progress(out, "outline", "completed")
        if cfg.research_only:
            if cfg.research_depth == "deep":
                for index, chapter in enumerate(outline["chapters"], 1):
                    chapter_report, new_sources = self.research_chapter(
                        index, chapter, research, sources
                    )
                    save_text(out / f"chapter_{index:02d}_research.md", chapter_report)
                    sources = merge_sources(sources, new_sources)
                    save_catalog()
            self.write_costs(out)
            return out
        previous = ""
        finished_chapters: list[str] = []
        for index, chapter in enumerate(outline["chapters"], 1):
            record_progress(
                out,
                "writing",
                chapter=index,
                activity="research" if cfg.research_depth == "deep" else "write",
            )
            chapter_research = ""
            if cfg.research_depth == "deep":
                chapter_research, added = self.research_chapter(
                    index, chapter, research, sources
                )
                save_text(out / f"chapter_{index:02d}_research.md", chapter_research)
                sources = merge_sources(sources, added)
                save_catalog()
            # Give the writing step the just-discovered primary references first.
            writing_sources = (
                merge_sources(added, sources)
                if cfg.research_depth == "deep"
                else sources
            )
            record_progress(out, "writing", chapter=index, activity="write")
            draft = self.chapter(
                index,
                chapter,
                research,
                writing_sources,
                previous,
                chapter_research=chapter_research,
            )
            prefix = f"chapter_{index:02d}"
            save_text(out / f"{prefix}_draft.md", draft)
            final = draft
            if cfg.review:
                record_progress(out, "writing", chapter=index, activity="review")
                report, final, reviewed_sources = self.review_chapter(
                    index, draft, sources
                )
                sources = merge_sources(sources, reviewed_sources)
                save_catalog()
                save_text(out / f"{prefix}_review.md", report)
            # Manuscript must pass deterministic gates before publication.
            # Citation presence is not proof of source-level factual accuracy.
            scan_sources = sources if not cfg.source_files else None
            issues = scan_manuscript(final, sources=scan_sources)
            citation_warnings = scan_citation_warnings(
                final,
                require_citations=bool(sources or cfg.source_files),
                sources=scan_sources,
            )
            if citation_warnings:
                save_json(
                    out / f"{prefix}_citation_warnings.json",
                    [vars(x) for x in citation_warnings],
                )
            if issues:
                save_json(
                    out / f"{prefix}_publication_issues.json", [vars(x) for x in issues]
                )
                raise ValueError(
                    f"{index}장 출판 검수 불합격: {len(issues)}건. "
                    f"{prefix}_publication_issues.json을 확인하세요. 미완성 내용은 DOCX에 넣지 않습니다."
                )
            save_text(out / f"{prefix}.md", final)
            finished_chapters.append(final.strip())
            previous = final[:3500]  # Short continuity context for the next chapter.
        book = [
            f"# {outline.get('title', cfg.topic)}",
            "> " + UI[cfg.language]["book_note"],
            *finished_chapters,
        ]
        full_book = "\n\n---\n\n".join(book)
        save_text(out / "book.md", full_book)  # original compatible filename
        save_text(out / "book_long.md", full_book)
        record_progress(out, "writing", "completed")
        if cfg.edition in ("short", "both"):
            record_progress(out, "summary")
            from modules.docs.book_versions import derive_short_without_api

            short_chapters = []
            for index, full_chapter in enumerate(finished_chapters, 1):
                prefix = f"chapter_{index:02d}"
                recovery_reasons = []
                try:
                    chapter_short = self.short_chapter(index, full_chapter)
                    novel_formulas = new_equations(full_chapter, chapter_short)
                    if novel_formulas:
                        recovery_reasons.append(
                            "요약 생성기가 원고에 없는 수식을 작성함"
                        )
                    else:
                        short_issues = scan_manuscript(
                            chapter_short,
                            sources=sources if not cfg.source_files else None,
                        )
                        if short_issues:
                            recovery_reasons.append(
                                "요약 초안 출판 검수 불합격: "
                                + "; ".join(issue.reason for issue in short_issues[:5])
                            )
                except MathProtectionError as exc:
                    recovery_reasons.append(str(exc))
                    chapter_short = ""
                    novel_formulas = []
                if recovery_reasons:
                    # Safe, zero-API recovery: use verified long-manuscript
                    # paragraphs and equations, NOT a model-generated new formula.
                    # Log the fallback outside the publishable DOCX.
                    self.progress(
                        f"[자동 복구] {index}장 요약판: 수식/인용 검사 불합격. "
                        "기존 원고로 발췌형 요약판 작성 (추가 API 호출 없음)."
                    )
                    chapter_short = derive_short_without_api(full_chapter)
                    save_json(
                        out / f"{prefix}_short_recovery.json",
                        {
                            "status": "source_extract_fallback",
                            "reason": recovery_reasons,
                            "extra_api_calls": 0,
                            "note": "상세판 원고에서 원문 그대로 발췌. 수식 의미 검증이나 원전 대조를 주장하지 않음.",
                        },
                    )
                # Publishing gates apply equally to successful AI summaries and
                # the safe fallback. Never suppress real unsupported LaTeX.
                novel_formulas = new_equations(full_chapter, chapter_short)
                short_issues = scan_manuscript(
                    chapter_short,
                    sources=sources if not cfg.source_files else None,
                )
                if novel_formulas or short_issues:
                    save_json(
                        out / f"{prefix}_short_publication_issues.json",
                        {
                            "new_equations": novel_formulas,
                            "issues": [vars(issue) for issue in short_issues],
                        },
                    )
                    raise ValueError(
                        f"{index}장 요약판은 원문 발췌 복구 후에도 출판 검수에 실패했습니다. "
                        f"{prefix}_short_publication_issues.json 확인."
                    )
                # Do not leave a stale v4 failure marker after successful recovery.
                old_error = out / f"{prefix}_short_formula_errors.json"
                if old_error.exists():
                    old_error.unlink()
                save_text(out / f"{prefix}_short.md", chapter_short)
                short_chapters.append(chapter_short)
            short_book = [
                f"# {outline.get('title', cfg.topic)} — 요약판"
                if cfg.language == "ko"
                else f"# {outline.get('title', cfg.topic)} (Short Edition)",
                "> " + UI[cfg.language]["book_note"],
                *short_chapters,
            ]
            save_text(out / "book_short.md", "\n\n---\n\n".join(short_book))
            record_progress(out, "summary", "completed")
        self.write_costs(out)
        return out

    def write_costs(self, out: Path) -> None:
        usage = {"input_tokens": 0, "output_tokens": 0, "web_search_calls": 0}
        for call in self.calls:
            for token_name in ("input_tokens", "output_tokens"):
                usage[token_name] += call["usage"][token_name]
            usage["web_search_calls"] += call["web_search_calls"]
        prices = MODEL_PRICES_USD_PER_M.get(self.cfg.model)
        estimate = None
        if prices:
            estimate = round(
                (usage["input_tokens"] * prices[0] + usage["output_tokens"] * prices[1])
                / 1_000_000
                + usage["web_search_calls"] * SEARCH_PRICE_PER_CALL,
                5,
            )
        save_json(
            out / "usage.json",
            {
                "model": self.cfg.model,
                "calls": self.calls,
                "total": usage,
                "rough_cost_usd": estimate,
                "note": "표준 단가 기준 추정치. 캐시, 장문 컨텍스트, 도구 과금 정책, 세금·요금 변경 등이 반영되지 않을 수 있음. 실제 청구액은 API 대시보드 확인.",
            },
        )
        self.progress(
            f"[완료] API 토큰/검색 사용량: {usage}, 추정 비용(USD): {estimate}"
        )
        if self.accounting:
            self.accounting.write_usage_summary()


def correct_existing_book(
    out: Path, builder: BookBuilder, *, force: bool = False
) -> bool:
    """Correct/translate Markdown only, without repeating web research or chapters."""
    source = out / "book.md"
    original = source.read_text(encoding="utf-8")
    chunks = re.split(r"(?m)(?=^#\s)", original)
    rewritten = []
    changed = False
    for index, chunk in enumerate(chunks):
        if not chunk.strip():
            rewritten.append(chunk)
            continue
        problems = find_mixed_language(chunk, builder.cfg.language)
        if not force and not problems:
            rewritten.append(chunk)
            continue
        prompt = (
            f"Rewrite this textbook excerpt in {NAMES[builder.cfg.language]} ONLY. "
            "Translate foreign-language prose without changing technical meaning. "
            "Preserve all heading levels, Markdown, code fences, source URLs, proper names, "
            "citations and student exercises. Exclude model answers, explanations and answer keys.\n\n"
            + chunk
        )
        # A chapter is typically a manageable size; avoid silently truncating.
        if len(chunk) > 50000:
            raise ValueError(
                "기존 교재의 섹션이 너무 깁니다(50,000자 초과). 장을 더 작게 나눈 뒤 실행하세요."
            )
        result = builder.request(
            f"기존 교재 언어수정 {index:02d}",
            prompt,
            effort="medium",
            check_language=False,
        ).output_text
        remaining = find_mixed_language(result, builder.cfg.language)
        if remaining:
            raise RuntimeError(f"교재 언어 수정이 불완전합니다: {remaining[:2]}")
        rewritten.append(result.strip() + "\n\n")
        changed = True
    if changed:
        save_text(out / "book.before_language_fix.md", original)
        save_text(source, "".join(rewritten))
    return changed
