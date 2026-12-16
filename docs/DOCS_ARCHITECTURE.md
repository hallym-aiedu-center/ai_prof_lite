# 교재 생성 모듈의 아키텍처

이 문서는 `modules/docs`의 책임, 실제 의존 관계, 기존 동작을 유지해야 하는 경계를 설명한다. HTTP API, DB 스키마, 저장 파일 이름과 구조는 기존 계약을 유지한다.

## 리팩터링 전 의존 관계

- `web.py`는 인증·자격증명 확인, 참고자료 업로드, 작업 목록·상태·다운로드를 처리하고 `web_worker.py`를 별도 프로세스로 실행했다.
- `web_worker.py`는 `main.py`를 파일 경로로 실행했다. 웹 작업의 진행률·계정 사용량 환경변수를 전달하고, 계정 작업에서는 `PYTHONPATH`도 추가했다.
- 1,691줄의 `main.py`에는 `TaskConfig`, `BookBuilder`, 응답·사용량 헬퍼, 저장 함수, 출판·복구·언어 교정, CLI 파싱과 실행 정책이 함께 있었다.
- `pptx_export.py`는 `from main import BookBuilder, TaskConfig`로 CLI를 다시 import했다. 직접 실행되는 `__main__`과 import된 `main`에 같은 구현이 중복 로드될 수 있었다.
- 출력·수학·언어·서지 모듈은 `from word_export import ...` 등 디렉터리에 의존하는 import를 사용했다. `original_sources.py`는 import할 때 저장소 경로를 `sys.path`에 넣었다.
- 웹 비용 처리는 `core/openai/usage_textbooks.py`의 `TextbookUsage`가 담당했다. 독립 CLI의 텍스트 호출은 `main.py`, 이미지 호출은 `image_assets.py` 또는 독립 이미지 어댑터가 직접 SDK를 호출했다.

## 현재 책임과 의존 관계

```mermaid
flowchart TD
    Web[web.py: HTTP·인증·업로드·다운로드] --> Worker[web_worker.py: 작업 프로세스·상태]
    Worker --> Main[main.py: CLI 진입점·호환 API]
    Main --> CLI[cli.py: 인자·자격증명·사전점검·종료코드]
    Main --> Engine[engine.py: BookBuilder·응답 복구·집필·언어 교정]
    Main --> Publishing[publishing.py: 원고 복구·출판 조정]
    CLI --> Config[config.py: TaskConfig]
    CLI --> Engine
    CLI --> Publishing
    Engine --> Config
    Engine --> Sources[original_sources.py·research_workflow.py]
    Engine --> Quality[언어·수학·출판 검사]
    Publishing --> Word[word_export.py: DOCX]
    Publishing --> PPTX[pptx_export.py: PPTX]
    Publishing --> Images[image_assets.py: Word 이미지]
    PPTX --> Engine
    Engine --> Standalone[usage_standalone.py: 독립 CLI 호출]
    CLI --> Usage[TextbookUsage: 웹 예약·정산]
    Usage --> Ledger[usage_ledger·usage_imports·provider adapters]
    Web --> References[reference_uploads.py]
    References --> Sources
```

`storage.py`는 기존 JSON/text 저장 방식과 단계 이름 생성을 제공한다. 엔진·출판·CLI가 함께 사용하며 저장 형식은 바꾸지 않았다. `web_progress.py`도 기존 파일 형식과 환경변수 활성화 정책을 유지한다.

`engine.py`는 CLI나 출판기를 import하지 않는다. PPTX의 텍스트 계획도 동일한 `BookBuilder`와 `TaskConfig`를 사용한다. `publishing.py`는 DOCX/PPTX·이미지 의존성을 기존처럼 필요할 때 로드하고 전달받은 `accounting`을 그대로 출력기에 전달한다.

나머지 책임은 다음과 같다.

