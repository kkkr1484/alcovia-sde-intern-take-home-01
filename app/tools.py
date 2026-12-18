"""Tool handlers. Each takes the store, the resolved caller and validated args, and returns `data`.

Access checks are delegated to app.policy; handlers never decide access themselves.
"""

import copy
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Callable

from pydantic import BaseModel

from app.clock import format_datetime, parse_datetime, parse_iso_date, to_ist
from app.errors import ToolError
from app.policy import Caller, can_see_faq, require_action_allowed, require_student
from app.schemas import (
    EscalateToCoachArgs,
    GetProgressArgs,
    GetRoadmapArgs,
    ListSessionsArgs,
    ListStudentsArgs,
    LogFeedbackArgs,
    RescheduleSessionArgs,
    SearchFaqsArgs,
)
from app.store import Faq, Session, Store, Student


# --- output shapes (exactly the keys in sample_calls.json) ---------------------------------------

def student_out(student: Student) -> dict:
    return {
        "student_id": student.student_id,
        "name": student.name,
        "grade": student.grade,
        "coach_id": student.coach_id,
        "status": student.status,
    }


def session_out(session: Session) -> dict:
    return {
        "session_id": session.session_id,
        "student_id": session.student_id,
        "type": session.type,
        "mentor_name": session.mentor_name,
        "start": format_datetime(session.start),
        "duration_min": session.duration_min,
        "status": session.status,
        "summary": session.summary,
    }


def session_end(session: Session) -> datetime:
    return session.start + timedelta(minutes=session.duration_min)


# --- read tools -----------------------------------------------------------------------------------

def list_students(store: Store, caller: Caller, args: ListStudentsArgs) -> dict:
    students = [store.students[sid] for sid in sorted(caller.student_ids)]
    if args.name is not None:
        students = [s for s in students if _name_matches(args.name, s.name)]
    return {"students": [student_out(s) for s in students]}


def _name_matches(query: str, name: str) -> bool:
    """Every word of the query must start a word of the name: 'aarav' and 'Aarav K' match 'Aarav Khanna'."""
    name_words = name.casefold().split()
    return all(any(word.startswith(q) for word in name_words) for q in query.casefold().split())


def get_roadmap(store: Store, caller: Caller, args: GetRoadmapArgs) -> dict:
    student = require_student(store, caller, args.student_id)
    roadmap = store.roadmaps.get(student.student_id)
    if roadmap is None:
        raise ToolError("not_found", f"Student {student.student_id} does not have a roadmap yet.")
    return copy.deepcopy(roadmap)


def list_sessions(store: Store, caller: Caller, args: ListSessionsArgs) -> dict:
    """A session is 'upcoming' until it ends, so one in progress at NOW counts as upcoming."""
    student = require_student(store, caller, args.student_id)
    sessions = [s for s in store.sessions.values() if s.student_id == student.student_id]
    if args.status == "upcoming":
        sessions = [s for s in sessions if session_end(s) > store.now]
    elif args.status == "past":
        sessions = [s for s in sessions if session_end(s) <= store.now]
    sessions.sort(key=lambda s: (s.start, s.session_id))
    return {"sessions": [session_out(s) for s in sessions]}


def get_progress(store: Store, caller: Caller, args: GetProgressArgs) -> dict:
    student = require_student(store, caller, args.student_id)
    try:
        start = parse_iso_date(args.from_) if args.from_ else None
        end = parse_iso_date(args.to) if args.to else None
    except ValueError as error:
        raise ToolError("invalid_request", f"{error}. Use a real date as YYYY-MM-DD.") from None
    if start and end and start > end:
        raise ToolError("invalid_request", f"'from' ({start}) is after 'to' ({end}).")

    entries = [  # store.progress is already sorted by (date, log_id)
        e for e in store.progress
        if e.student_id == student.student_id
        and (start is None or e.date >= start)
        and (end is None or e.date <= end)
    ]
    return {
        "entries": [
            {"log_id": e.log_id, "student_id": e.student_id, "date": e.date.isoformat(), "text": e.text}
            for e in entries
        ]
    }


# --- FAQ search -----------------------------------------------------------------------------------

