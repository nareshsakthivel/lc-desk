"""tools/tolerance.py: Art 30a/30b/30c interplay, explicit tolerance, rounding, Art 18b."""
import sys
from decimal import Decimal as X
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from tools.money import Money  # noqa: E402
from tools.tolerance import (Drawing, ToleranceError, amount_range, invoice_over_credit,  # noqa: E402
                             quantity_range, unit_price_range)


def drawing(credit="100000.00", drawn="100000.00", partial=False, full_qty=True, price_cut=False, cur="USD"):
    return Drawing(Money(X(credit), cur), Money(X(drawn), cur), partial, full_qty, price_cut)


# ---------------------------------------------------------------- 30a

def test_30a_amount_case_12():
    r = amount_range(X("200000.00"), X("216400.00"), "USD", about=True)
    assert (r.min_allowed, r.max_allowed, r.within, r.tolerance_pct, r.rule_ref) == \
        (X("180000.00"), X("220000.00"), True, X("10"), "UCP600-30a")
    assert r.exceeds_credit is False


def test_30a_quantity_case_12():
    r = quantity_range(X("400"), X("432.8"), about=True, in_units_or_items=False)
    assert (r.min_allowed, r.max_allowed, r.within, r.rule_ref) == (X("360"), X("440"), True, "UCP600-30a")


def test_30a_quantity_applies_even_in_units():
    r = quantity_range(X("100"), X("108"), about=True, in_units_or_items=True)
    assert r.within and r.rule_ref == "UCP600-30a"


def test_30a_amount_over_10_pct_exceeds():
    r = amount_range(X("200000.00"), X("220000.01"), "USD", about=True)
    assert not r.within and r.exceeds_credit


def test_30a_unit_price():
    r = unit_price_range(X("500.00"), X("545.00"), "USD", about=True)
    assert (r.min_allowed, r.max_allowed, r.within, r.rule_ref) == (X("450"), X("550"), True, "UCP600-30a")
    assert not unit_price_range(X("500.00"), X("501.00"), "USD", about=False).within


# ---------------------------------------------------------------- 30b

def test_30b_five_pct_on_bulk_quantity():
    r = quantity_range(X("12200"), X("12810"), about=False, in_units_or_items=False, drawing=drawing())
    assert (r.min_allowed, r.max_allowed, r.within, r.tolerance_pct, r.rule_ref) == \
        (X("11590"), X("12810"), True, X("5"), "UCP600-30b")
    assert not quantity_range(X("12200"), X("12811"), about=False, in_units_or_items=False, drawing=drawing()).within


def test_30b_not_for_units_or_items():
    r = quantity_range(X("3500"), X("3600"), about=False, in_units_or_items=True)
    assert not r.within and r.tolerance_pct == 0 and r.rule_ref is None


def test_30b_blocked_when_drawing_exceeds_credit():
    r = quantity_range(X("12200"), X("12500"), about=False, in_units_or_items=False,
                       drawing=drawing(drawn="100000.01"))
    assert not r.within and r.art30b_blocked_by_amount and r.rule_ref is None


def test_30b_needs_the_drawing():
    with pytest.raises(ToleranceError):
        quantity_range(X("12200"), X("12500"), about=False, in_units_or_items=False)


# ---------------------------------------------------------------- 30c

def test_30c_up_to_5_pct_less():
    r = amount_range(X("100000.00"), X("96000.00"), "USD", about=False, drawing=drawing(drawn="96000.00"))
    assert (r.min_allowed, r.max_allowed, r.within, r.tolerance_pct, r.rule_ref) == \
        (X("95000.00"), X("100000.00"), True, X("5"), "UCP600-30c")
    assert not amount_range(X("100000.00"), X("94999.99"), "USD", about=False, drawing=drawing()).within


def test_30c_never_allows_more():
    r = amount_range(X("100000.00"), X("100000.01"), "USD", about=False, drawing=drawing())
    assert not r.within and r.exceeds_credit


@pytest.mark.parametrize("kw", [{"full_qty": False}, {"price_cut": True}], ids=["short-quantity", "price-reduced"])
def test_30c_off_without_full_quantity_or_with_reduced_price(kw):
    r = amount_range(X("100000.00"), X("96000.00"), "USD", about=False, drawing=drawing(**kw))
    assert not r.within and r.rule_ref is None and r.min_allowed == X("100000.00")


def test_30c_off_when_partial_shipments_allowed_any_lesser_amount_ok():
    r = amount_range(X("100000.00"), X("40000.00"), "USD", about=False, drawing=drawing(partial=True))
    assert r.within and r.rule_ref is None and r.min_allowed == X("0.00")


def test_30c_does_not_apply_when_30a_applies():
    r = amount_range(X("100000.00"), X("91000.00"), "USD", about=True, drawing=drawing())
    assert r.rule_ref == "UCP600-30a" and r.min_allowed == X("90000.00")


def test_30c_does_not_apply_with_explicit_tolerance():
    r = amount_range(X("100000.00"), X("96000.00"), "USD", about=False, explicit_pct=X("2"), drawing=drawing())
    assert r.rule_ref is None and r.min_allowed == X("98000.00") and not r.within


def test_amount_without_tolerance_needs_the_drawing():
    with pytest.raises(ToleranceError):
        amount_range(X("100000.00"), X("96000.00"), "USD", about=False)


# ---------------------------------------------------------------- explicit, conflicts, rounding

def test_explicit_39a_schema_example():
    r = amount_range(X("125000.00"), X("131250.00"), "USD", about=False, explicit_pct=X("5"))
    assert (r.min_allowed, r.max_allowed, r.within, r.rule_ref) == (X("118750.00"), X("131250.00"), True, None)


def test_about_and_explicit_together_is_ambiguous():
    with pytest.raises(ToleranceError):
        amount_range(X("100000.00"), X("100000.00"), "USD", about=True, explicit_pct=X("5"))


def test_money_bounds_rounded_inwards_usd():
    r = amount_range(X("100.01"), X("110.01"), "USD", about=True)
    # exact 90.009 .. 110.011 -> 90.01 .. 110.01
    assert (r.min_allowed, r.max_allowed, r.within) == (X("90.01"), X("110.01"), True)


def test_money_bounds_rounded_inwards_jpy():
    r = amount_range(X("1000005"), X("1100005"), "JPY", about=True)
    # exact 900004.5 .. 1100005.5 -> 900005 .. 1100005
    assert (r.min_allowed, r.max_allowed, r.within) == (X("900005"), X("1100005"), True)


def test_too_many_decimals_for_currency():
    with pytest.raises(ToleranceError):
        amount_range(X("1000.5"), X("1000"), "JPY", about=True)


def test_drawing_currencies_must_match():
    with pytest.raises(ToleranceError):
        Drawing(Money(X("1.00"), "USD"), Money(X("1.00"), "EUR"), False, True, False)


# ---------------------------------------------------------------- 18b

def test_18b_invoice_over_credit_flagged():
    chk = invoice_over_credit(X("125000.01"), X("125000.00"), "USD", about=False)
    assert chk.exceeds_credit and chk.max_allowed == X("125000.00") and chk.rule_ref == "UCP600-18b"
    assert not invoice_over_credit(X("125000.00"), X("125000.00"), "USD", about=False).exceeds_credit


def test_18b_respects_about():
    assert not invoice_over_credit(X("216400.00"), X("200000.00"), "USD", about=True).exceeds_credit
    assert invoice_over_credit(X("220000.01"), X("200000.00"), "USD", about=True).exceeds_credit