| 모듈 | 책임 |
| --- | --- |
| `language_control.py` | 지원 언어·UI 문구·혼합 언어 탐지 |
| `book_versions.py` | 추가 API 호출 없는 요약 원고 복구 |
| `bibliography.py`, `research_workflow.py` | 출처 병합·인쇄용 서지정보·감사 보고서 |
| `publication_checks.py`, `math_integrity.py` | 출판 검사·수식 보존 |
| `equation_engine.py`, `math_render.py`, `pandoc_runtime.py` | 수식 변환·토큰화·Pandoc 확인 |
| `student_exercises.py`, `teaching_quality.py` | 학생·교수자 답안 분리·교육 품질 보고서 |
| `spread_word.py`, `table_finalizer.py` | Word 펼침 조판·표 후처리 |
| `pptx_options.py` | 표지를 포함한 슬라이드 수 검증 |
| `reference_uploads.py`, `original_sources.py` | 참고자료 저장·원전 추출 및 제한 |
| `legacy_import.py` | 기존 DOCX의 Markdown 가져오기 |
| `web_usage.py` | 기존 웹 작업의 제공자 증빙 재정산 |

## 실행 및 호환성

기존 `python modules/docs/main.py ...`, docs 디렉터리의 `python main.py ...`, `from main import BookBuilder, TaskConfig, publish_word`를 유지한다. `python -m modules.docs.main ...`도 지원하며 웹 워커는 저장소 루트에서 이 방식으로 실행한다. 워커의 별도 `PYTHONPATH` 주입은 제거했다.

`main.py`는 공개 정의와 기존 헬퍼를 재노출한다. 실제 클래스·함수는 패키지에 하나만 존재한다. 패키지 import는 `sys.path`를 변경하지 않는다. 저장소 경로 추가는 `main.py`와 기존 `legacy_import.py`의 직접 파일 실행을 지원하는 경계에만 남아 있다.

## 비용·복구 계약

- 일반 CLI는 별도로 제공된 API 키를 사용하고 웹 계정 원장을 만들지 않는다. `--dry-run`은 SDK·계정 원장 없이 실행된다. SDK 클라이언트의 `max_retries=0`, GET 조회 재시도, POST 자동 재시도 금지 정책을 유지한다.
- 웹 워커는 기존 계정/작업 식별 환경변수를 전달한다. CLI는 기존 조건대로 `TextbookUsage.from_environment`를 구성하여 생성 엔진과 출판기에 주입한다. 기존 `--word-only` 분기의 독립 실행 정책도 유지한다.
- `TextbookUsage`의 예산 검사, 비용 예약, 모호한 요청 보류, 제공자 증빙 저장, 실사용량 정산, 이미지 중복 방지, 사용량 보고서와 웹 재정산 로직은 바꾸지 않았다.
- 완료 응답 캐시, 응답 ID, 원장 marker, 제공자 영수증의 파일 이름과 순서를 유지한다. 완료 캐시를 읽을 때도 정산을 재확인하며 원장은 중복 청구를 막는다. 원장에 ID를 기록한 후 엔진의 ID 파일 저장 전에 중단돼도 기존 요청을 조회한다.
- 미완료 응답은 비용 정산 후 부분 원고·진단을 저장한다. 저장된 유료 장 원고를 이용한 무과금 복구, 요약판 수식 복구, 학생·교수자 답안 분리는 기존 흐름을 유지한다.
- 출력 파일 이름, 언어·판형, DOCX/PPTX 선택, 상세판에 우선 적용되는 슬라이드 수, 이미지 프롬프트·해상도, 진행률·다운로드 구조는 유지한다.

## 회귀 검증과 남은 기술 부채

`tests/test_docs_architecture.py`는 패키지 import 순서·경로 불변성, 기존 공개 API의 동일 구현, 직접/패키지 CLI 실행, SDK 없는 dry-run, 웹/독립 비용 정책, 워커 환경, 저장 중단 시 복구·중복 과금 방지, 미완료 응답 정산, 원고 복구 보존을 검증한다. 기존 테스트의 assertion은 변경하지 않았다.

`BookBuilder` 안에는 요청·연구·집필 정책이 아직 함께 있다. 다음 분리 작업에서는 체크포인트와 정산의 실행 순서를 별도로 검증해야 한다. `word_export.py`와 `spread_word.py`는 기존 private 렌더링 함수를 지연 import로 공유한다. 공유 렌더링 계층으로 옮길 수 있지만 이번에는 조판 동작 보존을 우선했다. 단계명 기반 캐시 키, JSON 작업 파일, 두 단계의 웹 프로세스 실행도 기존 계약을 유지했으며 별도의 후속 개선 대상이다.

