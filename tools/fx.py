"""FX conversion to USD from the mock dated table in rules/fx_rates.json (D9).

Deterministic code, Decimal only, never a float and never a model. Used by the Coordinator for the
USD 1,000,000 SENIOR_REVIEW tier (presentation amount, D9) and by AML-side price benchmarking.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

FX_FILE = Path(__file__).resolve().parents[1] / "rules" / "fx_rates.json"


class FxError(ValueError):
    """Unknown currency, or no rate table on or before the date."""


@lru_cache(maxsize=None)
def _tables() -> tuple:
    data = json.loads(FX_FILE.read_text(encoding="utf-8"))
    tables = [(date.fromisoformat(t["effective_date"]), {c: Decimal(r) for c, r in t["rates"].items()})
              for t in data["tables"]]
    return tuple(sorted(tables, key=lambda t: t[0]))


def rate_table(on_date: date) -> tuple[date, dict]:
    """The table with the latest effective_date on or before on_date."""
    chosen = None
    for eff, rates in _tables():
        if eff <= on_date:
            chosen = (eff, rates)
    if chosen is None:
        raise FxError(f"no FX table on or before {on_date.isoformat()}")
    return chosen


def usd_equivalent(amount: Decimal, currency: str, on_date: date) -> tuple[Decimal, Decimal, date]:
    """Return (amount in USD, USD per unit rate used, table effective date). Not rounded: callers round."""
    if not isinstance(amount, Decimal):
        raise TypeError("amount must be a Decimal")
    eff, rates = rate_table(on_date)
    if currency not in rates:
        raise FxError(f"unknown currency {currency!r}")
    rate = rates[currency]
    return amount * rate, rate, eff
