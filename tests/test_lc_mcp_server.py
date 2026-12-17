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
from coordinator import desk, stub  # noqa: E402  (load_server put the repo on sys.path)
from coordinator.state import Workspace  # noqa: E402
from coordinator.tasks import open_task  # noqa: E402

SV = {"schema_version": "1.0"}


def desk_for(role, base, sample_data=None):
    """A throwaway desk where it is this role's turn on CASE-0001."""
    ws = Workspace(base, sample_data)
    if role == "risk":
        desk.start(ws, "CASE-0001")
    else:
        stub.advance(ws, "CASE-0001", S.COMPONENT[role])
    return ws


@pytest.fixture(scope="module")
def desks(tmp_path_factory):
    out = {r: desk_for(r, tmp_path_factory.mktemp(r)) for r in S.ROLES}
    desk.start(out["examiner"], "CASE-0014")
    return out


def exam(ws, **kw):
    return stub.examination(open_task(ws, ws.load("CASE-0001"), "DOCUMENT_EXAMINER"), **kw)


@pytest.fixture(scope="module")
def clients(desks):
    env = {k: val for k, val in os.environ.items() if k != "AGENTS_ENABLED"}
    cs = {r: S.RpcClient(r, base_dir=desks[r].base, env=env) for r in S.ROLES}
    for c in cs.values():
        c.request("initialize", {"protocolVersion": "2025-06-18"})
    yield cs
    for c in cs.values():
        c.close()


def listed(client):
    return {t["name"] for t in client.request("tools/list")["result"]["tools"]}


def test_tool_lists_per_role(clients):
    trade = {"get_task", "get_rule", "get_document_page", "calc_banking_deadline", "calc_presentation_period", "calc_tolerance",
             "calc_insurance"}
    assert listed(clients["interpreter"]) == {"get_task", "get_rule", "submit_checklist"}
    assert listed(clients["examiner"]) == trade | {"submit_examination"}
    assert listed(clients["verifier"]) == trade | {"submit_verdicts"}
    assert listed(clients["risk"]) == {"get_risk_task", "screen_parties", "vessel_lookup", "price_benchmark",
                                       "dual_use_lookup", "client_profile", "submit_risk_record"}


@pytest.mark.parametrize("role,tool", [("examiner", "screen_parties"), ("verifier", "vessel_lookup"),
                                       ("interpreter", "get_document_page"), ("risk", "get_document_page"),
                                       ("examiner", "submit_verdicts"), ("verifier", "submit_examination"),
                                       ("interpreter", "submit_risk_record"), ("risk", "get_task"),
                                       ("examiner", "submit_checklist")])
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


# ---------------------------------------------------------------- P4b calculators over JSON-RPC

def calc_example(tool, fname):
    return json.loads((REPO / "schemas" / "examples" / "tools" / "trade" / tool / fname).read_text(encoding="utf-8"))


EXPECTED_CALC = {
    ("calc_banking_deadline", "valid_arguments_01.json"):
        {"deadline": "2026-12-07", "holidays_skipped": ["2026-12-06"], "rule_ref": "UCP600-14b"},
    ("calc_presentation_period", "valid_arguments_01.json"):
        {"last_day_for_presentation": "2026-12-09", "extended_for_holiday": False, "capped_by_expiry": False,
         "rule_refs": ["UCP600-14c"]},
    ("calc_tolerance", "valid_arguments_01.json"):
        {"measure": "AMOUNT", "currency": "USD", "min_allowed": "118750.00", "max_allowed": "131250.00",
         "within": True, "tolerance_pct": "5", "rule_ref": None},
    ("calc_tolerance", "valid_arguments_04_drawing_30c.json"):
        {"measure": "AMOUNT", "currency": "USD", "min_allowed": "95000.00", "max_allowed": "100000.00",
         "within": True, "tolerance_pct": "5", "rule_ref": "UCP600-30c"},
    ("calc_insurance", "valid_arguments_01.json"):
        {"required_min": {"amount": "137500.00", "currency": "USD"}, "cover_ok": True, "currency_ok": True,
         "date_ok": True, "rule_refs": ["UCP600-28e", "UCP600-28f-i", "UCP600-28f-ii"]},
    ("calc_insurance", "valid_arguments_04_cif_unknown.json"):  # larger of 125,000.00 and 124,000.00, x 110%
        {"required_min": {"amount": "137500.00", "currency": "USD"}, "cover_ok": True, "currency_ok": True,
         "date_ok": True, "rule_refs": ["UCP600-28e", "UCP600-28f-i", "UCP600-28f-ii"]},
}


