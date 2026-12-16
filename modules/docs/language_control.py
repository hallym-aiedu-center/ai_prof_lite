"""Explicit textbook language policy, localization and conservative script-level QA.

The QA intentionally ignores fenced/inline code, URLs and bibliographic link titles.
It detects suspicious script switching; it is not a universal language classifier.
"""

from __future__ import annotations

import re

ALIASES = {
    "ko": "ko",
    "kr": "ko",
    "korean": "ko",
    "한국어": "ko",
    "한글": "ko",
    "en": "en",
    "english": "en",
    "영어": "en",
    "zh": "zh",
    "cn": "zh",
    "chinese": "zh",
    "中文": "zh",
    "중국어": "zh",
    "ja": "ja",
    "jp": "ja",
    "japanese": "ja",
    "日本語": "ja",
    "일본어": "ja",
    "es": "es",
    "spanish": "es",
    "español": "es",
    "스페인어": "es",
    "fr": "fr",
    "french": "fr",
    "français": "fr",
    "프랑스어": "fr",
    "de": "de",
    "german": "de",
    "deutsch": "de",
    "독일어": "de",
}
NAMES = {
    "ko": "한국어 (Korean)",
    "en": "English",
    "zh": "简体中文 (Simplified Chinese)",
    "ja": "日本語 (Japanese)",
    "es": "Español",
    "fr": "Français",
    "de": "Deutsch",
}

DEFAULT_AUDIENCES = {
    "ko": "컴퓨터공학 학부 2~3학년 및 Python 기초를 아는 개발자",
    "en": "Developers and graduate students familiar with Python basics",
    "zh": "具备 Python 基础的开发人员和研究生",
    "ja": "Pythonの基礎を理解した開発者と大学院生",
    "es": "Desarrolladores y estudiantes de posgrado con conocimientos básicos de Python",
    "fr": "Développeurs et étudiants de master ou doctorat ayant les bases de Python",
    "de": "Entwickler und Studierende mit Python-Grundkenntnissen",
}

