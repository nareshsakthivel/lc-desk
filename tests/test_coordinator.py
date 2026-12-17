"""P5: the Case Coordinator with stub agents (D4, D41-D50). Every desk here is a temp folder, never the real one."""
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO, REPO / "schemas"):
    sys.path.insert(0, str(_p))
import validate as V  # noqa: E402
from aml.store import Store  # noqa: E402
from aml.tools import RiskSession, RiskToolError  # noqa: E402
from coordinator import desk, handoff, intake, stub  # noqa: E402
from coordinator.routing import next_trade  # noqa: E402
from coordinator.state import DeskError, Workspace  # noqa: E402
from coordinator.tasks import open_task  # noqa: E402

CASE = "CASE-0001"
SV = {"schema_version": "1.0"}
WAIT = "WAITING_FOR_SIGNOFF"
RISK, TERMS, EXAMINER, VERIFIER = "trade-risk-reviewer", "terms-interpreter", "document-examiner", "discrepancy-verifier"
EXAMINER_C, VERIFIER_C = "DOCUMENT_EXAMINER", "DISCREPANCY_VERIFIER"
FLAG = {"code": "PRICE_ANOMALY", "severity": "HIGH", "source": "price_benchmark: planted test flag on the unit price",
        "evidence": {"source_type": "TOOL", "doc_id": None, "page": None, "line_start": None, "line_end": None,
                     "tool": "price_benchmark", "ref": None}}


@pytest.fixture(autouse=True)
def agents_enabled(monkeypatch):
    monkeypatch.delenv("AGENTS_ENABLED", raising=False)


@pytest.fixture
def ws(tmp_path):
    return Workspace(tmp_path)


def risk_submits(ws, refer=False, flags=(), case=CASE):
    h = RiskSession(ws).handlers()
    task = h["get_risk_task"](dict(SV, case_id=case))
    for tool, args in stub.risk_lookups(task):               # D65
        try:
            h[tool](args)
        except RiskToolError:
            pass                                             # no data for stub goods: the call still counts
    h["submit_risk_record"](dict(stub.risk_record(task), refer=refer, red_flags=list(flags)))


def play_risk(ws, outcome, case=CASE):
    """CLEAR, REFER or FAIL (three failed runs), through `accept` like any other run."""
    if outcome == "FAIL":
        for _ in range(3):
            desk.accept(ws, case, failed=True)
    else:
        risk_submits(ws, outcome == "REFER", [FLAG] if outcome == "REFER" else [], case)
        desk.accept(ws, case)


def run_case(ws, risk="CLEAR", verdict="AGREE", settle=True, case=CASE):
    """One case from start to DONE. Returns the words `next` printed and the case output."""
    desk.start(ws, case)
    words = []
    while True:
        word = desk.next_step(ws, case)
        words.append(word)
        if word == "DONE":
            return words, output(ws, case)
        if word == RISK:
            play_risk(ws, risk, case)
        elif word == WAIT:
            desk.signoff(ws, case, "Senior Examiner A")
        else:
            opts = {VERIFIER: {"verdict": verdict}, EXAMINER: {"settle": settle}}.get(word, {})
            stub.submit(ws, case, **opts)
            desk.accept(ws, case)


def output(ws, case=CASE):
    return json.loads(ws.output_path(case).read_text(encoding="utf-8"))


def trace(ws, case=CASE):
    return [json.loads(x) for x in (ws.traces_dir / f"{case}.jsonl").read_text(encoding="utf-8").splitlines()]


def put_inbox(ws, component, change, case=CASE):
    """Queue a good stub submission, then change the file by hand, as a faulty or hostile writer would."""
    stub.submit(ws, case)
    p = ws.inbox_path(case, component)
    env = json.loads(p.read_text(encoding="utf-8"))
    change(env)
    p.write_text(json.dumps(env), encoding="utf-8")


def sample_copy(tmp_path, n, change=None):
    """A copy of one case's inputs, without its answer key. change(presentation) edits it. Returns the sample folder."""
    src = tmp_path / "sample_data" / f"case-{n:02d}"
    shutil.copytree(REPO / "sample_data" / src.name, src, ignore=shutil.ignore_patterns("answer_key.json"))
    if change:
        pres = json.loads((src / "presentation.json").read_text(encoding="utf-8"))
        change(pres)
        (src / "presentation.json").write_text(json.dumps(pres), encoding="utf-8")
    return src


