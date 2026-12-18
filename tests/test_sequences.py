"""Multi-step flows and odd-but-valid inputs, run over HTTP the way the hidden test script would."""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.store import Store
from tests.conftest import error_code


def log_lines(path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def starts(call, caller_id, role, student_id) -> dict[str, str]:
    sessions = call("list_sessions", caller_id, role, student_id=student_id)["data"]["sessions"]
    return {s["session_id"]: s["start"] for s in sessions}


def test_messy_session_id_is_normalised(call):
    body = call("reschedule_session", "P014", "parent", session_id=" s005 ", new_datetime="2026-12-28T17:30:00+05:30")
    assert body["data"]["session"]["session_id"] == "S005"


def test_full_week_sequence_with_restart_and_reset(client, call, isolated_logs):
    log_path = isolated_logs / "actions_log.jsonl"

    # 1. Parent moves S005 (ST014, mentor M05) from 29 Dec 16:30 to 28 Dec 17:30.
    assert call("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")["ok"]
    assert starts(call, "P014", "parent", "ST014")["S005"] == "2026-12-28T17:30:00+05:30"

    # 2. The new slot now blocks M05 for another family (ST007's S040)...
    blocked = call("reschedule_session", "P008", "parent", session_id="S040", new_datetime="2026-12-28T17:30:00+05:30")
    assert error_code(blocked) == "invalid_request" and "ST014" not in blocked["error"]["message"]
    # ...and the old slot is free again.
    assert call("reschedule_session", "P008", "parent", session_id="S040", new_datetime="2026-12-29T16:30:00+05:30")["ok"]

    # 3. Escalate and leave feedback.
    assert call("escalate_to_coach", "P014", "parent", student_id="ST014", reason="schedule_change",
                summary="Moved S005 to 28 Dec; wants a regular weekday slot.")["data"]["task"]["task_id"] == "T-0001"
    assert call("log_feedback", "ST014", "teen", student_id="ST014", text="Evening slots work better.")["data"]["feedback"]["feedback_id"] == "FB-0001"
    assert [e["action"] for e in log_lines(log_path)] == [
        "reschedule_session", "reschedule_session", "escalate_to_coach", "log_feedback",
    ]

    # 4. Restart: a new app instance reads the same log and carries on.
    restarted = TestClient(create_app(Store.from_directory()))

    def post(tool, caller_id, role, **args):
        return restarted.post(f"/tools/{tool}", json={"caller_id": caller_id, "role": role, "args": args}).json()

    sessions = post("list_sessions", "C02", "coach", student_id="ST014")["data"]["sessions"]
    assert {s["session_id"]: s["start"] for s in sessions}["S005"] == "2026-12-28T17:30:00+05:30"
    sessions = post("list_sessions", "C03", "coach", student_id="ST007")["data"]["sessions"]
    assert {s["session_id"]: s["start"] for s in sessions}["S040"] == "2026-12-29T16:30:00+05:30"
    assert post("escalate_to_coach", "P014", "parent", student_id="ST014", reason="other", summary="Follow-up.")["data"]["task"]["task_id"] == "T-0002"
    assert post("log_feedback", "ST014", "teen", student_id="ST014", text="Thanks.")["data"]["feedback"]["feedback_id"] == "FB-0002"

    # 5. Reset: original schedule, empty log, ids start again.
    assert restarted.post("/reset").json()["ok"] is True
    assert log_path.read_text(encoding="utf-8") == ""
    sessions = post("list_sessions", "C02", "coach", student_id="ST014")["data"]["sessions"]
    assert {s["session_id"]: s["start"] for s in sessions}["S005"] == "2026-12-29T16:30:00+05:30"
    sessions = post("list_sessions", "C03", "coach", student_id="ST007")["data"]["sessions"]
    assert {s["session_id"]: s["start"] for s in sessions}["S040"] == "2026-12-29T18:00:00+05:30"
    assert post("escalate_to_coach", "P014", "parent", student_id="ST014", reason="other", summary="Again.")["data"]["task"]["task_id"] == "T-0001"
    assert post("log_feedback", "ST014", "teen", student_id="ST014", text="Again.")["data"]["feedback"]["feedback_id"] == "FB-0001"


def test_coach_escalation_is_forbidden_and_documented(client, call):
    assert error_code(call("escalate_to_coach", "C02", "coach", student_id="ST014", reason="other", summary="x")) == "forbidden"
    description = next(t["description"] for t in client.get("/tools").json()["tools"] if t["name"] == "escalate_to_coach")
    assert "forbidden" in description and "coach" in description.split("forbidden", 1)[1]


# --- paused student (ST013) -----------------------------------------------------------------------

def test_paused_student_data_is_readable_and_shows_status(call):
    [student] = call("list_students", "P013", "parent")["data"]["students"]
    assert (student["student_id"], student["status"]) == ("ST013", "paused")
    assert call("get_roadmap", "P013", "parent", student_id="ST013")["ok"]
    assert len(call("get_progress", "P013", "parent", student_id="ST013")["data"]["entries"]) == 4


def test_paused_student_has_no_upcoming_sessions_and_none_are_invented(call):
    assert call("list_sessions", "ST013", "teen", student_id="ST013", status="upcoming")["data"]["sessions"] == []


def test_paused_student_cannot_move_a_past_session_but_can_ask_for_help(call):
    assert error_code(call("reschedule_session", "P013", "parent", session_id="S063", new_datetime="2027-01-10T17:00:00+05:30")) == "invalid_request"
    assert call("escalate_to_coach", "P013", "parent", student_id="ST013", reason="other", summary="When does the pause end?")["data"]["task"]["coach_id"] == "C03"


# --- newest student without a roadmap (ST015) -----------------------------------------------------

def test_student_without_roadmap_gets_not_found_and_empty_progress(call):
    roadmap = call("get_roadmap", "P015", "parent", student_id="ST015")
    assert error_code(roadmap) == "not_found" and "does not have a roadmap yet" in roadmap["error"]["message"]
    assert call("get_progress", "P015", "parent", student_id="ST015")["data"]["entries"] == []


def test_session_booked_inside_winter_break_is_listed_and_can_be_moved_out(call):
    # S068 is on 3 Jan 2027, inside the break (a data problem). It is shown as recorded, and can be moved out.
    upcoming = starts(call, "P015", "parent", "ST015")
    assert upcoming == {"S068": "2027-01-03T18:30:00+05:30"}
    moved = call("reschedule_session", "P015", "parent", session_id="S068", new_datetime="2027-01-05T18:30:00+05:30")
    assert moved["data"]["session"]["start"] == "2027-01-05T18:30:00+05:30"


def test_session_cannot_be_moved_to_another_day_inside_winter_break(call, isolated_logs):
    body = call("reschedule_session", "P015", "parent", session_id="S068", new_datetime="2027-01-02T18:30:00+05:30")
    assert error_code(body) == "invalid_request"
    assert log_lines(isolated_logs / "actions_log.jsonl") == []


@pytest.mark.parametrize("tool, args", [
    ("escalate_to_coach", {"student_id": "ST015", "reason": "academic", "summary": "Roadmap not set up yet."}),
    ("log_feedback", {"student_id": "ST015", "text": "Onboarding was smooth."}),
])
def test_new_student_actions_work(call, tool, args):
    assert call(tool, "P015", "parent", **args)["ok"]