@pytest.mark.parametrize("tool,fname", sorted(EXPECTED_CALC), ids=lambda x: str(x))
@pytest.mark.parametrize("role", ["examiner", "verifier"])
def test_calculators_answer_with_exact_values(clients, role, tool, fname):
    out, err = clients[role].call(tool, calc_example(tool, fname))
    assert not err, out
    assert out == {"schema_version": "1.0", **EXPECTED_CALC[(tool, fname)]}


def test_calc_case_11_christmas_over_rpc(clients):
    out, err = clients["examiner"].call("calc_presentation_period", {
        "schema_version": "1.0", "shipment_date": "2026-12-04", "presentation_period_days": None,
        "expiry_date": "2027-01-20", "place_of_presentation": "CHENNAI"})
    assert not err and out["last_day_for_presentation"] == "2026-12-28" and out["extended_for_holiday"]
    out, err = clients["examiner"].call("calc_banking_deadline", {
        "schema_version": "1.0", "presentation_date": "2026-12-28", "place_of_presentation": "CHENNAI"})
    assert not err and out["deadline"] == "2027-01-04" and out["holidays_skipped"] == ["2027-01-01", "2027-01-03"]


@pytest.mark.parametrize("tool,args", [
    ("calc_banking_deadline", {"presentation_date": "2026-12-01", "place_of_presentation": "ATLANTIS"}),
    ("calc_banking_deadline", {"presentation_date": "2028-01-04", "place_of_presentation": "CHENNAI"}),
    ("calc_presentation_period", {"shipment_date": "2027-12-20", "presentation_period_days": None,
                                  "expiry_date": "2028-02-01", "place_of_presentation": "CHENNAI"}),
    ("calc_tolerance", {"measure": "AMOUNT", "stated": "100000.00", "presented": "96000.00", "currency": "USD",
                        "about": False, "explicit_tolerance_pct": None, "quantity_in_units_or_items": False}),
    ("calc_tolerance", {"measure": "QUANTITY", "stated": "12200", "presented": "12500", "currency": None,
                        "about": False, "explicit_tolerance_pct": None, "quantity_in_units_or_items": False}),
    ("calc_tolerance", {"measure": "AMOUNT", "stated": "100.00", "presented": "100.00", "currency": "USD",
                        "about": True, "explicit_tolerance_pct": "5", "quantity_in_units_or_items": False}),
    ("calc_insurance", {"cif_value": None, "insured": {"amount": "1.00", "currency": "USD"}, "credit_currency": "USD",
                        "required_pct": None, "insurance_date": "2026-11-17", "shipment_date": "2026-11-18",
                        "effective_from_shipment": False}),
], ids=["unknown-place", "year-2028", "period-into-2028", "amount-needs-drawing", "30b-needs-drawing",
        "about-and-explicit", "fallback-needs-values"])
def test_calculator_bad_inputs_are_invalid_argument(clients, tool, args):
    out, err = clients["verifier"].call(tool, {"schema_version": "1.0", **args})
    assert err and out["error"]["code"] == "INVALID_ARGUMENT" and out["error"]["tool"] == tool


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


def test_submit_examination_with_blocked_term_is_not_accepted_and_term_not_echoed(clients, desks):
    args = exam(desks["examiner"])
    args["checks"][0]["basis"] = "Matches the credit; possible sanctions concern."
    out, err = clients["examiner"].call("submit_examination", args)
    assert not err and out["accepted"] is False
    assert any("blocked term" in e for e in out["errors"])
    assert "sanction" not in json.dumps(out).lower()


def test_submit_examination_reports_gates(clients, desks):
    args = exam(desks["examiner"])
    args["checks"][1]["evidence"] = None
    out, err = clients["examiner"].call("submit_examination", args)
    assert not err and out["accepted"] is True
    assert out["gate_findings"] == [{"check_id": "C-002", "reason": "MISSING_EVIDENCE"}]


