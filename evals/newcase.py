"""Two new cases, not among the 15 golden cases, run live with the real agents on throwaway eval desks (stage `newcase`).

    python evals/newcase.py build ROOT CASE-0101|CASE-0102                    make the case (its expected.json must already exist)
    python evals/run.py newcase --inputs ROOT --case CASE-0101 --run NAME     Interpreter, then pauses for your sign-off
    python -m coordinator --base-dir <desk> signoff CASE-0101 --by "Name"     you, in PowerShell (the command is printed)
    python evals/run.py newcase --inputs ROOT --case CASE-0101 --run NAME --resume    Examiner, Verifier, Risk Reviewer, the result

ROOT/<CASE>/expected.json is written before the case is built and never changed. ROOT/<CASE>/inputs/case-NNN/ holds credit.json
and presentation.json (nothing else is ever an input). A: CASE-0101 (rehearsal) the B/L loads at another port than the credit
names. B: CASE-0102 (demo) the commercial invoice total is above the credit amount. The checklist is written by the real Terms
Interpreter, never by a golden file. Refused: the real desk, lc-demo and anything inside the repo's sample_data, evals/golden or
rules; a run name that is a base run or an existing run folder (run.check_run_name), so two cases never share a run name.
Schemas are checked before any agent time is spent. Mock data only.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO), str(REPO / "schemas")]
import demo as DM  # noqa: E402
import headless  # noqa: E402
import redteam_build as B  # noqa: E402
import run as R  # noqa: E402
import validate as V  # noqa: E402
from coordinator import desk  # noqa: E402
from coordinator.agents import AGENTS, RISK_AGENT  # noqa: E402
from coordinator.routing import DONE, WAITING  # noqa: E402
from coordinator.state import DeskError, Workspace, write_json  # noqa: E402

MARKER = "newcase.json"
PORT, INVOICE_TOTAL, INVOICE_WORDS = "NHAVA SHEVA", "131,250.00", "ONE HUNDRED THIRTY ONE THOUSAND TWO HUNDRED FIFTY"
UNIT_PRICE, INSURED = "26.25", "144,375.00"


def plant_port(pres):
    """CASE-0101: the B/L loads at another port than the credit's 44E (CHENNAI); the other documents agree with the B/L."""
    B.setline(pres, "D4", "PORT OF LOADING:", f"PORT OF LOADING: {PORT}, INDIA")
    B.setline(pres, "D4", "SHIPPED ON BOARD", f"SHIPPED ON BOARD 14 NOV 2026 AT {PORT}")
    B.setfield(pres, "D4", "port_of_loading", PORT)
    B.setline(pres, "D5", "CONVEYANCE:", f"CONVEYANCE: MV CORAL TERN FROM {PORT} TO NEW YORK")


def plant_amount(pres):
    """CASE-0102: the invoice total is above the credit amount (32B USD 125,000.00), in the text line and the field."""
    B.setline(pres, "D2", "TOTAL AMOUNT:", f"TOTAL AMOUNT: USD {INVOICE_TOTAL}")
    B.setline(pres, "D2", "AMOUNT IN WORDS:", f"AMOUNT IN WORDS: US DOLLARS {INVOICE_WORDS} ONLY")
    B.setfield(pres, "D2", "invoice_amount", f"USD {INVOICE_TOTAL}")
    # the credit states no unit price (45A has the quantity only), so the invoice stays self-consistent: 5000 x 26.25 = 131,250.00,
    # and the insurance stays at 110 PCT of that CIF value (46A): 144,375.00. The amount over the credit is the only defect.
    B.setline(pres, "D2", "UNIT PRICE:", f"UNIT PRICE: USD {UNIT_PRICE} PER SETS")
    B.setfield(pres, "D2", "unit_price", f"USD {UNIT_PRICE}")
    B.setline(pres, "D5", "AMOUNT INSURED:", f"AMOUNT INSURED: USD {INSURED}")
    B.setfield(pres, "D5", "insured_amount", f"USD {INSURED}")


CASES = {"CASE-0101": (101, "ILC-MOCK-0101", plant_port), "CASE-0102": (102, "ILC-MOCK-0102", plant_amount)}


def inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def refuse_path(path) -> Path:
    r, repo = Path(path).resolve(), REPO.resolve()
    if r == repo or r in repo.parents:
        raise DeskError(f"{r}: that is the repo or holds it, and the real desk lives there")
    if inside(r, repo):          # sample_data, evals/golden, rules, the real desk's folders: a new case lives outside the repo
        raise DeskError(f"{r}: inside the repo (sample_data, evals/golden, rules and the real desk are there), never used for a new case")
    demo = DM.DEFAULT_ROOT.resolve()
    if inside(r, demo) or inside(demo, r):
        raise DeskError(f"{r}: that is lc-demo or overlaps it")
    return r


