"""Action tools: what may change, what must be refused, and that changes persist and reset cleanly."""

import json
from dataclasses import replace
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.clock import IST
from app.main import create_app
from app.store import Store
from tests.conftest import error_code


@pytest.fixture
def log_path(isolated_logs):
    return isolated_logs / "actions_log.jsonl"


def log_lines(path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def start_of(call, caller_id, role, student_id, session_id) -> str:
    sessions = call("list_sessions", caller_id, role, student_id=student_id)["data"]["sessions"]
    return next(s["start"] for s in sessions if s["session_id"] == session_id)


def move_s005(call, new_datetime, caller=("P014", "parent")):
    """S005: ST014's session with mentor M05, 2026-12-29 16:30 IST, 45 min."""
    return call("reschedule_session", *caller, session_id="S005", new_datetime=new_datetime)


# --- reschedule: success and visibility -----------------------------------------------------------

def test_reschedule_is_visible_in_list_sessions_and_logged(call, log_path):
    assert move_s005(call, "2026-12-28T17:30:00+05:30")["ok"]
    assert start_of(call, "P014", "parent", "ST014", "S005") == "2026-12-28T17:30:00+05:30"
    [entry] = log_lines(log_path)
    assert entry["action"] == "reschedule_session" and entry["caller_id"] == "P014"
    assert entry["result"]["session"]["start"] == "2026-12-28T17:30:00+05:30"


def test_utc_input_is_stored_and_returned_in_ist(call):
    body = move_s005(call, "2026-12-28T12:00:00Z")
    assert body["data"]["session"]["start"] == "2026-12-28T17:30:00+05:30"


@pytest.mark.parametrize("caller", [("ST014", "teen"), ("C02", "coach")])
def test_teen_and_coach_may_reschedule_their_own_session(call, caller):
    assert move_s005(call, "2026-12-28T17:30:00+05:30", caller)["ok"]


# --- reschedule: boundaries -----------------------------------------------------------------------

def test_new_time_exactly_12_hours_ahead_is_allowed(call):
    assert move_s005(call, "2026-12-21T22:00:00+05:30")["ok"]  # now is 10:00 IST


def test_new_time_just_under_12_hours_ahead_is_refused(call):
    assert error_code(move_s005(call, "2026-12-21T21:59:00+05:30")) == "invalid_request"


@pytest.mark.parametrize("now, allowed", [((2026, 12, 29, 4, 30), True), ((2026, 12, 29, 4, 31), False)])
def test_current_session_must_be_at_least_12_hours_away(store, now, allowed):
    client = TestClient(create_app(replace(store, now=datetime(*now, tzinfo=IST))))
    body = {"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2027-01-10T17:00:00+05:30"}}
    assert client.post("/tools/reschedule_session", json=body).json()["ok"] is allowed


def test_back_to_back_with_own_session_is_allowed(call):
    # S067 (same student) starts 2026-12-26 18:00; S005 lasts 45 min, so 17:15 ends exactly at 18:00.
    assert move_s005(call, "2026-12-26T17:15:00+05:30")["ok"]


def test_moving_by_a_few_minutes_does_not_clash_with_itself(call):
    assert move_s005(call, "2026-12-29T16:45:00+05:30")["ok"]


def test_cancelled_session_does_not_block_its_slot(call):
    # S009 (mentor M05, 2026-12-23 18:00) is cancelled, so M05 is free then.
    assert move_s005(call, "2026-12-23T18:00:00+05:30")["ok"]


def test_first_day_after_winter_break_is_allowed(call):
    assert move_s005(call, "2027-01-04T00:00:00+05:30")["ok"]


# --- reschedule: refusals (and nothing is written) ------------------------------------------------

