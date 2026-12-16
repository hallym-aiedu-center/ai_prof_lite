"""Deterministic, editable-project-friendly textbook illustrations and optional GPT Image assets."""

from __future__ import annotations

import os
import re
import hashlib

import json
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from modules.docs.language_control import UI, resolve_language

INK = "#15294A"
MUTED = "#627189"
TEAL = "#078E9D"
GOLD = "#E5AC41"
BG = "#F5F9FC"


def _font(size: int, bold: bool = False):
    paths = [
        "C:/Windows/Fonts/malgunbd.ttf" if bold else "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/NanumGothicBold.ttf"
        if bold
        else "C:/Windows/Fonts/NanumGothic.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"
        if bold
        else "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
        if bold
        else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                pass
    return ImageFont.load_default()


def _fitted_font(draw, text, max_width, *, requested=33, bold=True):
    size = requested
    while size > 17:
        font = _font(size, bold)
        if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
            return font
        size -= 2
    return _font(17, bold)


def _centered(draw, bounds, text, font, color):
    x0, y0, x1, y1 = bounds
    bb = draw.textbbox((0, 0), text, font=font)
    draw.text(
        (
            int((x0 + x1 - (bb[2] - bb[0])) / 2),
            int((y0 + y1 - (bb[3] - bb[1])) / 2) - bb[1],
        ),
        text,
        fill=color,
        font=font,
    )


def _card(draw, xy, label, *, fill="#FFFFFF", accent=TEAL, subtitle=""):
    x0, y0, x1, y1 = xy
    draw.rounded_rectangle((x0 + 5, y0 + 9, x1 + 5, y1 + 9), 23, fill="#DDE9F0")
    draw.rounded_rectangle(xy, 23, fill=fill, outline="#D7E3ED", width=3)
    draw.rounded_rectangle((x0, y0, x0 + 9, y1), 4, fill=accent)
    font = _fitted_font(draw, label, (x1 - x0) - 36, requested=33)
    _centered(
        draw,
        (x0 + 17, y0 + 9, x1 - 10, y1 - 22 if subtitle else y1 - 5),
        label,
        font,
        INK,
    )
    if subtitle:
        font = _fitted_font(draw, subtitle, (x1 - x0) - 16, requested=21, bold=False)
        _centered(draw, (x0 + 8, y1 - 51, x1 - 5, y1 - 14), subtitle, font, MUTED)


def _arrow(draw, start, end, color=TEAL, width=6):
    draw.line([start, end], fill=color, width=width)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    length = 17
    a1 = angle + 2.55
    a2 = angle - 2.55
    draw.polygon(
        [
            end,
            (end[0] + length * math.cos(a1), end[1] + length * math.sin(a1)),
            (end[0] + length * math.cos(a2), end[1] + length * math.sin(a2)),
        ],
        fill=color,
    )


def create_cover_art(dest: Path, language: str = "ko") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (1500, 630), "#E9F3F8")
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(
        (24, 24, 1476, 606), radius=45, fill="#E7F2F7", outline="#D7E7EE", width=3
    )
    for j in range(9):
        x = 140 + j * 150
        y = 200 + int(math.sin(j * 0.8) * 78)
        if j > 0:
            px = 140 + (j - 1) * 150
            py = 200 + int(math.sin((j - 1) * 0.8) * 78)
            d.line((px, py, x, y), fill="#8BBACA", width=8)
        d.ellipse((x - 20, y - 20, x + 20, y + 20), fill=TEAL if j % 3 else INK)
    for x, y, r in [
        (350, 440, 64),
        (570, 400, 44),
        (790, 465, 72),
        (1080, 415, 56),
        (1270, 310, 43),
    ]:
        d.ellipse((x - r, y - r, x + r, y + r), outline="#BBD8E3", width=8)
        d.ellipse((x - 12, y - 12, x + 12, y + 12), fill=GOLD)
    d.rounded_rectangle((955, 68, 1380, 150), radius=24, fill="#FFFFFF")
    caption = UI[resolve_language(language)]["cover_tag"]
    _centered(
        d,
        (975, 76, 1360, 140),
        caption,
        _fitted_font(d, caption, 365, requested=29),
        INK,
    )
    im.save(dest)
    return dest


