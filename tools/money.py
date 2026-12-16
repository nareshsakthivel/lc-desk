"""Decimal and money helpers shared by the calculators. Never a float.

Minor units per currency come from rules/currency_minor_units.json (the same table validate.py uses).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path

MINOR_UNITS_FILE = Path(__file__).resolve().parents[1] / "rules" / "currency_minor_units.json"
HUNDRED = Decimal(100)


class MoneyError(ValueError):
    """Unknown currency, too many decimals for the currency, a negative or non-finite amount."""


@lru_cache(maxsize=None)
def minor_units() -> dict:
    return json.loads(MINOR_UNITS_FILE.read_text(encoding="utf-8"))["minor_units"]


def require_decimal(value, name: str) -> Decimal:
    """Accept only a finite, non-negative Decimal. Floats, ints and strings are refused (TypeError)."""
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a Decimal, got {type(value).__name__}")
    if not value.is_finite() or value < 0:
        raise MoneyError(f"{name} must be a finite, non-negative decimal")
    return value


def require_bool(value, name: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def parse_decimal(text: str, name: str) -> Decimal:
    """For the MCP layer: a decimal string (already schema-checked) to Decimal. Never goes through float."""
    if not isinstance(text, str):
        raise TypeError(f"{name} must be a decimal string")
    try:
        return require_decimal(Decimal(text), name)
    except InvalidOperation as e:
        raise MoneyError(f"{name} is not a decimal string") from e


def units_for(currency: str) -> int:
    if currency not in minor_units():
        raise MoneyError(f"unknown currency {currency!r}")
    return minor_units()[currency]


def check_decimals(amount: Decimal, currency: str, name: str) -> None:
    exp = amount.as_tuple().exponent
    if isinstance(exp, int) and -exp > units_for(currency):
        raise MoneyError(f"{name} has more than {units_for(currency)} decimals for {currency}")


def round_up(amount: Decimal, currency: str) -> Decimal:
    return amount.quantize(Decimal(1).scaleb(-units_for(currency)), rounding=ROUND_CEILING)


def round_down(amount: Decimal, currency: str) -> Decimal:
    return amount.quantize(Decimal(1).scaleb(-units_for(currency)), rounding=ROUND_FLOOR)


def pct_of(amount: Decimal, pct: Decimal) -> Decimal:
    """amount * pct / 100, exact (scaleb shifts the exponent; no division rounding)."""
    return amount * pct.scaleb(-2)


def fmt(value: Decimal) -> str:
    """Plain decimal string, no exponent, matching common.schema.json decimal_string."""
    return format(abs(value) if value == 0 else value, "f")


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self):
        require_decimal(self.amount, "amount")
        if not isinstance(self.currency, str):
            raise TypeError("currency must be a string")
        check_decimals(self.amount, self.currency, "amount")

    def to_json(self) -> dict:
        return {"amount": fmt(self.amount), "currency": self.currency}
