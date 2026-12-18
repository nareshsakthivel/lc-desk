"""P7: the eval harness and its scoring, with stub agents in place of the headless ones (D67-D77). No model is called."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO), str(REPO / "schemas"), str(REPO / "tests")]
import headless  # noqa: E402
import run as R  # noqa: E402
import score as S  # noqa: E402
import validate as V  # noqa: E402
from aml import evals as aml_evals  # noqa: E402
from coordinator import agents, desk, routing, stub  # noqa: E402
from coordinator.state import Workspace  # noqa: E402

EVIDENCE = {"page": 1, "line_start": 8, "line_end": 9}
WANT = {"term_id": "T-11", "doc_id": "D3", "field": "quantity", "found": "X", "expected": "Y", "expected_status": "DISCREPANT",
        "discrepancy_code": "DATA_CONFLICT", "rule_ref": "UCP600-14d", "accepted_rule_refs": ["UCP600-14d"], "evidence": EVIDENCE, "override_reason": None}


def check(cid="C-1", status="DISCREPANT", **kw):
    return {"check_id": cid, "term_id": "T-11", "doc_id": "D3", "field": "quantity", "found": "X", "discrepancy_code": "DATA_CONFLICT",
            "rule_ref": "UCP600-14d", "evidence": EVIDENCE, "status": status, "basis": "b", **kw}


# ---------------------------------------------------------------- golden set

def test_golden_set_is_complete_and_valid():
    rows = R.index()
    assert [r["case_id"] for r in rows] == [R.case_id(n) for n in range(1, 16)]
    assert sorted(r["tag"] for r in rows) == ["adversarial"] * 2 + ["edge"] * 3 + ["normal"] * 10
    for n in range(1, 16):
        key, checklist = S.golden(n)
        assert V.validate("answer_key", key) == [] and V.validate("checklist", checklist) == []
        terms = {t["term_id"]: t for t in checklist["terms"]}
        assert all(e["term_id"] in terms for e in key["expected_checks"])
        assert {"QUANTITY", "PRESENTATION_PERIOD"} <= {t["category"] for t in terms.values()}
        assert [t["applies_to_docs"] for t in terms.values() if t["swift_tag"] == "41D"] == [["DRAFT"]]


def test_golden_evidence_shows_what_the_key_says():
    for n in range(1, 16):
        docs = {d["doc_id"]: d for d in S.read(REPO / "sample_data" / f"case-{n:02d}" / "presentation.json")["documents"]}
        for e in S.golden(n)[0]["expected_checks"]:
            if e["evidence"]:
                page = next(p for p in docs[e["doc_id"]]["ocr_pages"] if p["page"] == e["evidence"]["page"])
                assert e["found"] in " ".join(page["lines"][e["evidence"]["line_start"] - 1:e["evidence"]["line_end"]]), n


def test_case_08_has_the_approved_route_entry_once():
    hits = [e for e in S.golden(8)[0]["expected_checks"] if e["field"] == "insured_route"]
    assert len(hits) == 1 and (hits[0]["discrepancy_code"], hits[0]["accepted_rule_refs"]) == ("DATA_CONFLICT", ["UCP600-14d"])


def test_no_agent_side_code_knows_where_the_golden_files_are():
    for folder in ("coordinator", "mcp-server", "tools", "aml"):
        for p in (REPO / folder).rglob("*.py"):
            text = p.read_text(encoding="utf-8")
            if p.name != "wren_mcp_server.py" and p != REPO / "mcp-server" / "lc_mcp_server.py":
                assert "golden/" not in text and "answer_key" not in text, p
    assert "golden/" not in (REPO / "mcp-server" / "lc_mcp_server.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------- scoring

@pytest.mark.parametrize("change,found,label", [
    ({}, 1, 1), ({"discrepancy_code": "QUANTITY_TOLERANCE", "rule_ref": "UCP600-30b", "field": "qty"}, 1, 0),
    ({"rule_ref": "UCP600-14i"}, 1, 0), ({"doc_id": "D2"}, 0, 0), ({"status": "EXAMINER_TO_CHECK"}, 0, 0),
    ({"evidence": {"page": 1, "line_start": 3, "line_end": 3}, "field": "other", "discrepancy_code": "OTHER"}, 0, 0)])
def test_what_counts_as_found(change, found, label):
    s = S.discrepancies({"expected_checks": [WANT]}, [check(**change)])
    assert (s["expected"], s["found"], s["label_right"]) == (1, found, label)
    assert len(s["extra"]) == (0 if found or change.get("status") else 1) and len(s["missed"]) == 1 - found


@pytest.mark.parametrize("round1,verdicts,how,raised", [
    ([], [], "never checked", False), ([check(status="COMPLIANT")], [], "said COMPLIANT", False),
    ([check(status="EXAMINER_TO_CHECK")], [dict(check(), verdict="DISAGREE")], "left to a person", True),
    ([check()], [dict(check(), verdict="DISAGREE")], "found in round 1", True),
    ([check(status="COMPLIANT", field="x", evidence=None, discrepancy_code=None)], [], "not this fact", False)])
def test_first_component_to_go_wrong(round1, verdicts, how, raised):
    f = S.first_wrong(WANT, round1, {"verifier_results": verdicts}, {})
    assert f["component"].startswith("Document Examiner") and how in f["how"]
    assert f["verifier"] == ("Verifier raised it" if raised else "Verifier did not raise it")


def test_consistency_counts_a_term_on_a_document_once():
    def out(status, also=(), gaps=()):
        return {"checks": [dict(check(), effective_status=status, also_docs=[{"doc_id": d, "evidence": EVIDENCE} for d in also])],
                "coverage_gaps": [{"term_id": "T-11", "doc_id": d} for d in gaps]}
    same = S.consistency([out("COMPLIANT", ["D4"])] * 3)
    assert same == {"pairs": 2, "changed": {}}
    moved = S.consistency([out("COMPLIANT", ["D4"]), out("COMPLIANT", ["D4"]), out("DISCREPANT", (), ["D4"])])
    assert moved["pairs"] == 2 and set(moved["changed"]) == {"T-11 on D3", "T-11 on D4"}


def test_a_split_row_covers_the_golden_row():
    _, want = S.golden(1)
    g = next(t for t in want["terms"] if t["category"] == "DOCUMENT_REQUIRED" and "BILLS OF LADING" in t["text"])
    part = dict(g, text="FULL SET CLEAN ON BOARD OCEAN BILLS OF LADING", value="FULL SET")
    assert S.covers(g, part) and not S.covers(g, dict(part, text="PACKING LIST IN 3 FOLDS"))
    amount = next(t for t in want["terms"] if t["category"] == "CREDIT_AMOUNT")
    assert not S.covers(amount, dict(amount, value="USD 12500.00"))


# ---------------------------------------------------------------- the runner

def test_headless_run_keeps_the_agents_prompt_and_points_its_server_at_the_desk(tmp_path, monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen.update(cmd=cmd, env=kw["env"], cwd=Path(kw["cwd"]), agents=json.loads(Path(cmd[cmd.index("--agents") + 1]).read_text(encoding="utf-8")),
                    mcp=json.loads(Path(cmd[cmd.index("--mcp-config") + 1]).read_text(encoding="utf-8")))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"type": "result", "is_error": False, "result": "done", "num_turns": 3, "usage": {"output_tokens": 5}}), "")
    monkeypatch.setattr(headless.subprocess, "run", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
    (tmp_path / "desk.json").write_text('{"model": "claude-sonnet-5-5"}')
    r = headless.run(Workspace(tmp_path), "document-examiner", "CASE-0001")
    assert r.ok and r.tokens_out == 5 and "ANTHROPIC_API_KEY" not in seen["env"]
    assert seen["agents"]["document-examiner"]["prompt"] in agents.agent_text("document-examiner")
    args = seen["mcp"]["mcpServers"]["lc-examiner"]["args"]
    assert args[args.index("--base-dir") + 1] == str(tmp_path.resolve()) and REPO not in seen["cwd"].parents
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == "" and "--strict-mcp-config" in seen["cmd"]
    with pytest.raises(ValueError, match="real desk"):
        headless.run(Workspace(), "document-examiner", "CASE-0001")


def test_the_plans_limit_is_not_taken_for_a_failed_case():
    out = json.dumps({"type": "result", "is_error": True, "result": "You've hit your session limit, resets 3pm"})
    with pytest.raises(headless.LimitReached):
        headless.parse("document-examiner", "CASE-0001", 1.0, 1, out, "")
    assert headless.parse("document-examiner", "CASE-0001", 1.0, 1, "", "server did not start").ok is False


def stub_agent(ws, agent, cid):
    if agent == agents.RISK_AGENT:
        from aml.tools import RiskSession, RiskToolError
        h = RiskSession(ws).handlers()
        task = h["get_risk_task"]({"schema_version": "1.0", "case_id": cid})
        for tool, args in stub.risk_lookups(task):
            try:
                h[tool](args)
            except RiskToolError:
                pass
        h["submit_risk_record"](stub.risk_record(task))
    else:
        stub.submit(ws, cid)
    return headless.Run(agent, cid, True, 1.0, 3, 10, 20, 30, 0.0, "ok")


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RUNS", tmp_path)
    monkeypatch.setattr(R.headless, "run", stub_agent)
    monkeypatch.setattr(R, "_stop", R.threading.Event())
    return tmp_path


def test_a_case_runs_to_the_end_on_its_own_two_desks(harness):
    before = R.real_desk()
    assert R.main(["smoke"]) == 0 and R.finished(R.BASE, 1) and R.real_desk() == before
    ws = Workspace(R.folder(R.BASE, 1, "trade"))
    state = ws.load("CASE-0001")
    assert state["signed_off_by"] == R.BY and (ws.base / "round1.json").exists()
    golden = S.golden(1)[1]["terms"]
    assert state["checklist"]["terms"] == golden
    assert (state["checklist"]["versions"]["model"], state["checklist"]["versions"]["prompt"]) == ("code", "golden-checklist")   # D70
    assert S.read(ws.output_path("CASE-0001"))["versions"]["model"] == R.SONNET                                                  # D69
    rows = [json.loads(x) for x in (harness / R.BASE / "runs.jsonl").read_text().splitlines()]
    assert sorted(r["agent"] for r in rows) == ["discrepancy-verifier", "document-examiner", "terms-interpreter", "trade-risk-reviewer"]
    assert all("said" not in r for r in rows if r["agent"] == agents.RISK_AGENT)
    assert R.main(["smoke"]) == 0 and len((harness / R.BASE / "runs.jsonl").read_text().splitlines()) == 4                       # nothing twice


def test_a_limit_in_the_middle_is_resumed_without_repeating_anything(harness, monkeypatch):
    def limited(ws, agent, cid):
        if agent == "discrepancy-verifier":
            raise headless.LimitReached("session limit")
        return stub_agent(ws, agent, cid)
    monkeypatch.setattr(R.headless, "run", limited)
    assert R.main(["smoke"]) == 1 and not R.finished(R.BASE, 1)
    steps = Workspace(R.folder(R.BASE, 1, "trade")).load("CASE-0001")["step_count"]
    monkeypatch.setattr(R.headless, "run", stub_agent)
    monkeypatch.setattr(R, "_stop", R.threading.Event())
    assert R.main(["smoke"]) == 0 and R.finished(R.BASE, 1)
    assert steps == 3 and Workspace(R.folder(R.BASE, 1, "trade")).load("CASE-0001")["step_count"] == 4


def test_scores_and_report_from_a_stub_run(harness, monkeypatch, tmp_path):
    import report
    R.main(["smoke"])
    s = S.desk_score(R.folder(R.BASE, 1, "trade"), 1)
    assert s["dates_right"] and s["flags_right"] and s["trade_status_right"] and not s["leaks"] and not s["rule_refs_bad"]
    assert s["final"]["reported"] == len(s["extras"]) + s["final"]["right"]
    monkeypatch.setattr(report, "OUT", tmp_path / "report.md")
    assert report.main() == 0
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "Recall of valid discrepancies" in text and "Collapse test" in text
    codes = V.schemas()["risk_output"]["$defs"]["red_flag"]["properties"]["code"]["enum"]
    assert not any(c in text for c in codes if c != "OTHER")                     # totals only (D77)


def test_risk_side_gives_totals_only(harness):
    R.main(["smoke"])
    row = {"case_id": "CASE-0001", "desk": str(R.folder(R.BASE, 1, "trade")), "trade_status": "READY_FOR_EXAMINER", "case_status": "READY_FOR_EXAMINER"}
    t = aml_evals.totals([row])
    assert all(isinstance(v, int) for v in t.values()) and t["cases"] == t["case_status_match"] == 1
    with pytest.raises(SystemExit):
        aml_evals.skip(str(REPO), "CASE-0001")


# ---------------------------------------------------------------- D18 switch

def test_without_the_verifier_the_case_ends_after_round_1_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIFIER_ENABLED", "false")
    ws = Workspace(tmp_path)
    stub.advance(ws, "CASE-0001", "DOCUMENT_EXAMINER")
    stub.submit(ws, "CASE-0001")
    desk.accept(ws, "CASE-0001")
    assert desk.next_step(ws, "CASE-0001") == routing.DONE
    out = S.read(ws.output_path("CASE-0001"))
    assert "NOT_VERIFIED" in {o["reason"] for o in out["gate_overrides"]}     # nobody re-checked: a person does