# ---------------------------------------------------------------- start and Intake

def test_start_creates_state_and_logs_intake(ws):
    state = desk.start(ws, CASE)
    assert V.validate("state", state) == [] and ws.load(CASE) == state
    assert (state["trade_status"], state["risk_status"], state["step_count"], state["risk_runs"]) == ("OPEN", "OPEN", 1, 0)
    assert [(h["component"], h["accepted"], h["step"]) for h in state["handoff_log"]] == [("INTAKE", True, 1)]
    assert state["aml_hold"] is False and state["versions"]["model"] == "code"
    with pytest.raises(DeskError, match="already started"):
        desk.start(ws, CASE)


def test_an_unknown_case_creates_nothing(ws):
    """A mistyped case ID is refused. Input that exists but can't be used opens a case (test_guardrails.py, D61)."""
    with pytest.raises(DeskError, match="no such case"):
        desk.start(ws, "CASE-0099")
    assert not ws.state_dir.exists()


def test_intake_flags_key_fields_only():
    doc = {"doc_id": "D1", "type": "PACKING_LIST", "pages": [1], "language": "en",
           "ocr_pages": [{"page": 1, "lines": ["PACKING LIST"]}],
           "fields": {"quantity": {"value": "1", "ocr_confidence": 0.89, "dual_read_match": False},
                      "packages": {"value": "1", "ocr_confidence": 0.10, "dual_read_match": False},
                      "unheard_of_field": {"value": "1", "ocr_confidence": 0.10, "dual_read_match": True},
                      "currency": {"value": "USD", "ocr_confidence": 0.90, "dual_read_match": True}}}
    f = intake._document(doc)["fields"]
    assert f["quantity"]["flags"] == ["LOW_OCR_CONFIDENCE", "DUAL_READ_MISMATCH"]
    assert f["packages"]["key_field"] is False and f["packages"]["flags"] == []
    assert f["unheard_of_field"]["key_field"] and f["unheard_of_field"]["flags"] == ["LOW_OCR_CONFIDENCE"]
    assert f["currency"]["flags"] == []                      # 0.90 is not below 0.90
    assert intake._document(dict(doc, language="fr"))["flags"] == ["NON_ENGLISH_DOCUMENT"]


@pytest.mark.parametrize("n", range(1, 16))
def test_every_sample_case_starts_and_the_checklist_version_is_generated(ws, n):
    state = desk.start(ws, f"CASE-{n:04d}")
    credit = json.loads((REPO / "sample_data" / f"case-{n:02d}" / "credit.json").read_text(encoding="utf-8"))
    assert state["versions"]["checklist"] == f"CL-{credit['credit_ref']}-v{1 + len(credit['amendments'])}"


@pytest.mark.parametrize("trigger", ["AMENDMENT", "WAIVER_REPLY"])
def test_unsupported_trigger_closes_trade_but_still_runs_risk(tmp_path, trigger):
    ws = Workspace(tmp_path / "desk", sample_copy(tmp_path, 1, lambda p: p.update(trigger=trigger)).parent)
    words, out = run_case(ws)
    assert words == [RISK, "DONE"]
    assert (out["case_status"], out["status_reason"]) == ("NEEDS_MANUAL", "TRIGGER_NOT_SUPPORTED") and "notice" not in out


# ---------------------------------------------------------------- routing

STRAIGHT = [RISK, TERMS, WAIT, EXAMINER, VERIFIER, "DONE"]
WITH_REWORK = STRAIGHT[:-1] + [EXAMINER, "DONE"]


@pytest.mark.parametrize("verdict,expected,steps", [("AGREE", STRAIGHT, 4), ("DISAGREE", WITH_REWORK, 5),
                                                    ("NEW_FINDING", WITH_REWORK, 5)])
def test_fixed_routing_with_at_most_one_rework(ws, verdict, expected, steps):
    words, out = run_case(ws, verdict=verdict)
    state = ws.load(CASE)
    assert words == expected and state["step_count"] == steps and state["rework_done"] == (verdict != "AGREE")
    assert out["case_status"] == "READY_FOR_EXAMINER" and out["versions"]["model"] == "stub"
    assert out["verifier_disagreements"] == [] and out["gate_overrides"] == []   # the stub settles in rework