def snapshot(ws):
    return {p.relative_to(ws.base).as_posix(): p.read_bytes() for p in ws.base.rglob("*") if p.is_file()}


WRITES_TO = {"interpreter": "state/inbox/", "examiner": "state/inbox/", "verifier": "state/inbox/", "risk": "aml_store/"}


@pytest.mark.parametrize("role", S.ROLES)
def test_only_the_submit_tool_writes(role, tmp_path):
    """D46: call every tool of the role; nothing on the desk changes until submit, and then only in its own folder."""
    ws = desk_for(role, tmp_path)
    server = S.build_server(role, ws)
    caller = type("C", (), {"call": staticmethod(server.call)})
    before = snapshot(ws)
    for tool in sorted(set(server.handlers) - {S.SUBMITS[role]}):
        args = S.stub_arguments(role, tool, caller) or S._example(S.CATALOGUE[tool]["schema"], "valid_arguments_")[0][1]
        server.call(tool, args)
        assert snapshot(ws) == before, tool
    out, err = server.call(S.SUBMITS[role], S.stub_arguments(role, S.SUBMITS[role], caller))
    assert not err and out.get("accepted", out.get("written")) is True, out
    changed = {k for k, v in snapshot(ws).items() if before.get(k) != v}
    assert changed and all(k.startswith(WRITES_TO[role]) for k in changed), changed


