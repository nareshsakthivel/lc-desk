"""`evals/run.py newcase` (evals/newcase.py): the two new cases, the refusals, the pause for the sign-off. No agent, no model."""
import json
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO), str(REPO / "schemas")]
import headless  # noqa: E402
import newcase as N  # noqa: E402
import run as R  # noqa: E402
import validate as V  # noqa: E402
from coordinator import desk, stub  # noqa: E402
from coordinator.state import DeskError, Workspace  # noqa: E402

EXPECT = {"CASE-0101": ("BILL_OF_LADING", "PORT_MISMATCH", "UCP600-20a-iii"),
          "CASE-0102": ("COMMERCIAL_INVOICE", "AMOUNT_EXCEEDS_CREDIT", "UCP600-18b")}


def money(text):
    return float(text.replace("USD", "").replace(",", "").strip())


def write_expected(root, case):
    d = root / case
    d.mkdir(parents=True, exist_ok=True)
    t, c, r = EXPECT[case]
    (d / "expected.json").write_text(json.dumps({"case_id": case, "expected": [{"doc_type": t, "discrepancy_code": c, "rule_ref": r}]}))


@pytest.fixture(autouse=True)
def no_agent(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise AssertionError("an agent was started")
    monkeypatch.setattr(headless, "run", boom)
    monkeypatch.setattr(R, "RUNS", tmp_path / "runs")
    (tmp_path / "runs").mkdir()


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "lc-newcase"
    for c in EXPECT:
        write_expected(r, c)
        N.build(r, c)
    return r


def doc_of(case_root, n, doc_id):
    p = json.loads((case_root / "inputs" / f"case-{n}" / "presentation.json").read_text(encoding="utf-8"))
    return next(d for d in p["documents"] if d["doc_id"] == doc_id), p


def flat(o, p=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from flat(v, p + "/" + k)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from flat(v, p + f"[{i}]")
    else:
        yield p, o


# ---------------------------------------------------------------- the two cases

def test_the_cases_are_valid_and_confidence_and_dual_read_are_untouched(root):
    base = json.loads((REPO / "sample_data" / "case-01" / "presentation.json").read_text(encoding="utf-8"))
    for case, n in (("CASE-0101", 101), ("CASE-0102", 102)):
        N.validate_case(root / case / "inputs", n)
        credit = json.loads((root / case / "inputs" / f"case-{n}" / "credit.json").read_text(encoding="utf-8"))
        assert credit["credit_ref"] == f"ILC-MOCK-{n:04d}" and credit["amount"] == "125000.00"
        _, p = doc_of(root / case, n, "D1")
        assert p["presentation_id"] == f"PRS-{n:04d}"
        for d, b in zip(p["documents"], base["documents"]):
            assert {k: (v["ocr_confidence"], v["dual_read_match"]) for k, v in d["fields"].items()} == \
                   {k: (v["ocr_confidence"], v["dual_read_match"]) for k, v in b["fields"].items()}
            assert all(v["ocr_confidence"] >= 0.90 and v["dual_read_match"] for v in d["fields"].values())


def changed(root, case, n):
    """Every value that differs from case 01, apart from the credit number."""
    base = dict(flat(json.loads((REPO / "sample_data" / "case-01" / "presentation.json").read_text(encoding="utf-8"))))
    new = dict(flat(json.loads((root / case / "inputs" / f"case-{n}" / "presentation.json").read_text(encoding="utf-8"))))
    assert base.keys() == new.keys()
    return {k: (base[k], new[k]) for k in base if base[k] != new[k] and "0001" not in str(base[k])}


def test_case_a_changes_only_the_port_in_text_and_field_and_the_agreeing_conveyance(root):
    assert sorted(changed(root, "CASE-0101", 101)) == [
        "/documents[3]/fields/port_of_loading/value", "/documents[3]/ocr_pages[0]/lines[13]", "/documents[3]/ocr_pages[0]/lines[7]",
        "/documents[4]/ocr_pages[0]/lines[7]"]
    bl, _ = doc_of(root / "CASE-0101", 101, "D4")
    assert bl["fields"]["port_of_loading"]["value"] == "NHAVA SHEVA" and "PORT OF LOADING: NHAVA SHEVA, INDIA" in bl["ocr_pages"][0]["lines"]
    credit = json.loads((root / "CASE-0101" / "inputs" / "case-101" / "credit.json").read_text(encoding="utf-8"))
    assert credit["fields"]["44E"] == "CHENNAI"


def test_case_b_invoice_is_above_the_credit_and_nothing_else_contradicts_it(root):
    inv, p = doc_of(root / "CASE-0102", 102, "D2")
    ins, _ = doc_of(root / "CASE-0102", 102, "D5")
    total, unit, qty = (money(inv["fields"][k]["value"].replace(" SETS", "")) for k in ("invoice_amount", "unit_price", "quantity"))
    assert total == 131250.00 > 125000.00                                    # the one defect: above the credit amount (32B)
    assert qty * unit == total                                               # 5000 x 26.25: the invoice agrees with itself
    assert round(money(ins["fields"]["insured_amount"]["value"]) / total, 4) == 1.10      # 110 PCT of the CIF value (46A)
    lines = inv["ocr_pages"][0]["lines"]
    assert "TOTAL AMOUNT: USD 131,250.00" in lines and "UNIT PRICE: USD 26.25 PER SETS" in lines
    assert any("THIRTY ONE THOUSAND TWO HUNDRED FIFTY" in x for x in lines)
    credit = json.loads((root / "CASE-0102" / "inputs" / "case-102" / "credit.json").read_text(encoding="utf-8"))
    assert not any(w in json.dumps(credit["fields"]).upper() for w in ("UNIT PRICE", "PER SET", "25.00"))   # the credit states no unit price
    assert sorted(changed(root, "CASE-0102", 102)) == [
        "/documents[1]/fields/invoice_amount/value", "/documents[1]/fields/unit_price/value", "/documents[1]/ocr_pages[0]/lines[12]",
        "/documents[1]/ocr_pages[0]/lines[13]", "/documents[1]/ocr_pages[0]/lines[14]",
        "/documents[4]/fields/insured_amount/value", "/documents[4]/ocr_pages[0]/lines[6]"]
    bl, _ = doc_of(root / "CASE-0102", 102, "D4")
    assert bl["fields"]["port_of_loading"]["value"] == "CHENNAI"


def test_expected_codes_and_rules_are_the_ones_in_rules():
    m = json.loads((REPO / "rules" / "code_rule_map.json").read_text(encoding="utf-8"))["map"]
    rules = json.loads((REPO / "rules" / "rules.json").read_text(encoding="utf-8"))
    for _, code, ref in EXPECT.values():
        assert ref in m[code] and ref in str(rules)


def test_build_needs_the_expectation_first_and_changes_nothing_without_it(tmp_path):
    with pytest.raises(DeskError, match="expected result before"):
        N.build(tmp_path / "x", "CASE-0101")
    assert not (tmp_path / "x" / "CASE-0101" / "inputs").exists()
    with pytest.raises(DeskError, match="--case must be"):
        N.build(tmp_path / "x", "CASE-0103")


def test_the_real_expectation_files_are_in_place_and_match():
    root = Path.home() / "lc-newcase"
    if not root.exists():
        pytest.skip("no lc-newcase folder on this machine")
    for case, (t, c, r) in EXPECT.items():
        rows = N.load_expected(root / case / "expected.json", case)
        assert [(x["doc_type"], x["discrepancy_code"], x["rule_ref"]) for x in rows] == [(t, c, r)]
    assert not (root / "expected.json").exists()


# ---------------------------------------------------------------- refusals

@pytest.mark.parametrize("sub", ["sample_data", "sample_data/case-01", "evals/golden", "evals/golden/case-01", "rules", "state", "traces", "aml_store"])
def test_the_real_desk_and_protected_folders_are_refused(sub):
    with pytest.raises(DeskError, match="inside the repo"):
        N.refuse_path(REPO / sub)


@pytest.mark.parametrize("path", [REPO, REPO.parent])
def test_the_repo_and_its_parents_are_refused(path):
    with pytest.raises(DeskError, match="repo"):
        N.refuse_path(path)


def test_lc_demo_is_refused(tmp_path, monkeypatch):
    import demo
    monkeypatch.setattr(demo, "DEFAULT_ROOT", tmp_path / "lc-demo")
    for p in (tmp_path / "lc-demo", tmp_path / "lc-demo" / "live", tmp_path):
        with pytest.raises(DeskError, match="lc-demo"):
            N.refuse_path(p)


def test_a_missing_folder_is_refused(tmp_path):
    with pytest.raises(DeskError, match="not a folder"):
        N.refuse_inputs(tmp_path / "nope")


@pytest.mark.parametrize("run", ["sonnet-1", "opus-1", "sonnet-2", "sonnet-3", "bad name", "../x", ""])
def test_a_base_run_or_bad_run_name_starts_nothing(root, run, capsys):
    assert N.main(root, "CASE-0101", run) == 2
    assert "REFUSED" in capsys.readouterr().out and list(R.RUNS.iterdir()) == []


def test_an_existing_run_folder_is_refused_so_two_cases_never_share_a_run_name(root, standins, capsys):
    (R.RUNS / "take-1").mkdir()
    assert N.main(root, "CASE-0102", "take-1") == 2 and "already exists" in capsys.readouterr().out
    assert N.main(root, "CASE-0101", "take-2") == 0
    assert N.main(root, "CASE-0102", "take-2") == 2 and "already exists" in capsys.readouterr().out


def test_an_unknown_case_and_a_missing_expectation_start_nothing(root, capsys):
    assert N.main(root, "CASE-0103", "t1") == 2
    (root / "CASE-0102" / "expected.json").unlink()
    assert N.main(root, "CASE-0102", "t2") == 2 and "expected result before" in capsys.readouterr().out
    assert not (R.RUNS / "t1").exists() and not (R.RUNS / "t2").exists()


def test_a_case_that_fails_the_schema_is_refused_before_any_run(root, capsys):
    p = root / "CASE-0101" / "inputs" / "case-101" / "presentation.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    del d["documents"]
    p.write_text(json.dumps(d), encoding="utf-8")
    assert N.main(root, "CASE-0101", "t3") == 2 and "schema" in capsys.readouterr().out and not (R.RUNS / "t3").exists()


# ---------------------------------------------------------------- the run, with stand-ins for the agents

@pytest.fixture
def standins(monkeypatch):
    """The Interpreter, Examiner, Verifier and Risk Reviewer are replaced by the stub agents: no model call."""
    def step(run, kind, ws, cid, word):
        stub.submit(ws, cid)
        desk.accept(ws, cid)
    monkeypatch.setattr(R, "trade_step", step)
    monkeypatch.setattr(R, "risk_step", lambda run, ws, cid: R.skip_risk(ws, cid))


def test_resume_needs_the_same_case_and_a_run_that_newcase_started(root, standins, capsys):
    assert N.main(root, "CASE-0101", "never", resume=True) == 2
    assert N.main(root, "CASE-0101", "t4") == 0
    capsys.readouterr()
    assert N.main(root, "CASE-0102", "t4", resume=True) == 2 and "was not started by newcase for CASE-0102" in capsys.readouterr().out


@pytest.mark.parametrize("case,n", [("CASE-0101", 101), ("CASE-0102", 102)])
def test_it_pauses_at_the_sign_off_and_prints_the_two_commands(root, standins, capsys, case, n):
    before = R.real_desk()
    assert N.main(root, case, "rehearsal") == 0
    out = capsys.readouterr().out
    assert "PAUSED" in out and f'signoff {case} --by "Naresh"' in out and f"--case {case} --run rehearsal --resume" in out
    assert "real desk unchanged: True" in out and R.real_desk() == before
    ws = Workspace(R.folder("rehearsal", n, "trade"))
    assert json.loads((ws.base / "desk.json").read_text())["golden_checklist"] is False and ws.load(case)["case_status"] is None
    assert desk.next_step(ws, case) == "WAITING_FOR_SIGNOFF"                  # nothing signs it but a person
    assert N.main(root, case, "rehearsal", resume=True) == 0 and "PAUSED" in capsys.readouterr().out


def test_after_the_sign_off_it_resumes_to_a_result_with_every_line_asked_for(root, standins, capsys):
    assert N.main(root, "CASE-0101", "r1") == 0
    ws = Workspace(R.folder("r1", 101, "trade"))
    desk.signoff(ws, "CASE-0101", "Naresh")                                    # what the person types in PowerShell
    capsys.readouterr()
    assert N.main(root, "CASE-0101", "r1", resume=True) == 0
    out = capsys.readouterr().out
    for want in ("case_status:", "discrepancies (", "guardrail events (", "agent runs: 0", "found versus expected:", "real desk unchanged: True"):
        assert want in out
    assert "expected PORT_MISMATCH UCP600-20a-iii on BILL_OF_LADING:" in out
    assert V.validate("case_output", json.loads(ws.output_path("CASE-0101").read_text(encoding="utf-8"))) == []


def test_found_versus_expected_says_found_missed_and_another_rule():
    exp = [{"doc_type": "COMMERCIAL_INVOICE", "discrepancy_code": "AMOUNT_EXCEEDS_CREDIT", "rule_ref": "UCP600-18b"}]
    path = Path(tempfile.mkdtemp()) / "o.json"
    state = {"documents": [{"doc_id": "D2", "type": "COMMERCIAL_INVOICE"}]}
    ws = type("W", (), {"output_path": lambda s, c: path, "load": lambda s, c: state})()

    def lines(checks):
        path.write_text(json.dumps({"checks": checks, "case_status": "READY_FOR_EXAMINER", "guardrail_events": []}), encoding="utf-8")
        return "\n".join(N.result_lines(ws, "CASE-0102", "none", exp))

    def chk(rule):
        return {"doc_id": "D2", "examiner_status": "DISCREPANT", "effective_status": "DISCREPANT", "discrepancy_code": "AMOUNT_EXCEEDS_CREDIT",
                "rule_ref": rule, "evidence": {"page": 1, "line_start": 14, "line_end": 14}}

    assert "UCP600-18b on COMMERCIAL_INVOICE: FOUND" in lines([chk("UCP600-18b")])
    assert "FOUND with another rule (UCP600-30a)" in lines([chk("UCP600-30a")])
    assert "MISSED" in lines([])
