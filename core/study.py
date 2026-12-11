"""Study data services (progress, plans, memory, notes). Used by agent tools AND the UI."""
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import select

from .db import (Quiz, QuizResult, StudyNote, StudyPlan, TopicProgress,
                 UserMemory, session_scope)

MAX_MEMORIES = 30
WEAK_THRESHOLD = 60  # percent


def _key(topic: str) -> str:
    return " ".join(topic.lower().split())[:200]


def today_str() -> str:
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("Africa/Addis_Ababa"))
    except Exception:
        now = datetime.now(timezone.utc)
    return now.strftime("%A, %d %B %Y")


# ------------------------------------------------------------------ memory
def add_memory(user_id: int, fact: str) -> str:
    fact = " ".join(fact.split())[:500]
    if not fact:
        return "empty"
    with session_scope() as s:
        rows = s.scalars(select(UserMemory).where(UserMemory.user_id == user_id)
                         .order_by(UserMemory.id)).all()
        if any(r.fact.lower() == fact.lower() for r in rows):
            return "duplicate"
        if len(rows) >= MAX_MEMORIES:
            s.delete(rows[0])  # forget the oldest
        s.add(UserMemory(user_id=user_id, fact=fact))
    return "saved"


def list_memories(user_id: int) -> list[dict]:
    with session_scope() as s:
        rows = s.scalars(select(UserMemory).where(UserMemory.user_id == user_id)
                         .order_by(UserMemory.id)).all()
        return [{"id": r.id, "fact": r.fact} for r in rows]


def delete_memory(user_id: int, memory_id: int) -> bool:
    with session_scope() as s:
        row = s.get(UserMemory, memory_id)
        if row and row.user_id == user_id:
            s.delete(row)
            return True
    return False


# ------------------------------------------------------------------ study plans
def add_plan(user_id: int, title: str, content: str, target_date: str = "") -> int:
    with session_scope() as s:
        plan = StudyPlan(user_id=user_id, title=title.strip()[:200] or "Study plan",
                         content=content, target_date=target_date.strip()[:40] or None)
        s.add(plan)
        s.flush()
        return plan.id


def list_plans(user_id: int) -> list[dict]:
    with session_scope() as s:
        rows = s.scalars(select(StudyPlan).where(StudyPlan.user_id == user_id)
                         .order_by(StudyPlan.created_at.desc())).all()
        return [{"id": r.id, "title": r.title, "content": r.content,
                 "target_date": r.target_date, "created": r.created_at} for r in rows]


def delete_plan(user_id: int, plan_id: int) -> bool:
    with session_scope() as s:
        row = s.get(StudyPlan, plan_id)
        if row and row.user_id == user_id:
            s.delete(row)
            return True
    return False


# ------------------------------------------------------------------ progress
def set_topic_status(user_id: int, topic: str, status: str = "completed", course: str = "") -> None:
    status = status if status in ("in_progress", "completed") else "completed"
    key = _key(topic)
    with session_scope() as s:
        row = s.scalar(select(TopicProgress).where(
            TopicProgress.user_id == user_id, TopicProgress.topic_key == key))
        now = datetime.now(timezone.utc)
        if row:
            row.status, row.updated_at = status, now
            if course:
                row.course = course[:200]
        else:
            s.add(TopicProgress(user_id=user_id, topic=topic.strip()[:200], topic_key=key,
                                course=course.strip()[:200], status=status, updated_at=now))


def record_quiz(user_id: int, topic: str, score: int, total: int, weak_areas: str = "") -> None:
    if total <= 0 or not (0 <= score <= total):
        raise ValueError("score must be between 0 and total")
    with session_scope() as s:
        s.add(QuizResult(user_id=user_id, topic=topic.strip()[:200], score=score,
                         total=total, weak_areas=weak_areas[:1000]))


