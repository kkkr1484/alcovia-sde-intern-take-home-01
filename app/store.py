"""Loads data/ once and cleans it up, so the rest of the code only ever sees tidy records.

Privacy by construction: phone numbers, emails and mentors' internal notes are dropped here and never
held in memory, so no later bug can return them. The files in data/ are only read, never written.

Changes made by actions live in actions_log.jsonl and are replayed on top of the data at load time.
"""

import copy
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from app.action_log import PROJECT_ROOT, ActionLog, default_log_path
from app.clock import load_now, parse_data_date, parse_datetime, to_ist

DEFAULT_DATA_DIR = PROJECT_ROOT / "data"


@dataclass(frozen=True)
class Student:
    student_id: str
    name: str
    grade: int
    coach_id: str
    parent_ids: tuple[str, ...]
    status: str


@dataclass(frozen=True)
class Parent:
    parent_id: str
    name: str
    student_ids: tuple[str, ...]


@dataclass(frozen=True)
class Coach:
    coach_id: str
    name: str
    student_ids: tuple[str, ...]


@dataclass
class Session:  # not frozen: reschedule_session changes `start`
    session_id: str
    student_id: str
    mentor_id: str
    mentor_name: str
    type: str
    start: datetime  # always IST
    duration_min: int
    status: str
    summary: str | None  # from summary_for_family; "" and null both become None


@dataclass(frozen=True)
class ProgressEntry:
    log_id: str
    student_id: str
    date: date
    text: str


@dataclass(frozen=True)
class Faq:
    faq_id: str
    question: str
    answer: str
    category: str
    updated_at: date
    audience: str


def normalize_id(raw: str) -> str:
    """'st003 ' -> 'ST003'. IDs in the data and in tool arguments are compared this way."""
    return raw.strip().upper()


def clean_name(raw: str) -> str:
    """' aarav khanna' -> 'Aarav Khanna'. Only re-cases names that are clearly broken (all lower case),
    so names like 'Kiara D'Souza' are left alone."""
    name = " ".join(raw.split())
    return name.title() if name.islower() else name


def question_key(question: str) -> str:
    """Used to spot two FAQ entries that ask the same question."""
    return re.sub(r"[^a-z0-9 ]", "", question.lower()).strip()


@dataclass
class Store:
    now: datetime
    students: dict[str, Student]
    parents: dict[str, Parent]
    coaches: dict[str, Coach]
    roadmaps: dict[str, dict]
    sessions: dict[str, Session]
    progress: list[ProgressEntry]  # sorted by date
    faqs: list[Faq]  # superseded duplicates removed
    load_notes: list[str]  # what was cleaned up, for logs and DECISIONS.md
    data_dir: Path
    log: ActionLog

    @classmethod
    def from_directory(cls, data_dir: Path = DEFAULT_DATA_DIR, log_path: Path | None = None) -> "Store":
        """Load the original data, then replay every logged action on top of it."""

        def read(name: str):
            with open(data_dir / name, encoding="utf-8") as handle:
                return json.load(handle)

        notes: list[str] = []
        store = cls(
            now=load_now(read("meta.json")),
            students=_load_students(read("students.json"), notes),
            parents=_load_parents(read("parents.json")),
            coaches=_load_coaches(read("coaches.json")),
            roadmaps=_load_roadmaps(read("roadmaps.json")),
            sessions=_load_sessions(read("sessions.json"), notes),
            progress=_load_progress(read("progress_logs.json"), notes),
            faqs=_load_faqs(read("faqs.json"), notes),
            load_notes=notes,
            data_dir=data_dir,
            log=ActionLog(log_path or default_log_path()),
        )
        for entry in store.log.entries:
            store._apply(entry)
        return store

    def record(self, entry: dict) -> None:
        """Persist one successful action, then apply it. Disk first: if the write fails, nothing changed."""
        self.log.append(entry)
        self._apply(entry)

    def reset(self) -> "Store":
        """Clear the action log and return a store with the original data."""
        self.log.clear()
        return Store.from_directory(self.data_dir, self.log.path)

    def _apply(self, entry: dict) -> None:
        """The only place an action changes in-memory data. Tasks and feedback change nothing that is read."""
        if entry["action"] != "reschedule_session":
            return
        moved = entry["result"]["session"]
        session = self.sessions.get(moved["session_id"])
        if session is None:
            raise ValueError(f"Action log refers to unknown session {moved['session_id']!r}")
        session.start = to_ist(parse_datetime(moved["start"]))


