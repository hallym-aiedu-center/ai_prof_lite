"""Recover authored manuscripts and publish the existing DOCX/PPTX editions.

Exporters are loaded lazily. Publishing never imports the CLI, and it passes
any accounting adapter unchanged to text planning and image generation.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from modules.docs.language_control import UI
from modules.docs.storage import save_text, save_json
from modules.docs.web_progress import record_progress


def recover_book_from_saved_chapters(output_dir: Path, topic: str) -> Path:
    """Recover paid chapter drafts after a citation-only publishing rejection.

    Safe: no OpenAI calls, never overwrites existing book.md or saved drafts.
    Draft text is explicitly marked as unreviewed in the sidecar report, not
    silently promoted as an approved published edition.
    """
    out = Path(output_dir)
    path = out / "book.md"
    if path.exists():
        return path
    finished = {int(p.name[8:10]): p for p in out.glob("chapter_[0-9][0-9].md")}
    drafts = {int(p.name[8:10]): p for p in out.glob("chapter_[0-9][0-9]_draft.md")}
    present = sorted(set(finished) | set(drafts))
    if not present:
        raise FileNotFoundError(
            f"{path} 파일과 복구 가능한 chapter_XX_draft.md가 없습니다."
        )
    if present != list(range(1, present[-1] + 1)):
        raise ValueError(
            "저장된 장 번호에 누락이 있어 자동 복구하지 않습니다: " + str(present)
        )
    selected = [finished.get(i) or drafts[i] for i in present]
    sections = ["# " + topic.strip()]
    sections.extend(p.read_text(encoding="utf-8").strip() for p in selected)
    save_text(path, "\n\n".join(sections))
    report = {
        "status": "recovered_from_saved_chapters",
        "files": [p.name for p in selected],
        "draft_files": [p.name for p in selected if p.name.endswith("_draft.md")],
        "additional_api_calls": 0,
        "editorial_note": "초안만 존재한 장은 AI 검수 이전 상태일 수 있습니다. 학생에게 배포하기 전에 수동 교열하세요.",
    }
    save_json(out / "recovery_from_saved_chapters.json", report)
    print(
        "[무과금 복구] 기존 저장된 장 원고로 book.md를 구성했습니다. "
        "초안은 배포 전 반드시 검수하세요. 추가 API 호출 없음."
    )
    return path


def publish_word(
    output_dir: Path,
    *,
    topic: str,
    audience: str,
    author: str | None,
    image_mode: str,
    image_model: str,
    client: Any | None,
    language: str = "ko",
    edition: str = "both",
    layout: str = "classic",
    output_format: str = "docx",
    pptx_slide_count: int | None = None,
    accounting=None,
) -> Path:
    """Build Word and/or PowerPoint editions from the same authored manuscripts."""
    from modules.docs.image_assets import prepare_images
    from modules.docs.word_export import export_docx
    from modules.docs.teaching_quality import save_report
    from modules.docs.bibliography import write_bibliography_audit

    if output_format not in ("docx", "pptx", "both"):
        raise ValueError("출력 형식은 docx, pptx, both 중 하나여야 합니다.")
    if output_format in ("pptx", "both"):
        from modules.docs.pptx_export import export_pptx
        from modules.docs.pptx_options import validate_slide_count

        validate_slide_count(pptx_slide_count)
        if client is None:
            raise ValueError(
                "PPTX 슬라이드 이미지 생성에는 OpenAI API 클라이언트가 필요합니다."
            )

    book_md = recover_book_from_saved_chapters(output_dir, topic)
    outline_path = output_dir / "outline.json"
    if outline_path.exists():
        outline = json.loads(outline_path.read_text(encoding="utf-8"))
    else:
        # Fallback if an older output directory has no outline.json.
        from modules.docs.word_export import _is_chapter_heading

        headings = re.findall(
            r"^#\s+([^\n]+)", book_md.read_text(encoding="utf-8"), re.M
        )
        chapters = [h for h in headings if _is_chapter_heading(h)]
        outline = {
            "title": topic,
            "chapters": [{"title": ch, "objective": ""} for ch in chapters],
        }
    # After translating an existing book, the saved outline may still be in its
    # original language. Use the current Markdown headings for cover and figures.
    headings = re.findall(r"^#\s+([^\n]+)$", book_md.read_text(encoding="utf-8"), re.M)
    if headings:
        outline["title"] = headings[0].strip()
    from modules.docs.word_export import _is_chapter_heading

    chapter_titles = [h.strip() for h in headings[1:] if _is_chapter_heading(h)]
    if chapter_titles and len(chapter_titles) == len(outline.get("chapters", [])):
        for ch, title_text in zip(outline["chapters"], chapter_titles):
            ch["title"] = title_text
    image_map = {}
    if output_format in ("docx", "both"):
        record_progress(output_dir, "images")
        image_map = prepare_images(
            output_dir,
            topic,
            outline,
            image_mode,
            client,
            image_model,
            language=language,
            accounting=accounting,
        )
        record_progress(output_dir, "images", "completed")
    if output_format == "docx":
        record_progress(output_dir, "export")
    sources_file = output_dir / "sources.json"
    stored_sources = (
        json.loads(sources_file.read_text(encoding="utf-8"))
        if sources_file.exists()
        else []
    )
    if edition not in ("short", "long", "both"):
        raise ValueError("edition 값은 short, long, both 중 하나여야 합니다.")
    if edition in ("short", "both") and not (output_dir / "book_short.md").exists():
        from modules.docs.book_versions import derive_short_without_api

        short_text = derive_short_without_api(book_md.read_text(encoding="utf-8"))
        save_text(output_dir / "book_short.md", short_text)
        print("[안내] 요약판 원고가 없어 API 호출 없는 핵심 발췌판을 생성했습니다.")
    if edition in ("short", "both"):
        # Existing jobs from v4 may contain a saved, invalid AI short edition.
        # Never publish its invented formula even when --word-only is used.
        from modules.docs.math_integrity import new_equations
        from modules.docs.book_versions import derive_short_without_api

        short_path = output_dir / "book_short.md"
        invalid = new_equations(
            book_md.read_text(encoding="utf-8"), short_path.read_text(encoding="utf-8")
        )
        if invalid:
            import shutil

            backup = output_dir / "book_short.before_formula_recovery.md"
            if not backup.exists():
                shutil.copy2(short_path, backup)
            repaired = derive_short_without_api(book_md.read_text(encoding="utf-8"))
            if new_equations(book_md.read_text(encoding="utf-8"), repaired):
                raise ValueError(
                    "요약판 수식 자동 복구에 실패했습니다. 상세판 원본은 보존했습니다."
                )
            save_text(short_path, repaired)
            print(
                "[자동 복구] 기존 요약판의 변형 수식을 발견했습니다. "
                "원문 수식 그대로 발췌형 요약판으로 대체했습니다(추가 API 호출 없음)."
            )
    # Produce instructor-only solution files; student Word exports always strip them.
    from modules.docs.student_exercises import split_student_teacher

    answer_keys = []
    for input_name, label in (("book.md", "long"), ("book_short.md", "short")):
        if label == "long" and edition not in ("long", "both"):
            continue
        if label == "short" and edition not in ("short", "both"):
            continue
        src = output_dir / input_name
        if not src.exists():
            continue
        student_text, answer_text = split_student_teacher(
            src.read_text(encoding="utf-8")
        )
        # Keep the authored Markdown untouched and print a sanitized student document.
        if answer_text:
            key = output_dir / f"answer_key_{label}.md"
            save_text(key, answer_text)
            answer_keys.append((key, label))
    if edition in ("long", "both"):
        if output_format in ("docx", "both"):
            dest = output_dir / "textbook_long.docx"
            export_docx(
                book_md,
                dest,
                title=outline.get("title") or topic,
                audience=audience,
                author=author or UI[language]["author"],
                image_map=image_map,
                language=language,
                edition="long",
                sources=stored_sources,
                layout=layout,
            )
            import shutil

            shutil.copy2(dest, output_dir / "textbook.docx")
        if output_format in ("pptx", "both"):
            dest = export_pptx(
                book_md,
                output_dir / "textbook_long.pptx",
                title=outline.get("title") or topic,
                audience=audience,
                author=author or UI[language]["author"],
                language=language,
                edition="long",
                sources=stored_sources,
                client=client,
                accounting=accounting,
                slide_count=pptx_slide_count,
            )
        if not (output_dir / "book_long.md").exists():
            import shutil

            shutil.copy2(book_md, output_dir / "book_long.md")
        save_report(
            output_dir,
            book_md.read_text(encoding="utf-8"),
            "long",
            "teaching_review_long.json",
        )
        write_bibliography_audit(
            output_dir,
            book_md.read_text(encoding="utf-8"),
            stored_sources,
            language,
            "bibliography_audit_long.json",
        )
        print(f"[교재 상세판] {dest.resolve()}")
    if edition in ("short", "both"):
        if output_format in ("docx", "both"):
            dest = output_dir / "textbook_short.docx"
            export_docx(
                output_dir / "book_short.md",
                dest,
                title=(outline.get("title") or topic)
                + (" — 학생용 복습 노트" if language == "ko" else " (Study Notes)"),
                audience=audience,
                author=author or UI[language]["author"],
                image_map=image_map
                if layout in ("report", "classic", "spread")
                else {},
                language=language,
                edition="short",
                sources=stored_sources,
                layout=layout,
            )
        if output_format in ("pptx", "both"):
            dest = export_pptx(
                output_dir / "book_short.md",
                output_dir / "textbook_short.pptx",
                title=(outline.get("title") or topic)
                + (" — 학생용 복습 노트" if language == "ko" else " (Study Notes)"),
                audience=audience,
                author=author or UI[language]["author"],
                language=language,
                edition="short",
                sources=stored_sources,
                client=client,
                accounting=accounting,
                slide_count=pptx_slide_count if edition == "short" else None,
            )
        short_content = (output_dir / "book_short.md").read_text(encoding="utf-8")
        save_report(output_dir, short_content, "short", "teaching_review_short.json")
        write_bibliography_audit(
            output_dir,
            short_content,
            stored_sources,
            language,
            "bibliography_audit_short.json",
        )
        print(f"[교재 학생용 복습판] {dest.resolve()}")
    if output_format in ("pptx", "both"):
        record_progress(output_dir, "pptx", "completed")
        record_progress(output_dir, "export")
    for key, label in answer_keys if output_format in ("docx", "both") else []:
        instructor_dest = output_dir / f"instructor_answers_{label}.docx"
        export_docx(
            key,
            instructor_dest,
            title="교수자용 정답 및 해설",
            audience="교수자 전용",
            author=author or UI[language]["author"],
            image_map={},
            language=language,
            edition=label,
            sources=[],
            layout=layout,
            instructor=True,
        )
        print(f"[별도 교수자용 정답] {instructor_dest.resolve()}")
    record_progress(output_dir, "export", "completed")
    if accounting:
        accounting.write_usage_summary()
    return dest
