"""Banking days, the examination deadline and the day-4 senior takeover (UCP 600 Art 14b; D8, D14, D30.3, D38).

Deterministic code: never a model, never wall-clock time. Only the simulated dates passed in are used.
The calendar comes from rules/holidays.json for the place of presentation only (D30.3): every Sunday, the Saturdays of
the month listed in `saturdays_of_month` (D38: 2nd and 4th for CHENNAI) and the listed holidays are closed.
An unknown place, or any date in a year the file does not cover, raises CalendarError. There is no silent default.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

HOLIDAYS_FILE = Path(__file__).resolve().parents[1] / "rules" / "holidays.json"
DEADLINE_DAYS = 5          # Art 14b: five banking days following the day of presentation
SENIOR_TAKEOVER_DAYS = 4   # D14: no decision by day 4 -> senior takes over
RULE_REF = "UCP600-14b"


class CalendarError(ValueError):
    """Unknown place of presentation, or a date in a year the holiday file does not cover."""


@dataclass(frozen=True)
class DeadlineInfo:
    deadline: date
    senior_takeover_due: date
    banking_days_left: int
    holidays_skipped: tuple  # closed days strictly between presentation and deadline, ascending
    rule_ref: str = RULE_REF


@lru_cache(maxsize=None)
def _calendar() -> tuple:
    data = json.loads(HOLIDAYS_FILE.read_text(encoding="utf-8"))
    places = {}
    for name, p in data["places"].items():
        weekly = p["weekly_closed"]
        places[name] = (bool(weekly.get("sunday")), frozenset(weekly.get("saturdays_of_month", [])),
                        frozenset(date.fromisoformat(h["date"]) for h in p["holidays"]))
    return frozenset(data["covered_years"]), places


def require_date(d) -> date:
    if isinstance(d, datetime) or not isinstance(d, date):
        raise TypeError(f"expected a datetime.date (not a datetime), got {type(d).__name__}")
    return d


def _place(place: str) -> tuple:
    if not isinstance(place, str):
        raise TypeError("place must be a string")
    _, places = _calendar()
    if place not in places:
        raise CalendarError(f"no holiday list for place of presentation {place}")
    return places[place]


def is_banking_day(d: date, place: str) -> bool:
    d = require_date(d)
    sunday_closed, closed_saturdays, holidays = _place(place)
    years, _ = _calendar()
    if d.year not in years:
        raise CalendarError(f"no holiday list for {d.year} (covered: {sorted(years)})")
    if d.weekday() == 6 and sunday_closed:
        return False
    if d.weekday() == 5 and (d.day - 1) // 7 + 1 in closed_saturdays:
        return False
    return d not in holidays


def next_banking_day_on_or_after(d: date, place: str) -> date:
    d = require_date(d)
    while not is_banking_day(d, place):
        d += timedelta(days=1)
    return d


def nth_banking_day_after(d: date, n: int, place: str) -> date:
    """The n-th banking day following d (d itself never counts)."""
    d = require_date(d)
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise TypeError("n must be a positive int")
    count = 0
    while count < n:
        d += timedelta(days=1)
        if is_banking_day(d, place):
            count += 1
    return d


def deadline(presentation_date: date, place: str) -> date:
    """Last day to examine (Art 14b): the 5th banking day following the day of presentation (D29: date as given)."""
    return nth_banking_day_after(presentation_date, DEADLINE_DAYS, place)


def senior_takeover_due(presentation_date: date, place: str) -> date:
    """D14: the 4th banking day following the day of presentation."""
    return nth_banking_day_after(presentation_date, SENIOR_TAKEOVER_DAYS, place)


def banking_days_left(as_of: date, deadline_date: date, place: str) -> int:
    """D8: banking days after as_of, up to and including the deadline. 0 once as_of is on or after the deadline."""
    as_of, deadline_date = require_date(as_of), require_date(deadline_date)
    is_banking_day(as_of, place)  # as_of must be in a covered year too
    count, d = 0, as_of
    while d < deadline_date:
        d += timedelta(days=1)
        if is_banking_day(d, place):
            count += 1
    return count


def closed_days_between(start: date, end: date, place: str) -> tuple:
    """Closed days strictly between start and end (weekly closures and listed holidays), ascending."""
    start, end = require_date(start), require_date(end)
    out, d = [], start + timedelta(days=1)
    while d < end:
        if not is_banking_day(d, place):
            out.append(d)
        d += timedelta(days=1)
    return tuple(out)


def deadline_info(presentation_date: date, as_of: date, place: str) -> DeadlineInfo:
    """Everything the Coordinator needs for routing (D7, D8, D14) in one call."""
    dl = deadline(presentation_date, place)
    return DeadlineInfo(deadline=dl, senior_takeover_due=senior_takeover_due(presentation_date, place),
                        banking_days_left=banking_days_left(as_of, dl, place),
                        holidays_skipped=closed_days_between(presentation_date, dl, place))
