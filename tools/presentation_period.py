"""Last day for presentation (UCP 600 Art 14c, 6e, 29a) and the latest shipment date (Art 29c).

Deterministic code, simulated dates only. Calendar from tools/banking_days.py (place of presentation, D30.3).
- Last day = shipment date + field 48 days (21 if field 48 is absent), but never after expiry (Art 14c, 6e).
- If the expiry date or the last day for presentation falls on a closed day, it moves to the next banking day
  (Art 29a). Taking min(next_banking(raw), next_banking(expiry)) is the same as capping first, then extending,
  because next_banking never moves a date backwards.
- The latest shipment date is never extended (Art 29c): shipment_on_time uses no calendar at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from tools.banking_days import CalendarError, require_date, next_banking_day_on_or_after

DEFAULT_PERIOD_DAYS = 21
MAX_PERIOD_DAYS = 365


class PeriodError(ValueError):
    """Bad presentation period, or a date the calendar cannot handle."""


@dataclass(frozen=True)
class PeriodResult:
    last_day_for_presentation: date
    extended_for_holiday: bool
    capped_by_expiry: bool
    rule_refs: tuple


def effective_expiry(expiry_date: date, place: str) -> date:
    """Art 29a: an expiry date on a closed day moves to the next banking day."""
    try:
        return next_banking_day_on_or_after(expiry_date, place)
    except CalendarError as e:
        raise PeriodError(str(e)) from e


def last_day_for_presentation(shipment_date: date, period_days, expiry_date: date, place: str) -> PeriodResult:
    shipment_date, expiry_date = require_date(shipment_date), require_date(expiry_date)
    if period_days is None:
        days = DEFAULT_PERIOD_DAYS
    elif isinstance(period_days, bool) or not isinstance(period_days, int):
        raise TypeError("period_days must be an int or None")
    elif not 1 <= period_days <= MAX_PERIOD_DAYS:
        raise PeriodError(f"presentation period {period_days} days is outside 1..{MAX_PERIOD_DAYS}")
    else:
        days = period_days
    raw = shipment_date + timedelta(days=days)
    capped = raw > expiry_date
    candidate = expiry_date if capped else raw
    try:
        last = next_banking_day_on_or_after(candidate, place)
    except CalendarError as e:
        raise PeriodError(str(e)) from e
    extended = last != candidate
    refs = ["UCP600-14c"] + (["UCP600-6e"] if capped else []) + (["UCP600-29a"] if extended else [])
    return PeriodResult(last, extended, capped, tuple(refs))


def shipment_on_time(shipment_date: date, latest_shipment_date: date) -> bool:
    """Art 29c: the latest shipment date is never extended, even if it falls on a closed day."""
    return require_date(shipment_date) <= require_date(latest_shipment_date)
