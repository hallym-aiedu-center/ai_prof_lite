"""Non-fabricating pedagogical completeness review (advisory, not fact checking)."""

from __future__ import annotations
import json
import re
from pathlib import Path

LONG_SECTIONS = {
    "learning_objectives": r"학습\s*목표|learning objectives",
    "prerequisites": r"(?:선수|선행)\s*(?:지식|개념)|prerequisites",
    "worked_examples": r"풀이\s*예제|예제|worked example",
    "practice_labs": r"실습|experiment|lab",
    "lab_submissions": r"제출물|제출\s*항목|deliverable",
    "assessment": r"평가\s*(?:기준|루브릭)|채점\s*기준|rubric",
    "misconceptions": r"흔한\s*오류|오개념|pitfall|common mistakes",
    "summary": r"핵심\s*정리|요약|summary",
    "questions": r"연습\s*문제|학습\s*점검|자가\s*점검|quiz|exercises",
}
SHORT_SECTIONS = {
    "learning_objectives": LONG_SECTIONS["learning_objectives"],
    "core_concepts": r"핵심\s*개념|개념|핵심\s*정리|key concepts",
    "review_questions": r"자가\s*점검|복습\s*문제|학습\s*점검|연습\s*문제|quiz",
}


def analyze_teaching(markdown: str, edition: str = "long") -> dict:
    rules = LONG_SECTIONS if edition == "long" else SHORT_SECTIONS
    headings = "\n".join(re.findall(r"(?m)^#{2,4}\s+(.+)$", markdown))
    # Section labels only: the presence of a word in prose doesn't satisfy the check.
    checks = {
        name: bool(re.search(pattern, headings, re.IGNORECASE))
        for name, pattern in rules.items()
    }
    chapters = re.findall(r"(?m)^#\s+(?:제\s*\d+\s*장|Chapter\s+\d+)", markdown)
    return {
        "edition": edition,
        "chapter_count": len(chapters),
        "heading_checks": checks,
        "missing_sections": [k for k, ok in checks.items() if not ok],
        "advisory_only": True,
        "note": "목차의 교육 구성요소 존재 여부만 점검하며 정확성, 평가기준 적절성, 실습 재현성을 보장하지 않습니다.",
    }


def save_report(folder: Path, markdown: str, edition: str, filename: str):
    checked, augmented = add_generic_rubric(markdown, edition)
    report = analyze_teaching(checked, edition)
    report["common_rubric_appended_in_word"] = augmented
    (folder / filename).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


COMMON_RUBRIC = """## 공통 실습 제출물과 평가 기준(권장 · 총 100점)

다음 양식은 수업 운영자가 실습별 기준에 맞게 조정하는 **공통 채점 틀**이다. 정답으로 제시된 관찰값과 실제 실행값은 구별해 제출한다.

**제출물**: (1) 실행 가능한 코드 또는 명령어, (2) Python·운영체제 버전과 실행 조건, (3) 실행 로그·표·스크린샷 중 확인 가능한 결과, (4) 기대 결과와 실제 관찰값의 차이 및 해석.

| 평가 항목 | 배점 | 확인 기준 |
|---|---:|---|
| 개념 이해 | 30점 | 사용한 개념과 가정을 정확히 설명한다. |
| 구현·재현 | 30점 | 실행 방법과 입력 조건을 명시하고 절차를 재현할 수 있다. |
| 관찰·분석 | 25점 | 실제 관찰값을 기록하고 차이·오류를 근거로 해석한다. |
| 제출물 명료성 | 15점 | 코드, 환경, 출력, 결론을 체계적으로 구분해 제출한다. |

> 이 표는 실습별 상세 채점표가 없는 기존 원고를 위한 편집용 공통 기준이며, 교과목별 공식 평가 기준을 대신하지 않는다.
"""


def add_generic_rubric(markdown: str, edition: str = "long") -> tuple[str, bool]:
    """Append a transparently labeled, content-neutral rubric to old long chapters.

    Never invent domain facts, sample outputs or fabricated lab outcomes.
    No rubric for student handouts or chapters without an actual lab heading.
    """
    if edition != "long":
        return markdown, False
    chapters = re.split(r"(?m)(?=^#\s+(?:제\s*\d+\s*장|Chapter\s+\d+))", markdown)
    added = False
    parts = []
    for section in chapters:
        heads = "\n".join(re.findall(r"(?m)^#{2,4}\s+(.+)$", section))
        has_lab = bool(re.search(r"(?im)^.{0,20}(?:실습\s*\d*|lab\s*\d*)", heads))
        has_rubric = bool(re.search(r"(?:평가\s*기준|채점\s*기준|rubric)", heads, re.I))
        if has_lab and not has_rubric:
            section = section.rstrip() + "\n\n" + COMMON_RUBRIC + "\n"
            added = True
        parts.append(section)
    return "".join(parts), added
