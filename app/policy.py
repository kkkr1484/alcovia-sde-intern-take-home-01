"""Every access rule lives here. Tools never decide on their own who may see a student or an FAQ.

Identity comes only from caller_id + role (the logged-in user). Nothing in a tool's args can widen it.
"""

from dataclasses import dataclass
from typing import Literal, get_args

from app.errors import ToolError
from app.store import Faq, Store, Student, normalize_id

Role = Literal["teen", "parent", "coach"]
ROLES: tuple[str, ...] = get_args(Role)


@dataclass(frozen=True)
class Caller:
    caller_id: str
    role: Role
    student_ids: frozenset[str]  # the students this caller may see and act for


def resolve_caller(store: Store, caller_id: object, role: object) -> Caller:
    """Turn the raw identity from the request into a Caller, or refuse."""
    if not isinstance(role, str) or role not in ROLES:
        raise ToolError("invalid_request", f"role must be one of {', '.join(ROLES)}.")
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError("invalid_request", "caller_id must be a non-empty string.")

    cid = normalize_id(caller_id)
    student_ids = _linked_students(store, cid, role)
    if student_ids is None:
        raise ToolError("forbidden", f"No {role} account matches caller_id {caller_id!r}.")
    return Caller(caller_id=cid, role=role, student_ids=student_ids)


def _linked_students(store: Store, caller_id: str, role: str) -> frozenset[str] | None:
    """The students linked to this caller, or None if the caller does not exist in that role.

    Parent and coach links are recorded on both sides of the data; we require both sides to agree,
    so a one-sided mistake in the data can never grant access.
    """
    if role == "teen":
        return frozenset({caller_id}) if caller_id in store.students else None
    if role == "parent":
        parent = store.parents.get(caller_id)
        if parent is None:
            return None
        return frozenset(
            sid for sid in parent.student_ids
            if sid in store.students and caller_id in store.students[sid].parent_ids
        )
    coach = store.coaches.get(caller_id)
    if coach is None:
        return None
    return frozenset(
        sid for sid in coach.student_ids
        if sid in store.students and store.students[sid].coach_id == caller_id
    )


def require_student(store: Store, caller: Caller, student_id: str) -> Student:
    """The single gate for any student-level data or action.

    Unknown ID -> not_found. Real student the caller is not linked to -> forbidden.
    """
    sid = normalize_id(student_id)
    student = store.students.get(sid)
    if student is None:
        raise ToolError("not_found", f"No student with id {student_id!r}.")
    if sid not in caller.student_ids:
        raise ToolError("forbidden", f"You do not have access to student {sid}.")
    return student


# Who may use each action (on students they are linked to). Nothing in the brief, the FAQs or the samples
# stops teens; the sample log_feedback call is made by a teen. A coach escalating to themselves is meaningless.
ACTION_ROLES: dict[str, frozenset[str]] = {
    "reschedule_session": frozenset({"teen", "parent", "coach"}),
    "escalate_to_coach": frozenset({"teen", "parent"}),
    "log_feedback": frozenset({"teen", "parent", "coach"}),
}


def require_action_allowed(caller: Caller, action: str) -> None:
    if caller.role not in ACTION_ROLES[action]:
        raise ToolError("forbidden", f"A {caller.role} cannot use {action}.")


def can_see_faq(caller: Caller, faq: Faq) -> bool:
    """'all' FAQs are public; 'internal' ones are for coaches only; anything else is hidden (fail closed)."""
    if faq.audience == "all":
        return True
    if faq.audience == "internal":
        return caller.role == "coach"
    return False
