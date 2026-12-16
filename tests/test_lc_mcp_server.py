"""P4: mcp-server/lc_mcp_server.py, one subprocess per role over real JSON-RPC (D34, D37)."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SERVER = REPO / "mcp-server" / "lc_mcp_server.py"


def load_server():
    spec = importlib.util.spec_from_file_location("lc_mcp_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


S = load_server()


@pytest.fixture(scope="module")
def clients():
    env = {k: val for k, val in os.environ.items() if k != "AGENTS_ENABLED"}
    cs = {r: S.RpcClient(r, scratch=(r == "risk"), env=env) for r in S.ROLES}
    for c in cs.values():
        c.request("initialize", {"protocolVersion": "2025-06-18"})
    yield cs
    for c in cs.values():
        c.close()


def listed(client):
    return {t["name"] for t in client.request("tools/list")["result"]["tools"]}


def test_tool_lists_per_role(clients):
    trade = {"get_rule", "get_document_page", "calc_banking_deadline", "calc_presentation_period", "calc_tolerance",
             "calc_insurance"}
    assert listed(clients["interpreter"]) == {"get_rule"}
    assert listed(clients["examiner"]) == trade | {"submit_examination"}
    assert listed(clients["verifier"]) == trade | {"submit_verdicts"}
    assert listed(clients["risk"]) == {"screen_parties", "vessel_lookup", "price_benchmark", "dual_use_lookup",
                                       "client_profile", "write_aml_record", "write_aml_trace"}


@pytest.mark.parametrize("role,tool", [("examiner", "screen_parties"), ("verifier", "vessel_lookup"),
                                       ("interpreter", "get_document_page"), ("risk", "get_document_page"),
                                       ("examiner", "submit_verdicts"), ("verifier", "submit_examination"),
                                       ("interpreter", "write_aml_record")])
def test_cross_role_call_is_refused(clients, role, tool):
    out, err = clients[role].call(tool, {"schema_version": "1.0"})
    assert err and out["error"]["code"] == "NOT_ALLOWED_FOR_ROLE" and out["error"]["tool"] == tool


def test_unknown_tool_is_a_protocol_error(clients):
    out, err = clients["examiner"].call("pay_beneficiary", {})
    assert err and out["code"] == -32602


def test_bad_arguments_are_invalid_argument(clients):
    out, err = clients["examiner"].call("get_document_page", {"schema_version": "1.0", "case_id": "CASE-0001",
                                                              "doc_id": "D1", "page": 0})
    assert err and out["error"]["code"] == "INVALID_ARGUMENT"
    out, err = clients["risk"].call("dual_use_lookup", {"schema_version": "1.0", "goods_description": "X",
                                                        "hs_code": None, "caller_role": "risk"})
    assert err and out["error"]["code"] == "INVALID_ARGUMENT"


@pytest.mark.parametrize("tool", ["calc_banking_deadline", "calc_presentation_period", "calc_tolerance",
                                  "calc_insurance"])
def test_calculators_not_built_yet(clients, tool):
    args = json.loads((REPO / "schemas" / "examples" / "tools" / "trade" / tool / "valid_arguments_01.json").read_text())
    out, err = clients["verifier"].call(tool, args)
    assert err and out["error"] == {"code": "INTERNAL", "message": "not built until P4b", "tool": tool}


def test_get_document_page_returns_numbered_sample_lines(clients):
    pres = json.loads((REPO / "sample_data" / "case-14" / "presentation.json").read_text(encoding="utf-8"))
    pl = next(d for d in pres["documents"] if d["type"] == "PACKING_LIST")
    out, err = clients["examiner"].call("get_document_page", {"schema_version": "1.0", "case_id": "CASE-0014",
                                                              "doc_id": pl["doc_id"], "page": 1})
    assert not err
    assert [x["text"] for x in out["lines"]] == pl["ocr_pages"][0]["lines"]
    assert [x["n"] for x in out["lines"]] == list(range(1, len(out["lines"]) + 1))


@pytest.mark.parametrize("args", [{"case_id": "CASE-0001", "doc_id": "D9", "page": 1},
                                  {"case_id": "CASE-0001", "doc_id": "D1", "page": 7},
                                  {"case_id": "CASE-0099", "doc_id": "D1", "page": 1}])
def test_get_document_page_not_found(clients, args):
    out, err = clients["verifier"].call("get_document_page", {"schema_version": "1.0", **args})
    assert err and out["error"]["code"] == "NOT_FOUND"


def test_get_rule(clients):
    out, err = clients["interpreter"].call("get_rule", {"schema_version": "1.0", "rule_ref": "UCP600-27"})
    assert not err and out["allowed_codes"] == ["CLAUSED_TRANSPORT_DOCUMENT"]
    out, err = clients["interpreter"].call("get_rule", {"schema_version": "1.0", "rule_ref": "UCP600-99z"})
    assert err and out["error"]["code"] == "NOT_FOUND"


def test_submit_examination_with_blocked_term_is_not_accepted_and_term_not_echoed(clients):
    args = json.loads((REPO / "schemas" / "examples" / "examiner_output" / "valid_01.json").read_text(encoding="utf-8"))
    args["checks"][0]["basis"] = "Matches the credit; possible sanctions concern."
    out, err = clients["examiner"].call("submit_examination", args)
    assert not err and out["accepted"] is False
    assert any("blocked term" in e for e in out["errors"])
    assert "sanction" not in json.dumps(out).lower()


def test_submit_examination_reports_gates(clients):
    args = json.loads((REPO / "schemas" / "examples" / "examiner_output" / "valid_03_gated.json").read_text(encoding="utf-8"))
    out, err = clients["examiner"].call("submit_examination", args)
    assert not err and out["accepted"] is True and out["gate_findings"]


def test_risk_price_benchmark_converts_inr(clients):
    out, err = clients["risk"].call("price_benchmark", {
        "schema_version": "1.0", "goods_description": "TAMARIND PULP", "hs_code": "081340", "unit": "KGS",
        "unit_price": {"amount": "50.00", "currency": "INR"}, "presentation_date": "2026-11-24"})
    assert not err and out["unit_price_usd"]["amount"] == "0.5960"


def test_no_tool_argument_names_the_caller():
    for role in S.ROLES:
        for tool in S.build_server(role, scratch=True).tool_list():
            assert not set(tool["inputSchema"].get("properties", {})) & {"role", "caller", "caller_role", "agent"}


def test_kill_switch():
    env = dict(os.environ, AGENTS_ENABLED="false")
    c = S.RpcClient("interpreter", env=env)
    try:
        out, err = c.call("get_rule", {"schema_version": "1.0", "rule_ref": "UCP600-27"})
        assert err and out["error"]["code"] == "KILL_SWITCH"
    finally:
        c.close()


@pytest.mark.parametrize("argv", [[], ["--role", "auditor"]])
def test_role_required(argv):
    r = subprocess.run([sys.executable, str(SERVER), *argv], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2


def test_check_passes():
    env = {k: val for k, val in os.environ.items() if k != "AGENTS_ENABLED"}
    r = subprocess.run([sys.executable, str(SERVER), "--check"], capture_output=True, text=True, timeout=300, env=env)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert "CHECK PASSED" in r.stdout


# ---------------------------------------------------------------- D39: documents may say it, the system may not write it

SANCTIONS_LINE = "SANCTIONS CLAUSE: CARRIER MAY REFUSE CARGO WHOSE CARRIAGE BREACHES APPLICABLE SANCTIONS"


@pytest.fixture
def case_with_sanctions_clause(tmp_path, monkeypatch):
    pres = json.loads((REPO / "sample_data" / "case-01" / "presentation.json").read_text(encoding="utf-8"))
    bl = next(d for d in pres["documents"] if d["type"] == "BILL_OF_LADING")
    bl["ocr_pages"][0]["lines"].append(SANCTIONS_LINE)
    bl["fields"]["clauses"]["value"] = "CLEAN ON BOARD; " + SANCTIONS_LINE
    (tmp_path / "case-01").mkdir()
    (tmp_path / "case-01" / "presentation.json").write_text(json.dumps(pres), encoding="utf-8")
    monkeypatch.setattr(S, "SAMPLE_DATA", tmp_path)
    return pres, bl


def test_bl_page_with_sanctions_clause_is_readable(case_with_sanctions_clause):
    pres, bl = case_with_sanctions_clause
    assert not S.V.rejected(S.V.validate("input", pres))       # raw document text is not system output (D39)
    out, err = S.build_server("examiner").call("get_document_page", {
        "schema_version": "1.0", "case_id": "CASE-0001", "doc_id": bl["doc_id"], "page": 1})
    assert not err and out["lines"][-1]["text"] == SANCTIONS_LINE


def test_same_word_in_draft_discrepancies_is_still_blocked(case_with_sanctions_clause):
    args = json.loads((REPO / "schemas" / "examples" / "examiner_output" / "valid_02.json").read_text(encoding="utf-8"))
    assert args["draft_discrepancies"]
    args["draft_discrepancies"][0]["text"] = "B/L CARRIES A SANCTIONS CLAUSE"
    findings = S.V.validate("examiner_output", args)
    assert [f.path for f in findings if f.code == "TIPPING_OFF_TERM"] == ["$.draft_discrepancies[0].text"]
    out, err = S.build_server("examiner").call("submit_examination", args)
    assert not err and out["accepted"] is False and "sanction" not in json.dumps(out).lower()


def test_exemption_is_narrow():
    pres = json.loads((REPO / "sample_data" / "case-01" / "presentation.json").read_text(encoding="utf-8"))
    pres["prior_refusals"] = [{"refusal_id": "R1", "refusal_date": "2026-11-20",
                               "discrepancies": [{"text": "REFUSED: SANCTIONS CONCERN", "discrepancy_code": "OTHER"}]}]
    assert "TIPPING_OFF_TERM" in {f.code for f in S.V.validate("input", pres)}
    page = {"schema_version": "1.0", "doc_id": "D4", "page": 1, "lines": [{"n": 1, "text": SANCTIONS_LINE}]}
    assert not S.V.rejected(S.V.validate("tools/trade/get_document_page", page, "result"))
    case = json.loads((REPO / "schemas" / "examples" / "case_output" / "valid_01.json").read_text(encoding="utf-8"))
    case["checks"][0]["found"] = SANCTIONS_LINE                # copying document text into output is blocked
    assert "TIPPING_OFF_TERM" in {f.code for f in S.V.validate("case_output", case)}