def _load_students(rows: list[dict], notes: list[str]) -> dict[str, Student]:
    students = {}
    for row in rows:
        student_id = normalize_id(row["student_id"])
        name = clean_name(row["name"])
        if name != row["name"]:
            notes.append(f"{student_id}: name {row['name']!r} cleaned to {name!r}")
        students[student_id] = Student(
            student_id=student_id,
            name=name,
            grade=row["grade"],
            coach_id=normalize_id(row["coach_id"]),
            parent_ids=tuple(normalize_id(p) for p in row["parent_ids"]),
            status=row["status"],
        )
    return students


def _load_parents(rows: list[dict]) -> dict[str, Parent]:
    return {
        normalize_id(row["parent_id"]): Parent(
            parent_id=normalize_id(row["parent_id"]),
            name=row["name"],
            student_ids=tuple(normalize_id(s) for s in row["student_ids"]),
        )
        for row in rows
    }


def _load_coaches(rows: list[dict]) -> dict[str, Coach]:
    return {
        normalize_id(row["coach_id"]): Coach(
            coach_id=normalize_id(row["coach_id"]),
            name=row["name"],
            student_ids=tuple(normalize_id(s) for s in row["student_ids"]),
        )
        for row in rows
    }


def _load_roadmaps(rows: list[dict]) -> dict[str, dict]:
    # Already in the exact shape get_roadmap returns; copied so callers can never edit the source.
    return {normalize_id(row["student_id"]): copy.deepcopy(row) for row in rows}


def _load_sessions(rows: list[dict], notes: list[str]) -> dict[str, Session]:
    sessions: dict[str, Session] = {}
    raw_by_id: dict[str, dict] = {}
    for row in rows:
        session_id = normalize_id(row["session_id"])
        if session_id in raw_by_id:
            if raw_by_id[session_id] != row:
                raise ValueError(f"Conflicting duplicate rows for session {session_id}")
            notes.append(f"{session_id}: exact duplicate row dropped")
            continue
        raw_by_id[session_id] = row

        start = parse_datetime(row["start"])
        if start.tzinfo is None:
            raise ValueError(f"Session {session_id} start has no UTC offset: {row['start']!r}")
        if not row["start"].endswith("+05:30"):
            notes.append(f"{session_id}: start {row['start']!r} converted to IST {to_ist(start).isoformat()}")

        sessions[session_id] = Session(
            session_id=session_id,
            student_id=normalize_id(row["student_id"]),
            mentor_id=normalize_id(row["mentor_id"]),
            mentor_name=row["mentor_name"],
            type=row["type"],
            start=to_ist(start),
            duration_min=int(row["duration_min"]),
            status=row["status"],
            summary=row.get("summary_for_family") or None,
            # internal_note is deliberately not copied.
        )
    return sessions


def _load_progress(rows: list[dict], notes: list[str]) -> list[ProgressEntry]:
    entries = []
    for row in rows:
        entry = ProgressEntry(
            log_id=row["log_id"],
            student_id=normalize_id(row["student_id"]),
            date=parse_data_date(row["date"]),
            text=row["text"],
        )
        if entry.student_id != row["student_id"]:
            notes.append(f"{entry.log_id}: student_id {row['student_id']!r} normalised to {entry.student_id}")
        if entry.date.isoformat() != row["date"]:
            notes.append(f"{entry.log_id}: date {row['date']!r} read day-first as {entry.date.isoformat()}")
        entries.append(entry)
    return sorted(entries, key=lambda e: (e.date, e.log_id))


def _load_faqs(rows: list[dict], notes: list[str]) -> list[Faq]:
    newest: dict[tuple[str, str], Faq] = {}  # (question, audience) -> newest entry
    for row in rows:
        faq = Faq(
            faq_id=row["faq_id"],
            question=row["question"],
            answer=row["answer"],
            category=row["category"],
            updated_at=parse_data_date(row["updated_at"]),
            audience=row["audience"],
        )
        key = (question_key(faq.question), faq.audience)
        kept = newest.get(key)
        if kept is None or faq.updated_at > kept.updated_at:
            if kept is not None:
                notes.append(f"{kept.faq_id}: superseded by newer {faq.faq_id} (same question)")
            newest[key] = faq
        else:
            notes.append(f"{faq.faq_id}: superseded by newer {kept.faq_id} (same question)")
    return sorted(newest.values(), key=lambda f: f.faq_id)