UI = {
    "ko": dict(
        book_note="핵심 개념, 수학적 정의, 구현 절차 및 참고문헌을 함께 학습한다.",
        sources="수집된 검색 출처",
        source_note="주요 학술 자료 및 기술 문헌 목록.",
        chapter="제{n}장",
        figure="그림",
        toc="목차",
        toc_note="목차 제목을 클릭하면 해당 절로 이동합니다.",
        cover_tag="실습 중심 기술 교재",
        cover_sub="이론부터 실습까지 단계적으로 학습하는 교재",
        audience="대상 독자",
        author="학습 교재",
        ai_note="학술·기술 학습 자료",
        running="기술 교재",
        footer="기술 교재",
        image="이미지",
        rag_sub="지식 구축과 질의응답 연결 구조",
        rag_top=[
            ("지식 문서", "원천 데이터"),
            ("청크 분할", "문맥 단위"),
            ("임베딩", "벡터 표현"),
            ("벡터 DB", "색인 저장"),
        ],
        rag_bottom=[
            ("사용자 질문", "질의 입력"),
            ("유사도 검색", "관련 청크"),
            ("LLM + 문맥", "답변 생성"),
            ("최종 답변", "근거 확인"),
        ],
        evidence="검색 근거",
        rag_caption="RAG 지식 구축 및 검색 증강 답변 흐름(개념도)",
        learning_map="학습 흐름도",
        learning_cards=[
            ("01 선수 지식", "학습 준비"),
            ("02 핵심 개념", "원리 이해"),
            ("03 구현 실습", "직접 적용"),
            ("04 평가·확장", "이해 확인"),
        ],
        learn_caption="이 장의 학습 순서(학습 흐름도, 기술 아키텍처가 아님)",
        ai_caption="학습 주제를 설명하는 AI 생성 개념 삽화",
    ),
    "en": dict(
        book_note="AI-generated textbook draft. Verify sources, facts and exercises before publishing.",
        sources="Collected references",
        source_note="Automatically collected URLs; verify that each source supports its associated claim.",
        chapter="Chapter {n}",
        figure="Figure",
        toc="Contents",
        toc_note="Click a heading to navigate to that section.",
        cover_tag="Hands-on technical textbook",
        cover_sub="Learn progressively from theory to practical exercises",
        audience="Intended readers",
        author="Learning textbook",
        ai_note="AI-assisted draft · Verification required",
        running="Hands-on technical textbook",
        footer="AI-generated educational draft · Review before distribution",
        image="Image",
        rag_sub="Knowledge preparation and question-answer workflow",
        rag_top=[
            ("Documents", "Source data"),
            ("Chunking", "Text segments"),
            ("Embeddings", "Vector features"),
            ("Vector DB", "Index"),
        ],
        rag_bottom=[
            ("User query", "Question"),
            ("Similarity", "Retrieval"),
            ("LLM + context", "Generation"),
            ("Answer", "Citations"),
        ],
        evidence="Evidence",
        rag_caption="RAG knowledge indexing and grounded answering (conceptual)",
        learning_map="LEARNING MAP",
        learning_cards=[
            ("01 Prerequisites", "Prepare"),
            ("02 Concepts", "Understand"),
            ("03 Practice", "Apply"),
            ("04 Assessment", "Evaluate"),
        ],
        learn_caption="Chapter learning progression (not a system architecture)",
        ai_caption="AI-generated conceptual illustration",
    ),
    "zh": dict(
        book_note="本教材由AI辅助生成。出版前请核实资料、事实及练习。",
        sources="参考资料",
        source_note="以下网址由系统自动收集；请核实其内容是否支持正文论述。",
        chapter="第{n}章",
        figure="图",
        toc="目录",
        toc_note="点击目录项目可跳转至对应章节。",
        cover_tag="技术实践教材",
        cover_sub="循序渐进，从理论到实践",
        audience="适用读者",
        author="学习教材",
        ai_note="AI辅助编写 · 发布前须核验",
        running="技术实践教材",
        footer="AI教材草稿 · 发布前请审核",
        image="图片",
        rag_sub="知识构建与问答流程",
        rag_top=[
            ("知识文档", "原始资料"),
            ("文本分块", "语义单元"),
            ("向量嵌入", "特征表示"),
            ("向量数据库", "索引存储"),
        ],
        rag_bottom=[
            ("用户问题", "输入问题"),
            ("相似度检索", "相关片段"),
            ("LLM与上下文", "生成回答"),
            ("最终回答", "依据核查"),
        ],
        evidence="检索依据",
        rag_caption="RAG知识构建与检索增强问答流程（示意图）",
        learning_map="学习路线图",
        learning_cards=[
            ("01 预备知识", "学习准备"),
            ("02 核心概念", "理解原理"),
            ("03 实践操作", "动手应用"),
            ("04 评估延伸", "巩固知识"),
        ],
        learn_caption="本章学习顺序（非技术架构图）",
        ai_caption="AI生成的概念插图",
    ),
    "ja": dict(
        book_note="本書はAIが生成した教材草稿です。公開前に出典・内容・演習を検証してください。",
        sources="参考文献",
        source_note="自動収集したURLです。各記述と原典の整合性を確認してください。",
        chapter="第{n}章",
        figure="図",
        toc="目次",
        toc_note="目次の項目をクリックすると該当箇所に移動します。",
        cover_tag="実践的な技術教材",
        cover_sub="理論から演習まで段階的に学ぶ",
        audience="対象読者",
        author="学習教材",
        ai_note="AI支援執筆 · 公開前の検証が必要",
        running="実践的な技術教材",
        footer="AI生成教材の草稿 · 公開前に要確認",
        image="画像",
        rag_sub="知識構築と質問応答の流れ",
        rag_top=[
            ("知識文書", "元データ"),
            ("分割処理", "文脈単位"),
            ("埋め込み", "ベクトル化"),
            ("ベクトルDB", "索引保存"),
        ],
        rag_bottom=[
            ("ユーザー質問", "質問入力"),
            ("類似度検索", "関連断片"),
            ("LLMと文脈", "回答生成"),
            ("最終回答", "根拠確認"),
        ],
        evidence="検索根拠",
        rag_caption="RAGの知識構築と検索拡張型応答（概念図）",
        learning_map="学習マップ",
        learning_cards=[
            ("01 前提知識", "準備"),
            ("02 基本概念", "理解"),
            ("03 実装演習", "応用"),
            ("04 評価・発展", "確認"),
        ],
        learn_caption="本章の学習の流れ（システム構成図ではありません）",
        ai_caption="AI生成の概念イラスト",
    ),
    "es": dict(
        book_note="Borrador creado con IA. Verifique fuentes, hechos y ejercicios antes de publicar.",
        sources="Referencias recopiladas",
        source_note="Verifique que las fuentes respalden las afirmaciones.",
        chapter="Capítulo {n}",
        figure="Figura",
        toc="Índice",
        toc_note="Seleccione un título para ir a la sección.",
        cover_tag="Manual técnico práctico",
        cover_sub="De la teoría a la práctica, paso a paso",
        audience="Público destinatario",
        author="Manual de aprendizaje",
        ai_note="Borrador con IA · Requiere revisión",
        running="Manual técnico práctico",
        footer="Borrador educativo generado por IA",
        image="Imagen",
        rag_sub="Preparación del conocimiento y respuestas",
        rag_top=[
            ("Documentos", "Fuentes"),
            ("Fragmentos", "Contexto"),
            ("Embeddings", "Vectores"),
            ("Base vectorial", "Índice"),
        ],
        rag_bottom=[
            ("Consulta", "Pregunta"),
            ("Similitud", "Búsqueda"),
            ("LLM y contexto", "Generación"),
            ("Respuesta", "Evidencias"),
        ],
        evidence="Evidencia",
        rag_caption="Flujo de indexación y respuesta RAG (diagrama conceptual)",
        learning_map="MAPA DE APRENDIZAJE",
        learning_cards=[
            ("01 Requisitos", "Preparar"),
            ("02 Conceptos", "Comprender"),
            ("03 Práctica", "Aplicar"),
            ("04 Evaluación", "Revisar"),
        ],
        learn_caption="Progresión de aprendizaje del capítulo",
        ai_caption="Ilustración conceptual generada con IA",
    ),
    "fr": dict(
        book_note="Brouillon rédigé avec une IA. Vérifiez les sources, les faits et les exercices avant publication.",
        sources="Références recueillies",
        source_note="Vérifiez que chaque source étaye bien les affirmations.",
        chapter="Chapitre {n}",
        figure="Figure",
        toc="Sommaire",
        toc_note="Cliquez sur un titre pour accéder à la section.",
        cover_tag="Manuel technique pratique",
        cover_sub="De la théorie aux exercices, étape par étape",
        audience="Public visé",
        author="Manuel d'apprentissage",
        ai_note="Brouillon assisté par IA · Vérification nécessaire",
        running="Manuel technique pratique",
        footer="Brouillon pédagogique assisté par IA",
        image="Image",
        rag_sub="Préparation des connaissances et réponses",
        rag_top=[
            ("Documents", "Sources"),
            ("Segments", "Contexte"),
            ("Vecteurs", "Encodage"),
            ("Base vectorielle", "Index"),
        ],
        rag_bottom=[
            ("Question", "Requête"),
            ("Similarité", "Recherche"),
            ("LLM + contexte", "Génération"),
            ("Réponse", "Sources"),
        ],
        evidence="Preuves",
        rag_caption="Flux RAG : indexation et génération avec sources",
        learning_map="PARCOURS D'APPRENTISSAGE",
        learning_cards=[
            ("01 Prérequis", "Préparer"),
            ("02 Concepts", "Comprendre"),
            ("03 Travaux", "Appliquer"),
            ("04 Évaluer", "Contrôler"),
        ],
        learn_caption="Progression pédagogique du chapitre",
        ai_caption="Illustration conceptuelle générée par IA",
    ),
    "de": dict(
        book_note="KI-generierter Lehrbuchentwurf. Quellen, Fakten und Übungen vor Veröffentlichung prüfen.",
        sources="Quellenverzeichnis",
        source_note="Automatisch gesammelte URLs. Aussagen anhand der Originalquellen prüfen.",
        chapter="Kapitel {n}",
        figure="Abbildung",
        toc="Inhalt",
        toc_note="Klicken Sie auf eine Überschrift, um zur Stelle zu springen.",
        cover_tag="Praxisorientiertes Techniklehrbuch",
        cover_sub="Schrittweise von der Theorie zur Praxis",
        audience="Zielgruppe",
        author="Lernlehrbuch",
        ai_note="KI-Entwurf · Überprüfung erforderlich",
        running="Praxisorientiertes Techniklehrbuch",
        footer="KI-Lehrbuchentwurf · Vor Verteilung prüfen",
        image="Bild",
        rag_sub="Wissensaufbau und Fragebeantwortung",
        rag_top=[
            ("Dokumente", "Quellen"),
            ("Abschnitte", "Kontext"),
            ("Embeddings", "Vektoren"),
            ("Vektordatenbank", "Index"),
        ],
        rag_bottom=[
            ("Nutzerfrage", "Anfrage"),
            ("Ähnlichkeit", "Suche"),
            ("LLM + Kontext", "Generieren"),
            ("Antwort", "Belege"),
        ],
        evidence="Belege",
        rag_caption="RAG-Wissensaufbau und belegte Antwortgenerierung",
        learning_map="LERNPFAD",
        learning_cards=[
            ("01 Grundlagen", "Vorbereiten"),
            ("02 Konzepte", "Verstehen"),
            ("03 Übungen", "Anwenden"),
            ("04 Bewertung", "Prüfen"),
        ],
        learn_caption="Lernabfolge dieses Kapitels",
        ai_caption="KI-generierte Konzeptillustration",
    ),
}


