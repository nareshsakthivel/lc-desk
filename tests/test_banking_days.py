"""tools/banking_days.py: Art 14b deadline, D8 banking_days_left, D14 senior takeover, D38 Chennai calendar."""
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from tools.banking_days import (CalendarError, banking_days_left, closed_days_between, deadline,  # noqa: E402
                                deadline_info, is_banking_day, nth_banking_day_after, senior_takeover_due)

C = "CHENNAI"


@pytest.mark.parametrize("d", [date(2026, 12, 5), date(2026, 12, 19), date(2027, 1, 30)],
                         ids=["1st-sat", "3rd-sat", "5th-sat"])
def test_first_third_fifth_saturdays_are_open(d):
    assert d.weekday() == 5
    assert is_banking_day(d, C)


@pytest.mark.parametrize("d", [date(2026, 12, 12), date(2026, 12, 26), date(2027, 1, 9), date(2027, 1, 23)],
                         ids=["2nd-sat-dec", "4th-sat-dec", "2nd-sat-jan", "4th-sat-jan"])
def test_second_and_fourth_saturdays_are_closed(d):
    assert d.weekday() == 5
    assert not is_banking_day(d, C)


def test_sundays_closed_weekdays_open():
    assert not is_banking_day(date(2026, 12, 6), C)
    assert is_banking_day(date(2026, 12, 7), C)


@pytest.mark.parametrize("d", [date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 15), date(2027, 1, 26)])
def test_listed_holidays_closed(d):
    assert d.weekday() < 5
    assert not is_banking_day(d, C)


def test_d38_example_deadline_and_senior_takeover():
    # Tue 1 Dec 2026: Wed 2, Thu 3, Fri 4, Sat 5 (1st Sat, open) = day 4, Sun 6 closed, Mon 7 = day 5.
    assert deadline(date(2026, 12, 1), C) == date(2026, 12, 7)
    assert senior_takeover_due(date(2026, 12, 1), C) == date(2026, 12, 5)


def test_presentation_day_itself_never_counts():
    assert nth_banking_day_after(date(2026, 12, 7), 1, C) == date(2026, 12, 8)


def test_deadline_crossing_new_year_2027():
    # case-11: Mon 28 Dec: 29, 30, 31, (Fri 1 Jan holiday), Sat 2 Jan (1st Sat) = day 4, (Sun 3), Mon 4 Jan = day 5.
    info = deadline_info(date(2026, 12, 28), date(2026, 12, 29), C)
    assert info.deadline == date(2027, 1, 4)
    assert info.senior_takeover_due == date(2027, 1, 2)
    assert info.banking_days_left == 4
    assert info.holidays_skipped == (date(2027, 1, 1), date(2027, 1, 3))
    assert info.rule_ref == "UCP600-14b"


def test_deadline_skips_2nd_saturday_and_sunday():
    # Mon 7 Dec: 8, 9, 10, 11, (Sat 12 2nd Sat, Sun 13), Mon 14.
    assert deadline(date(2026, 12, 7), C) == date(2026, 12, 14)
    assert closed_days_between(date(2026, 12, 7), date(2026, 12, 14), C) == (date(2026, 12, 12), date(2026, 12, 13))


def test_deadline_across_christmas_and_4th_saturday():
    # Tue 22 Dec: 23, 24, (Fri 25 Christmas, Sat 26 4th Sat, Sun 27), 28, 29, 30.
    assert deadline(date(2026, 12, 22), C) == date(2026, 12, 30)
    assert senior_takeover_due(date(2026, 12, 22), C) == date(2026, 12, 29)


@pytest.mark.parametrize("as_of,left", [(date(2026, 12, 2), 4), (date(2026, 12, 4), 2), (date(2026, 12, 5), 1),
                                        (date(2026, 12, 6), 1), (date(2026, 12, 7), 0), (date(2026, 12, 9), 0)],
                         ids=["4", "2", "1-on-open-sat", "1-on-sunday", "0-on-deadline", "0-overdue"])
def test_banking_days_left(as_of, left):
    assert banking_days_left(as_of, date(2026, 12, 7), C) == left


def test_case_05_urgent_on_a_third_saturday_deadline():
    info = deadline_info(date(2026, 11, 16), date(2026, 11, 20), C)
    assert info.deadline == date(2026, 11, 21) and info.deadline.weekday() == 5
    assert info.banking_days_left == 1


def test_unknown_place_is_an_error_never_a_default():
    with pytest.raises(CalendarError):
        is_banking_day(date(2026, 12, 7), "ATLANTIS")
    with pytest.raises(CalendarError):
        deadline(date(2026, 12, 7), "chennai")  # exact key only


@pytest.mark.parametrize("d", [date(2025, 12, 31), date(2028, 1, 3)])
def test_uncovered_year_is_an_error(d):
    with pytest.raises(CalendarError):
        is_banking_day(d, C)


def test_deadline_running_into_an_uncovered_year_is_an_error():
    with pytest.raises(CalendarError):
        deadline(date(2027, 12, 29), C)


def test_as_of_in_uncovered_year_is_an_error():
    with pytest.raises(CalendarError):
        banking_days_left(date(2025, 12, 31), date(2026, 1, 5), C)


@pytest.mark.parametrize("bad", [datetime(2026, 12, 1, 9, 0), "2026-12-01", 20261201])
def test_only_plain_dates_accepted(bad):
    with pytest.raises(TypeError):
        deadline(bad, C)