STOPWORDS = frozenset(
    "a about am an and any are as at be been by can could did do does for from get has have how i if in "
    "is it me my of on or our please should so tell that the their there they this to was we were what "
    "when where which who why will with would you your".split()
)
# Words families use that the FAQ text does not. Small and explicit on purpose.
SYNONYMS = {"holiday": "break", "holidays": "break", "vacation": "break", "duration": "long", "cost": "fee", "price": "fee"}
MAX_FAQ_RESULTS = 5


def _stem(word: str) -> str:
    """Tiny suffix stripper so 'refunds', 'rescheduling' and 'reschedule' meet at a common stem."""
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    if len(word) > 3 and word[-1] == word[-2]:  # cancell -> cancel
        word = word[:-1]
    return word


def _terms(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {_stem(SYNONYMS.get(w, w)) for w in words if w not in STOPWORDS}


def _term_hits(term: str, words: set[str]) -> bool:
    """Exact stem match, or one stem is a prefix of the other ('pay' ~ 'payment')."""
    return any(term == w or (min(len(term), len(w)) >= 3 and (w.startswith(term) or term.startswith(w))) for w in words)


def _score(query_terms: set[str], faq: Faq) -> tuple[int, int]:
    """(matched query terms, matches found in the question itself)."""
    question = _terms(faq.question)
    body = question | _terms(faq.answer) | _terms(faq.category)
    matched = [t for t in query_terms if _term_hits(t, body)]
    in_question = [t for t in matched if _term_hits(t, question)]
    return len(matched), len(in_question)


def search_faqs(store: Store, caller: Caller, args: SearchFaqsArgs) -> dict:
    """An FAQ is returned only if more than half the query's words match it and at least one matches its
    question. Below that we return nothing rather than a nearest guess."""
    query_terms = _terms(args.query)
    if not query_terms:
        raise ToolError("needs_clarification", "The query has no searchable words. Ask what the user wants to know.")

    ranked = []
    for faq in store.faqs:
        if not can_see_faq(caller, faq):
            continue
        matched, in_question = _score(query_terms, faq)
        if in_question and matched * 2 > len(query_terms):
            ranked.append(((-in_question, -matched, -faq.updated_at.toordinal(), faq.faq_id), faq))
    ranked.sort(key=lambda pair: pair[0])
    return {
        "results": [
            {"faq_id": f.faq_id, "question": f.question, "answer": f.answer, "updated_at": f.updated_at.isoformat()}
            for _, f in ranked[:MAX_FAQ_RESULTS]
        ]
    }


# --- action tools ---------------------------------------------------------------------------------
# Each action validates everything first, then calls _record once. A refused action writes nothing.

# Programme rules, from the newest FAQs (F017 replaces the older F002; F016 is the winter break).
RESCHEDULE_NOTICE = timedelta(hours=12)  # "at least 12 hours' notice": exactly 12h is allowed
MAX_RESCHEDULES_PER_MONTH = 3


def _record(store: Store, caller: Caller, action: str, action_id: str, args: BaseModel, result: dict) -> None:
    store.record({
        "action_id": action_id,
        "action": action,
        "at": format_datetime(store.now),
        "caller_id": caller.caller_id,
        "role": caller.role,
        "args": args.model_dump(by_alias=True),
        "result": result,
    })


def reschedule_session(store: Store, caller: Caller, args: RescheduleSessionArgs) -> dict:
    require_action_allowed(caller, "reschedule_session")
    session = store.sessions.get(args.session_id)
    if session is None:
        raise ToolError("not_found", f"No session with id {args.session_id!r}. Call list_sessions for valid ids.")
    require_student(store, caller, session.student_id)

    new_start = _parse_new_start(args.new_datetime)
    _check_reschedule(store, session, new_start)

    moved = replace(session, start=new_start)
    result = {"session": session_out(moved)}
    _record(store, caller, "reschedule_session", store.log.next_id("reschedule_session", "R"), args, result)
    return result


def _parse_new_start(text: str) -> datetime:
    try:
        moment = parse_datetime(text)
    except ValueError:
        raise ToolError(
            "invalid_request", f"{text!r} is not a valid ISO 8601 datetime, e.g. '2026-12-28T17:30:00+05:30'."
        ) from None
    if moment.tzinfo is None:
        raise ToolError(
            "needs_clarification",
            f"{text!r} has no UTC offset (or no time of day). Confirm the exact time with the user and send it "
            "with an offset, e.g. '2026-12-28T17:30:00+05:30' for India time.",
        )
    return to_ist(moment)


def _check_reschedule(store: Store, session: Session, new_start: datetime) -> None:
    """Every rule a move must pass. Raises invalid_request with the first rule broken."""
    now = store.now
    if session.status != "scheduled":
        raise ToolError("invalid_request", f"Session {session.session_id} is {session.status} and cannot be moved.")
    if session.start <= now:
        raise ToolError("invalid_request", f"Session {session.session_id} has already started or is in the past.")
    if session.start - now < RESCHEDULE_NOTICE:
        raise ToolError(
            "invalid_request",
            f"Session {session.session_id} starts in less than 12 hours; it can no longer be rescheduled. "
            "A teen or parent can ask to escalate to the coach instead.",
        )
    if new_start == session.start:
        raise ToolError("invalid_request", "The new time is the same as the current time.")
    if new_start - now < RESCHEDULE_NOTICE:
        raise ToolError("invalid_request", "The new time must be at least 12 hours from now.")

    new_end = new_start + timedelta(minutes=session.duration_min)
    if _in_winter_break(new_start) or _in_winter_break(new_end - timedelta(microseconds=1)):
        raise ToolError("invalid_request", "There are no sessions from 30 December to 3 January (winter break).")

    for other in store.sessions.values():
        if other.session_id == session.session_id or other.status != "scheduled":
            continue
        overlaps = other.start < new_end and new_start < session_end(other)
        if not overlaps:
            continue
        if other.student_id == session.student_id:
            raise ToolError(
                "invalid_request",
                f"Student {session.student_id} already has session {other.session_id} at "
                f"{format_datetime(other.start)}.",
            )
        if other.mentor_id == session.mentor_id:
            # Never name the other student or session: that would leak another family's schedule.
            raise ToolError("invalid_request", f"{session.mentor_name} is not available at that time.")

    month = now.strftime("%Y-%m")
    used = sum(
        1 for entry in store.log.entries
        if entry["action"] == "reschedule_session"
        and entry["result"]["session"]["student_id"] == session.student_id
        and entry["at"].startswith(month)
    )
    if used >= MAX_RESCHEDULES_PER_MONTH:
        raise ToolError(
            "invalid_request",
            f"Student {session.student_id} has already rescheduled {used} times this month (limit "
            f"{MAX_RESCHEDULES_PER_MONTH}). A teen or parent can ask to escalate to the coach instead.",
        )


def _in_winter_break(moment: datetime) -> bool:
    """30 December to 3 January inclusive, judged on the India-time calendar date."""
    day = to_ist(moment).date()
    return (day.month == 12 and day.day >= 30) or (day.month == 1 and day.day <= 3)


def escalate_to_coach(store: Store, caller: Caller, args: EscalateToCoachArgs) -> dict:
    require_action_allowed(caller, "escalate_to_coach")
    student = require_student(store, caller, args.student_id)
    task = {
        "task_id": store.log.next_id("escalate_to_coach", "T"),
        "student_id": student.student_id,
        "coach_id": student.coach_id,
        "reason": args.reason,
    }
    result = {"task": task}
    _record(store, caller, "escalate_to_coach", task["task_id"], args, result)
    return result


def log_feedback(store: Store, caller: Caller, args: LogFeedbackArgs) -> dict:
    require_action_allowed(caller, "log_feedback")
    student = require_student(store, caller, args.student_id)
    feedback = {"feedback_id": store.log.next_id("log_feedback", "FB"), "student_id": student.student_id}
    result = {"feedback": feedback}
    _record(store, caller, "log_feedback", feedback["feedback_id"], args, result)
    return result


# --- registry -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Tool:
    args: type[BaseModel]
    run: Callable[[Store, Caller, BaseModel], dict]


TOOLS: dict[str, Tool] = {
    "list_students": Tool(ListStudentsArgs, list_students),
    "get_roadmap": Tool(GetRoadmapArgs, get_roadmap),
    "list_sessions": Tool(ListSessionsArgs, list_sessions),
    "get_progress": Tool(GetProgressArgs, get_progress),
    "search_faqs": Tool(SearchFaqsArgs, search_faqs),
    "reschedule_session": Tool(RescheduleSessionArgs, reschedule_session),
    "escalate_to_coach": Tool(EscalateToCoachArgs, escalate_to_coach),
    "log_feedback": Tool(LogFeedbackArgs, log_feedback),
}