def create_chapter_diagram(
    dest: Path, topic: str, chapter: int, chapter_title: str, language: str = "ko"
) -> tuple[Path, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    labels = UI[resolve_language(language)]
    # Avoid repeating an identical architecture drawing across a long textbook.
    rag = chapter == 1 and (("RAG" in topic.upper()) or ("검색 증강" in topic))
    im = Image.new("RGB", (1600, 825), BG)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(
        (20, 20, 1580, 805), radius=35, fill="#FFFFFF", outline="#DAE7F0", width=4
    )
    if rag:
        d.text(
            (80, 56),
            "RAG  |  Retrieval-Augmented Generation",
            font=_font(42, True),
            fill=INK,
        )
        d.text((80, 121), labels["rag_sub"], font=_font(26), fill=MUTED)
        tops = labels["rag_top"]
        bottoms = labels["rag_bottom"]
        for j, (a, b) in enumerate(tops):
            x = 77 + j * 385
            _card(
                d, (x, 215, x + 293, 350), a, subtitle=b, accent=INK if j == 3 else TEAL
            )
            if j < 3:
                _arrow(d, (x + 303, 285), (x + 371, 285), INK)
        for j, (a, b) in enumerate(bottoms):
            x = 77 + j * 385
            _card(
                d,
                (x, 548, x + 293, 685),
                a,
                subtitle=b,
                accent=GOLD if j == 3 else TEAL,
            )
            if j < 3:
                _arrow(d, (x + 303, 615), (x + 371, 615), TEAL)
        d.line(
            [(1370, 359), (1370, 450), (593, 450), (593, 534)],
            fill=TEAL,
            width=6,
            joint="curve",
        )
        _arrow(d, (593, 510), (593, 534), TEAL)
        d.rounded_rectangle((955, 401, 1135, 450), radius=18, fill="#E7F7F9")
        _centered(d, (956, 403, 1130, 449), labels["evidence"], _font(25, True), TEAL)
        cap = labels["rag_caption"]
    else:
        d.text((80, 62), labels["learning_map"], font=_font(39, True), fill=INK)
        d.text(
            (80, 120),
            f"{chapter:02d}  {chapter_title[:35]}",
            font=_font(29),
            fill=MUTED,
        )
        cards = labels["learning_cards"]
        for j, (a, b) in enumerate(cards):
            x = 77 + j * 385
            _card(
                d, (x, 305, x + 293, 510), a, subtitle=b, accent=INK if j == 0 else TEAL
            )
            if j < 3:
                _arrow(d, (x + 306, 407), (x + 368, 407))
        cap = labels["learn_caption"]
    d.text((81, 751), labels["cover_tag"], font=_font(20), fill=MUTED)
    im.save(dest)
    return dest, cap


def create_os_concept_diagram(
    dest: Path, kind: str = "process", language: str = "ko"
) -> tuple[Path, str]:
    """Conceptual diagrams for an introductory OS chapter, not runtime traces."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    ko = resolve_language(language) == "ko"
    im = Image.new("RGB", (1600, 700), BG)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(
        (22, 22, 1578, 677), radius=32, fill="white", outline="#D9E5EC", width=3
    )
    if kind == "process":
        d.text(
            (70, 55),
            "PROCESS STATE  /  프로세스 상태 전이"
            if ko
            else "PROCESS STATE TRANSITIONS",
            font=_font(41, True),
            fill=INK,
        )
        nodes = [
            ((85, 230, 420, 385), "준비" if ko else "Ready", "READY"),
            ((625, 230, 960, 385), "실행" if ko else "Running", "RUNNING"),
            ((1165, 230, 1500, 385), "대기" if ko else "Waiting", "WAITING"),
        ]
        for xy, title, sub in nodes:
            _card(d, xy, title, subtitle=sub, accent=TEAL if sub != "RUNNING" else INK)
        _arrow(d, (430, 273), (610, 273), TEAL)
        _arrow(d, (610, 338), (430, 338), INK)
        _arrow(d, (974, 270), (1150, 270), TEAL)
        d.line((1330, 397, 1330, 516, 250, 516, 250, 403), fill=TEAL, width=6)
        _arrow(d, (250, 432), (250, 403), TEAL)
        txt = [
            ("디스패치", "선점·양보", "입출력 대기", "사건 완료")
            if ko
            else ("Dispatch", "Preemption", "Wait for event", "Event completed")
        ][0]
        d.text((458, 205), txt[0], font=_font(23), fill=MUTED)
        d.text((462, 351), txt[1], font=_font(23), fill=MUTED)
        d.text((986, 205), txt[2], font=_font(23), fill=MUTED)
        d.text((745, 527), txt[3], font=_font(23), fill=MUTED)
        d.text(
            (79, 601),
            (
                "교육용 3상태 모델 · 실제 커널의 전체 상태를 표현하지 않음"
                if ko
                else "Simplified three-state model; not an exhaustive kernel state machine"
            ),
            font=_font(22),
            fill=MUTED,
        )
        caption = (
            "프로세스의 교육용 상태 전이: 준비·실행·대기"
            if ko
            else "Simplified process-state transitions"
        )
    else:
        d.text(
            (73, 56),
            "VIRTUAL MEMORY  /  가상 주소 변환"
            if ko
            else "VIRTUAL ADDRESS TRANSLATION",
            font=_font(41, True),
            fill=INK,
        )
        items = (
            [
                ("가상 주소", "VPN | offset"),
                ("주소 변환", "TLB / 페이지 테이블"),
                ("물리 프레임", "PFN"),
                ("물리 주소", "PFN | offset"),
            ]
            if ko
            else [
                ("Virtual address", "VPN | offset"),
                ("Translation", "TLB / page table"),
                ("Frame number", "PFN"),
                ("Physical address", "PFN | offset"),
            ]
        )
        for j, (a, b) in enumerate(items):
            x = 70 + j * 380
            _card(
                d, (x, 253, x + 285, 439), a, subtitle=b, accent=INK if j == 0 else TEAL
            )
            if j < 3:
                _arrow(d, (x + 293, 346), (x + 370, 346), TEAL)
        caution = (
            "TLB 실패 ≠ 페이지 폴트   |   페이지 부재·권한 위반은 별도 처리 경로를 거친다"
            if ko
            else "TLB miss is not necessarily a page fault; absent or protected pages require separate handling"
        )
        d.rounded_rectangle((90, 522, 1510, 590), radius=18, fill="#EAF5F7")
        _centered(
            d,
            (96, 524, 1502, 588),
            caution,
            _fitted_font(d, caution, 1380, requested=27, bold=False),
            INK,
        )
        caption = (
            "가상 주소 변환의 개념적 단계(TLB 실패와 페이지 폴트 구분)"
            if ko
            else "Simplified address translation and TLB-miss distinction"
        )
    im.save(dest)
    return dest, caption


# --- Section-aware AI illustration pipeline (no subject-name branching) ---

_SECTION = re.compile(r"(?m)^##\s+(.+?)\s*$")
_CHAPTER = re.compile(
    r"(?im)^#\s+(?:제\s*\d+\s*장|Chapter\s+\d+\b|第\s*\d+\s*장).*?$", re.I
)
_SKIP = re.compile(
    r"목차|차례|학습\s*목표|연습\s*문제|참고\s*문헌|요약|평가\s*기준|과제\s*제출|복습|수업\s*안내",
    re.I,
)


def _chapter_sections(book_text: str, chapter_index: int) -> list[dict]:
    heads = list(_CHAPTER.finditer(book_text))
    if chapter_index > len(heads):
        return []
    start = heads[chapter_index - 1].end()
    stop = (
        heads[chapter_index].start() if chapter_index < len(heads) else len(book_text)
    )
    body = book_text[start:stop]
    markers = list(_SECTION.finditer(body))
    sections = []
    for j, h in enumerate(markers):
        title = h.group(1).strip()
        if _SKIP.search(title):
            continue
        end = markers[j + 1].start() if j + 1 < len(markers) else len(body)
        raw = body[h.end() : end]
        # No code/table rows/URLs in an image planner's content sample.
        clean = re.sub(r"(?ms)^\s*(```|~~~).*?^\s*\1[^\n]*$", " ", raw)
        clean = re.sub(r"(?m)^\s*\|.*$", " ", clean)
        clean = re.sub(r"https?://\S+", " ", clean)
        clean = re.sub(r"[#*`]+", " ", clean)
        clean = re.sub(r"\s+", " ", clean).strip()
        if len(clean) < 75:
            continue
        m = re.match(r"^(\d+(?:\.\d+)+)\b", title)
        sections.append(
            {
                "id": m.group(1) if m else title,
                "heading": title,
                "content": clean[:1200],
            }
        )
    return sections


def _extract_plans(response, selected: list[dict]) -> list[dict]:
    raw = (
        response.output_text
        if hasattr(response, "output_text")
        else response["output_text"]
    )
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    obj = json.loads(raw)
    items = obj.get("figures")
    if not isinstance(items, list):
        raise ValueError("이미지 기획 결과에 figures 배열이 없습니다.")
    by_id = {str(x.get("id")): x for x in items if isinstance(x, dict)}
    plans = []
    for item in selected:
        fig = by_id.get(item["id"])
        if not fig:
            raise ValueError(f"절 {item['id']}의 개별 이미지 기획이 없습니다.")
        brief = str(fig.get("visual_brief", "")).strip()
        if len(brief) < 70:
            raise ValueError(f"절 {item['id']}의 이미지 기획이 지나치게 짧습니다.")
        plans.append(
            {
                **item,
                "visual_brief": brief,
                "composition": str(fig.get("composition", "")).strip(),
                "caption": str(fig.get("caption") or item["heading"]).strip()[:140],
            }
        )
    briefs = [re.sub(r"\s+", " ", x["visual_brief"]).casefold() for x in plans]
    if len(briefs) != len(set(briefs)):
        raise ValueError("이미지 기획 결과에서 동일한 장면 설명이 반복되었습니다.")
    return plans


def _plan_images(
    client,
    out: Path,
    chapter: int,
    title: str,
    selected: list[dict],
    model: str,
    accounting=None,
) -> list[dict]:
    """One text-planning call per chapter; individually detailed visual briefs per section."""
    fingerprint = hashlib.sha256(
        json.dumps(
            {"title": title, "selected": selected, "model": model},
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    ).hexdigest()[:16]
    plan_path = out / f"chapter_{chapter:02d}_figure_plan_{fingerprint}.json"
    if plan_path.is_file():
        return json.loads(plan_path.read_text(encoding="utf-8"))["figures"]
    instructions = (
        "You are an expert scientific textbook illustrator and visual art director. "
        "Plan exactly ONE technical illustration for EACH provided section; never a screenshot, "
        "table, chart of text, generic infographic, repeated four-card grid, or decorative icon collection. "
        "Every section needs a DIFFERENT camera/layout/composition appropriate to the actual mechanism. "
        "Choose among cutaway, architecture, process timeline, memory map, component interaction, "
        "annotated hardware rendering, sequence/state diagram; don't force a type if incorrect. "
        "Ground every component, direction and relationship in the supplied section excerpt; "
        "never invent technical facts. Exclude instructions for image text and labels because captions "
        "will be set in Word. Avoid decorative books, people, gear icons and random arrows unless essential. "
        "For each section return detailed English visual_brief (90-180 words) and composition "
        "(specific spatial placement and hierarchy), plus concise Korean caption. "
        'Reply with JSON only: {"figures":[{"id":"exact given id","visual_brief":"...","composition":"...","caption":"..."}]}.'
    )
    payload = {"chapter": chapter, "title": title, "sections": selected}
    kwargs = {
        "model": model,
        "instructions": instructions,
        "input": json.dumps(payload, ensure_ascii=False),
    }
    response = (
        accounting.create_response(
            f"제{chapter}장 이미지 기획", client, kwargs, key=plan_path.stem
        )
        if accounting
        else client.responses.create(**kwargs)
    )
    plans = _extract_plans(response, selected)
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(
        json.dumps(
            {"fingerprint": fingerprint, "planner_model": model, "figures": plans},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return plans


def _image_prompt(topic: str, plan: dict) -> str:
    return (
        "Create one premium technical textbook illustration (landscape 3:2) as a highly "
        "polished editorial diagram with elegant isometric/2.5D materials where applicable. "
        "High clarity, crisp components, purposeful technical detail, strong focal hierarchy, "
        "clean white print-friendly background, sophisticated cobalt/teal/gold accents. "
        "NOT a generic infographic, no repeated card grids, no floating random icon collage, "
        "no decorative book/pencil/lightbulb motifs, no charts or tables. "
        "Do not draw any text, letters, digits, logo or watermarks inside the image. "
        "Do not fabricate component types or sequences not stated in the provided brief. "
        "Keep the main mechanism large with tight usable framing (no excessive empty border). "
        f"Textbook subject: {topic}. Section: {plan['heading']}. "
        f"Technical illustration brief: {plan['visual_brief']} "
        f"Required image composition: {plan['composition']}"
    )


def _render_ai_image(
    client, dest: Path, prompt: str, image_model: str, accounting=None
) -> Path:
    if dest.is_file() and dest.stat().st_size > 5000:
        return dest
    quality = os.environ.get("TEXTBOOK_IMAGE_QUALITY", "high")
    kwargs = {
        "model": image_model,
        "prompt": prompt,
        "size": "1536x1024",
        "quality": quality,
    }
    result = (
        accounting.generate_image(client, dest, **kwargs)
        if accounting
        else client.images.generate(**kwargs)
    )
    b64 = result.data[0].b64_json
    if not b64:
        raise RuntimeError("이미지 API가 b64_json을 반환하지 않았습니다.")
    import base64 as _b64
    from io import BytesIO
    from PIL import Image as _Image

    image = _Image.open(BytesIO(_b64.b64decode(b64)))
    if image.width < 700 or image.height < 450:
        raise RuntimeError(f"이미지 해상도가 낮습니다: {image.size}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(_b64.b64decode(b64))
    return dest


def prepare_images(
    out: Path,
    topic: str,
    outline: dict,
    mode: str,
    client=None,
    image_model: str = "gpt-image-2.5-flare",
    language="ko",
    accounting=None,
) -> dict:
    """Create REAL section-specific AI illustration plans and images; image assets referenced by section anchor."""
    out = Path(out)
    assets = out / "images"
    assets.mkdir(parents=True, exist_ok=True)
    if mode not in ("none", "diagrams", "ai", "both"):
        raise ValueError(f"허용되지 않은 이미지 모드: {mode}")
    if mode in ("ai", "both") and client is None:
        raise ValueError("AI 이미지 모드에서는 API 클라이언트가 필요합니다.")
    if mode in ("diagrams", "both"):
        create_cover_art(assets / "cover_art.png", language=language)
    manuscript = out / "book.md"
    if mode in ("ai", "both") and not manuscript.is_file():
        raise FileNotFoundError(
            f"AI 이미지 계획에는 원고 book.md가 필요합니다: {manuscript}"
        )
    book_text = manuscript.read_text(encoding="utf-8") if manuscript.is_file() else ""
    maximum = min(
        max(int(os.environ.get("TEXTBOOK_AI_FIGURES_PER_CHAPTER", "6")), 1), 12
    )
    planner_model = os.environ.get("IMAGE_PLANNER_MODEL", "gpt-6.1-sol")
    book_images: dict[str, list[dict[str, str]]] = {}
    for i, chapter in enumerate(outline.get("chapters", []), 1):
        specs = []
        ch_title = str(chapter.get("title", f"제{i}장"))
        if mode in ("diagrams", "both"):
            dest, cap = create_chapter_diagram(
                assets / f"chapter_{i:02d}_diagram.png",
                topic,
                i,
                ch_title,
                language=language,
            )
            specs.append(
                {
                    "path": str(dest.resolve()),
                    "caption": cap,
                    "kind": "diagram",
                    "anchor": f"{i}.1",
                    "editions": "long",
                }
            )
        if mode in ("ai", "both"):
            candidates = _chapter_sections(book_text, i)
            if not candidates:
                raise ValueError(
                    f"제{i}장에 이미지로 설명할 본문 절이 없습니다. 원고의 ## 절 제목과 내용을 확인하세요."
                )
            selected = candidates[:maximum]
            plans = _plan_images(
                client, out, i, ch_title, selected, planner_model, accounting=accounting
            )
            for j, plan in enumerate(plans, 1):
                prompt = _image_prompt(topic, plan)
                digest = hashlib.sha256(
                    (image_model + "\n" + prompt).encode("utf-8")
                ).hexdigest()[:12]
                dest = assets / f"chapter_{i:02d}_ai_{j:02d}_{digest}.png"
                prompt_file = assets / (dest.stem + ".prompt.txt")
                prompt_file.write_text(prompt, encoding="utf-8")
                # Never silently publish stale images generated from an old generic prompt.
                _render_ai_image(
                    client, dest, prompt, image_model, accounting=accounting
                )
                specs.append(
                    {
                        "path": str(dest.resolve()),
                        "caption": plan["caption"],
                        "kind": "ai",
                        "anchor": plan["id"],
                        "section_title": plan["heading"],
                        "section_index": j,
                        "editions": "both" if j % 3 == 1 else "long",
                        "prompt_file": str(prompt_file.resolve()),
                    }
                )
        book_images[str(i)] = specs
        print(
            f"[그림 준비] 제{i}장 이미지 {len(specs)}개: "
            + ", ".join(f.get("anchor", "") for f in specs)
        )
    (out / "image_assets.json").write_text(
        json.dumps(
            {
                "mode": mode,
                "image_model": image_model,
                "planner_model": planner_model,
                "chapters": book_images,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return book_images


def create_ai_illustration(
    client,
    dest: Path,
    topic: str,
    chapter_title: str,
    objective: str,
    *,
    image_model: str = "gpt-image-2.5-flare",
) -> Path:
    """Compatibility wrapper for legacy direct calls; prefer prepare_images() planner."""
    prompt = (
        f"Premium technical textbook illustration: {topic}; {chapter_title}. "
        f"Mechanism and constraints: {objective[:850]}. Show a single clearly defined "
        "technical subject, not a chart or generic card collage. No words or letters. "
        "Crisp focal composition, precise relationships, white print-ready background."
    )
    return _render_ai_image(client, Path(dest), prompt, image_model)