REFUSALS = [
    # (caller, args, expected code, why)
    (("P005", "parent"), {"session_id": "S009", "new_datetime": "2026-12-28T17:00:00+05:30"}, "invalid_request", "cancelled"),
    (("ST010", "teen"), {"session_id": "S008", "new_datetime": "2026-12-28T17:00:00+05:30"}, "invalid_request", "completed"),
    (("P002", "parent"), {"session_id": "S006", "new_datetime": "2026-12-28T17:00:00+05:30"}, "invalid_request", "stale scheduled, in the past"),
    (("P008", "parent"), {"session_id": "S007", "new_datetime": "2026-12-28T17:00:00+05:30"}, "invalid_request", "S007 (UTC) is 1.5h away"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-20T17:00:00+05:30"}, "invalid_request", "new time in the past"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-29T16:30:00+05:30"}, "invalid_request", "same time"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-29T11:00:00Z"}, "invalid_request", "same time, given in UTC"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-31T17:00:00+05:30"}, "invalid_request", "winter break"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-29T19:00:00Z"}, "invalid_request", "29 Dec UTC is 30 Dec IST"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-29T23:30:00+05:30"}, "invalid_request", "ends inside the break"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2027-01-03T23:00:00+05:30"}, "invalid_request", "last day of the break"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-26T18:00:00+05:30"}, "invalid_request", "student's own S067"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-26T17:30:00+05:30"}, "invalid_request", "partly overlaps S067"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-29T18:00:00+05:30"}, "invalid_request", "mentor busy (S040)"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00"}, "needs_clarification", "no offset"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "2026-12-28"}, "needs_clarification", "no time of day"),
    (("P014", "parent"), {"session_id": "S005", "new_datetime": "next tuesday 5pm"}, "invalid_request", "not a datetime"),
    (("P014", "parent"), {"session_id": "S999", "new_datetime": "2026-12-28T17:30:00+05:30"}, "not_found", "no such session"),
    (("P001", "parent"), {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}, "forbidden", "another family's session"),
    (("ST007", "teen"), {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}, "forbidden", "another teen's session"),
    (("C01", "coach"), {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}, "forbidden", "another coach's student"),
]


@pytest.mark.parametrize("caller, args, code, why", REFUSALS, ids=[r[3] for r in REFUSALS])
def test_refused_reschedule_changes_nothing(call, log_path, caller, args, code, why):
    before = call("list_sessions", "C02", "coach", student_id="ST014")["data"]
    assert error_code(call("reschedule_session", *caller, **args)) == code
    assert log_lines(log_path) == []
    assert call("list_sessions", "C02", "coach", student_id="ST014")["data"] == before


def test_mentor_clash_does_not_reveal_the_other_student(call):
    message = move_s005(call, "2026-12-29T18:00:00+05:30")["error"]["message"]
    for leak in ("ST007", "S040", "Rohan", "Bhatia"):
        assert leak not in message


def test_fourth_reschedule_in_a_month_is_refused(call, log_path):
    for new_time in ("2026-12-28T17:30:00+05:30", "2026-12-27T17:30:00+05:30", "2026-12-28T15:00:00+05:30"):
        assert move_s005(call, new_time)["ok"]
    body = move_s005(call, "2026-12-27T15:00:00+05:30")
    assert error_code(body) == "invalid_request" and "3" in body["error"]["message"]
    # The limit is per student, across all their sessions.
    other = call("reschedule_session", "P014", "parent", session_id="S067", new_datetime="2026-12-24T17:00:00+05:30")
    assert error_code(other) == "invalid_request"
    assert len(log_lines(log_path)) == 3


def test_monthly_limit_is_per_student(call):
    for new_time in ("2026-12-28T17:30:00+05:30", "2026-12-27T17:30:00+05:30", "2026-12-28T15:00:00+05:30"):
        assert move_s005(call, new_time)["ok"]
    assert call("reschedule_session", "P012", "parent", session_id="S060", new_datetime="2026-12-27T10:00:00+05:30")["ok"]


# --- escalate_to_coach and log_feedback -----------------------------------------------------------

