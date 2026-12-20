"""Localize persisted lecture progress without changing queue/DB status values."""

import re

from core.lang.loader import translate

_STATES = {"queued", "running", "completed", "failed", "cancelled", "awaiting_review"}
_MESSAGES = {
    "강의 구성과 퀴즈 생성 중": "plan",
    "슬라이드 시각자료 생성 중": "images",
    "PPT와 슬라이드 생성 중": "slides",
    "설명 음성 생성 중": "narration",
    "슬라이드 영상 생성 중": "timeline",
    "Ditto TalkingHead 생성 중": "avatar",
    "최종 강의 영상 합성 중": "compose",
    "Moodle 배포 중": "deploy",
    "PPT 검토 대기 중 · 승인하면 영상 생성을 이어갑니다.": "review",
    "강의 생성이 완료되었습니다.": "completed",
    "작업이 중단되었습니다.": "failed",
    "작업 대기 중": "queued",
    "작업 대기 중 · 저장된 단계부터 재개합니다.": "resume",
    "검토 반영 · 작업 재개 대기 중": "resume",
    "PPT 승인 · 작업 재개 대기 중": "resume",
    "PPT 승인 · 영상 생성 재개 대기 중": "resume",
    "앱 재시작 · 저장된 단계부터 재개 대기 중": "resume",
    "재시도 대기 중": "retry",
    "워커 연결이 끊겨 재시도합니다.": "retry",
    "워커 중단 후 최대 시도 횟수를 초과했습니다.": "retry_exhausted",
    "사용자가 대기 중인 작업을 취소했습니다.": "cancelled",
}


def lecture_status_label(status: str, language: str) -> str:
    key = status if status in _STATES else "unknown"
    return translate(f"lectures.status.{key}", language)


def lecture_status_message(status: str, message: str | None, language: str) -> str:
    if message:
        key = _MESSAGES.get(message)
        if key:
            return translate(f"lectures.progress.{key}", language)
        if message.startswith("강의 시간이 부족해 설명을 보강하는 중"):
            duration = re.search(
                r"\((\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)분, (\d+)/(\d+)회\)", message
            )
            if duration:
                actual, target, attempt, maximum = duration.groups()
                return translate(
                    "lectures.progress.expand_detail",
                    language,
                    actual=actual,
                    target=target,
                    attempt=attempt,
                    maximum=maximum,
                )
            return translate("lectures.progress.expand", language)
        # Preserve unknown diagnostics in Korean; other locales show a useful
        # state label instead of a raw untranslated worker message.
        if language == "ko":
            return message
    return lecture_status_label(status, language)