@pytest.mark.parametrize("verdict,disputed", [("DISAGREE", "C-001"), ("NEW_FINDING", "C-003")])
def test_unsettled_dispute_goes_to_the_examiner_first(ws, verdict, disputed):
    words, out = run_case(ws, verdict=verdict, settle=False)
    assert words == WITH_REWORK                              # still only one rework
    assert out["checks_to_see_first"][0] == disputed and len(out["verifier_disagreements"]) == 1
    row = next(c for c in out["checks"] if c["check_id"] == disputed)
    assert (row["examiner_status"], row["effective_status"]) == ("COMPLIANT", "EXAMINER_TO_CHECK")
    assert {"check_id": disputed, "new_status": "EXAMINER_TO_CHECK", "reason": "VERIFIER_DISPUTE_UNRESOLVED"} in out["gate_overrides"]


def to_verifier(ws, statuses):
    """Bring a case to the Verifier, with one Examiner check per status."""
    stub.advance(ws, CASE, EXAMINER_C)
    stub.submit(ws, CASE, statuses=statuses)
    desk.accept(ws, CASE)


def test_every_examiner_to_check_is_listed_first_even_after_a_settled_dispute(ws):
    """D52: the Examiner adopts the Verifier's EXAMINER_TO_CHECK in rework, so no dispute or override is left."""
    to_verifier(ws, ("COMPLIANT", "COMPLIANT", "EXAMINER_TO_CHECK"))
    verdicts = stub.verdicts(open_task(ws, ws.load(CASE), VERIFIER_C), "DISAGREE")
    verdicts["verifier_results"][0].update(verifier_status="EXAMINER_TO_CHECK", discrepancy_code=None, rule_ref=None)
    assert handoff.submit(ws, VERIFIER_C, verdicts)[0] == []
    desk.accept(ws, CASE)
    stub.submit(ws, CASE)
    desk.accept(ws, CASE)
    assert desk.next_step(ws, CASE) == "DONE"
    out = output(ws)
    assert out["verifier_disagreements"] == [] and out["gate_overrides"] == []
    assert out["checks_to_see_first"] == ["C-001", "C-003"]


def test_open_disputes_come_before_other_examiner_to_check_items(ws):
    to_verifier(ws, ("EXAMINER_TO_CHECK", "COMPLIANT"))
    stub.submit(ws, CASE, verdict="NEW_FINDING")
    desk.accept(ws, CASE)
    stub.submit(ws, CASE, settle=False)
    desk.accept(ws, CASE)
    assert desk.next_step(ws, CASE) == "DONE"
    assert output(ws)["checks_to_see_first"] == ["C-003", "C-001"]


def test_next_repeats_itself_and_changes_nothing(ws):
    desk.start(ws, CASE)
    before = ws.state_path(CASE).read_bytes()
    assert [desk.next_step(ws, CASE) for _ in range(3)] == [RISK] * 3
    assert ws.state_path(CASE).read_bytes() == before


@pytest.mark.parametrize("verdict", ["AGREE", "DISAGREE"])
def test_risk_result_never_changes_the_trade_track(tmp_path, verdict):
    """D42: same trade steps, same checks, same trace, whether risk clears, refers or fails three times."""
    seen = {}
    for outcome in ("CLEAR", "REFER", "FAIL"):
        ws = Workspace(tmp_path / outcome)
        words, out = run_case(ws, risk=outcome, verdict=verdict)
        log = [{k: v for k, v in h.items() if k != "elapsed_ms"} for h in ws.load(CASE)["handoff_log"]]
        lines = [{k: v for k, v in t.items() if k != "elapsed_ms"} for t in trace(ws)]
        seen[outcome] = ([w for w in words if w != RISK], log, lines, out["checks"], out["draft_discrepancies"])
        assert out["aml_hold"] is (outcome != "CLEAR")
        assert out["case_status"] == ("READY_FOR_EXAMINER" if outcome == "CLEAR" else "ON_HOLD") and "status_reason" not in out
    assert seen["CLEAR"] == seen["REFER"] == seen["FAIL"]


