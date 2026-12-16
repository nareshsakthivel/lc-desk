"""Insurance cover, currency and date checks (UCP 600 Art 28e, 28f-i, 28f-ii).

Deterministic code, Decimal only.
- Minimum cover: the credit's required % of the CIF/CIP value, or 110% if the credit is silent (28f-ii).
  If the CIF/CIP value can't be found (cif_value None), the base is the larger of the amount demanded and the gross
  invoice value (28f-ii fallback). Both must then be given; nothing is guessed.
- Cover must be in the credit currency (28f-i). Cover in another currency is never compared (no FX here).
- The insurance date must not be after shipment, unless cover is shown effective from no later than shipment (28e).
required_min is rounded up to the currency's minor unit; cover_ok compares against the exact minimum.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from tools.banking_days import require_date
from tools.money import HUNDRED, Money, pct_of, require_bool, require_decimal, round_up

DEFAULT_COVER_PCT = Decimal(110)


class InsuranceError(ValueError):
    """Inputs are inconsistent or a needed input is missing."""


@dataclass(frozen=True)
class InsuranceResult:
    required_min: Money
    cover_ok: bool
    currency_ok: bool
    date_ok: bool
    rule_refs: tuple
    base_used: str  # "CIF_VALUE" or "FALLBACK_LARGER_OF_DEMANDED_AND_INVOICE"


def _money(value, name, required=True):
    if value is None and not required:
        return None
    if not isinstance(value, Money):
        raise TypeError(f"{name} must be Money")
    return value


def check_insurance(*, cif_value: Money | None, insured: Money, credit_currency: str, required_pct=None,
                    insurance_date: date, shipment_date: date, effective_from_shipment: bool,
                    amount_demanded: Money | None = None, invoice_gross: Money | None = None) -> InsuranceResult:
    insured = _money(insured, "insured")
    cif_value = _money(cif_value, "cif_value", required=False)
    amount_demanded = _money(amount_demanded, "amount_demanded", required=False)
    invoice_gross = _money(invoice_gross, "invoice_gross", required=False)
    if not isinstance(credit_currency, str):
        raise TypeError("credit_currency must be a string")
    insurance_date, shipment_date = require_date(insurance_date), require_date(shipment_date)
    require_bool(effective_from_shipment, "effective_from_shipment")

    refs = {"UCP600-28e", "UCP600-28f-i"}
    if cif_value is not None:
        base, base_used = cif_value, "CIF_VALUE"
    else:
        if amount_demanded is None or invoice_gross is None:
            raise InsuranceError("CIF/CIP value unknown: amount demanded and gross invoice value are both needed "
                                 "(Art 28f-ii)")
        if amount_demanded.currency != invoice_gross.currency:
            raise InsuranceError("amount demanded and invoice value are in different currencies")
        base = amount_demanded if amount_demanded.amount >= invoice_gross.amount else invoice_gross
        base_used = "FALLBACK_LARGER_OF_DEMANDED_AND_INVOICE"
        refs.add("UCP600-28f-ii")
    if base.currency != credit_currency:
        raise InsuranceError("value used for cover is not in the credit currency")

    if required_pct is None:
        pct = DEFAULT_COVER_PCT
        refs.add("UCP600-28f-ii")
    else:
        pct = require_decimal(required_pct, "required_pct")
        if pct <= 0 or pct > 10 * HUNDRED:
            raise InsuranceError("required cover % must be above 0 and at most 1000")
    exact_min = pct_of(base.amount, pct)
    currency_ok = insured.currency == credit_currency
    cover_ok = currency_ok and insured.amount >= exact_min
    date_ok = insurance_date <= shipment_date or effective_from_shipment
    return InsuranceResult(Money(round_up(exact_min, credit_currency), credit_currency), cover_ok, currency_ok,
                           date_ok, tuple(sorted(refs)), base_used)
