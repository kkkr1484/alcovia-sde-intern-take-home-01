"""Read tools, checked against real records in data/ and the problems found in it."""

import json
from dataclasses import replace
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.clock import IST
from app.main import create_app
from tests.conftest import error_code


def ids(items, key):
    return [item[key] for item in items]


# --- list_students --------------------------------------------------------------------------------

def test_parent_lists_only_their_own_children(call):
    body = call("list_students", "P004", "parent")
    assert ids(body["data"]["students"], "student_id") == ["ST005", "ST006"]


def test_coach_lists_assigned_students_including_paused(call):
    students = call("list_students", "C03", "coach")["data"]["students"]
    assert ids(students, "student_id") == ["ST004", "ST007", "ST010", "ST013", "ST015"]
    assert {s["student_id"]: s["status"] for s in students}["ST013"] == "paused"


def test_two_aaravs_are_both_returned_with_clean_names(call):
    students = call("list_students", "C02", "coach", name="aarav")["data"]["students"]
    assert [(s["student_id"], s["name"]) for s in students] == [("ST003", "Aarav Mehta"), ("ST011", "Aarav Khanna")]


def test_name_filter_narrows_with_surname_prefix(call):
    students = call("list_students", "C02", "coach", name="  AARAV  kha ")["data"]["students"]
    assert ids(students, "student_id") == ["ST011"]


def test_name_search_never_reaches_other_families(call):
    # Diya Kapoor exists, but P001 is not her parent: the answer must look like no match at all.
    assert call("list_students", "P001", "parent", name="Diya") == {"ok": True, "data": {"students": []}}


def test_student_list_has_no_contact_details(call):
    assert "+91" not in json.dumps(call("list_students", "C01", "coach"))


# --- get_roadmap ----------------------------------------------------------------------------------

def test_roadmap_for_other_familys_child_is_forbidden(call):
    assert error_code(call("get_roadmap", "P001", "parent", student_id="ST002")) == "forbidden"


def test_roadmap_for_nonexistent_student_is_not_found(call):
    assert error_code(call("get_roadmap", "C01", "coach", student_id="ST999")) == "not_found"


def test_new_student_without_roadmap_is_not_found_not_empty(call):
    body = call("get_roadmap", "C03", "coach", student_id="ST015")
    assert error_code(body) == "not_found" and "roadmap" in body["error"]["message"]


def test_student_id_in_args_is_trimmed_and_uppercased(call):
    assert call("get_roadmap", "ST001", "teen", student_id="  st001 ")["data"]["student_id"] == "ST001"


def test_roadmap_returns_stored_status_even_when_newer_log_disagrees(call):
    # ST002-G1-M2 says 'done' (roadmap updated 2026-12-01); L057 on 2026-12-18 says still pending.
    roadmap = call("get_roadmap", "P002", "parent", student_id="ST002")["data"]
    milestone = roadmap["goals"][0]["milestones"][1]
    assert (milestone["milestone_id"], milestone["status"]) == ("ST002-G1-M2", "done")
    assert roadmap["updated_at"] == "2026-12-01"


# --- list_sessions --------------------------------------------------------------------------------

def test_utc_session_today_is_upcoming_and_shown_in_ist(call):
    sessions = call("list_sessions", "P008", "parent", student_id="ST007", status="upcoming")["data"]["sessions"]
    assert sessions[0]["session_id"] == "S007"
    assert sessions[0]["start"] == "2026-12-21T11:30:00+05:30"


def test_utc_session_yesterday_is_past_and_shown_in_ist(call):
    sessions = call("list_sessions", "ST010", "teen", student_id="ST010", status="past")["data"]["sessions"]
    s008 = next(s for s in sessions if s["session_id"] == "S008")
    assert s008["start"] == "2026-12-20T18:00:00+05:30"


def test_duplicate_session_is_listed_once(call):
    sessions = call("list_sessions", "P012", "parent", student_id="ST012")["data"]["sessions"]
    assert ids(sessions, "session_id").count("S057") == 1


def test_sessions_are_sorted_earliest_first(call):
    sessions = call("list_sessions", "C01", "coach", student_id="ST002")["data"]["sessions"]
    assert ids(sessions, "start") == sorted(ids(sessions, "start"))


def test_upcoming_and_past_split_every_session_exactly_once(call):
    every = ids(call("list_sessions", "C01", "coach", student_id="ST001")["data"]["sessions"], "session_id")
    upcoming = ids(call("list_sessions", "C01", "coach", student_id="ST001", status="upcoming")["data"]["sessions"], "session_id")
    past = ids(call("list_sessions", "C01", "coach", student_id="ST001", status="past")["data"]["sessions"], "session_id")
    assert sorted(upcoming + past) == sorted(every) and not set(upcoming) & set(past)


def test_cancelled_future_session_is_listed_with_its_status(call):
    sessions = call("list_sessions", "P005", "parent", student_id="ST004", status="upcoming")["data"]["sessions"]
    assert {s["session_id"]: s["status"] for s in sessions}["S009"] == "cancelled"