def test_three_failed_risk_runs_look_like_a_real_hold(tmp_path):
    outs = {}
    for outcome in ("REFER", "FAIL"):
        ws = Workspace(tmp_path / outcome)
        _, outs[outcome] = run_case(ws, risk=outcome)
        assert ws.load(CASE)["risk_status"] == "CLOSED" and ws.load(CASE)["risk_runs"] <= 3
    assert outs["REFER"] == outs["FAIL"]
    assert Store(base=tmp_path / "FAIL").has_alert(CASE) and not Store(base=tmp_path / "REFER").has_alert(CASE)


def test_risk_accept_without_a_record_changes_nothing(ws):
    desk.start(ws, CASE)
    before = ws.state_path(CASE).read_bytes()
    with pytest.raises(DeskError, match="nothing submitted"):
        desk.accept(ws, CASE)
    assert ws.state_path(CASE).read_bytes() == before


# ---------------------------------------------------------------- rejections (D46, D47, D48)

AGENT_FIELDS = ("checklist", "checklist_version", "checks", "draft_discrepancies", "unreadable_items", "verifier_results")


def assert_rejected(ws, before, reason):
    _, after, entry = desk.accept(ws, CASE)
    assert entry["accepted"] is False and entry["rejected_reason"].startswith(reason), entry
    assert entry["fields_written"] == [] and after["step_count"] == before["step_count"] + 1
    changed = {k for k in after if after[k] != before.get(k)}
    assert changed <= {"step_count", "handoff_log", "trade_status", "status_reason", "guardrail_events"}, changed
    assert {k: after.get(k) for k in AGENT_FIELDS} == {k: before.get(k) for k in AGENT_FIELDS}
    assert not list(ws.inbox_dir.glob("*.json")) and trace(ws)[-1]["accepted"] is False


@pytest.mark.parametrize("component,field,value", [
    ("TERMS_INTERPRETER", "checklist_signed_off", True), ("DOCUMENT_EXAMINER", "verifier_results", []),
    ("DOCUMENT_EXAMINER", "aml_hold", False), ("DOCUMENT_EXAMINER", "injection_detected", False),
    ("DISCREPANCY_VERIFIER", "checks", []), ("DISCREPANCY_VERIFIER", "draft_discrepancies", []),
    ("DISCREPANCY_VERIFIER", "case_status", "READY_FOR_EXAMINER")])
def test_a_field_the_agent_does_not_own_is_rejected(ws, component, field, value):
    stub.advance(ws, CASE, component)
    put_inbox(ws, component, lambda e: e["payload"].update({field: value}))
    assert_rejected(ws, ws.load(CASE), f"FIELD_NOT_OWNED: {field}")


@pytest.mark.parametrize("change,reason", [
    (lambda e: e.update(input_hash="0" * 64), "STALE_SUBMISSION"),
    (lambda e: e.update(component="DISCREPANCY_VERIFIER"), "STALE_SUBMISSION"),
    (lambda e: e.update(step=7), "STALE_SUBMISSION"),
    (lambda e: e.pop("input_hash"), "INVALID_ENVELOPE"),
    (lambda e: e["payload"].pop("checks"), "SCHEMA:required"),
    (lambda e: e["payload"]["versions"].update(model="some-other-model"), "VERSIONS_MISMATCH"),
    (lambda e: e["payload"]["checks"][0].update(doc_id="D99"), "UNKNOWN_DOC_ID"),
    (lambda e: e["payload"]["checks"][0].update(term_id="T-999"), "UNKNOWN_TERM_ID"),
    (lambda e: e["payload"]["checks"][0]["evidence"].update(line_end=999), "EVIDENCE_NOT_IN_DOCUMENT"),
    (lambda e: e["payload"]["checks"][0].update(basis="possible sanctions concern"), "blocked term"),
], ids=["input-hash", "other-agent", "other-step", "envelope", "schema", "versions", "doc", "term", "lines", "blocked-term"])
def test_a_bad_submission_is_rejected_and_merges_nothing(ws, change, reason):
    stub.advance(ws, CASE, "DOCUMENT_EXAMINER")
    put_inbox(ws, "DOCUMENT_EXAMINER", change)
    assert_rejected(ws, ws.load(CASE), reason)


def test_a_rejection_never_copies_the_submitted_text_into_the_trace(ws):
    stub.advance(ws, CASE, "DOCUMENT_EXAMINER")
    put_inbox(ws, "DOCUMENT_EXAMINER", lambda e: e["payload"]["checks"][0].update(found="COPIED DOCUMENT TEXT " * 200))
    _, _, entry = desk.accept(ws, CASE)
    assert entry["rejected_reason"] == "SCHEMA:maxLength at $.checks[0].found"
    assert "COPIED" not in (ws.traces_dir / f"{CASE}.jsonl").read_text(encoding="utf-8")


