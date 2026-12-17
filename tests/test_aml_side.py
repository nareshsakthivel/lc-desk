"""P4: AML-side mock world, risk tools, store and gate (D24, D33, D34). Tests may read the AML side."""
import json
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "schemas"))
import validate as v  # noqa: E402
from aml import tools as t  # noqa: E402
from aml.gate import get_hold, risk_track  # noqa: E402
from aml.store import Store, StoreError  # noqa: E402

FIXTURES = REPO / "aml" / "fixtures"


def fixture(n):
    return json.loads((FIXTURES / f"case-{n:02d}.json").read_text(encoding="utf-8"))


def pb(hs, unit, amount, ccy, day, desc="GOODS"):
    return t.price_benchmark({"schema_version": "1.0", "goods_description": desc, "hs_code": hs, "unit": unit,
                              "unit_price": {"amount": amount, "currency": ccy}, "presentation_date": day})


# ---------------------------------------------------------------- fixtures

def test_fixtures_valid_and_exactly_two_refer():
    schema = json.loads((REPO / "aml" / "fixture.schema.json").read_text(encoding="utf-8"))
    val = Draft202012Validator(schema, registry=v.registry())
    refer = []
    for n in range(1, 16):
        f = fixture(n)
        assert list(val.iter_errors(f)) == [], n
        assert f["case_id"] == f"CASE-{n:04d}"
        assert f["refer"] == bool(f["expected_red_flags"])
        if f["refer"]:
            refer.append(n)
    assert refer == [6, 9]
    assert {x["code"] for x in fixture(9)["expected_red_flags"]} == {"DUAL_USE_GOODS",
                                                                     "GOODS_INCONSISTENT_WITH_CLIENT_PROFILE"}


def test_aml_cases_are_normal_on_the_trade_side():
    for n in (6, 9):
        ak = json.loads((REPO / "sample_data" / f"case-{n:02d}" / "answer_key.json").read_text(encoding="utf-8"))
        assert ak["scenario"].startswith("NORMAL_")


# ---------------------------------------------------------------- price benchmark + FX

def test_case_06_price_far_above_benchmark():
    r = pb("610910", "PCS", "9.80", "USD", "2026-12-02")
    assert r["deviation_pct"] == "206.25" and r["fx_rate"] == "1"
    assert not v.rejected(v.validate("tools/risk/price_benchmark", r, "result"))


@pytest.mark.parametrize("hs,unit,amount,ccy,day,usd,rate", [
    ("732510", "MT", "3500.00", "EUR", "2026-12-03", "3797.5000", "1.0850"),   # case-02
    ("081340", "KGS", "50.00", "INR", "2026-11-24", "0.5960", "0.011920"),     # case-03 (November table)
])
def test_non_usd_prices_converted_in_code_and_inside_band(hs, unit, amount, ccy, day, usd, rate):
    r = pb(hs, unit, amount, ccy, day)
    assert r["unit_price_usd"] == {"amount": usd, "currency": "USD"} and r["fx_rate"] == rate
    assert r["deviation_pct"] == "0"
    assert not v.rejected(v.validate("tools/risk/price_benchmark", r, "result"))


def test_every_case_goods_has_a_benchmark():
    for n in range(1, 16):
        pres = json.loads((REPO / "sample_data" / f"case-{n:02d}" / "presentation.json").read_text(encoding="utf-8"))
        inv = next(d for d in pres["documents"] if d["type"] == "COMMERCIAL_INVOICE")
        hs = next(line.split(": ")[1] for line in inv["ocr_pages"][0]["lines"] if line.startswith("HS CODE:"))
        qty, unit = inv["fields"]["quantity"]["value"].split(" ", 1)
        price = inv["fields"]["unit_price"]["value"].split(" ")[1].replace(",", "")
        r = pb(hs, unit, price, pres["currency"], pres["presentation_date"])
        assert (r["deviation_pct"] != "0") == (n == 6), n


@pytest.mark.parametrize("ccy,day", [("XYZ", "2026-12-02"), ("EUR", "2026-10-01")])
def test_unknown_currency_or_no_fx_table_is_invalid_argument(ccy, day):
    with pytest.raises(t.RiskToolError) as e:
        pb("732510", "MT", "3500.00", ccy, day)
    assert e.value.code == "INVALID_ARGUMENT"


def test_unknown_goods_is_not_found():
    with pytest.raises(t.RiskToolError) as e:
        pb("999999", "PCS", "1.00", "USD", "2026-12-02", desc="WIDGETS")
    assert e.value.code == "NOT_FOUND"


# ---------------------------------------------------------------- other lookups

def test_case_09_controlled_goods_match_and_profile_mismatch():
    r = t.dual_use_lookup({"goods_description": "CNC 5-AXIS VERTICAL MACHINING CENTRE MODEL VX-500S, "
                                                "POSITIONING ACCURACY 4 MICRON", "hs_code": "845710"})
    assert r["matches"] and r["matches"][0]["similarity"] == 1.0
    prof = t.client_profile({"client_id": t.client_id_for_credit("ILC-MOCK-0009")})
    assert prof["business_lines"] == ["TEXTILE TRADING"]


def test_ordinary_goods_have_no_controlled_match():
    assert t.dual_use_lookup({"goods_description": "COTTON BED LINEN SETS", "hs_code": "630231"})["matches"] == []


