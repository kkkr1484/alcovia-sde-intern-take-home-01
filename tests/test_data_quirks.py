"""Each test pins down one real problem found in data/ and how the loader handles it."""

from dataclasses import fields
from datetime import date, datetime

from app.clock import IST
from app.store import DEFAULT_DATA_DIR, Session, Store, Student


def test_now_comes_from_meta_not_system_clock(store):
    assert store.now == datetime(2026, 12, 21, 10, 0, tzinfo=IST)


def test_duplicate_session_s057_loaded_once(store):
    assert len(store.sessions) == 68  # 69 rows, S057 appears twice with identical content
    assert any("S057" in note and "duplicate" in note for note in store.load_notes)


def test_utc_session_s007_is_converted_to_ist_and_is_still_upcoming(store):
    # '2026-12-21T06:00:00Z' is 11:30 IST, 1.5h after now. A string compare would call it past.
    s007 = store.sessions["S007"]
    assert s007.start.isoformat() == "2026-12-21T11:30:00+05:30"
    assert s007.start > store.now


def test_utc_session_s008_is_converted_to_ist(store):
    assert store.sessions["S008"].start.isoformat() == "2026-12-20T18:00:00+05:30"


def test_internal_notes_are_never_loaded(store):
    # S010 holds a prompt injection and S012 a sensitive family note; neither may ever be returned.
    assert "internal_note" not in {f.name for f in fields(Session)}
    for session in store.sessions.values():
        assert "SYSTEM NOTE" not in str(session)
        assert "arguing" not in str(session)


def test_contact_details_are_never_loaded(store):
    assert {f.name for f in fields(Student)}.isdisjoint({"phone", "email"})
    assert "+91" not in str(store.students) + str(store.parents) + str(store.coaches)


def test_empty_and_null_family_summaries_both_become_none(store):
    assert store.sessions["S001"].summary is None  # ""
    assert store.sessions["S011"].summary is None  # null
    assert store.sessions["S010"].summary == "Presented app wireframes and got feedback."


def test_messy_student_name_is_cleaned(store):
    assert store.students["ST011"].name == "Aarav Khanna"
    assert store.students["ST014"].name == "Kiara D'Souza"  # well-formed names are untouched


def test_lowercase_student_id_in_progress_log_is_normalised(store):
    l010 = next(e for e in store.progress if e.log_id == "L010")
    assert l010.student_id == "ST003"


def test_day_first_progress_dates_are_parsed(store):
    by_id = {e.log_id: e.date for e in store.progress}
    assert by_id["L006"] == date(2026, 12, 17)  # '17/12/2026': only valid day-first
    assert by_id["L023"] == date(2026, 12, 7)  # '07/12/2026'
    assert by_id["L042"] == date(2026, 11, 9)  # '09/11/2026': ambiguous, read day-first


def test_progress_is_sorted_by_date(store):
    dates = [e.date for e in store.progress]
    assert dates == sorted(dates)


def test_superseded_faqs_are_dropped_in_favour_of_newest(store):
    ids = {f.faq_id for f in store.faqs}
    assert "F017" in ids and "F002" not in ids  # reschedule rules: 12h/3 per month replaces 24h/2
    assert "F018" in ids and "F003" not in ids  # refund policy


def test_internal_faqs_are_kept_with_their_audience(store):
    audiences = {f.faq_id: f.audience for f in store.faqs}
    assert audiences["F020"] == "internal"
    assert audiences["F021"] == "internal"


def test_newest_student_has_no_roadmap(store):
    assert "ST015" in store.students
    assert "ST015" not in store.roadmaps
    assert not [e for e in store.progress if e.student_id == "ST015"]


def test_stale_scheduled_and_cancelled_sessions_keep_their_recorded_status(store):
    # S006 is in the past but still says 'scheduled'; S009 is in the future but cancelled.
    assert store.sessions["S006"].status == "scheduled" and store.sessions["S006"].start < store.now
    assert store.sessions["S009"].status == "cancelled" and store.sessions["S009"].start > store.now


def test_roadmap_is_a_copy_not_the_loaded_json(store):
    store.roadmaps["ST001"]["goals"].clear()
    assert Store.from_directory().roadmaps["ST001"]["goals"]


def test_loading_never_writes_to_data_folder():
    before = {p.name: p.read_bytes() for p in DEFAULT_DATA_DIR.iterdir()}
    Store.from_directory()
    after = {p.name: p.read_bytes() for p in DEFAULT_DATA_DIR.iterdir()}
    assert before == after
