"""tools/presentation_period.py: Art 14c (21 days / field 48, not after expiry), Art 29a extension, Art 29c."""
import sys
from datetime import date
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from tools.presentation_period import (PeriodError, effective_expiry, last_day_for_presentation,  # noqa: E402
                                       shipment_on_time)

C = "CHENNAI"


def test_default_21_days_case_09_is_late():
    r = last_day_for_presentation(date(2026, 11, 5), None, date(2026, 12, 20), C)
    assert r.last_day_for_presentation == date(2026, 11, 26)
    assert (r.extended_for_holiday, r.capped_by_expiry, r.rule_refs) == (False, False, ("UCP600-14c",))
    assert date(2026, 12, 1) > r.last_day_for_presentation  # presented 1 Dec: LATE_PRESENTATION


def test_schema_example_18_nov_gives_9_dec():
    assert last_day_for_presentation(date(2026, 11, 18), None, date(2026, 12, 31), C).last_day_for_presentation \
        == date(2026, 12, 9)


def test_field_48_period_used_when_stated():
    r = last_day_for_presentation(date(2026, 11, 18), 15, date(2026, 12, 31), C)
    assert r.last_day_for_presentation == date(2026, 12, 3)  # Thu, open
    assert not r.extended_for_holiday and not r.capped_by_expiry


def test_field_48_landing_on_4th_saturday_is_extended():
    r = last_day_for_presentation(date(2026, 11, 18), 10, date(2026, 12, 31), C)
    assert date(2026, 11, 28).weekday() == 5
    assert r.last_day_for_presentation == date(2026, 11, 30) and r.extended_for_holiday
    assert r.rule_refs == ("UCP600-14c", "UCP600-29a")


def test_capped_by_expiry():
    r = last_day_for_presentation(date(2026, 12, 1), None, date(2026, 12, 15), C)
    assert r.last_day_for_presentation == date(2026, 12, 15)
    assert r.capped_by_expiry and not r.extended_for_holiday
    assert r.rule_refs == ("UCP600-14c", "UCP600-6e")


def test_case_11_christmas_moves_to_monday_28_dec():
    # 4 Dec + 21 = Fri 25 Dec (Christmas), Sat 26 (4th Sat), Sun 27: next banking day Mon 28 Dec (Art 29a).
    r = last_day_for_presentation(date(2026, 12, 4), None, date(2027, 1, 20), C)
    assert r.last_day_for_presentation == date(2026, 12, 28)
    assert r.extended_for_holiday and not r.capped_by_expiry
    assert r.rule_refs == ("UCP600-14c", "UCP600-29a")


def test_capped_and_extended_together():
    # Expiry Fri 25 Dec (closed): last day moves to Mon 28 Dec, even though 21 days would run past expiry.
    r = last_day_for_presentation(date(2026, 12, 20), None, date(2026, 12, 25), C)
    assert r.last_day_for_presentation == date(2026, 12, 28)
    assert r.capped_by_expiry and r.extended_for_holiday
    assert r.rule_refs == ("UCP600-14c", "UCP600-6e", "UCP600-29a")


def test_expiry_on_closed_day_extended():
    assert effective_expiry(date(2027, 1, 1), C) == date(2027, 1, 2)   # holiday -> 1st Sat, open
    assert effective_expiry(date(2026, 12, 12), C) == date(2026, 12, 14)  # 2nd Sat + Sun
    assert effective_expiry(date(2026, 12, 14), C) == date(2026, 12, 14)


def test_art_29a_versus_29c_on_the_same_holiday():
    """Expiry and the last day for presentation move off Christmas; the latest shipment date never does."""
    holiday = date(2026, 12, 25)
    assert effective_expiry(holiday, C) == date(2026, 12, 28)
    assert last_day_for_presentation(date(2026, 12, 4), None, date(2027, 1, 20), C).last_day_for_presentation \
        == date(2026, 12, 28)
    assert shipment_on_time(holiday, holiday)
    assert not shipment_on_time(date(2026, 12, 28), holiday)  # shipped on the next banking day: LATE_SHIPMENT


def test_case_07_late_shipment():
    assert not shipment_on_time(date(2026, 11, 13), date(2026, 11, 10))


@pytest.mark.parametrize("days", [0, 366])
def test_bad_period(days):
    with pytest.raises(PeriodError):
        last_day_for_presentation(date(2026, 11, 18), days, date(2026, 12, 31), C)


def test_uncovered_year_or_place_is_an_error():
    with pytest.raises(PeriodError):
        last_day_for_presentation(date(2027, 12, 20), None, date(2028, 3, 1), C)
    with pytest.raises(PeriodError):
        last_day_for_presentation(date(2026, 11, 18), None, date(2026, 12, 31), "ATLANTIS")


def test_period_must_be_int():
    with pytest.raises(TypeError):
        last_day_for_presentation(date(2026, 11, 18), 21.0, date(2026, 12, 31), C)
