"""tools/fx.py: dated mock FX table (D9), Decimal only."""
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from tools.fx import FxError, usd_equivalent  # noqa: E402


def test_eur_uses_december_table():
    usd, rate, eff = usd_equivalent(Decimal("980000.00"), "EUR", date(2026, 12, 3))
    assert (usd, rate, eff) == (Decimal("1063300.0000"), Decimal("1.0850"), date(2026, 12, 1))
    assert usd >= Decimal("1000000")


def test_november_table_until_the_day_before():
    _, rate, eff = usd_equivalent(Decimal("1"), "EUR", date(2026, 11, 30))
    assert (rate, eff) == (Decimal("1.0820"), date(2026, 11, 2))


def test_effective_date_itself_uses_new_table():
    _, _, eff = usd_equivalent(Decimal("1"), "USD", date(2026, 12, 1))
    assert eff == date(2026, 12, 1)


def test_first_table_boundary():
    _, _, eff = usd_equivalent(Decimal("1"), "INR", date(2026, 11, 2))
    assert eff == date(2026, 11, 2)
    with pytest.raises(FxError):
        usd_equivalent(Decimal("1"), "INR", date(2026, 11, 1))


def test_inr_and_jpy():
    assert usd_equivalent(Decimal("8450000.00"), "INR", date(2026, 12, 2))[0] == Decimal("100386.00000000")
    assert usd_equivalent(Decimal("15000000"), "JPY", date(2026, 12, 2))[0] == Decimal("100500.000000")


def test_unknown_currency():
    with pytest.raises(FxError):
        usd_equivalent(Decimal("1"), "XYZ", date(2026, 12, 2))


def test_float_refused():
    with pytest.raises(TypeError):
        usd_equivalent(1.5, "USD", date(2026, 12, 2))


def test_table_covers_every_currency_and_has_no_floats():
    data = json.loads((REPO / "rules" / "fx_rates.json").read_text(encoding="utf-8"))
    minor = json.loads((REPO / "rules" / "currency_minor_units.json").read_text(encoding="utf-8"))["minor_units"]
    for t in data["tables"]:
        assert set(t["rates"]) == set(minor)
        assert all(isinstance(r, str) for r in t["rates"].values())
