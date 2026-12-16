"""Course-scoped student roster/progress reporting and imported lecture quizzes.

Identifiers are taken from verified LTI launches. Browser-provided course/user IDs
never authorize access. A viewing heartbeat is *not* secure examination evidence.
"""

from __future__ import annotations

import json
import sqlite3
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field
from core.database.client import get_connection


async def upsert_course_member(
    course_pk: int, subject: str, name: str | None, role: str
) -> None:
    db = await get_connection()
    try:
        await db.execute(
            """INSERT INTO studio_course_members(course_pk, platform_subject, display_name, role)
          VALUES(?,?,?,?) ON CONFLICT(course_pk, platform_subject) DO UPDATE SET
          display_name=COALESCE(NULLIF(excluded.display_name,''),studio_course_members.display_name),
          role=excluded.role, last_seen_at=CURRENT_TIMESTAMP""",
            (course_pk, subject, (name or "").strip()[:160], role),
        )
        await db.commit()
    finally:
        await db.close()


async def course_student_report(course_pk: int) -> dict:
    db = await get_connection()
    try:
        # Each observed LTI learner, including those with zero watched time.
        async with db.execute(
            """SELECT m.platform_subject, m.display_name,m.last_seen_at,
           COUNT(p.video_id) AS viewed_count,
           COALESCE(SUM(p.watched_seconds),0) AS watched_seconds,
           COALESCE(SUM(p.completed),0) AS completed_count,
           COUNT(v.id) AS available_videos
           FROM studio_course_members m
           LEFT JOIN studio_videos v ON v.course_pk=m.course_pk
           LEFT JOIN studio_video_progress p
             ON p.course_pk=m.course_pk AND p.platform_subject=m.platform_subject AND p.video_id=v.id
           WHERE m.course_pk=? AND m.role='learner'
           GROUP BY m.course_pk,m.platform_subject,m.display_name,m.last_seen_at
           ORDER BY m.display_name,m.platform_subject LIMIT 1000""",
            (course_pk,),
        ) as cur:
            # counted available_videos is all videos for each learner
            learners = [dict(x) for x in await cur.fetchall()]
        async with db.execute(
            """SELECT p.platform_subject,COALESCE(NULLIF(m.display_name,''),'이름 미제공') AS student,p.video_id,v.title,
            p.position_seconds,p.max_position_seconds,p.duration_seconds,p.watched_seconds,p.completed,p.last_watched_at
            FROM studio_video_progress p JOIN studio_videos v
              ON v.id=p.video_id AND v.course_pk=p.course_pk
            JOIN studio_course_members m ON m.course_pk=p.course_pk AND m.platform_subject=p.platform_subject
            WHERE p.course_pk=? AND m.role='learner' ORDER BY m.platform_subject,v.created_at DESC LIMIT 10000""",
            (course_pk,),
        ) as cur:
            details = [dict(x) for x in await cur.fetchall()]
        return {
            "learners": learners,
            "details": details,
            "note": "LTI 접속자와 NRPS에서 동기화한 수강생이 포함됩니다. 접속하지 않은 학생의 시청 시간은 0입니다. 브라우저 이벤트는 출석 인증의 확정 근거가 아닙니다.",
        }
    finally:
        await db.close()


def normalize_generated_quiz(raw) -> list[dict]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return []
    if isinstance(raw, dict):
        raw = raw.get("quiz", raw.get("questions", []))
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw[:30]:
        if not isinstance(item, dict):
            continue
        question, choices, answer = (
            item.get("question"),
            item.get("choices"),
            item.get("answer_index"),
        )
        if (
            isinstance(question, str)
            and isinstance(choices, list)
            and len(choices) == 4
            and all(isinstance(v, str) and 0 < len(v) <= 1000 for v in choices)
            and isinstance(answer, int)
            and not isinstance(answer, bool)
            and 0 <= answer <= 3
        ):
            result.append(
                {
                    "question": question[:1500],
                    "choices": choices,
                    "answer_index": answer,
                    "explanation": str(item.get("explanation") or "")[:1500],
                }
            )
    return result