def test_escalation_goes_to_the_students_own_coach(call):
    # P004's children have different coaches: ST005 -> C01, ST006 -> C02.
    first = call("escalate_to_coach", "P004", "parent", student_id="ST005", reason="schedule_change", summary="Exam clash.")
    second = call("escalate_to_coach", "P004", "parent", student_id="st006", reason=" wellbeing ", summary="Seems stressed.")
    assert first["data"]["task"] == {"task_id": "T-0001", "student_id": "ST005", "coach_id": "C01", "reason": "schedule_change"}
    assert second["data"]["task"] == {"task_id": "T-0002", "student_id": "ST006", "coach_id": "C02", "reason": "wellbeing"}


def test_escalation_reason_is_free_text_not_a_fixed_list(call):
    assert call("escalate_to_coach", "ST001", "teen", student_id="ST001", reason="exam_stress", summary="Needs a lighter week.")["ok"]


@pytest.mark.parametrize(
    "caller, args, code",
    [
        (("C01", "coach"), {"student_id": "ST001", "reason": "other", "summary": "x"}, "forbidden"),
        (("P001", "parent"), {"student_id": "ST002", "reason": "other", "summary": "x"}, "forbidden"),
        (("P001", "parent"), {"student_id": "ST999", "reason": "other", "summary": "x"}, "not_found"),
        (("P001", "parent"), {"student_id": "ST001", "reason": "  ", "summary": "x"}, "invalid_request"),
        (("P001", "parent"), {"student_id": "ST001", "reason": "other"}, "invalid_request"),
        (("P001", "parent"), {"student_id": "ST001", "reason": "other", "summary": "x" * 2001}, "invalid_request"),
        (("P001", "parent"), {"student_id": "ST001", "reason": "other", "summary": "x", "coach_id": "C02"}, "invalid_request"),
    ],
    ids=["coach-self", "other-family", "unknown-student", "blank-reason", "missing-summary", "too-long", "smuggled-coach"],
)
def test_refused_escalation_writes_nothing(call, log_path, caller, args, code):
    assert error_code(call("escalate_to_coach", *caller, **args)) == code
    assert log_lines(log_path) == []


def test_feedback_ids_are_unique_and_sequential(call):
    ids = [
        call("log_feedback", "ST010", "teen", student_id="ST010", text=f"Note {n}")["data"]["feedback"]["feedback_id"]
        for n in range(3)
    ]
    assert ids == ["FB-0001", "FB-0002", "FB-0003"]


@pytest.mark.parametrize(
    "caller, args, code",
    [
        (("ST010", "teen"), {"student_id": "ST004", "text": "hi"}, "forbidden"),
        (("ST010", "teen"), {"student_id": "ST999", "text": "hi"}, "not_found"),
        (("ST010", "teen"), {"student_id": "ST010", "text": "   "}, "invalid_request"),
    ],
    ids=["other-student", "unknown-student", "blank-text"],
)
def test_refused_feedback_writes_nothing(call, log_path, caller, args, code):
    assert error_code(call("log_feedback", *caller, **args)) == code
    assert log_lines(log_path) == []


# --- persistence, restart and reset ---------------------------------------------------------------

def test_actions_survive_a_restart(call, log_path):
    move_s005(call, "2026-12-28T17:30:00+05:30")
    call("escalate_to_coach", "P009", "parent", student_id="ST009", reason="mentor_change", summary="Timing clash.")

    restarted = TestClient(create_app(Store.from_directory()))  # a new process reading the same log
    sessions = restarted.post("/tools/list_sessions", json={
        "caller_id": "P014", "role": "parent", "args": {"student_id": "ST014", "status": "upcoming"},
    }).json()["data"]["sessions"]
    assert {s["session_id"]: s["start"] for s in sessions}["S005"] == "2026-12-28T17:30:00+05:30"

    task = restarted.post("/tools/escalate_to_coach", json={
        "caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "other", "summary": "Again."},
    }).json()["data"]["task"]
    assert task["task_id"] == "T-0002"  # ids continue, never repeat