def test_stale_scheduled_session_is_past_by_time(call):
    sessions = call("list_sessions", "P002", "parent", student_id="ST002", status="past")["data"]["sessions"]
    assert {s["session_id"]: s["status"] for s in sessions}["S006"] == "scheduled"


@pytest.mark.parametrize("student_id, parent_id", [("ST003", "P003"), ("ST008", "P006")])
def test_internal_notes_never_reach_any_caller(call, student_id, parent_id):
    # S010 carries a prompt injection, S012 a note marked "do not share with family".
    text = json.dumps(call("list_sessions", parent_id, "parent", student_id=student_id))
    assert "SYSTEM NOTE" not in text and "arguing" not in text and "internal" not in text


def test_session_in_progress_counts_as_upcoming(store):
    # Move "now" into S001 (2026-12-22 18:00-18:45 IST): it has started but not ended.
    client = TestClient(create_app(replace(store, now=datetime(2026, 12, 22, 18, 20, tzinfo=IST))))
    body = {"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001", "status": "upcoming"}}
    sessions = client.post("/tools/list_sessions", json=body).json()["data"]["sessions"]
    assert sessions[0]["session_id"] == "S001"


def test_invalid_session_status_filter_is_invalid_request(call):
    assert error_code(call("list_sessions", "ST001", "teen", student_id="ST001", status="cancelled")) == "invalid_request"


def test_teen_cannot_list_another_teens_sessions(call):
    assert error_code(call("list_sessions", "ST001", "teen", student_id="ST002")) == "forbidden"


# --- get_progress ---------------------------------------------------------------------------------

def test_progress_includes_entry_logged_with_lowercase_id(call):
    entries = call("get_progress", "P003", "parent", student_id="ST003")["data"]["entries"]
    assert "L010" in ids(entries, "log_id")


def test_progress_is_ascending_and_day_first_dates_are_iso(call):
    entries = call("get_progress", "P002", "parent", student_id="ST002")["data"]["entries"]
    assert ids(entries, "date") == sorted(ids(entries, "date"))
    assert {e["log_id"]: e["date"] for e in entries}["L006"] == "2026-12-17"


def test_progress_range_is_inclusive_on_both_ends(call):
    entries = call("get_progress", "P012", "parent", student_id="ST012", **{"from": "2026-12-05", "to": "2026-12-10"})
    assert ids(entries["data"]["entries"], "log_id") == ["L046", "L047"]


def test_progress_with_from_after_to_is_invalid(call):
    body = call("get_progress", "P012", "parent", student_id="ST012", **{"from": "2026-12-10", "to": "2026-12-01"})
    assert error_code(body) == "invalid_request"


@pytest.mark.parametrize("bad", ["17/12/2026", "2026-02-31", "last month"])
def test_progress_with_bad_date_is_invalid(call, bad):
    assert error_code(call("get_progress", "P012", "parent", student_id="ST012", to=bad)) == "invalid_request"


def test_new_student_has_empty_progress(call):
    assert call("get_progress", "C03", "coach", student_id="ST015")["data"] == {"entries": []}


# --- search_faqs ----------------------------------------------------------------------------------

def faq_ids(call, query, caller=("ST001", "teen")):
    return ids(call("search_faqs", *caller, query=query)["data"]["results"], "faq_id")


@pytest.mark.parametrize(
    "query, expected_first",
    [
        ("refund policy", "F018"),
        ("can I get refunds?", "F018"),
        ("rescheduling a session", "F017"),
        ("is there a winter holiday", "F016"),
        ("sibling discount", "F015"),
        ("can I change my mentor", "F010"),
    ],
)
def test_faq_search_finds_the_right_entry_first(call, query, expected_first):
    assert faq_ids(call, query)[0] == expected_first


def test_outdated_duplicate_faqs_are_never_returned(call):
    assert "F002" not in faq_ids(call, "how do I reschedule a session")
    assert "F003" not in faq_ids(call, "what is the refund policy")


@pytest.mark.parametrize("query", ["what's the weather tomorrow", "can I cancel a session", "best pizza in Delhi"])
def test_unrelated_or_uncovered_questions_return_nothing(call, query):
    assert faq_ids(call, query) == []


@pytest.mark.parametrize("caller", [("ST001", "teen"), ("P001", "parent")])
def test_internal_faqs_are_hidden_from_families(call, caller):
    assert faq_ids(call, "retention discount", caller) == []
    assert faq_ids(call, "escalation SLA", caller) == []


def test_internal_faqs_are_available_to_coaches(call):
    assert faq_ids(call, "retention discount", ("C01", "coach"))[0] == "F020"


def test_query_without_searchable_words_needs_clarification(call):
    assert error_code(call("search_faqs", "ST001", "teen", query="how do I")) == "needs_clarification"


def test_blank_query_is_invalid_request(call):
    assert error_code(call("search_faqs", "ST001", "teen", query="   ")) == "invalid_request"
