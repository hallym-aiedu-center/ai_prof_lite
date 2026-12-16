"""Shared limits for a user's total PPTX slide count, including the cover."""

MIN_SLIDES = 2
MAX_SLIDES = 100


def validate_slide_count(value: int | None) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not MIN_SLIDES <= value <= MAX_SLIDES:
        raise ValueError(
            f"PPTX 슬라이드 수는 표지를 포함해 {MIN_SLIDES}~{MAX_SLIDES} 사이의 정수로 입력하세요."
        )
    return value


def parse_slide_count(value: str) -> int | None:
    value = value.strip()
    if not value:
        return None
    if not value.isdecimal() or len(value) > 3:
        raise ValueError(
            f"PPTX 슬라이드 수는 {MIN_SLIDES}~{MAX_SLIDES} 사이의 정수로 입력하세요."
        )
    return validate_slide_count(int(value))
