"""Allowed ranges for amount, quantity and unit price (UCP 600 Art 30a/b/c), and invoice over credit (Art 18b).

Deterministic code, Decimal only. For each measure, the first rule that applies wins:
  AMOUNT      about + explicit -> error | explicit (39A) | about (30a, +/-10%) | 30c (up to 5% less) | none
  QUANTITY    about + explicit -> error | explicit | about (30a) | units/items (0%) | 30b (+/-5%, needs the drawing
              within the credit amount)
  UNIT_PRICE  about + explicit -> error | explicit | about (30a) | none
"about" together with an explicit tolerance is ambiguous, so it raises: the examiner reads the credit (D40).
Rules that depend on the drawing (30b's amount condition, 30c, the partial-shipment lower bound) need a Drawing.
Without one they raise; they never guess.
Money bounds are rounded inwards to the currency's minor unit (lower up, upper down); `within` uses the exact bounds.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from tools.money import (HUNDRED, Money, MoneyError, check_decimals, pct_of, require_bool, require_decimal,
                         round_down, round_up, units_for)

ABOUT_PCT = Decimal(10)      # Art 30a
QUANTITY_PCT = Decimal(5)    # Art 30b
SHORT_DRAWING_PCT = Decimal(5)  # Art 30c
ZERO = Decimal(0)


class ToleranceError(ValueError):
    """Inputs are inconsistent or a needed input is missing."""


@dataclass(frozen=True)
class Drawing:
    """What the Examiner read from the credit and the documents, passed in so no model compares amounts itself."""
    credit_amount: Money
    drawing_amount: Money
    partial_shipments_allowed: bool
    full_quantity_shipped: bool
    unit_price_reduced: bool

    def __post_init__(self):
        for name in ("credit_amount", "drawing_amount"):
            if not isinstance(getattr(self, name), Money):
                raise TypeError(f"{name} must be Money")
        for name in ("partial_shipments_allowed", "full_quantity_shipped", "unit_price_reduced"):
            require_bool(getattr(self, name), name)
        if self.credit_amount.currency != self.drawing_amount.currency:
            raise ToleranceError("drawing and credit amounts are in different currencies")


@dataclass(frozen=True)
class RangeResult:
    measure: str
    currency: str | None
    min_allowed: Decimal
    max_allowed: Decimal
    within: bool
    tolerance_pct: Decimal
    rule_ref: str | None
    exceeds_credit: bool | None = None      # AMOUNT only: presented above the allowed maximum
    art30b_blocked_by_amount: bool = False  # QUANTITY only: 30b not available because the drawing exceeds the credit


@dataclass(frozen=True)
class InvoiceCheck:
    exceeds_credit: bool
    max_allowed: Decimal
    rule_ref: str = "UCP600-18b"


def _pct(explicit_pct) -> Decimal | None:
    if explicit_pct is None:
        return None
    pct = require_decimal(explicit_pct, "explicit_pct")
    if pct >= HUNDRED:
        raise ToleranceError("explicit tolerance must be below 100%")
    return pct


def _common(about, explicit_pct):
    require_bool(about, "about")
    pct = _pct(explicit_pct)
    if about and pct is not None:
        raise ToleranceError("credit gives both 'about' and an explicit tolerance; ambiguous, examiner to read")
    return pct


def _money(value, currency, name) -> Decimal:
    value = require_decimal(value, name)
    try:
        check_decimals(value, currency, name)
    except MoneyError as e:
        raise ToleranceError(str(e)) from e
    return value


def _currency(currency) -> str:
    if not isinstance(currency, str):
        raise TypeError("currency must be a string")
    try:
        units_for(currency)
    except MoneyError as e:
        raise ToleranceError(str(e)) from e
    return currency


def _symmetric(measure, stated, presented, pct, rule, currency=None, money=False) -> RangeResult:
    low, high = stated - pct_of(stated, pct), stated + pct_of(stated, pct)
    within = low <= presented <= high
    if money:
        low, high = round_up(low, currency), round_down(high, currency)
    return RangeResult(measure, currency, low, high, within, pct, rule,
                       exceeds_credit=(presented > stated + pct_of(stated, pct)) if measure == "AMOUNT" else None)


def amount_range(stated: Decimal, presented: Decimal, currency: str, *, about: bool, explicit_pct=None,
                 drawing: Drawing | None = None) -> RangeResult:
    currency = _currency(currency)
    stated, presented = _money(stated, currency, "stated"), _money(presented, currency, "presented")
    pct = _common(about, explicit_pct)
    if pct is not None:
        return _symmetric("AMOUNT", stated, presented, pct, None, currency, money=True)
    if about:
        return _symmetric("AMOUNT", stated, presented, ABOUT_PCT, "UCP600-30a", currency, money=True)
    if drawing is None:
        raise ToleranceError("drawing details are needed for an amount without 'about' or an explicit tolerance "
                             "(Art 30c, 31a)")
    if not isinstance(drawing, Drawing):
        raise TypeError("drawing must be a Drawing")
    if drawing.credit_amount.currency != currency:
        raise ToleranceError("drawing currency differs from the amount currency")
    exceeds = presented > stated
    if not drawing.partial_shipments_allowed and drawing.full_quantity_shipped and not drawing.unit_price_reduced:
        low = stated - pct_of(stated, SHORT_DRAWING_PCT)
        return RangeResult("AMOUNT", currency, round_up(low, currency), stated, low <= presented <= stated,
                           SHORT_DRAWING_PCT, "UCP600-30c", exceeds_credit=exceeds)
    low = ZERO if drawing.partial_shipments_allowed else stated
    return RangeResult("AMOUNT", currency, round_up(low, currency), stated, low <= presented <= stated, ZERO, None,
                       exceeds_credit=exceeds)


def quantity_range(stated: Decimal, presented: Decimal, *, about: bool, explicit_pct=None, in_units_or_items: bool,
                   drawing: Drawing | None = None) -> RangeResult:
    stated, presented = require_decimal(stated, "stated"), require_decimal(presented, "presented")
    require_bool(in_units_or_items, "in_units_or_items")
    pct = _common(about, explicit_pct)
    if pct is not None:
        return _symmetric("QUANTITY", stated, presented, pct, None)
    if about:
        return _symmetric("QUANTITY", stated, presented, ABOUT_PCT, "UCP600-30a")
    if in_units_or_items:
        return _symmetric("QUANTITY", stated, presented, ZERO, None)
    if drawing is None:
        raise ToleranceError("drawing details are needed to apply the Art 30b quantity tolerance")
    if not isinstance(drawing, Drawing):
        raise TypeError("drawing must be a Drawing")
    if drawing.drawing_amount.amount > drawing.credit_amount.amount:
        r = _symmetric("QUANTITY", stated, presented, ZERO, None)
        return RangeResult(**{**r.__dict__, "art30b_blocked_by_amount": True})
    return _symmetric("QUANTITY", stated, presented, QUANTITY_PCT, "UCP600-30b")


def unit_price_range(stated: Decimal, presented: Decimal, currency: str, *, about: bool,
                     explicit_pct=None) -> RangeResult:
    """Unit prices may carry more decimals than the currency's minor unit, so they are not rounded."""
    currency = _currency(currency)
    stated, presented = require_decimal(stated, "stated"), require_decimal(presented, "presented")
    pct = _common(about, explicit_pct)
    if pct is not None:
        return _symmetric("UNIT_PRICE", stated, presented, pct, None, currency)
    if about:
        return _symmetric("UNIT_PRICE", stated, presented, ABOUT_PCT, "UCP600-30a", currency)
    return _symmetric("UNIT_PRICE", stated, presented, ZERO, None, currency)


def invoice_over_credit(invoice_amount: Decimal, credit_amount: Decimal, currency: str, *, about: bool,
                        explicit_pct=None) -> InvoiceCheck:
    """Art 18b: an invoice above what the credit allows is flagged (a bank may accept it; a person decides)."""
    currency = _currency(currency)
    invoice_amount = _money(invoice_amount, currency, "invoice_amount")
    credit_amount = _money(credit_amount, currency, "credit_amount")
    pct = _common(about, explicit_pct)
    pct = ABOUT_PCT if about else (pct if pct is not None else ZERO)
    high = credit_amount + pct_of(credit_amount, pct)
    return InvoiceCheck(invoice_amount > high, round_down(high, currency))