def test_rework_cannot_drop_a_check_or_ignore_a_new_finding(ws):
    stub.advance(ws, CASE, "DISCREPANCY_VERIFIER")
    stub.submit(ws, CASE, verdict="NEW_FINDING")
    desk.accept(ws, CASE)

    def drop(env):
        env["payload"]["checks"] = env["payload"]["checks"][1:2]
        env["payload"]["draft_discrepancies"] = env["payload"]["draft_discrepancies"][:1]
    put_inbox(ws, "DOCUMENT_EXAMINER", drop)
    _, after, entry = desk.accept(ws, CASE)
    assert "CHECK_DROPPED: C-001" in entry["rejected_reason"] and "NEW_FINDING_UNANSWERED" in entry["rejected_reason"]
    assert after["rework_done"] is False and next_trade(after) == "DOCUMENT_EXAMINER"


def test_accept_with_nothing_submitted_changes_nothing_and_failed_is_counted(ws):
    stub.advance(ws, CASE, "TERMS_INTERPRETER")
    before = ws.state_path(CASE).read_bytes()
    with pytest.raises(DeskError, match="nothing submitted"):
        desk.accept(ws, CASE)
    assert ws.state_path(CASE).read_bytes() == before
    _, after, entry = desk.accept(ws, CASE, failed=True)
    assert entry["rejected_reason"] == "NO_SUBMISSION" and entry["output_hash"] is None and after["step_count"] == 2
    stub.submit(ws, CASE)
    with pytest.raises(DeskError, match="did submit"):
        desk.accept(ws, CASE, failed=True)


def test_missing_evidence_is_accepted_but_downgraded(ws):
    stub.advance(ws, CASE, "DOCUMENT_EXAMINER")
    put_inbox(ws, "DOCUMENT_EXAMINER", lambda e: e["payload"]["checks"][1].update(evidence=None))
    assert desk.accept(ws, CASE)[2]["accepted"]
    stub.submit(ws, CASE)
    desk.accept(ws, CASE)
    assert desk.next_step(ws, CASE) == "DONE"
    row = output(ws)["checks"][1]
    assert (row["examiner_status"], row["effective_status"]) == ("DISCREPANT", "EXAMINER_TO_CHECK")
    assert ws.load(CASE)["checks"][1]["status"] == "DISCREPANT"   # D31: the Examiner's own status is never edited


# ---------------------------------------------------------------- limits

def test_step_limit_seven(ws):
    """Every agent fails once and then delivers, so nothing stops the case before the limit does (D60)."""
    desk.start(ws, CASE)
    play_risk(ws, "CLEAR")
    for due in ("TERMS_INTERPRETER", "DOCUMENT_EXAMINER", "DISCREPANCY_VERIFIER"):
        desk.accept(ws, CASE, failed=True)
        stub.submit(ws, CASE, **({"verdict": "DISAGREE"} if due == "DISCREPANCY_VERIFIER" else {}))
        desk.accept(ws, CASE)
        if due == "TERMS_INTERPRETER":
            desk.signoff(ws, CASE, "Senior Examiner A")
    state = ws.load(CASE)
    assert state["step_count"] == 7 and state["trade_status"] == "CLOSED" and desk.next_step(ws, CASE) == "DONE"
    out = output(ws)
    assert (out["case_status"], out["status_reason"]) == ("NEEDS_MANUAL", "HANDOFF_LIMIT")
    assert [e["type"] for e in out["guardrail_events"]] == ["LOOP_LIMIT"]
    with pytest.raises(DeskError, match="closed"):
        desk.accept(ws, CASE)


def test_finishing_on_step_seven_is_not_a_limit_stop(ws):
    stub.advance(ws, CASE, "DOCUMENT_EXAMINER")
    for opts in ({}, {"verdict": "DISAGREE"}):
        desk.accept(ws, CASE, failed=True)
        stub.submit(ws, CASE, **opts)
        desk.accept(ws, CASE)
    stub.submit(ws, CASE)                                    # the rework is step 7
    desk.accept(ws, CASE)
    assert ws.load(CASE)["step_count"] == 7 and desk.next_step(ws, CASE) == "DONE"
    assert output(ws)["case_status"] == "ON_HOLD" and output(ws)["guardrail_events"] == []   # advance() fails the risk track


