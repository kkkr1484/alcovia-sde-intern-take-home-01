from datetime import date

import pytest

from app.clock import format_datetime, load_now, parse_data_date, parse_datetime, parse_iso_date


def test_utc_z_suffix_is_parsed_and_formatted_in_ist():
    assert format_datetime(parse_datetime("2026-12-29T20:00:00Z")) == "2026-12-30T01:30:00+05:30"


def test_datetime_without_offset_stays_naive_so_callers_can_refuse_it():
    assert parse_datetime("2026-12-28T17:30:00").tzinfo is None


@pytest.mark.parametrize("bad", ["17/12/2026", "2026-12-1", "20261217", "tomorrow", ""])
def test_tool_argument_dates_must_be_strict_iso(bad):
    with pytest.raises(ValueError):
        parse_iso_date(bad)


def test_dataset_dates_accept_day_first():
    assert parse_data_date("09/11/2026") == date(2026, 11, 9)
    assert parse_data_date("2026-11-09") == date(2026, 11, 9)


def test_impossible_dataset_date_is_rejected():
    with pytest.raises(ValueError):
        parse_data_date("31/02/2026")


def test_meta_with_unexpected_timezone_is_rejected():
    with pytest.raises(ValueError):
        load_now({"now": "2026-12-21T10:00:00+05:30", "timezone": "Europe/London"})