async def import_generated_quiz(
    *, course_pk: int, video_id: str | None, lecture_id: int, title: str, raw_quiz
) -> str | None:
    items = normalize_generated_quiz(raw_quiz)
    if not items:
        return None
    db = await get_connection()
    quiz_id = uuid.uuid4().hex
    try:
        await db.execute(
            """INSERT INTO studio_quizzes(id,course_pk,video_id,source_lecture_id,title,questions_json)
          VALUES(?,?,?,?,?,?) ON CONFLICT(course_pk,source_lecture_id) DO NOTHING""",
            (
                quiz_id,
                course_pk,
                video_id,
                lecture_id,
                f"{title} · 이해도 퀴즈"[:200],
                json.dumps(items, ensure_ascii=False),
            ),
        )
        async with db.execute(
            "SELECT id FROM studio_quizzes WHERE course_pk=? AND source_lecture_id=?",
            (course_pk, lecture_id),
        ) as cur:
            row = await cur.fetchone()
        await db.commit()
        return row["id"] if row else None
    finally:
        await db.close()


async def list_quizzes(course_pk: int, include_answers: bool = False) -> list[dict]:
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT q.id,q.video_id,q.title,q.questions_json,q.source_lecture_id,q.lineitem_url,q.created_at,
             (SELECT COUNT(*) FROM studio_quiz_links l WHERE l.course_pk=q.course_pk AND l.quiz_id=q.id) AS linked_count
             FROM studio_quizzes q WHERE q.course_pk=? ORDER BY q.created_at DESC LIMIT 200""",
            (course_pk,),
        ) as cur:
            rows = [dict(x) for x in await cur.fetchall()]
        for row in rows:
            questions = json.loads(row.pop("questions_json"))
            if not include_answers:
                questions = [
                    {"question": q["question"], "choices": q["choices"]}
                    for q in questions
                ]
            row["questions"] = questions
            row["question_count"] = len(questions)
            # Each generated lecture's video and quiz share the same module key.
            row["module_key"] = row["video_id"] or f"quiz:{row['id']}"
            row["canvas_gradebook"] = bool(row["linked_count"])
            if not include_answers:
                row.pop("lineitem_url", None)
        return rows
    finally:
        await db.close()


async def quiz_for_course(course_pk: int, quiz_id: str) -> dict:
    db = await get_connection()
    try:
        async with db.execute(
            "SELECT * FROM studio_quizzes WHERE course_pk=? AND id=?",
            (course_pk, quiz_id),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Quiz not in course")
        return dict(row)
    finally:
        await db.close()


class QuizCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    video_id: str | None = None
    questions: list[dict] = Field(min_length=1, max_length=30)


async def create_quiz(course_pk: int, payload: QuizCreate) -> dict:
    questions = normalize_generated_quiz(payload.questions)
    if len(questions) != len(payload.questions):
        raise HTTPException(
            422,
            "각 문항은 question, choices(4개), answer_index(0~3), explanation 형식이어야 합니다",
        )
    db = await get_connection()
    quiz_id = uuid.uuid4().hex
    try:
        if payload.video_id:
            async with db.execute(
                "SELECT id FROM studio_videos WHERE course_pk=? AND id=?",
                (course_pk, payload.video_id),
            ) as cur:
                if not await cur.fetchone():
                    raise HTTPException(404, "Video not found in course")
        await db.execute(
            "INSERT INTO studio_quizzes(id,course_pk,video_id,title,questions_json) VALUES (?,?,?,?,?)",
            (
                quiz_id,
                course_pk,
                payload.video_id,
                payload.title,
                json.dumps(questions, ensure_ascii=False),
            ),
        )
        await db.commit()
        return {"id": quiz_id, "title": payload.title, "questions": questions}
    finally:
        await db.close()


class QuizSubmit(BaseModel):
    answers: list[int] = Field(min_length=1, max_length=30)


async def submit_quiz(
    course_pk: int,
    subject: str,
    quiz_id: str,
    payload: QuizSubmit,
    resource_link_id: str = "",
) -> dict:
    # An already-finalized module attempt is immutable. Return the saved
    # result instead of 409 (which used to make the UI fetch a missing result).
    try:
        saved = await quiz_result_for_user(
            course_pk, subject, quiz_id, resource_link_id
        )
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    else:
        return saved
    quiz = await quiz_for_course(course_pk, quiz_id)
    questions = json.loads(quiz["questions_json"])
    if len(payload.answers) != len(questions) or any(
        type(x) is not int or x not in range(4) for x in payload.answers
    ):
        raise HTTPException(422, "모든 문항의 답을 선택하세요")
    review = []
    for i, (answer, q) in enumerate(zip(payload.answers, questions), 1):
        correct_answer = q["answer_index"]
        review.append(
            {
                "number": i,
                "question": q["question"],
                "student_answer": q["choices"][answer],
                "correct_answer": q["choices"][correct_answer],
                "is_correct": answer == correct_answer,
                "explanation": q.get("explanation") or "제공된 정답 해설이 없습니다.",
            }
        )
    correct = sum(int(row["is_correct"]) for row in review)
    points = round(100.0 * correct / len(questions), 2)
    db = await get_connection()
    try:
        try:
            if resource_link_id:
                # Not user-supplied: verified by Canvas LTI JWT + mapping in route.
                # v16 course-wide attempts are preserved, but MUST NOT block a
                # distinct Canvas resource link. The link-scoped primary key
                # is the sole authority for one submission per module.
                # Unknown historical attempts remain pending teacher reconciliation.
                await db.execute(
                    """INSERT INTO studio_quiz_module_attempts
                     (course_pk,resource_link_id,quiz_id,platform_subject,answers_json,score,graded_at,canvas_sync)
                     VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP,'pending')""",
                    (
                        course_pk,
                        resource_link_id,
                        quiz_id,
                        subject,
                        json.dumps(payload.answers),
                        points,
                    ),
                )
            else:
                await db.execute(
                    """INSERT INTO studio_quiz_attempts
                     (quiz_id,course_pk,platform_subject,answers_json,score,graded_at,canvas_sync,feedback_json)
                     VALUES(?,?,?,?,?,CURRENT_TIMESTAMP,'pending',NULL)""",
                    (quiz_id, course_pk, subject, json.dumps(payload.answers), points),
                )
            await db.commit()
        except sqlite3.IntegrityError:
            # Concurrent double-click / retry: uniqueness protects the first
            # grade. Return that stored result, never grade the retry.
            await db.rollback()
            return await quiz_result_for_user(
                course_pk, subject, quiz_id, resource_link_id
            )
    finally:
        await db.close()
    return {
        "quiz_id": quiz_id,
        "score": points,
        "correct": correct,
        "total": len(questions),
        "review": review,
        "canvas_sync": "pending",
    }


async def save_quiz_feedback(
    course_pk: int,
    subject: str,
    quiz_id: str,
    answers: list[int],
    feedback: dict,
    resource_link_id: str = "",
) -> None:
    """Bind feedback to the exact submitted answers, never a newer retake."""
    db = await get_connection()
    try:
        if resource_link_id:
            await db.execute(
                """UPDATE studio_quiz_module_attempts SET feedback_json=?
              WHERE course_pk=? AND quiz_id=? AND resource_link_id=?
              AND platform_subject=? AND answers_json=?""",
                (
                    json.dumps(feedback, ensure_ascii=False),
                    course_pk,
                    quiz_id,
                    resource_link_id,
                    subject,
                    json.dumps(answers),
                ),
            )
        else:
            await db.execute(
                """UPDATE studio_quiz_attempts SET feedback_json=?
                 WHERE course_pk=? AND quiz_id=? AND platform_subject=? AND answers_json=?""",
                (
                    json.dumps(feedback, ensure_ascii=False),
                    course_pk,
                    quiz_id,
                    subject,
                    json.dumps(answers),
                ),
            )
        await db.commit()
    finally:
        await db.close()


async def attempts_for_user(
    course_pk: int, subject: str, resource_link_id: str = ""
) -> list[dict]:
    """A module sees only its own attempt; legacy course menu keeps own attempts."""
    db = await get_connection()
    try:
        if resource_link_id:
            sql = """SELECT a.quiz_id,q.title,q.video_id,a.score,a.feedback_json,
              a.graded_at,a.resource_link_id FROM studio_quiz_module_attempts a
              JOIN studio_quizzes q ON q.id=a.quiz_id AND q.course_pk=a.course_pk
              WHERE a.course_pk=? AND a.platform_subject=? AND a.resource_link_id=?
              ORDER BY a.graded_at DESC"""
            params = (course_pk, subject, resource_link_id)
        else:
            sql = """SELECT a.quiz_id,q.title,q.video_id,a.score,a.feedback_json,
              a.graded_at FROM studio_quiz_attempts a
              JOIN studio_quizzes q ON q.id=a.quiz_id AND q.course_pk=a.course_pk
              WHERE a.course_pk=? AND a.platform_subject=? ORDER BY a.graded_at DESC LIMIT 200"""
            params = (course_pk, subject)
        async with db.execute(sql, params) as cur:
            rows = [dict(row) for row in await cur.fetchall()]
        for row in rows:
            row["feedback"] = (
                json.loads(row.pop("feedback_json"))
                if row.get("feedback_json")
                else None
            )
        return rows
    finally:
        await db.close()


async def quiz_result_for_user(
    course_pk: int, subject: str, quiz_id: str, resource_link_id: str = ""
) -> dict:
    quiz = await quiz_for_course(course_pk, quiz_id)
    db = await get_connection()
    try:
        if resource_link_id:
            sql = """SELECT answers_json,score,feedback_json,graded_at
              FROM studio_quiz_module_attempts WHERE course_pk=? AND quiz_id=?
              AND platform_subject=? AND resource_link_id=?"""
            args = (course_pk, quiz_id, subject, resource_link_id)
        else:
            sql = """SELECT answers_json,score,feedback_json,graded_at
              FROM studio_quiz_attempts WHERE course_pk=? AND quiz_id=? AND platform_subject=?"""
            args = (course_pk, quiz_id, subject)
        async with db.execute(sql, args) as cur:
            attempt = await cur.fetchone()
    finally:
        await db.close()
    # Legacy quiz-wide results are intentionally not projected onto an
    # arbitrary module. An unattempted module must be allowed to start.
    if not attempt:
        raise HTTPException(404, "이 모듈의 응시 기록이 없습니다")
    questions = json.loads(quiz["questions_json"])
    answers = json.loads(attempt["answers_json"])
    review = []
    for num, (question, answer) in enumerate(zip(questions, answers), 1):
        answer_index = question["answer_index"]
        review.append(
            {
                "number": num,
                "question": question["question"],
                "student_answer": question["choices"][answer],
                "correct_answer": question["choices"][answer_index],
                "is_correct": answer == answer_index,
                "explanation": question.get("explanation") or "제공된 해설이 없습니다.",
            }
        )
    return {
        "quiz_id": quiz_id,
        "score": attempt["score"],
        "correct": sum(int(item["is_correct"]) for item in review),
        "total": len(questions),
        "review": review,
        "feedback": json.loads(attempt["feedback_json"])
        if attempt["feedback_json"]
        else None,
        "graded_at": attempt["graded_at"],
        "already_submitted": True,
        "resource_link_id": resource_link_id or None,
    }


async def grades_for_teacher(course_pk: int) -> list[dict]:
    """Per-student x per-module grade matrix with explicit unsubmitted state."""
    db = await get_connection()
    try:
        # Include every registered Canvas learner in every linked module,
        # even if they have never taken the quiz.
        async with db.execute(
            """SELECT m.platform_subject,
          COALESCE(NULLIF(m.display_name,''),'이름 미제공') AS student,
          q.id AS quiz_id,q.title,l.resource_link_id,
          COALESCE(NULLIF(t.title,''),q.title) AS module_title,
          a.score,a.canvas_sync,a.graded_at,
          CASE WHEN a.platform_subject IS NULL THEN '미응시' ELSE '응시 완료' END AS status
          FROM studio_quiz_links l JOIN studio_quizzes q
            ON q.course_pk=l.course_pk AND q.id=l.quiz_id
          JOIN studio_course_members m ON m.course_pk=l.course_pk AND m.role='learner'
          LEFT JOIN studio_quiz_link_titles t
            ON t.course_pk=l.course_pk AND t.resource_link_id=l.resource_link_id
          LEFT JOIN studio_quiz_module_attempts a
            ON a.course_pk=l.course_pk AND a.resource_link_id=l.resource_link_id
            AND a.platform_subject=m.platform_subject
          WHERE l.course_pk=?
          ORDER BY q.title,l.resource_link_id,student LIMIT 10000""",
            (course_pk,),
        ) as cur:
            linked = [dict(x) for x in await cur.fetchall()]
        # Legacy course-menu attempts remain visible, never masquerade as module results.
        async with db.execute(
            """SELECT a.platform_subject,
          COALESCE(NULLIF(m.display_name,''),'이름 미제공') AS student,
          q.id AS quiz_id,q.title,NULL AS resource_link_id,
          '기존 퀴즈 기록' AS module_title,a.score,
          a.canvas_sync,a.graded_at,'응시 완료 (기존 기록)' AS status
          FROM studio_quiz_attempts a
          JOIN studio_quizzes q ON q.id=a.quiz_id AND q.course_pk=a.course_pk
          LEFT JOIN studio_course_members m
            ON m.course_pk=a.course_pk AND m.platform_subject=a.platform_subject
          WHERE a.course_pk=? AND NOT EXISTS (
            SELECT 1 FROM studio_quiz_module_attempts ma
            WHERE ma.course_pk=a.course_pk AND ma.quiz_id=a.quiz_id
              AND ma.platform_subject=a.platform_subject)
          ORDER BY q.title,student LIMIT 10000""",
            (course_pk,),
        ) as cur:
            legacy = [dict(x) for x in await cur.fetchall()]
        return linked + legacy
    finally:
        await db.close()


async def update_quiz(course_pk: int, quiz_id: str, payload: QuizCreate) -> dict:
    questions = normalize_generated_quiz(payload.questions)
    if len(questions) != len(payload.questions):
        raise HTTPException(422, "Invalid quiz question schema")
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT 1 FROM studio_quiz_attempts WHERE course_pk=? AND quiz_id=? LIMIT 1",
            (course_pk, quiz_id),
        ) as cur:
            if await cur.fetchone():
                raise HTTPException(409, "응시 기록이 있는 퀴즈는 수정할 수 없습니다")
        async with db.execute(
            "SELECT 1 FROM studio_quiz_links WHERE course_pk=? AND quiz_id=? LIMIT 1",
            (course_pk, quiz_id),
        ) as cur:
            if await cur.fetchone():
                raise HTTPException(
                    409, "Canvas 과제에 연결된 퀴즈는 수정할 수 없습니다"
                )
        if payload.video_id:
            async with db.execute(
                "SELECT id FROM studio_videos WHERE id=? AND course_pk=?",
                (payload.video_id, course_pk),
            ) as cur:
                if not await cur.fetchone():
                    raise HTTPException(404, "Video not found in course")
        result = await db.execute(
            """UPDATE studio_quizzes SET title=?,questions_json=?,video_id=COALESCE(?,video_id)
                WHERE id=? AND course_pk=?""",
            (
                payload.title,
                json.dumps(questions, ensure_ascii=False),
                payload.video_id,
                quiz_id,
                course_pk,
            ),
        )
        if result.rowcount != 1:
            raise HTTPException(404, "Quiz not in course")
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()
    return {"id": quiz_id, "title": payload.title, "questions": questions}


async def delete_quiz(course_pk: int, quiz_id: str) -> None:
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT 1 FROM studio_quiz_attempts WHERE course_pk=? AND quiz_id=? LIMIT 1",
            (course_pk, quiz_id),
        ) as cur:
            if await cur.fetchone():
                raise HTTPException(409, "응시 기록이 있는 퀴즈는 삭제할 수 없습니다")
        async with db.execute(
            "SELECT lineitem_url FROM studio_quizzes WHERE course_pk=? AND id=?",
            (course_pk, quiz_id),
        ) as cur:
            item = await cur.fetchone()
        if not item:
            raise HTTPException(404, "Quiz not in course")
        async with db.execute(
            "SELECT 1 FROM studio_quiz_links WHERE course_pk=? AND quiz_id=? LIMIT 1",
            (course_pk, quiz_id),
        ) as cur:
            linked = await cur.fetchone()
        if item["lineitem_url"] or linked:
            raise HTTPException(409, "Canvas 과제에 연결된 퀴즈는 삭제할 수 없습니다")
        await db.execute(
            "DELETE FROM studio_quizzes WHERE course_pk=? AND id=?",
            (course_pk, quiz_id),
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()


# v18: explicit, audited instructor recovery of pre-v17 quiz-wide attempts.
async def list_unassigned_legacy_attempts(course_pk: int) -> list[dict]:
    """Only attempts whose original module cannot be inferred automatically."""
    db = await get_connection()
    try:
        async with db.execute(
            """SELECT a.quiz_id,a.platform_subject,
            COALESCE(NULLIF(m.display_name,''),'이름 미제공') AS student_name,
            q.title AS quiz_title,a.score,a.graded_at
            FROM studio_quiz_attempts a
            JOIN studio_quizzes q ON q.course_pk=a.course_pk AND q.id=a.quiz_id
            LEFT JOIN studio_course_members m ON m.course_pk=a.course_pk
                AND m.platform_subject=a.platform_subject
            WHERE a.course_pk=?
              AND (SELECT COUNT(*) FROM studio_quiz_links l
                   WHERE l.course_pk=a.course_pk AND l.quiz_id=a.quiz_id)>1
              AND NOT EXISTS (
                   SELECT 1 FROM studio_quiz_legacy_resolutions r
                   WHERE r.course_pk=a.course_pk AND r.quiz_id=a.quiz_id
                     AND r.platform_subject=a.platform_subject)
              AND NOT EXISTS (
                   SELECT 1 FROM studio_quiz_module_attempts ma
                   WHERE ma.course_pk=a.course_pk AND ma.quiz_id=a.quiz_id
                     AND ma.platform_subject=a.platform_subject
                     AND ma.answers_json=a.answers_json AND ma.graded_at=a.graded_at)
            ORDER BY a.graded_at DESC LIMIT 500""",
            (course_pk,),
        ) as cur:
            attempts = [dict(r) for r in await cur.fetchall()]
        for attempt in attempts:
            async with db.execute(
                """SELECT l.resource_link_id,
                COALESCE(NULLIF(t.title,''),q.title) AS module_title
                FROM studio_quiz_links l JOIN studio_quizzes q
                     ON q.id=l.quiz_id AND q.course_pk=l.course_pk
                LEFT JOIN studio_quiz_link_titles t ON t.course_pk=l.course_pk
                     AND t.resource_link_id=l.resource_link_id
                WHERE l.course_pk=? AND l.quiz_id=?
                ORDER BY module_title, l.resource_link_id""",
                (course_pk, attempt["quiz_id"]),
            ) as cur:
                attempt["modules"] = [dict(r) for r in await cur.fetchall()]
        return attempts
    finally:
        await db.close()


async def reconcile_legacy_attempt(
    *,
    course_pk: int,
    quiz_id: str,
    subject: str,
    resource_link_id: str,
    instructor_subject: str,
) -> dict:
    """Move a known old attempt into precisely one instructor-selected module.

    The original record is retained. Do not use the old record as a score for
    any other module. The audit row makes this operation idempotent and safe.
    """
    if not resource_link_id or not subject or not quiz_id:
        raise HTTPException(422, "퀴즈, 학생, 모듈을 선택하세요")
    db = await get_connection()
    try:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            """SELECT quiz_id FROM studio_quiz_links
            WHERE course_pk=? AND resource_link_id=?""",
            (course_pk, resource_link_id),
        ) as cur:
            linked = await cur.fetchone()
        if not linked or linked["quiz_id"] != quiz_id:
            raise HTTPException(404, "이 모듈은 해당 퀴즈에 연결되어 있지 않습니다")
        async with db.execute(
            """SELECT * FROM studio_quiz_attempts
            WHERE course_pk=? AND quiz_id=? AND platform_subject=?""",
            (course_pk, quiz_id, subject),
        ) as cur:
            old = await cur.fetchone()
        if not old:
            raise HTTPException(404, "이 학생의 과거 퀴즈 기록이 없습니다")
        async with db.execute(
            """SELECT resource_link_id FROM studio_quiz_legacy_resolutions
            WHERE course_pk=? AND quiz_id=? AND platform_subject=?""",
            (course_pk, quiz_id, subject),
        ) as cur:
            resolution = await cur.fetchone()
        if resolution:
            if resolution["resource_link_id"] == resource_link_id:
                await db.commit()
                return {
                    "status": "already_reconciled",
                    "resource_link_id": resource_link_id,
                }
            raise HTTPException(409, "이미 다른 모듈에 연결한 과거 기록입니다")
        async with db.execute(
            """SELECT resource_link_id,answers_json,graded_at
            FROM studio_quiz_module_attempts
            WHERE course_pk=? AND quiz_id=? AND platform_subject=?""",
            (course_pk, quiz_id, subject),
        ) as cur:
            existing = [dict(r) for r in await cur.fetchall()]
        if any(
            r["answers_json"] == old["answers_json"]
            and r["graded_at"] == old["graded_at"]
            for r in existing
        ):
            raise HTTPException(409, "이미 모듈로 이관된 과거 기록입니다")
        if any(r["resource_link_id"] == resource_link_id for r in existing):
            raise HTTPException(409, "선택한 모듈에는 이미 학생 응시 기록이 있습니다")
        await db.execute(
            """INSERT INTO studio_quiz_module_attempts
          (course_pk,resource_link_id,quiz_id,platform_subject,answers_json,
           score,canvas_sync,feedback_json,graded_at)
          VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                course_pk,
                resource_link_id,
                quiz_id,
                subject,
                old["answers_json"],
                old["score"],
                "pending",
                old["feedback_json"],
                old["graded_at"],
            ),
        )
        await db.execute(
            """INSERT INTO studio_quiz_legacy_resolutions
           (course_pk,quiz_id,platform_subject,resource_link_id,resolved_by)
           VALUES(?,?,?,?,?)""",
            (course_pk, quiz_id, subject, resource_link_id, instructor_subject),
        )
        await db.commit()
        return {"status": "reconciled", "resource_link_id": resource_link_id}
    except BaseException:
        await db.rollback()
        raise
    finally:
        await db.close()