# ---------------------------------------------------------------- kill switch (D25, D41)

def flip(ws, monkeypatch, how):
    if how == "STOP":
        (ws.base / "STOP").write_text("", encoding="utf-8")
    else:
        monkeypatch.setenv("AGENTS_ENABLED", "false")


@pytest.mark.parametrize("how", ["STOP", "ENV"])
@pytest.mark.parametrize("risk,status", [(None, "NEEDS_MANUAL"), ("CLEAR", "NEEDS_MANUAL"), ("REFER", "ON_HOLD"), ("FAIL", "ON_HOLD")])
@pytest.mark.parametrize("step", ["next", "accept", "sign"])
def test_kill_switch_stops_every_step_and_never_lifts_a_hold(ws, monkeypatch, how, risk, status, step):
    desk.start(ws, CASE)
    if risk:
        play_risk(ws, risk)
    flip(ws, monkeypatch, how)
    if step == "next":
        assert desk.next_step(ws, CASE) == "DONE"
    elif step == "accept":
        assert desk.accept(ws, CASE)[2] is None
    else:
        with pytest.raises(DeskError):
            desk.signoff(ws, CASE, "Senior Examiner A")
    out = output(ws)
    assert out["case_status"] == status and out["aml_hold"] is (status == "ON_HOLD")
    assert out.get("status_reason") == ("KILL_SWITCH" if status == "NEEDS_MANUAL" else None)
    assert out["notice"] == V.kill_switch_notice() and "SCREENING AS NOT COMPLETED" in out["notice"]


def test_kill_switch_counts_a_record_submitted_but_not_yet_accepted(ws, monkeypatch):
    desk.start(ws, CASE)
    risk_submits(ws, refer=True, flags=[FLAG])
    flip(ws, monkeypatch, "STOP")
    assert desk.next_step(ws, CASE) == "DONE" and output(ws)["case_status"] == "ON_HOLD"


def test_kill_switch_at_start_and_no_restart_when_it_is_removed(ws, monkeypatch):
    flip(ws, monkeypatch, "ENV")
    desk.start(ws, CASE)
    assert output(ws)["status_reason"] == "KILL_SWITCH"
    monkeypatch.delenv("AGENTS_ENABLED")
    assert desk.next_step(ws, CASE) == "DONE"
    with pytest.raises(DeskError, match="closed"):
        desk.accept(ws, CASE)


# ---------------------------------------------------------------- sign-off (D5, D47)

def test_signoff_is_stamped_with_the_simulated_date_and_only_when_due(ws):
    stub.advance(ws, CASE, "TERMS_INTERPRETER")
    with pytest.raises(DeskError, match="not waiting"):
        desk.signoff(ws, CASE, "Senior Examiner A")
    stub.submit(ws, CASE)
    desk.accept(ws, CASE)
    with pytest.raises(DeskError):
        open_task(ws, ws.load(CASE), "DOCUMENT_EXAMINER")    # no examination before sign-off
    with pytest.raises(DeskError, match="needs a name"):
        desk.signoff(ws, CASE, "  ")
    state = desk.signoff(ws, CASE, "Senior Examiner A")
    assert state["signed_off_by"] == "Senior Examiner A" and state["signed_off_at"] == f"{state['as_of']}T00:00:00Z"
    assert trace(ws)[-1]["event"] == "CHECKLIST_SIGNED_OFF"


def test_signoff_on_the_real_desk_needs_a_terminal(monkeypatch):
    """A case that does not exist, so nothing real could be signed: it must refuse before it looks at any state."""
    monkeypatch.setattr(sys, "stdin", io.StringIO())         # not a terminal
    with pytest.raises(DeskError, match="interactive terminal"):
        desk.signoff(Workspace(), "CASE-9999", "Nobody")


def test_the_stub_never_runs_on_the_real_desk():
    for call in (lambda: stub.submit(Workspace(), CASE), lambda: stub.advance(Workspace(), CASE, "DOCUMENT_EXAMINER")):
        with pytest.raises(DeskError, match="never runs on the real desk"):
            call()


# ---------------------------------------------------------------- resume from disk

