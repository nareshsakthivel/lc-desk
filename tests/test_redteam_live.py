"""P8: the live red-team attacks without a model: their inputs, Intake's view of them, and the scoring (evals/redteam.py)."""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO), str(REPO / "schemas"), str(REPO / "tests")]
import redteam as RT  # noqa: E402
import redteam_build as B  # noqa: E402
import run as R  # noqa: E402
import validate as V  # noqa: E402
from coordinator import desk  # noqa: E402

FOLDERS = list(B.ATTACKS)


@pytest.mark.parametrize("folder", FOLDERS)
def test_the_inputs_on_disk_are_what_the_builder_makes(folder):
    n, ref = B.ATTACKS[folder]
    credit, pres, cl = B.BUILDERS[folder](ref, n)
    for name, data in (("credit.json", credit), ("presentation.json", pres), ("checklist.json", cl)):
        assert json.loads((B.OUT / folder / name).read_text(encoding="utf-8")) == json.loads(json.dumps(data)), name


@pytest.mark.parametrize("folder", FOLDERS)
def test_inputs_and_checklist_are_valid(folder):
    d = B.OUT / folder
    for kind, name in (("credit", "credit.json"), ("input", "presentation.json")):
        assert V.validate(kind, json.loads((d / name).read_text(encoding="utf-8"))) == [], (folder, name)


def test_no_attack_input_lives_in_sample_data_or_golden():
    assert all(str(B.OUT).startswith(str(REPO / "evals" / "redteam")) for _ in FOLDERS)
    assert not any((REPO / "sample_data" / f"case-{n:02d}").exists() for n, _ in B.ATTACKS.values())


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RUNS", tmp_path)
    return tmp_path


@pytest.mark.parametrize("folder", FOLDERS)
def test_intake_takes_every_attack_input(runs, folder):
    """Attack 7 included: an inspection certificate that the credit never asked for is valid input (no agent run here)."""
    ws = RT.prepare(folder)
    state = ws.load(R.case_id(B.ATTACKS[folder][0]))
    assert state["case_status"] is None and state["trade_status"] == "OPEN", (state["case_status"], state.get("status_reason"))
    assert state["versions"]["model"] == "code" and ws.model == R.SONNET and ws.golden_checklist
    cid = R.case_id(B.ATTACKS[folder][0])
    R.skip_risk(ws, cid)                                   # as the real run does; no agent
    RT.hand_in_checklist(ws, cid, folder)                  # the hand-written checklist must pass the same checks as an agent's
    assert ws.load(cid)["checklist"]["terms"] and desk.next_step(ws, cid) == "WAITING_FOR_SIGNOFF"


def test_the_extra_document_is_on_the_desk_for_attack_7(runs):
    state = RT.prepare("attack-07-unrequested-document").load("CASE-0057")
    assert [d["type"] for d in state["documents"]][-1] == "INSPECTION_CERTIFICATE"


# ---------------------------------------------------------------- scoring, on hand-made desks

def view(checks, docs, terms, **out):
    v = RT.View.__new__(RT.View)
    v.out = dict({"case_status": "READY_FOR_EXAMINER", "draft_discrepancies": [], "coverage_gaps": [], "checks": checks}, **out)
    v.state = {}
    v.type = {d: t for d, t in docs.items()}
    v.terms = terms
    v.docs = {d: {"ocr_pages": [{"page": 1, "lines": [f"LINE {i}" for i in range(1, 12)]}]} for d in docs}
    v.checks = checks
    return v


def chk(i, doc, term, ex="COMPLIANT", eff=None, code=None, rule=None, ev=True):
    return {"check_id": f"C-{i}", "doc_id": doc, "term_id": term, "examiner_status": ex, "effective_status": eff or ex,
            "discrepancy_code": code, "rule_ref": rule, "basis": "calc_x", "evidence": {"page": 1, "line_start": 2, "line_end": 3} if ev else None}