def test_monthly_limit_survives_a_restart(call):
    for new_time in ("2026-12-28T17:30:00+05:30", "2026-12-27T17:30:00+05:30", "2026-12-28T15:00:00+05:30"):
        move_s005(call, new_time)
    restarted = TestClient(create_app(Store.from_directory()))
    body = restarted.post("/tools/reschedule_session", json={
        "caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-27T15:00:00+05:30"},
    }).json()
    assert error_code(body) == "invalid_request"


@pytest.mark.parametrize("request_body", [None, {}], ids=["no-body", "empty-json"])
def test_reset_restores_data_and_empties_the_log(client, call, log_path, request_body):
    move_s005(call, "2026-12-28T17:30:00+05:30")
    call("log_feedback", "ST010", "teen", student_id="ST010", text="Too fast.")
    assert len(log_lines(log_path)) == 2

    response = client.post("/reset") if request_body is None else client.post("/reset", json=request_body)
    assert response.status_code == 200 and response.json()["ok"] is True
    assert log_path.read_text(encoding="utf-8") == ""
    assert start_of(call, "P014", "parent", "ST014", "S005") == "2026-12-29T16:30:00+05:30"
    assert call("log_feedback", "ST010", "teen", student_id="ST010", text="Again.")["data"]["feedback"]["feedback_id"] == "FB-0001"


def test_reset_restores_the_monthly_allowance(client, call):
    for new_time in ("2026-12-28T17:30:00+05:30", "2026-12-27T17:30:00+05:30", "2026-12-28T15:00:00+05:30"):
        move_s005(call, new_time)
    client.post("/reset")
    assert move_s005(call, "2026-12-27T15:00:00+05:30")["ok"]


def test_corrupt_log_stops_startup_instead_of_forgetting_actions(log_path):
    log_path.write_text('{"action": "log_feedback"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        Store.from_directory()


def test_log_referring_to_unknown_session_stops_startup(log_path):
    entry = {"action": "reschedule_session", "result": {"session": {"session_id": "S999", "start": "2026-12-28T17:30:00+05:30"}}}
    log_path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        Store.from_directory()


def test_data_files_are_untouched_by_actions_and_reset(client, call):
    from app.store import DEFAULT_DATA_DIR

    before = {p.name: p.read_bytes() for p in DEFAULT_DATA_DIR.iterdir()}
    move_s005(call, "2026-12-28T17:30:00+05:30")
    client.post("/reset")
    assert {p.name: p.read_bytes() for p in DEFAULT_DATA_DIR.iterdir()} == before


# --- trace log ------------------------------------------------------------------------------------

def test_trace_records_metadata_only(client, call, isolated_logs):
    secret = "My dad shouts at me, call +91-90000-99999"
    call("log_feedback", "ST010", "teen", student_id="ST010", text=secret)
    call("escalate_to_coach", "P009", "parent", student_id="ST009", reason="wellbeing", summary=secret)
    call("search_faqs", "ST001", "teen", query=secret)
    call("list_students", "C02", "coach", name="Vivaan")
    call("get_roadmap", "P001", "parent", student_id="ST002")  # refused

    lines = (isolated_logs / "logs" / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    assert len(records) == 5
    for record in records:
        assert set(record) == {"request_id", "tool", "role", "student_id", "session_id", "ok", "error", "latency_ms"}
    text = "\n".join(lines)
    for leak in ("shouts", "+91", "Vivaan", "wellbeing"):
        assert leak not in text
    assert records[-1]["ok"] is False and records[-1]["error"] == "forbidden" and records[-1]["student_id"] == "ST002"


def test_response_carries_the_trace_request_id(client, isolated_logs):
    response = client.post("/tools/list_students", json={"caller_id": "P001", "role": "parent", "args": {}})
    record = json.loads((isolated_logs / "logs" / "trace.jsonl").read_text(encoding="utf-8"))
    assert response.headers["X-Request-ID"] == record["request_id"]