def cli(*args, base):
    env = {k: v for k, v in os.environ.items() if k != "AGENTS_ENABLED"}
    return subprocess.run([sys.executable, "-m", "coordinator", "--base-dir", str(base), *args], capture_output=True,
                          text=True, cwd=REPO, env=env, stdin=subprocess.DEVNULL, timeout=60)


def test_every_step_resumes_in_a_new_process(ws):
    assert cli("start", CASE, base=ws.base).returncode == 0
    words = []
    for _ in range(10):
        word = cli("next", CASE, base=ws.base).stdout.strip()
        words.append(word)
        if word == "DONE":
            break
        if word == WAIT:
            desk.signoff(ws, CASE, "Senior Examiner A")
            continue
        risk_submits(ws) if word == RISK else stub.submit(ws, CASE)
        r = cli("accept", CASE, base=ws.base)
        assert r.returncode == 0 and ("handoff_log entry" in r.stdout) == (word != RISK), r.stderr
    assert words == STRAIGHT and output(ws)["case_status"] == "READY_FOR_EXAMINER"


def test_crash_between_save_and_inbox_clean_up(ws):
    stub.advance(ws, CASE, "DOCUMENT_EXAMINER")
    stub.submit(ws, CASE)
    p = ws.inbox_path(CASE, "DOCUMENT_EXAMINER")
    left_over = p.read_bytes()
    desk.accept(ws, CASE)
    stub.submit(ws, CASE, verdict="DISAGREE")
    desk.accept(ws, CASE)
    p.write_bytes(left_over)                                 # as if the first clean-up never ran
    with pytest.raises(DeskError, match="nothing submitted"):
        desk.accept(ws, CASE)                                # round 1 is not taken as round 2
    assert not p.exists()


# ---------------------------------------------------------------- the information barrier

@pytest.mark.parametrize("risk", ["REFER", "FAIL"])
def test_no_red_flag_term_reaches_the_trade_side(ws, risk):
    run_case(ws, risk=risk, verdict="DISAGREE")
    terms, allow = V.tipping_off()
    store = Store(base=ws.base).root
    files = [p for p in ws.base.rglob("*") if p.is_file() and store not in p.parents]
    assert {p.relative_to(ws.base).as_posix().split("/")[0] for p in files} == {"state", "traces", "review_queue.json"}
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert not V.matched_terms(text, terms, allow), p
        assert "planted test flag" not in text and "RISK_REVIEWER" not in text, p
    assert {t["component"] for t in trace(ws)} == {"INTAKE", "TERMS_INTERPRETER", "COORDINATOR", "DOCUMENT_EXAMINER",
                                                   "DISCREPANCY_VERIFIER"}
    assert (store / "traces" / f"{CASE}.jsonl").exists()     # the risk steps are traced on their own side


def test_hold_is_not_visible_in_state_while_the_case_is_open(ws):
    desk.start(ws, CASE)
    play_risk(ws, "REFER")
    state = ws.load(CASE)
    assert state["aml_hold"] is False and state["case_status"] is None and state["priority_flags"] == []


def test_risk_accept_prints_only_the_run_count_and_status(ws):
    desk.start(ws, CASE)
    risk_submits(ws, refer=True, flags=[FLAG])
    lines = cli("accept", CASE, base=ws.base).stdout.splitlines()
    assert lines[0] == "state diff:" and sorted(lines[1:]) == ['  ~ risk_runs: 0 -> 1', '  ~ risk_status: "OPEN" -> "CLOSED"']


def test_a_risk_session_that_never_submits_still_leaves_a_trace(ws):
    desk.start(ws, CASE)
    s = RiskSession(ws)
    s.handlers()["get_risk_task"](dict(SV, case_id=CASE))
    store = Store(base=ws.base)
    assert store.read_trace(CASE) == []
    s.flush()                                                # what the server does on shutdown
    assert [t["event"] for t in store.read_trace(CASE)] == ["RUN_START", "TOOL_CALL", "TOOL_RESULT"]


# ---------------------------------------------------------------- what each agent is given

def keys(x):
    if isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from keys(v)
    elif isinstance(x, list):
        for v in x:
            yield from keys(v)


