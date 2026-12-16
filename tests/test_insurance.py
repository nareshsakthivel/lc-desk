"""tools/insurance.py: Art 28f-ii 110% default and fallback, 28f-i currency, 28e date."""
import sys
from datetime import date
from decimal import Decimal as X
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from tools.insurance import InsuranceError, check_insurance  # noqa: E402
from tools.money import Money  # noqa: E402


def usd(a):
    return Money(X(a), "USD")


def run(**kw):
    args = dict(cif_value=usd("125000.00"), insured=usd("137500.00"), credit_currency="USD", required_pct=None,
                insurance_date=date(2026, 11, 17), shipment_date=date(2026, 11, 18), effective_from_shipment=False)
    args.update(kw)
    return check_insurance(**args)


def test_110_pct_default_exactly_met():
    r = run()
    assert r.required_min == usd("137500.00") and r.cover_ok and r.currency_ok and r.date_ok
    assert r.rule_refs == ("UCP600-28e", "UCP600-28f-i", "UCP600-28f-ii") and r.base_used == "CIF_VALUE"


def test_case_08_under_insured():
    r = run(cif_value=usd("210000.00"), insured=usd("220000.00"))
    assert r.required_min == usd("231000.00") and not r.cover_ok


def test_one_cent_short_fails():
    assert not run(insured=usd("137499.99")).cover_ok


def test_credit_stated_percentage_replaces_default():
    r = run(required_pct=X("120"), insured=usd("150000.00"))
    assert r.required_min == usd("150000.00") and r.cover_ok
    assert "UCP600-28f-ii" not in r.rule_refs


@pytest.mark.parametrize("demanded,invoice,base", [("125000.00", "124000.00", "125000.00"),
                                                   ("120000.00", "126000.00", "126000.00")],
                         ids=["demanded-larger", "invoice-larger"])
def test_28f_ii_fallback_uses_the_larger(demanded, invoice, base):
    r = run(cif_value=None, amount_demanded=usd(demanded), invoice_gross=usd(invoice), insured=usd("1.00"))
    assert r.required_min.amount == X(base) * X("1.1")
    assert r.base_used == "FALLBACK_LARGER_OF_DEMANDED_AND_INVOICE" and "UCP600-28f-ii" in r.rule_refs


def test_fallback_with_stated_pct_still_cites_28f_ii():
    r = run(cif_value=None, amount_demanded=usd("100000.00"), invoice_gross=usd("100000.00"),
            required_pct=X("120"), insured=usd("120000.00"))
    assert r.cover_ok and "UCP600-28f-ii" in r.rule_refs


@pytest.mark.parametrize("kw", [{"amount_demanded": usd("1.00")}, {"invoice_gross": usd("1.00")}, {}])
def test_fallback_needs_both_values(kw):
    with pytest.raises(InsuranceError):
        run(cif_value=None, **kw)


def test_cover_in_other_currency_is_not_ok_and_not_compared():
    r = run(insured=Money(X("200000.00"), "EUR"))
    assert not r.currency_ok and not r.cover_ok


def test_base_not_in_credit_currency_is_an_error():
    with pytest.raises(InsuranceError):
        run(cif_value=Money(X("125000.00"), "EUR"))


def test_28e_date_after_shipment_fails():
    assert not run(insurance_date=date(2026, 11, 19)).date_ok
    assert run(insurance_date=date(2026, 11, 18)).date_ok


def test_28e_effective_from_shipment_saves_a_later_date():
    assert run(insurance_date=date(2026, 11, 19), effective_from_shipment=True).date_ok


def test_required_min_rounds_up():
    r = run(cif_value=usd("100.01"), insured=usd("110.02"))
    assert r.required_min == usd("110.02") and r.cover_ok  # exact 110.011
    assert not run(cif_value=usd("100.01"), insured=usd("110.01")).cover_ok


def test_jpy_rounds_up_to_whole_yen():
    jpy = lambda a: Money(X(a), "JPY")  # noqa: E731
    r = run(cif_value=jpy("1000005"), insured=jpy("1100006"), credit_currency="JPY")
    assert r.required_min == jpy("1100006") and r.cover_ok  # exact 1100005.5
