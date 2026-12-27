"""
The local start time for a New-York session.

Hardcoding "21:55" is right on a machine set to New York and silently hours
wrong anywhere else, so these pin the conversion for several real zones, in
both halves of the year, and pin the daylight-saving divergence that a fixed
weekly trigger cannot follow.
"""
from datetime import date

import pytest

import schedule_times as st

NY = "America/New_York"
WINTER = date(2027, 1, 20)      # both zones on standard time
SUMMER = date(2027, 7, 20)      # both on summer time
GAP = date(2027, 3, 20)         # US has sprung forward, Europe has not


def at(on_date, local_tz, lead=5, start="22:00"):
    return st.local_start(NY, start, lead, on_date, local_tz).strftime("%H:%M")


def test_a_new_york_machine_starts_five_minutes_before():
    assert at(WINTER, NY) == "21:55"
    assert at(SUMMER, NY) == "21:55"


def test_a_utc_machine_in_winter():
    """New York is UTC-5 in January, so 22:00 there is 03:00 here."""
    assert at(WINTER, "UTC") == "02:55"


def test_a_utc_machine_in_summer():
    """UTC-4 in July, so an hour earlier than in winter."""
    assert at(SUMMER, "UTC") == "01:55"


def test_a_london_machine_tracks_new_york_except_in_the_gap():
    assert at(WINTER, "Europe/London") == "02:55"     # both standard
    assert at(SUMMER, "Europe/London") == "02:55"     # both summer
    assert at(GAP, "Europe/London") == "01:55"        # only the US has moved


def test_the_lead_time_is_subtracted():
    assert at(WINTER, NY, lead=0) == "22:00"
    assert at(WINTER, NY, lead=30) == "21:30"


def test_the_lead_can_cross_midnight_backwards():
    assert at(WINTER, NY, lead=5, start="00:10") == "00:05"
    assert at(WINTER, NY, lead=20, start="00:10") == "23:50"


# --- the divergence a fixed weekly trigger cannot follow ----------------------

def test_a_new_york_machine_never_drifts():
    """Same zone both sides, so daylight saving cancels out."""
    assert st.next_shift(NY, "22:00", 5, WINTER, NY) is None


def test_a_utc_machine_drifts_when_new_york_springs_forward():
    shift = st.next_shift(NY, "22:00", 5, WINTER, "UTC")
    assert shift is not None
    day, moved = shift
    assert day == date(2027, 3, 14)        # second Sunday in March
    assert moved == "01:55"


def test_a_london_machine_drifts_on_the_us_date_then_back():
    """
    Two shifts: the US moves first, Europe catches up a fortnight later.

    The second date is the 27th, not Europe's actual change date of Sunday the
    28th, and that is correct rather than off by one: 22:00 in New York on the
    evening of the 27th is 02:00 UTC on the 28th, which is already past the
    01:00 UTC moment Europe springs forward. The session crosses midnight, so
    the night that *starts* on the 27th is the first one affected.
    """
    first = st.next_shift(NY, "22:00", 5, WINTER, "Europe/London")
    assert first == (date(2027, 3, 14), "01:55")    # second Sunday, US moves
    second = st.next_shift(NY, "22:00", 5, first[0], "Europe/London")
    assert second == (date(2027, 3, 27), "02:55")   # the night Europe catches up


def test_no_shift_is_reported_outside_the_search_window():
    assert st.next_shift(NY, "22:00", 5, WINTER, "UTC", days=1) is None


# --- reading the real config -------------------------------------------------

def test_it_reads_the_session_from_the_shipped_config():
    tz, start, end = st.session_of("config.yaml")
    assert tz == NY
    assert (start, end) == ("22:00", "06:00")


def test_the_machine_readable_output_is_one_time(capsys):
    assert st.main(["--config", "config.yaml"]) == 0
    printed = capsys.readouterr().out.strip()
    assert len(printed.split(":")) == 2
    hours, minutes = (int(p) for p in printed.split(":"))
    assert 0 <= hours < 24 and 0 <= minutes < 60


def test_explain_names_the_session_and_the_machine(capsys):
    assert st.main(["--config", "config.yaml", "--explain"]) == 0
    out = capsys.readouterr().out
    assert NY in out
    assert "22:00-06:00" in out
    assert "before the session opens" in out