## 변경 파일과 검증 결과

새 파일 8개:

```text
modules/docs/config.py
modules/docs/engine.py
modules/docs/cli.py
modules/docs/publishing.py
modules/docs/storage.py
core/openai/usage_standalone.py
tests/test_docs_architecture.py
docs/DOCS_ARCHITECTURE.md
```

구조를 변경한 기존 파일 13개:

```text
core/openai/usage_textbooks.py
modules/docs/bibliography.py
modules/docs/book_versions.py
modules/docs/equation_engine.py
modules/docs/image_assets.py
modules/docs/legacy_import.py
modules/docs/main.py
modules/docs/math_integrity.py
modules/docs/original_sources.py
modules/docs/pptx_export.py
modules/docs/spread_word.py
modules/docs/web_worker.py
modules/docs/word_export.py
```

수정 전부터 있던 전체 저장소 포맷 검사 실패를 해결하기 위해 아래 45개 파일은 포맷만 정리했다. 모두 `HEAD`의 Python AST와 동일하며 기존 테스트 assertion도 그대로다.

```text
core/body_limit.py
core/database/schema_base.py
core/lti/routes.py
core/openai/usage_imports.py
core/openai/usage_responses.py
core/openai/web_search.py
core/security_headers.py
modules/credentials/providers.py
modules/credentials/routes.py
modules/docs/pptx_options.py
modules/docs/reference_uploads.py
modules/docs/web.py
modules/docs/web_progress.py
modules/docs/web_usage.py
modules/lecture/planner.py
modules/lecture/review.py
modules/lecture/slide_rendering.py
modules/lecture/slides.py
modules/mentorix_studio/console.py
modules/mentorix_studio/deep_linking.py
modules/mentorix_studio/repository.py
modules/mentorix_studio/routes.py
modules/mentorix_studio/storage.py
modules/mentorix_studio/thumbnails.py
modules/mentorix_studio/views.py
modules/users/routes.py
modules/users/settings_context.py
tests/test_account_settings.py
tests/test_docs_web.py
tests/test_language_reload.py
tests/test_lecture_creation_wizard.py
tests/test_lecture_web_search.py
tests/test_lti_address_presets.py
tests/test_lti_course_discovery.py
tests/test_lti_quiz_management_ui.py
tests/test_lti_settings_tabs.py
tests/test_management_lists.py
tests/test_navigation_groups.py
tests/test_openai_budget.py
tests/test_studio_console_management.py
tests/test_studio_console_tabs.py
tests/test_studio_lti_i18n.py
tests/test_textbook_exports.py
tests/test_textbook_slide_count.py
tests/test_textbook_usage.py
```

단계별 관련 기존 테스트는 각각 **74 passed**, 신규 회귀 테스트는 **16 passed**였다. 최종 전체 검증은 **468 passed, 6 warnings (143.15s)**였다. 경고는 이번 구조 변경과 관계없는 Pillow `Image.getdata()` 사용에서 발생했다. `ruff format --check .`, `ruff check .`, `git diff --check`도 통과했다.

검증은 설치된 `ditto` Python 환경을 사용했다. 이 샌드박스에서는 SQLite 스레드의 asyncio 깨우기가 전달되지 않는 문제가 최소 예제에서도 재현됐다. 저장소를 변경하지 않고 `/tmp/docs-refactor-test-runtime/sitecustomize.py`에서 selector의 대기 시간을 최대 1ms로 제한해 이벤트 루프를 깨워 전체 테스트를 실행했다. 테스트나 비용 처리 로직을 대체하지 않았다. 실행 명령은 다음과 같다.

```bash
PATH=/u2a/ai_prof_lite/miniforge3/envs/ditto/bin:$PATH \
PYTHONPATH=/tmp/docs-refactor-test-runtime pytest -q
```

자동 commit, push, merge는 수행하지 않았다.
