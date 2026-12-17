"""P3: schemas, examples and validate.py code checks."""
import copy
import json
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "schemas"))
import validate as v  # noqa: E402

EXAMPLES = REPO / "schemas" / "examples"
NON_INSTANCE = {"common"}  # library of $defs only


def load_example(name, fname):
    return json.loads((EXAMPLES / name / fname).read_text(encoding="utf-8"))


def codes(findings, severity=None):
    return {f.code for f in findings if severity is None or f.severity == severity}


def walk(node, path="#"):
    if isinstance(node, dict):
        yield path, node
        for k, val in node.items():
            yield from walk(val, f"{path}/{k}")
    elif isinstance(node, list):
        for i, val in enumerate(node):
            yield from walk(val, f"{path}/{i}")


# ---------------------------------------------------------------- the examples

def test_selftest_all_examples_behave():
    assert v.selftest(verbose=False) == []


@pytest.mark.parametrize("name", sorted(set(v.schemas()) - NON_INSTANCE))
def test_every_schema_has_three_valid_and_three_invalid_examples(name):
    files = [p.name for p in (EXAMPLES / name).glob("*.json") if not p.name.startswith("_")]
    assert sum(f.startswith("valid_") for f in files) >= 3
    assert sum(f.startswith("invalid_") for f in files) >= 3
    if name.startswith("tools/"):
        for part in v.TOOL_PARTS:
            assert any(f.startswith(f"valid_{part}_") for f in files), part
            assert any(f.startswith(f"invalid_{part}_") for f in files), part


# ---------------------------------------------------------------- schema structure

