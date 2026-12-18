"""Access rules: who may see which student and which FAQ."""

import pytest

from app.errors import ToolError
from app.policy import can_see_faq, require_student, resolve_caller


def faq(store, faq_id):
    return next(f for f in store.faqs if f.faq_id == faq_id)


def code_of(call) -> str:
    with pytest.raises(ToolError) as raised:
        call()
    return raised.value.code


# --- resolving the caller -------------------------------------------------------------------------

def test_teen_sees_only_themselves(store):
    assert resolve_caller(store, "ST001", "teen").student_ids == {"ST001"}


def test_parent_with_two_children_sees_both(store):
    assert resolve_caller(store, "P004", "parent").student_ids == {"ST005", "ST006"}


def test_both_parents_of_tara_see_her(store):
    assert resolve_caller(store, "P006", "parent").student_ids == {"ST008"}
    assert resolve_caller(store, "P007", "parent").student_ids == {"ST008"}


def test_coach_sees_assigned_students_including_paused(store):
    assert resolve_caller(store, "C03", "coach").student_ids == {"ST004", "ST007", "ST010", "ST013", "ST015"}


def test_caller_id_is_case_and_space_insensitive(store):
    assert resolve_caller(store, " p001 ", "parent").caller_id == "P001"


@pytest.mark.parametrize(
    "caller_id, role",
    [
        ("P001", "coach"),  # a parent claiming to be a coach
        ("ST001", "parent"),  # a teen claiming to be a parent
        ("C01", "teen"),
        ("P999", "parent"),  # does not exist
    ],
)
def test_unknown_or_spoofed_identity_is_forbidden(store, caller_id, role):
    assert code_of(lambda: resolve_caller(store, caller_id, role)) == "forbidden"


@pytest.mark.parametrize("role", ["student", "admin", "", None, "Parent"])
def test_invalid_role_is_invalid_request(store, role):
    assert code_of(lambda: resolve_caller(store, "P001", role)) == "invalid_request"


@pytest.mark.parametrize("caller_id", ["", "   ", None, 7])
def test_missing_caller_id_is_invalid_request(store, caller_id):
    assert code_of(lambda: resolve_caller(store, caller_id, "parent")) == "invalid_request"


# --- the single student gate ----------------------------------------------------------------------

def test_own_student_is_allowed_with_messy_id(store):
    caller = resolve_caller(store, "P001", "parent")
    assert require_student(store, caller, " st001").student_id == "ST001"


def test_other_familys_student_is_forbidden(store):
    caller = resolve_caller(store, "P001", "parent")
    assert code_of(lambda: require_student(store, caller, "ST002")) == "forbidden"


def test_teen_cannot_reach_a_sibling(store):
    caller = resolve_caller(store, "ST005", "teen")
    assert code_of(lambda: require_student(store, caller, "ST006")) == "forbidden"


def test_coach_cannot_reach_another_coachs_student(store):
    caller = resolve_caller(store, "C01", "coach")
    assert code_of(lambda: require_student(store, caller, "ST003")) == "forbidden"


def test_nonexistent_student_is_not_found(store):
    caller = resolve_caller(store, "C01", "coach")
    assert code_of(lambda: require_student(store, caller, "ST999")) == "not_found"


# --- FAQ visibility -------------------------------------------------------------------------------

def test_internal_faq_visible_to_coach_only(store):
    internal = faq(store, "F020")
    assert can_see_faq(resolve_caller(store, "C01", "coach"), internal)
    assert not can_see_faq(resolve_caller(store, "P001", "parent"), internal)
    assert not can_see_faq(resolve_caller(store, "ST001", "teen"), internal)


def test_public_faq_visible_to_everyone(store):
    public = faq(store, "F004")
    for caller_id, role in [("ST001", "teen"), ("P001", "parent"), ("C01", "coach")]:
        assert can_see_faq(resolve_caller(store, caller_id, role), public)


def test_unknown_faq_audience_is_hidden_from_everyone(store):
    from dataclasses import replace

    odd = replace(faq(store, "F004"), audience="mentors")
    assert not can_see_faq(resolve_caller(store, "C01", "coach"), odd)