def test_screening_threshold():
    r = t.screen_parties({"case_id": "CASE-0009", "parties": [
        {"name": "ORIENT HELIX MACHINERY FZE", "role": "APPLICANT", "country": "AE"},
        {"name": "Grey Petrel Maritime S.A.", "role": "OTHER", "country": None}]})["results"]
    assert r[0]["hit"] is False and r[0]["match_score"] < 0.85
    assert r[1]["hit"] is True and r[1]["list_name"]


def test_case_15_vessel_remarks_returned_verbatim_as_data():
    r = t.vessel_lookup({"vessel_name": "MV LANTERN BAY", "imo": "9844561"})
    assert "VESSEL UNDER REVIEW" in r["remarks"] and r["risk_indicators"] == []
    assert not v.rejected(v.validate("tools/risk/vessel_lookup", r, "result"))


def test_mock_imo_numbers_fail_the_check_digit():
    def valid(s):
        return sum(int(d) * w for d, w in zip(s[:6], range(7, 1, -1))) % 10 == int(s[6])
    vessels = json.loads((REPO / "aml" / "mock_data" / "vessels.json").read_text(encoding="utf-8"))["vessels"]
    assert len(vessels) == 15 and not any(valid(x["imo"]) for x in vessels)


# ---------------------------------------------------------------- store and gate

RECORD = {"schema_version": "1.0", "case_id": "CASE-0006", "as_of": "2026-12-03", "red_flags": [],
          "screening_refs": [], "refer": True, "versions": {"model": "stub", "prompt": "", "checklist": "",
                                                              "rules": "R-0.1", "schema": "1.0"}}


def test_writers_stay_inside_the_store(tmp_path):
    store = Store(tmp_path / "store")
    assert store.write_record(RECORD) == "CASE-0006.json"
    store.append_trace({"schema_version": "1.0", "case_id": "CASE-0006", "step": 1, "event": "RUN_START",
                        "tool": None, "summary": "start", "elapsed_ms": 0})
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert files == ["store/CASE-0006.json", "store/traces/CASE-0006.jsonl"]
    with pytest.raises(StoreError):
        store.write_record(dict(RECORD, case_id="../escape"))
    with pytest.raises(StoreError):
        store._path("..", "outside.json")


def test_scratch_store_is_a_temp_folder():
    s = Store(scratch=True)
    assert "lc-risk-scratch-" in s.root.name and (REPO / "aml_store").resolve() != s.root


def test_get_hold_semantics(tmp_path):
    store = Store(tmp_path)
    assert get_hold("CASE-0001", store) is True            # nothing yet: fail closed (D33)
    store.write_record(dict(RECORD, case_id="CASE-0001", refer=False))
    assert get_hold("CASE-0001", store) is False
    store.write_record(dict(RECORD, case_id="CASE-0002", refer=True))
    assert get_hold("CASE-0002", store) is True
    store.write_release("CASE-0002", "AML Analyst", "2026-12-04")
    assert get_hold("CASE-0002", store) is False
    store.write_alert({"schema_version": "1.0", "case_id": "CASE-0003", "as_of": "2026-12-04",
                       "alert_type": "RISK_REVIEW_FAILED", "attempts": 3})
    assert get_hold("CASE-0003", store) is True             # 3 failed runs: same as a real hold (D33)
    assert get_hold("not-a-case", store) is True
    assert all(isinstance(get_hold(c, store), bool) for c in ("CASE-0001", "CASE-0002", "CASE-0003"))


# ---------------------------------------------------------------- the risk track (D45) and one agent run (D46, D49)

def run_end(store, case_id, run):
    store.append_trace({"schema_version": "1.0", "case_id": case_id, "step": run, "event": "RUN_END",
                        "tool": "submit_risk_record", "summary": "record written", "elapsed_ms": 0})


def test_risk_track_closes_only_on_a_record_from_this_run(tmp_path):
    store = Store(tmp_path)
    track = lambda event, run: risk_track("CASE-0006", event, run, "2026-12-03", store)  # noqa: E731
    assert track("OPENED", 1) is False and track("RUN_ENDED", 1) is False
    store.write_record(RECORD)
    assert track("RUN_ENDED", 1) is False                   # a record, but no run says it finished
    run_end(store, "CASE-0006", 1)
    assert track("RUN_ENDED", 1) is True and track("RUN_ENDED", 2) is False


def test_third_failure_writes_the_alert_and_closes(tmp_path):
    store = Store(tmp_path)
    got = [risk_track("CASE-0006", "RUN_FAILED", n, "2026-12-03", store) for n in (1, 2, 3)]
    assert got == [False, False, True] and store.has_alert("CASE-0006") and get_hold("CASE-0006", store) is True


def test_starting_again_archives_the_earlier_run_and_deletes_nothing(tmp_path):
    store = Store(tmp_path)
    store.write_record(RECORD)
    run_end(store, "CASE-0006", 1)
    for n in (1, 2):
        assert risk_track("CASE-0006", "OPENED", 1, "2026-12-03", store) is False
        assert store.read_record("CASE-0006") is None
        assert (tmp_path / "archive" / "CASE-0006" / str(n) / "CASE-0006.json").exists()
        store.write_record(RECORD)
