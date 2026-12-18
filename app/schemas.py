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


class RescheduleSessionArgs(Args):
    session_id: Annotated[
        str,
        Field(min_length=1, max_length=20, description="Session id from list_sessions, e.g. 'S005'."),
        AfterValidator(normalize_id),
    ]
    new_datetime: str = Field(
        min_length=1,
        max_length=40,
        description="New start time, ISO 8601 with a UTC offset, e.g. '2026-12-28T17:30:00+05:30' (IST).",
    )


class EscalateToCoachArgs(Args):
    student_id: StudentId
    reason: str = Field(
        min_length=1,
        max_length=50,
        description="Short category, e.g. mentor_change, schedule_change, wellbeing, academic, billing, complaint, other.",
    )
    summary: str = Field(
        min_length=1,
        max_length=2000,
        description="What the coach needs to know and what the user wants, in a few sentences.",
    )


class LogFeedbackArgs(Args):
    student_id: StudentId
    text: str = Field(min_length=1, max_length=2000, description="The feedback or complaint, in the user's words.")


# --- descriptions ---------------------------------------------------------------------------------

_FORBIDDEN = (
    "forbidden: the user is not allowed to see this student. Tell them you cannot access that student's "
    "information. Do not retry with another id or role."
)
_NOT_FOUND_STUDENT = (
    "not_found: no student has this id. Call list_students to get the right id; never guess ids."
)
_INVALID = "invalid_request: an argument is missing or malformed; the message says which. Fix it and retry once."
_UNKNOWN_CALLER = (
    "forbidden: the signed-in identity (caller_id and role) is not recognised; stop and tell the user you "
    "cannot access their account."
)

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
        "Errors: " + _INVALID + " " + _UNKNOWN_CALLER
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
        "no recorded outcome; say that instead of assuming it took place. A scheduled session between 30 "
        "December and 3 January falls in the winter break: tell the user it may need moving and offer to "
        "help, rather than confirming it.\n"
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
        "what they want to know. " + _INVALID + " " + _UNKNOWN_CALLER
    ),
    "reschedule_session": (
        "Move one scheduled session to a new start time. This really changes the family's calendar: only "
        "call it after the user has clearly asked for this exact session to move to this exact new time. "
        "Get the session_id from list_sessions first; never guess it from a weekday alone.\n"
        "`new_datetime` must be ISO 8601 with a UTC offset; use +05:30 for India time, e.g. "
        "'2026-12-28T17:30:00+05:30'.\n"
        "Rules (programme policy): the session must be 'scheduled', and both its current time and the new "
        "time must be at least 12 hours from now. No sessions from 30 December to 3 January (winter "
        "break). The new time must not overlap the student's other sessions or the mentor's other "
        "sessions. Each student can reschedule at most 3 times per calendar month.\n"
        "Returns {session: {...}} with the new start; list_sessions shows the change straight away.\n"
        "Errors: invalid_request: the move breaks a rule above (the message says which) or the time is "
        "not a valid datetime. Tell the user why; you may offer another time, but call again only after "
        "the user picks one. If the rules cannot be met, a teen or parent can ask for escalate_to_coach. needs_clarification: the time has no UTC offset, or no time of day; confirm the "
        "exact time with the user. not_found: no session has this id; call list_sessions. "
        + _FORBIDDEN
    ),
    "escalate_to_coach": (
        "Create a task for the student's guidance coach, for things the assistant cannot do or should not "
        "decide alone: changing mentor, a schedule problem the rules do not allow, wellbeing or safety "
        "concerns, billing questions, complaints that need a person. Teens and parents can use it; coaches "
        "cannot escalate to themselves. It creates a real task, so call it once per issue, after telling "
        "the user you are passing it to their coach.\n"
        "`reason` is a short category such as mentor_change, schedule_change, wellbeing, academic, "
        "billing, complaint or other. `summary` states what happened and what the user wants, in a few "
        "sentences, with no guesses added.\n"
        "Returns {task: {task_id, student_id, coach_id, reason}}. Nothing is sent to the coach immediately; "
        "do not promise a reply time.\n"
        "Errors: forbidden: the user cannot escalate for this student, or is a coach. Do not retry. "
        + _NOT_FOUND_STUDENT + " " + _INVALID
    ),
    "log_feedback": (
        "Record feedback or a complaint about the programme (a workshop, a session, a mentor, the app) "
        "for one student. Use it when the user wants their opinion recorded. If they also need something "
        "to change or someone to act, use escalate_to_coach instead or as well.\n"
        "`text` is the feedback in the user's own words; do not rewrite or soften it.\n"
        "Returns {feedback: {feedback_id, student_id}}. Call it once per piece of feedback.\n"
        "Errors: " + _FORBIDDEN + " " + _NOT_FOUND_STUDENT + " " + _INVALID
    ),
}