@pytest.mark.parametrize("name", sorted(v.schemas()))
def test_schema_is_valid_2020_12(name):
    s = v.schemas()[name]
    assert s["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(s)


@pytest.mark.parametrize("name", sorted(v.schemas()))
def test_every_object_is_closed(name):
    """additionalProperties: false on every object; maps (propertyNames + typed values) may use a schema instead."""
    for path, node in walk(v.schemas()[name]):
        t = node.get("type")
        if t == "object" or (isinstance(t, list) and "object" in t):
            ap = node.get("additionalProperties", True)
            assert ap is False or (isinstance(ap, dict) and "propertyNames" in node), f"{name} {path} is open"


@pytest.mark.parametrize("name", sorted(set(v.schemas()) - NON_INSTANCE))
def test_every_schema_requires_schema_version(name):
    s = v.schemas()[name]
    if name.startswith("tools/"):
        for part in v.TOOL_PARTS:
            d = s["$defs"][part]
            assert "$ref" in d or "schema_version" in d["required"], f"{name} {part}"
    else:
        assert "schema_version" in s["required"]
    for dname, d in s.get("$defs", {}).items():
        if dname in ("alert", "trace_entry"):
            assert "schema_version" in d["required"]


def test_shared_tool_error_requires_schema_version():
    assert "schema_version" in v.schemas()["common"]["$defs"]["tool_error"]["required"]


@pytest.mark.parametrize("name", sorted(v.schemas()))
def test_no_amount_or_price_is_a_number(name):
    for path, node in walk(v.schemas()[name]):
        for prop, sub in (node.get("properties") or {}).items():
            if "amount" in prop or "price" in prop or prop in v.MONEY_KEYS:
                t = sub.get("type")
                types = t if isinstance(t, list) else [t]
                assert "number" not in types and "integer" not in types, f"{name} {path}/{prop}"


def test_dates_are_iso_formats():
    d = v.schemas()["common"]["$defs"]
    assert d["iso_date"]["format"] == "date"
    assert d["iso_datetime"]["format"] == "date-time"


# ---------------------------------------------------------------- state ownership (§11b, D31)

def test_state_schema_has_one_owner_per_field_and_no_red_flag_names():
    assert v.state_schema_problems(v.schemas()["state"]) == []


def test_state_owner_set_excludes_risk_reviewer():
    owners = {p["x-owner"] for p in v.schemas()["state"]["properties"].values()}
    assert owners <= v.OWNERS
    assert not any("RISK" in o for o in owners)


def test_state_check_catches_missing_owner():
    s = copy.deepcopy(v.schemas()["state"])
    s["properties"]["orphan"] = {"type": "string"}
    assert any(p.startswith("orphan:") for p in v.state_schema_problems(s))


@pytest.mark.parametrize("bad", ["screening_refs", "red_flags", "refer", "redFlag", "referral_note", "aml_reason",
                                 "sanctions_hit"])
def test_state_check_rejects_red_flag_names(bad):
    s = copy.deepcopy(v.schemas()["state"])
    s["properties"][bad] = {"x-owner": "COORDINATOR", "type": "string"}
    assert any(p.startswith(f"{bad}:") for p in v.state_schema_problems(s))


@pytest.mark.parametrize("ok", ["credit_ref", "reference_no", "prefer_local", "streak", "aml_hold"])
def test_state_check_matches_whole_tokens_only(ok):
    s = copy.deepcopy(v.schemas()["state"])
    s["properties"][ok] = {"x-owner": "COORDINATOR", "type": "string"}
    assert v.state_schema_problems(s) == []


# ---------------------------------------------------------------- tipping-off matcher (D23)

@pytest.mark.parametrize("text", ["Possible sanctions concern", "RED FLAGS noted", "price_anomaly", "PriceAnomaly",
                                  "sent to FIU", "dual-use item", "STR filed", "aml_store/CASE-1.json"])
def test_tipping_off_matcher_hits(text):
    terms, allow = v.tipping_off()
    assert v.matched_terms(text, terms, allow)


@pytest.mark.parametrize("text", ["STRING", "construction steel", "instrument", "Amla oil", "aml_hold", "OTHER",
                                  "refer to field 44E", "screening of documents"])
def test_tipping_off_matcher_misses(text):
    terms, allow = v.tipping_off()
    assert not v.matched_terms(text, terms, allow)


def test_risk_payloads_are_not_scanned_but_trade_payloads_are():
    risk = load_example("risk_output", "valid_02.json")
    assert not v.rejected(v.validate("risk_output", risk))
    case = load_example("case_output", "valid_01.json")
    case["checks"][0]["basis"] = "Checked; no red flag."
    assert "TIPPING_OFF_TERM" in codes(v.validate("case_output", case), v.ERROR)


# ---------------------------------------------------------------- tools

FORBIDDEN_TOOL_WORDS = {"decide", "refuse", "pay", "waive", "amend", "send", "contact", "clear", "file", "notify",
                        "approve", "release", "honour", "honor", "swift", "mt734", "mt750", "str"}


def test_no_tool_can_decide_pay_refuse_or_send():
    tools = [n.split("/")[-1] for n in v.schemas() if n.startswith("tools/")]
    assert len(tools) == 17
    for t in tools:
        assert not FORBIDDEN_TOOL_WORDS & set(v.tokens(t)), t


def test_tool_roles_are_declared_and_risk_tools_are_risk_only():
    for n, s in v.schemas().items():
        if n.startswith("tools/risk/"):
            assert s["x-roles"] == ["risk"], n
        elif n.startswith("tools/trade/"):
            assert s["x-roles"] and "risk" not in s["x-roles"], n


# ---------------------------------------------------------------- rules files

def test_code_rule_map_covers_every_code_and_cites_only_library_rules():
    enum = v.schemas()["common"]["$defs"]["discrepancy_code"]["enum"]
    m = v.code_rule_map()
    assert set(m) == set(enum)
    for code, refs in m.items():
        assert refs, code
        for r in refs:
            assert r == "*" and code == "OTHER" or r in v.rules(), (code, r)


def test_rule_keys_match_rule_ref_pattern():
    import re
    pat = re.compile(v.schemas()["common"]["$defs"]["rule_ref"]["pattern"])
    assert all(pat.match(k) for k in v.rules())


# ---------------------------------------------------------------- code checks the examples don't cover

def test_gate_vs_error_for_reversed_evidence():
    exam = load_example("examiner_output", "valid_01.json")
    exam["checks"][1]["evidence"] = {"page": 1, "line_start": 7, "line_end": 6}
    f = v.validate("examiner_output", exam)
    assert not v.rejected(f) and "EVIDENCE_LINES_REVERSED" in codes(f, v.GATE)
    case = load_example("case_output", "valid_01.json")
    case["checks"][1]["evidence"] = {"page": 1, "line_start": 7, "line_end": 6}
    assert "MISSING_EVIDENCE" in codes(v.validate("case_output", case), v.ERROR)


def test_case_urgent_flag_must_match_banking_days():
    case = load_example("case_output", "valid_01.json")
    case["banking_days_left"] = 1
    assert "URGENT_FLAG_MISMATCH" in codes(v.validate("case_output", case), v.ERROR)


def test_case_status_precedence_against_flags():
    case = load_example("case_output", "valid_01.json")
    case.update(case_status="SENIOR_REVIEW", priority_flags=["SENIOR_REVIEW", "URGENT"], banking_days_left=1)
    assert "STATUS_FLAGS_MISMATCH" in codes(v.validate("case_output", case), v.ERROR)


def test_case_unreadable_never_compliant():
    case = load_example("case_output", "valid_01.json")
    case["unreadable_items"] = [{"doc_id": "D1", "page": None, "field": "invoice_amount", "reason": "DUAL_READ_MISMATCH"}]
    assert "UNREADABLE_MARKED_COMPLIANT" in codes(v.validate("case_output", case), v.ERROR)


def test_examiner_compliant_on_unreadable_is_gated():
    exam = load_example("examiner_output", "valid_01.json")
    exam["unreadable_items"] = [{"doc_id": "D1", "page": None, "field": "invoice_amount", "reason": "LOW_OCR_CONFIDENCE"}]
    assert "FLAGGED_FIELD_MARKED_COMPLIANT" in codes(v.validate("examiner_output", exam), v.GATE)


def test_case_disputed_check_must_be_shown_first():
    case = load_example("case_output", "valid_02_on_hold_urgent.json")
    case["checks_to_see_first"] = ["C-002"]
    assert "SEE_FIRST_MISSING" in codes(v.validate("case_output", case), v.ERROR)


def test_case_every_examiner_to_check_must_be_shown_first():
    """D52: also when no override or dispute is left on the check."""
    case = load_example("case_output", "valid_01.json")
    case["checks"][0].update(examiner_status="EXAMINER_TO_CHECK", effective_status="EXAMINER_TO_CHECK")
    assert "SEE_FIRST_MISSING" in codes(v.validate("case_output", case), v.ERROR)
    case["checks_to_see_first"] = ["C-001", "C-002"]
    assert not v.rejected(v.validate("case_output", case))


def test_case_senior_takeover_within_window():
    case = load_example("case_output", "valid_01.json")
    case["senior_takeover_due"] = "2026-12-09"
    assert "SENIOR_TAKEOVER_OUT_OF_RANGE" in codes(v.validate("case_output", case), v.ERROR)


def test_case_bad_rule_ref_needs_matching_override():
    case = load_example("case_output", "valid_01.json")
    case["checks"][1]["rule_ref"] = "UCP600-14c"
    assert "RULE_REF_NOT_ALLOWED_FOR_CODE" in codes(v.validate("case_output", case), v.ERROR)
    case["checks"][1]["effective_status"] = "EXAMINER_TO_CHECK"
    case["gate_overrides"] = [{"check_id": "C-002", "new_status": "EXAMINER_TO_CHECK",
                               "reason": "RULE_REF_NOT_ALLOWED_FOR_CODE"}]
    assert not v.rejected(v.validate("case_output", case))


def test_input_ocr_pages_must_match_pages():
    p = load_example("input", "valid_01.json")
    p["documents"][2]["pages"] = [1, 2, 3]
    assert "OCR_PAGES_MISMATCH" in codes(v.validate("input", p), v.ERROR)


def test_input_old_ocr_text_shape_is_rejected():
    p = load_example("input", "valid_01.json")
    p["documents"][0]["ocr_text"] = "COMMERCIAL INVOICE ..."
    assert "SCHEMA:additionalProperties" in codes(v.validate("input", p))


def test_state_bad_signed_off_at_fails_format():
    p = load_example("state", "valid_02_after_examiner.json")
    assert not v.rejected(v.validate("state", p))
    p["signed_off_at"] = "2026-13-01T10:15:00+05:30"  # matches the pattern; only the format check can catch month 13
    f = v.validate("state", p)
    assert v.rejected(f) and {x.path for x in f} == {"$.signed_off_at"}


def test_unknown_currency_rejected():
    p = load_example("input", "valid_01.json")
    p["currency"] = "XYZ"
    assert "UNKNOWN_CURRENCY" in codes(v.validate("input", p), v.ERROR)


def test_jpy_whole_amount_ok_and_usd_without_decimals_ok():
    p = load_example("input", "valid_01.json")
    p["amount"] = "125000"
    assert not v.rejected(v.validate("input", p))
