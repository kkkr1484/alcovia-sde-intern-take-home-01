"""Tool handlers. Each takes the store, the resolved caller and validated args, and returns `data`.

Access checks are delegated to app.policy; handlers never decide access themselves.
"""

import copy
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from pydantic import BaseModel

from app.clock import format_datetime, parse_iso_date
from app.errors import ToolError
from app.policy import Caller, can_see_faq, require_student
from app.schemas import (
    GetProgressArgs,
    GetRoadmapArgs,
    ListSessionsArgs,
    ListStudentsArgs,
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


def session_end(session: Session):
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
}