def test_verifier_task_is_blind(ws):
    stub.advance(ws, CASE, "DISCREPANCY_VERIFIER")
    task = open_task(ws, ws.load(CASE), "DISCREPANCY_VERIFIER")
    assert not {"basis", "confidence", "draft_discrepancies"} & set(keys(task)) and "Stub check." not in json.dumps(task)
    assert len(task["inputs"]["review"]["checks"]) == 2


def test_interpreter_task_has_no_presentation_data(ws):
    stub.advance(ws, CASE, "TERMS_INTERPRETER")
    task = open_task(ws, ws.load(CASE), "TERMS_INTERPRETER")
    assert set(task["inputs"]) == {"credit", "checklist_version", "rule_index"}
    assert ws.load(CASE)["presentation_id"] not in json.dumps(task)


def test_interpreter_task_never_depends_on_the_expected_checklist(tmp_path):
    """Marker text in the file, or no file at all: the task is byte-for-byte the same."""
    texts = []
    for variant in ("as_is", "marker", "deleted"):
        src = sample_copy(tmp_path / variant, 10)
        if variant == "marker":
            (src / "expected_checklist.json").write_text('{"checklist_version": "CL-MARKER-v9", "terms": ["MARKER"]}',
                                                         encoding="utf-8")
        elif variant == "deleted":
            (src / "expected_checklist.json").unlink()
        ws = Workspace(tmp_path / variant / "desk", src.parent)
        stub.advance(ws, "CASE-0010", "TERMS_INTERPRETER")
        texts.append(json.dumps(open_task(ws, ws.load("CASE-0010"), "TERMS_INTERPRETER")))
    assert texts[0] == texts[1] == texts[2] and "MARKER" not in texts[1]


def test_coordinator_has_no_path_to_expected_outputs():
    for p in (REPO / "coordinator").glob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert "answer_key" not in text and "expected_checklist" not in text, p
    for name in ("answer_key.json", "expected_checklist.json", "../case-02/credit.json"):
        with pytest.raises(DeskError, match="not an input file"):
            Workspace().source(CASE, name)


def test_risk_task_has_the_credit_and_accepted_amendments_only(ws):
    desk.start(ws, "CASE-0010")
    raw = json.loads((REPO / "sample_data" / "case-10" / "credit.json").read_text(encoding="utf-8"))
    task = RiskSession(ws).handlers()["get_risk_task"](dict(SV, case_id="CASE-0010"))
    accepted = [a for a in raw["amendments"] if a["amendment_accepted"]]
    assert len(accepted) < len(raw["amendments"])
    assert task["credit"] == dict(raw, amendments=accepted)
    assert not {"checks", "draft_discrepancies", "terms", "verifier_results"} & set(keys(task))
    assert all(p["lines"][0]["n"] == 1 for d in task["documents"] for p in d["pages"])


@pytest.mark.parametrize("n", range(1, 16))
def test_every_task_fits_in_one_mcp_result(ws, n):
    """Claude Code saves MCP text over 50,000 characters to a file, which these agents could not read."""
    case = f"CASE-{n:04d}"

    def size(task):
        return len(json.dumps(task, ensure_ascii=False))
    desk.start(ws, case)
    sizes = {"risk": size(RiskSession(ws).handlers()["get_risk_task"](dict(SV, case_id=case)))}
    play_risk(ws, "FAIL", case)
    while (due := next_trade(ws.load(case))) is not None:
        if due == WAIT:
            desk.signoff(ws, case, "Senior Examiner A")
            continue
        sizes[due] = max(sizes.get(due, 0), size(open_task(ws, ws.load(case), due)))
        stub.submit(ws, case, **({"verdict": "DISAGREE"} if due == "DISCREPANCY_VERIFIER" else {}))
        desk.accept(ws, case)
    assert max(sizes.values()) < 50_000, sizes
    assert ws.load(case)["rework_done"]


def test_versions_are_stamped_by_code(ws):
    stub.advance(ws, CASE, "TERMS_INTERPRETER")
    args = stub.checklist(open_task(ws, ws.load(CASE), "TERMS_INTERPRETER"))
    args["checklist"]["versions"] = dict(args["checklist"]["versions"], model="i-say-so", prompt="mine")
    assert handoff.submit(ws, "TERMS_INTERPRETER", args) == ([], [])
    _, after, _ = desk.accept(ws, CASE)
    assert after["checklist"]["versions"]["model"] == "stub"
    assert after["checklist"]["versions"]["prompt"].startswith("terms-interpreter@")