def progress_report(user_id: int) -> dict:
    with session_scope() as s:
        topics = s.scalars(select(TopicProgress).where(TopicProgress.user_id == user_id)
                           .order_by(TopicProgress.updated_at.desc())).all()
        quizzes = s.scalars(select(QuizResult).where(QuizResult.user_id == user_id)
                            .order_by(QuizResult.created_at)).all()
        topic_rows = [{"topic": t.topic, "course": t.course, "status": t.status,
                       "updated": t.updated_at} for t in topics]
        quiz_rows = [{"topic": q.topic, "score": q.score, "total": q.total,
                      "pct": round(100 * q.score / q.total), "weak": q.weak_areas,
                      "at": q.created_at} for q in quizzes]

    per_topic: dict[str, list[dict]] = {}
    for q in quiz_rows:
        per_topic.setdefault(q["topic"], []).append(q)
    quiz_summary = [{"topic": t, "attempts": len(v),
                     "avg_pct": round(sum(x["pct"] for x in v) / len(v)),
                     "last_pct": v[-1]["pct"]} for t, v in per_topic.items()]

    weak = Counter()
    for q in quiz_rows:
        for w in q["weak"].split(","):
            w = w.strip().lower()
            if w:
                weak[w] += 1
    weak_topics = [x["topic"] for x in quiz_summary if x["last_pct"] < WEAK_THRESHOLD]

    return {"topics": topic_rows, "quizzes": quiz_rows, "quiz_summary": quiz_summary,
            "weak_areas": weak.most_common(8), "weak_topics": weak_topics}


def format_report(r: dict) -> str:
    done = [t for t in r["topics"] if t["status"] == "completed"]
    doing = [t for t in r["topics"] if t["status"] == "in_progress"]
    lines = [f"Completed topics ({len(done)}): " + (", ".join(t["topic"] for t in done) or "none yet"),
             f"In progress ({len(doing)}): " + (", ".join(t["topic"] for t in doing) or "none")]
    if r["quiz_summary"]:
        lines.append("Quiz performance:")
        for x in r["quiz_summary"]:
            lines.append(f"- {x['topic']}: {x['attempts']} attempt(s), average {x['avg_pct']}%, "
                         f"latest {x['last_pct']}%")
    else:
        lines.append("No quizzes taken yet.")
    if r["weak_areas"]:
        lines.append("Recurring weak areas: " + ", ".join(f"{w} (x{c})" for w, c in r["weak_areas"]))
    if r["weak_topics"]:
        lines.append(f"Topics below {WEAK_THRESHOLD}% on the latest quiz: " + ", ".join(r["weak_topics"]))
    return "\n".join(lines)


# ------------------------------------------------------------------ quizzes
def save_quiz(user_id: int, topic: str, payload: str) -> int:
    with session_scope() as s:
        quiz = Quiz(user_id=user_id, topic=topic[:200], payload=payload)
        s.add(quiz)
        s.flush()
        return quiz.id


def get_quiz(user_id: int, quiz_id: int) -> dict | None:
    with session_scope() as s:
        q = s.get(Quiz, quiz_id)
        if q and q.user_id == user_id:
            return {"id": q.id, "topic": q.topic, "payload": q.payload}
    return None


# ------------------------------------------------------------------ saved notes (PDF)
def save_note(user_id: int, title: str, pdf: bytes) -> int:
    with session_scope() as s:
        note = StudyNote(user_id=user_id, title=title.strip()[:200] or "Study notes", pdf=pdf)
        s.add(note)
        s.flush()
        return note.id


def list_notes(user_id: int) -> list[dict]:
    with session_scope() as s:
        rows = s.execute(select(StudyNote.id, StudyNote.title, StudyNote.created_at)
                         .where(StudyNote.user_id == user_id)
                         .order_by(StudyNote.created_at.desc())).all()
        return [{"id": r.id, "title": r.title, "created": r.created_at} for r in rows]


def get_note(user_id: int, note_id: int) -> tuple[str, bytes] | None:
    with session_scope() as s:
        row = s.get(StudyNote, note_id)
        if row and row.user_id == user_id:
            return row.title, bytes(row.pdf)
    return None


def delete_note(user_id: int, note_id: int) -> bool:
    with session_scope() as s:
        row = s.get(StudyNote, note_id)
        if row and row.user_id == user_id:
            s.delete(row)
            return True
    return False
