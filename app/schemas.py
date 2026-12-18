"""Request and argument models, plus the tool descriptions a model reads from GET /tools.

Descriptions are written for the model that chooses tools: when to call, what to pass, what comes back,
and what to do on each error code.
"""

from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.store import normalize_id


class ToolRequest(BaseModel):
    """The body of POST /tools/<name>. Identity is checked by policy.resolve_caller, not here."""

    caller_id: str
    role: str
    args: dict[str, Any] = Field(default_factory=dict)


class Args(BaseModel):
    """Base for tool arguments: unknown fields are rejected, so a model cannot sneak in e.g. caller_id."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


StudentId = Annotated[
    str,
    Field(min_length=1, max_length=20, description="Student id from list_students, e.g. 'ST001'."),
    AfterValidator(normalize_id),
]
IsoDate = Annotated[
    str,
    Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="A calendar date as YYYY-MM-DD, e.g. '2026-11-01'."),
]


class ListStudentsArgs(Args):
    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Optional. First name, last name or the start of either, any case, e.g. 'aarav' or 'Mehta'.",
    )


class GetRoadmapArgs(Args):
    student_id: StudentId


class ListSessionsArgs(Args):
    student_id: StudentId
    status: Literal["upcoming", "past"] | None = Field(
        default=None,
        description="'upcoming' = sessions that have not ended yet; 'past' = sessions that have ended; omit for all.",
    )


class GetProgressArgs(Args):
    model_config = ConfigDict(populate_by_name=True)

    student_id: StudentId
    from_: IsoDate | None = Field(default=None, alias="from", description="Optional start date, inclusive, YYYY-MM-DD.")
    to: IsoDate | None = Field(default=None, description="Optional end date, inclusive, YYYY-MM-DD.")


class SearchFaqsArgs(Args):
    query: str = Field(
        min_length=1,
        max_length=300,
        description="The user's question in plain words, e.g. 'how long is a mentor session'.",
    )


# --- descriptions ---------------------------------------------------------------------------------

_FORBIDDEN = (
    "forbidden: the user is not allowed to see this student. Tell them you cannot access that student's "
    "information. Do not retry with another id or role."
)
_NOT_FOUND_STUDENT = (
    "not_found: no student has this id. Call list_students to get the right id; never guess ids."
)
_INVALID = "invalid_request: an argument is missing or malformed; the message says which. Fix it and retry once."

DESCRIPTIONS: dict[str, str] = {
    "list_students": (
        "List the students the current user may act for: a teen sees only themselves, a parent sees their "
        "own children, a coach sees their assigned students. Call this first whenever the user names a "
        "student or says 'my son', 'my daughter' or 'my child', or whenever you need a student_id; every "
        "other student tool needs a student_id from here.\n"
        "Optional `name` filters by first or last name, or the start of either, ignoring case.\n"
        "Returns {students: [{student_id, name, grade, coach_id, status}]}. status 'paused' means the "
        "student's programme is on hold.\n"
        "If more than one student matches (two students can share a first name), do not pick one: list "
        "the matches by full name and ask the user which one they mean. An empty list means no student "
        "this user may see matches the name: say so, and do not try other names or ids to find them.\n"
        "Errors: " + _INVALID
    ),
    "get_roadmap": (
        "Get one student's roadmap: their goals, each broken into milestones with a status (done, "
        "in_progress, not_started) and a due_date (YYYY-MM-DD). Use for 'what's left on the roadmap?', "
        "'what is she working on?' or milestone deadlines. Not for sessions (use list_sessions) or "
        "weekly progress notes (use get_progress).\n"
        "Returns {student_id, updated_at, goals: [{goal_id, title, milestones: [...]}]}. updated_at is "
        "when the roadmap was last edited. If a newer progress note contradicts a milestone status, tell "
        "the user both and that the roadmap may be out of date; do not choose one yourself.\n"
        "Errors: not_found: the student does not exist, or has no roadmap yet (new students); tell the "
        "user it is not set up yet and do not invent one. " + _FORBIDDEN + " " + _INVALID
    ),
    "list_sessions": (
        "List one student's mentor sessions, sorted by start time, earliest first. Use for 'when is my "
        "next session?', 'what happened last session?', or to find the session_id before "
        "reschedule_session.\n"
        "`status`: 'upcoming' = sessions that have not ended yet (including one in progress right now); "
        "'past' = sessions that have ended; omit for all.\n"
        "Returns {sessions: [{session_id, student_id, type, mentor_name, start, duration_min, status, "
        "summary}]}. start is ISO 8601 in India time (+05:30); say 'IST' when you give a time. status is "
        "scheduled, completed or cancelled. summary is the note written for the family, or null.\n"
        "The next session is the first upcoming one whose status is 'scheduled'. A cancelled session will "
        "not happen; never present it as the next session. A past session still marked 'scheduled' has "
        "no recorded outcome; say that instead of assuming it took place.\n"
        "Errors: " + _FORBIDDEN + " " + _NOT_FOUND_STUDENT + " " + _INVALID
    ),
    "get_progress": (
        "Get the dated progress notes the coach has logged for one student, sorted by date, earliest "
        "first. Use for 'how is my child doing?' or 'what did she do in November?'.\n"
        "Optional `from` and `to` are dates as YYYY-MM-DD, both inclusive; omit both for every entry. "
        "Turn phrases like 'last month' into exact dates before calling.\n"
        "Returns {entries: [{log_id, student_id, date, text}]}. An empty list means nothing was logged in "
        "that range: say so, and do not guess how the student is doing.\n"
        "Errors: invalid_request: a date is not a real YYYY-MM-DD date, or `from` is after `to`; fix and "
        "retry once. " + _FORBIDDEN + " " + _NOT_FOUND_STUDENT
    ),
    "search_faqs": (
        "Search the programme FAQ: policies and how things work (rescheduling rules, session length, "
        "missed sessions, refunds, payments, breaks, workshops, the app, support hours, data privacy). "
        "Use for general questions, not for a particular student's data.\n"
        "`query` is the user's question in plain words, e.g. 'how long is a mentor session'.\n"
        "Returns {results: [{faq_id, question, answer, updated_at}]}, best match first. Answer only from "
        "the returned answer text, and mention updated_at if the user relies on a policy.\n"
        "An empty list means the FAQ does not cover the question. Tell the user you do not have that "
        "information; never answer policy questions from general knowledge.\n"
        "Errors: needs_clarification: the query had no searchable words (e.g. 'how do I'); ask the user "
        "what they want to know. " + _INVALID
    ),
}