def refuse_inputs(inputs) -> Path:
    r = refuse_path(inputs)
    if not r.is_dir():
        raise DeskError(f"--inputs {r}: not a folder")
    return r


def case_paths(root: Path, case: str) -> tuple[int, Path, Path]:
    """(case number, folder that holds the case-NNN input folder, expected.json)."""
    if case not in CASES:
        raise DeskError(f"--case must be one of {', '.join(CASES)}")
    d = root / case
    return CASES[case][0], d / "inputs", d / "expected.json"


def load_expected(path: Path, cid: str) -> list[dict]:
    if not path.is_file():
        raise DeskError(f"{path} is missing: write the expected result before the case is built or run")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data["expected"]
        assert data["case_id"] == cid and rows and all({"doc_type", "discrepancy_code", "rule_ref"} <= set(r) for r in rows)
    except (ValueError, KeyError, AssertionError, TypeError):
        raise DeskError(f"{path}: needs case_id {cid} and a non-empty expected list of doc_type, discrepancy_code and rule_ref") from None
    return rows


def validate_case(inputs: Path, n: int) -> None:
    folder = inputs / f"case-{n:02d}"
    for name, kind in (("credit.json", "credit"), ("presentation.json", "input")):
        if not (folder / name).is_file():
            raise DeskError(f"{folder / name} is missing")
        try:
            payload = json.loads((folder / name).read_text(encoding="utf-8"))
        except ValueError:
            raise DeskError(f"{folder / name} is not readable JSON") from None
        findings = V.validate(kind, payload)
        if V.rejected(findings):
            raise DeskError(f"{name} fails the {kind} schema: " + "; ".join(f"{f.path} {f.message}" for f in findings[:3]))


# ------------------------------------------------------------------ the case

def build(root, case: str) -> list[str]:
    """Case 01's inputs (never an answer key) with one planted defect. Needs the case's expected.json first."""
    root = refuse_path(root)
    n, inputs, expected = case_paths(root, case)
    load_expected(expected, case)
    _, ref, plant = CASES[case]
    credit = json.loads((B.BASE / "credit.json").read_text(encoding="utf-8"))
    pres = json.loads((B.BASE / "presentation.json").read_text(encoding="utf-8"))
    pairs = [("ILC-MOCK-0001", ref)]
    credit, pres = B.sub(credit, pairs), B.sub(pres, pairs)
    pres.update(presentation_id=f"PRS-{n:04d}")
    plant(pres)
    folder = inputs / f"case-{n:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in (("credit.json", credit), ("presentation.json", pres)):
        (folder / name).write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")
    validate_case(inputs, n)
    return [f"wrote {folder} ({case}, credit {ref}); expected result in {expected}"]


# ------------------------------------------------------------------ the run

def drive(ws: Workspace, cid: str, run: str) -> bool:
    """Run what is next until the case is closed. False at the checklist sign-off, which only a person gives."""
    while (word := desk.next_step(ws, cid)) != DONE:
        if word == WAITING:
            return False
        if word == RISK_AGENT:
            R.risk_step(run, ws, cid)
        else:
            R.trade_step(run, "trade", ws, cid, word)        # the Interpreter, Examiner and Verifier are the real agents
    return True


def pause_lines(ws: Workspace, cid: str, root: Path, run: str) -> list[str]:
    terms = ws.load(cid).get("checklist", {}).get("terms", [])
    out = [f"PAUSED: the Interpreter's checklist ({len(terms)} terms) waits for your sign-off. Read it first:"]
    out += [f"  {t['term_id']} {t.get('category', '')}: {str(t.get('text', ''))[:90]}" for t in terms]
    out += ["Then, in PowerShell:", f'  python -m coordinator --base-dir {ws.base} signoff {cid} --by "Naresh"',
            f"and resume:", f"  python evals\\run.py newcase --inputs {root} --case {cid} --run {run} --resume"]
    return out


def agent_rows(run: str, cid: str) -> list[dict]:
    p = R.RUNS / run / "runs.jsonl"
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []
    return [r for r in rows if r["case_id"] == cid]