def resolve_language(value: str | None) -> str:
    candidate = (value or "ko").strip()
    code = ALIASES.get(candidate.casefold())
    if code is None:
        raise ValueError(
            "지원 언어: ko(한국어), en(영어), zh(중국어), ja(일본어), es(스페인어), fr(프랑스어), de(독일어)"
        )
    return code


def language_instruction(language: str) -> str:
    name = NAMES[resolve_language(language)]
    return (
        f"CRITICAL LANGUAGE POLICY: The target output language is {name}. "
        f"All textbook prose, outlines, research summaries, headings, exercises, solutions, review notes, "
        f"figure captions, and editorial instructions MUST be written in {name} only. "
        "Do not switch to another language mid-sentence or mid-paragraph, even when the web sources "
        "use another language. Explain source content in the target language. "
        "EXCEPTIONS ONLY: code syntax, library names, acronyms, exact titles of cited works, "
        "proper names, and original URLs. Never translate code or change citation URLs. "
        "Before answering, internally check every paragraph for accidental language mixing."
    )


def _prose_only(text: str) -> str:
    text = re.sub(r"(?ms)^\s*(```|~~~).*?^\s*\1[^\n]*$", "", text)
    text = re.sub(r"(?s)```.*?```|~~~.*?~~~", "", text)
    text = re.sub(r"`[^`\n]*`", "", text)
    text = re.sub(r"!?\[[^]\n]*\]\([^)]*\)", "", text)
    text = re.sub(r"https?://\S+", "", text)
    # Never mistake source reference titles for the author's narrative voice.
    text = re.sub(r"(?m)^\s*[-*\d.]+\s+https?\S+.*$", "", text)
    return text


def find_mixed_language(text: str, language: str, limit: int = 5) -> list[str]:
    """Conservative suspicious-script detector, not a guarantee of language purity."""
    target = resolve_language(language)
    if target == "ko":
        pattern = re.compile(
            r"[\u3040-\u30ff]{2,}|[\u3400-\u9fff]{4,}|(?:这是|这个|我们|可以|通过|因为|因此|其中|进行|以及|首先|其次|例如)"
        )
    elif target == "zh":
        pattern = re.compile(r"[가-힣]{3,}|[\u3040-\u30ff]{3,}")
    elif target == "ja":
        pattern = re.compile(r"[가-힣]{3,}")
    else:
        pattern = re.compile(r"[가-힣]{3,}|[\u3040-\u30ff]{3,}|[\u3400-\u9fff]{4,}")
    clean = _prose_only(text)
    violations = []
    for line in clean.splitlines():
        line = line.strip()
        if not line or line.startswith("|") and line.count("|") < 2:
            continue
        if pattern.search(line):
            violations.append(line[:190])
            if len(violations) >= limit:
                break
    return violations