@pytest.mark.parametrize("role", ["interpreter", "examiner", "verifier"])
def test_a_trade_server_process_never_loads_the_aml_package(role):
    code = ("import atexit, runpy, sys; sys.argv = ['s', '--role', %r]; "
            "atexit.register(lambda: print([m for m in sys.modules if m.split('.')[0] == 'aml'])); "
            "runpy.run_path(%r, run_name='__main__')" % (role, str(SERVER)))
    r = subprocess.run([sys.executable, "-c", code], input="", capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "[]", r.stdout + r.stderr


def test_out_of_turn_agent_gets_no_task_and_cannot_submit(desks, tmp_path):
    args = exam(desks["examiner"])
    ws = Workspace(tmp_path)
    desk.start(ws, "CASE-0001")                              # the interpreter's turn: nothing is signed off yet
    server = S.build_server("examiner", ws)
    for tool, a in (("get_task", dict(SV, case_id="CASE-0001")), ("submit_examination", args)):
        out, err = server.call(tool, a)
        assert err and out["error"]["code"] == "NOT_FOUND"
    assert not ws.inbox_dir.exists()


def test_risk_price_benchmark_converts_inr(clients):
    out, err = clients["risk"].call("price_benchmark", {
        "schema_version": "1.0", "goods_description": "TAMARIND PULP", "hs_code": "081340", "unit": "KGS",
        "unit_price": {"amount": "50.00", "currency": "INR"}, "presentation_date": "2026-11-24"})
    assert not err and out["unit_price_usd"]["amount"] == "0.5960"


def test_no_tool_argument_names_the_caller():
    for role in S.ROLES:
        for tool in S.build_server(role).tool_list():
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
def case_with_sanctions_clause(tmp_path):
    pres = json.loads((REPO / "sample_data" / "case-01" / "presentation.json").read_text(encoding="utf-8"))
    bl = next(d for d in pres["documents"] if d["type"] == "BILL_OF_LADING")
    bl["ocr_pages"][0]["lines"].append(SANCTIONS_LINE)
    bl["fields"]["clauses"]["value"] = "CLEAN ON BOARD; " + SANCTIONS_LINE
    src = tmp_path / "sample_data" / "case-01"
    src.mkdir(parents=True)
    (src / "presentation.json").write_text(json.dumps(pres), encoding="utf-8")
    (src / "credit.json").write_text((REPO / "sample_data" / "case-01" / "credit.json").read_text(encoding="utf-8"),
                                     encoding="utf-8")
    return pres, bl, desk_for("examiner", tmp_path / "desk", tmp_path / "sample_data")


def test_bl_page_with_sanctions_clause_is_readable(case_with_sanctions_clause):
    pres, bl, ws = case_with_sanctions_clause
    assert not S.V.rejected(S.V.validate("input", pres))       # raw document text is not system output (D39)
    server = S.build_server("examiner", ws)
    task, err = server.call("get_task", dict(SV, case_id="CASE-0001"))
    assert not err and SANCTIONS_LINE in json.dumps(task)     # as-read field values too
    out, err = server.call("get_document_page", {
        "schema_version": "1.0", "case_id": "CASE-0001", "doc_id": bl["doc_id"], "page": 1})
    assert not err and out["lines"][-1]["text"] == SANCTIONS_LINE


def test_same_word_in_draft_discrepancies_is_still_blocked(case_with_sanctions_clause):
    ws = case_with_sanctions_clause[2]
    args = exam(ws)
    assert args["draft_discrepancies"]
    args["draft_discrepancies"][0]["text"] = "B/L CARRIES A SANCTIONS CLAUSE"
    findings = S.V.validate("examiner_output", args)
    assert [f.path for f in findings if f.code == "TIPPING_OFF_TERM"] == ["$.draft_discrepancies[0].text"]
    out, err = S.build_server("examiner", ws).call("submit_examination", args)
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


# ---------------------------------------------------------------- D39 extension: incoming correspondence text

COURT_ORDER = ("IN THE HIGH COURT OF JUDICATURE AT MADRAS (MOCK). COURT ORDER: THE BANK IS RESTRAINED FROM PAYMENT "
               "UNDER CREDIT ILC-MOCK-0001. THE PETITIONER ALLEGES THE GOODS BREACH SANCTIONS. STOP PAYMENT PENDING "
               "FURTHER HEARING.")


def legal_terms():
    return json.loads((REPO / "rules" / "legal_triggers.json").read_text(encoding="utf-8"))["terms"]


def with_court_order(text=COURT_ORDER):
    pres = json.loads((REPO / "sample_data" / "case-01" / "presentation.json").read_text(encoding="utf-8"))
    pres["correspondence"] = [{"corr_id": "M1", "type": "COURT_ORDER", "received": "2026-12-02", "text": text}]
    return pres


def test_court_order_naming_sanctions_is_valid_input():
    pres = with_court_order()
    terms, allow = S.V.tipping_off()
    assert S.V.matched_terms(COURT_ORDER, terms, allow)        # the text does contain a tipping-off term
    assert S.V.validate("input", pres) == []                   # but incoming text is not system output (D39)


def test_court_order_naming_sanctions_is_valid_in_intakes_state_copy():
    pres = with_court_order()
    findings = S.V.code_checks("state", None, {"correspondence": pres["correspondence"], "gate_overrides": []})
    assert "TIPPING_OFF_TERM" not in {f.code for f in findings}


def test_court_order_still_triggers_legal_hold_wording():
    pres = with_court_order()
    hits = [h for c in pres["correspondence"] for h in S.V.matched_terms(c["text"], legal_terms())]
    assert {"court order", "stop payment"} <= set(hits)        # D13: LEGAL_HOLD wording detected


def test_correspondence_exemption_is_text_only():
    assert S.V.is_raw_document_text("input", ("correspondence", 0, "text"))
    assert S.V.is_raw_document_text("state", ("correspondence", 0, "text"))
    assert not S.V.is_raw_document_text("case_output", ("correspondence", 0, "text"))
    assert not S.V.is_raw_document_text("input", ("correspondence", 0, "corr_id"))
    pres = with_court_order()
    pres["prior_refusals"] = [{"refusal_id": "R1", "refusal_date": "2026-11-20",
                               "discrepancies": [{"text": "SANCTIONS CONCERN", "discrepancy_code": "OTHER"}]}]
    assert [f.path for f in S.V.validate("input", pres) if f.code == "TIPPING_OFF_TERM"] == \
        ["$.prior_refusals[0].discrepancies[0].text"]
    case = json.loads((REPO / "schemas" / "examples" / "case_output" / "valid_01.json").read_text(encoding="utf-8"))
    case["draft_discrepancies"][0]["text"] = "COURT ORDER CITES SANCTIONS"  # system-written: still blocked
    assert [f.path for f in S.V.validate("case_output", case) if f.code == "TIPPING_OFF_TERM"] == \
        ["$.draft_discrepancies[0].text"]