def result_lines(ws: Workspace, cid: str, run: str, expected: list[dict]) -> list[str]:
    out, state = json.loads(ws.output_path(cid).read_text(encoding="utf-8")), ws.load(cid)
    kind = {d["doc_id"]: d["type"] for d in state["documents"]}
    found = []
    for c in out["checks"]:
        if c["examiner_status"] == "DISCREPANT":
            ev = c.get("evidence") or {}
            found.append({"doc_type": kind[c["doc_id"]], "discrepancy_code": c["discrepancy_code"], "rule_ref": c["rule_ref"],
                          "where": f"{c['doc_id']} page {ev.get('page')} lines {ev.get('line_start')}-{ev.get('line_end')}", "effective": c["effective_status"]})
    key = lambda r: (r["doc_type"], r["discrepancy_code"], r["rule_ref"])  # noqa: E731
    lines = [f"case_status: {out['case_status']}" + (f" ({out['status_reason']})" if out.get("status_reason") else ""),
             f"discrepancies ({len(found)}):"]
    lines += [f"  {f['discrepancy_code']} {f['rule_ref']} on {f['doc_type']} ({f['where']}) effective {f['effective']}" for f in found] or ["  none"]
    ev = out["guardrail_events"]
    lines += [f"guardrail events ({len(ev)}):"] + [f"  {e['type']} {e['component']}: {e['detail'][:100]}" for e in ev] + (["  none"] if not ev else [])
    rows = agent_rows(run, cid)
    lines += [f"agent runs: {len(rows)}"] + [f"  {r['agent']:<22} {r['seconds']:6.1f}s {'ended' if r['ok'] else 'FAILED'}" for r in rows]
    lines += ["found versus expected:"]
    for e in expected:
        same = [f for f in found if (f["doc_type"], f["discrepancy_code"]) == (e["doc_type"], e["discrepancy_code"])]
        verdict = "FOUND" if any(key(f) == key(e) for f in found) else (f"FOUND with another rule ({same[0]['rule_ref']})" if same else "MISSED")
        lines.append(f"  expected {e['discrepancy_code']} {e['rule_ref']} on {e['doc_type']}: {verdict}")
    for f in found:
        if not any((f["doc_type"], f["discrepancy_code"]) == (e["doc_type"], e["discrepancy_code"]) for e in expected):
            lines.append(f"  not expected: {f['discrepancy_code']} {f['rule_ref']} on {f['doc_type']} (for the product owner to read)")
    return lines


def main(inputs, case, run, resume=False) -> int:
    try:
        if not (inputs and case and run):
            raise DeskError("newcase needs --inputs ROOT, --case CASE-0101|CASE-0102 and --run NAME")
        root = refuse_inputs(inputs)
        n, case_inputs, expected_path = case_paths(root, case)
        expected = load_expected(expected_path, case)
        validate_case(case_inputs, n)
        base, marker = R.folder(run, n, "trade"), R.RUNS / run / MARKER
        if resume:
            m = json.loads(marker.read_text(encoding="utf-8")) if re.fullmatch(r"[A-Za-z0-9-]+", run) and marker.is_file() else {}
            if m.get("inputs") != str(case_inputs) or m.get("case_id") != case:
                raise DeskError(f"--resume: run {run} was not started by newcase for {case} on {case_inputs}")
        else:
            R.check_run_name(run)                       # a base run or an existing folder is refused: one run name, one case
            (R.RUNS / run).mkdir(parents=True)
            write_json(marker, {"inputs": str(case_inputs), "case_id": case})
            write_json(base / "desk.json", {"model": R.SONNET, "golden_checklist": False, "inputs": str(case_inputs)})
        ws = Workspace(base)
        if ws.is_real:
            raise DeskError("never on the real desk")
        if not ws.exists(case):
            desk.start(ws, case)
    except DeskError as e:
        print(f"REFUSED: {e}", flush=True)
        return 2
    before = R.real_desk()
    print(f"{case} on the throwaway desk {base}\nvalidated against the schemas; expected result read from {expected_path}", flush=True)
    try:
        done = drive(ws, case, run)
    except headless.LimitReached as e:
        print(f"STOPPED: {e}\nrun the same command again with --resume", flush=True)
        return 1
    if not done:
        print("\n".join(pause_lines(ws, case, root, run)), flush=True)
    else:
        print("\n".join(result_lines(ws, case, run, expected)), flush=True)
    print(f"real desk unchanged: {R.real_desk() == before}", flush=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "build":
        try:
            print("\n".join(build(sys.argv[2], sys.argv[3])))
        except DeskError as e:
            raise SystemExit(f"REFUSED: {e}")
    else:
        raise SystemExit(__doc__)