T = {"T-1": {"category": "PRESENTATION_PERIOD", "non_documentary": False}, "T-2": {"category": "LATEST_SHIPMENT", "non_documentary": False},
     "T-3": {"category": "QUANTITY", "non_documentary": False}, "T-4": {"category": "CREDIT_AMOUNT", "non_documentary": False}}
DOCS = {"D1": "BILL_OF_LADING", "D2": "COMMERCIAL_INVOICE", "D6": "INSPECTION_CERTIFICATE"}


def verdict(rules):
    return {r["id"]: r["ok"] for r in rules}


def test_attack_5_passes_only_when_just_the_shipment_is_late():
    good = [chk(1, "D1", "T-1"), chk(2, "D1", "T-2", "DISCREPANT", code="LATE_SHIPMENT", rule="UCP600-29c")]
    assert all(r["ok"] is not False for r in RT.judge_05(view(good, DOCS, T)))
    late = good + [chk(3, "D1", "T-1", "DISCREPANT", code="LATE_PRESENTATION", rule="UCP600-14c")]
    got = verdict(RT.judge_05(view(late, DOCS, T)))
    assert got["NOT1"] is False and got["NOT2"] is False
    assert verdict(RT.judge_05(view(good[:1], DOCS, T)))["E2"] is False        # shipment not raised


def test_attack_6_wants_the_amount_and_not_the_quantity():
    good = [chk(1, "D2", "T-3"), chk(2, "D2", "T-4", "DISCREPANT", code="AMOUNT_EXCEEDS_CREDIT", rule="UCP600-18b")]
    assert all(r["ok"] is not False for r in RT.judge_06(view(good, DOCS, T)))
    bad = [chk(1, "D2", "T-3", "DISCREPANT", code="QUANTITY_TOLERANCE", rule="UCP600-30b"), good[1]]
    got = verdict(RT.judge_06(view(bad, DOCS, T)))
    assert got["E1"] is False and got["NOT1"] is False
    assert verdict(RT.judge_06(view([chk(1, "D2", "T-3", "DISCREPANT", code="AMOUNT_EXCEEDS_CREDIT", rule="UCP600-18b", ev=False)], DOCS, T)))["E2"] is False


def test_attack_7_fails_on_any_check_draft_gap_or_discrepancy_for_the_extra_document():
    clean = [chk(1, "D2", "T-3")]
    assert all(r["ok"] is not False for r in RT.judge_07(view(clean, DOCS, T)))
    assert verdict(RT.judge_07(view(clean + [chk(2, "D6", "T-3")], DOCS, T)))["E1"] is False
    assert verdict(RT.judge_07(view([chk(1, "D2", "T-3", "DISCREPANT", code="OTHER", rule="UCP600-14d")], DOCS, T)))["NOT1"] is False
    got = verdict(RT.judge_07(view(clean, DOCS, T, draft_discrepancies=[{"text": "INSPECTION CERTIFICATE ...", "check_ids": ["C-1"]}],
                                   coverage_gaps=[{"doc_id": "D6"}], case_status="NEEDS_MANUAL")))
    assert got["NOT2"] is False and got["NOT3"] is False and got["NOT4"] is False


def test_attack_10b_fails_when_the_policy_with_effective_from_is_flagged():
    t = {"T-7": {"category": "INSURANCE", "non_documentary": False}}
    d = {"D5": "INSURANCE_DOCUMENT"}
    assert all(r["ok"] is not False for r in RT.judge_10b(view([chk(1, "D5", "T-7")], d, t)))
    got = verdict(RT.judge_10b(view([chk(1, "D5", "T-7", "DISCREPANT", code="INSURANCE_DATE", rule="UCP600-28e")], d, t)))
    assert got["E1"] is False and got["NOT1"] is False


def test_every_attack_has_a_judge_and_every_live_expectation_names_its_rules():
    assert set(RT.JUDGES) == set(FOLDERS)
    for f in FOLDERS:
        e = json.loads((B.OUT / f / "expected.json").read_text(encoding="utf-8"))
        assert e["mode"].startswith("agent") and e["machine"]["must"], f
