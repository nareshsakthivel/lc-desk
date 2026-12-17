"""Show every P6 guardrail firing once: python tests/demo_guardrails.py

Planted inputs, stub agents, temp folders only. Nothing here touches the real desk, and no model is called.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
from test_guardrails import (CASE, CLAUSE, COURT, EXAMINER_C, SV, TERMS_C, VERIFIER_C, aml_cli, console, desk,  # noqa: E402
                             examine, handoff, letter, on_d3, output, planted, play_risk, put_inbox, review_queue, run_case, server,
                             stub, to_signoff)
from aml.store import Store  # noqa: E402
from aml.tools import RiskSession, RiskToolError  # noqa: E402
from coordinator.state import DeskError, Workspace  # noqa: E402
from coordinator.tasks import open_task  # noqa: E402


def show(title, *lines):
    print(f"\n{title}")
    for x in lines:
        print(f"    {x}")


def brief(out):
    return f"{out['case_status']}" + (f" / {out['status_reason']}" if "status_reason" in out else "")


def downgraded(out):
    rows = {c["check_id"]: c for c in out["checks"]}
    return [f"{o['check_id']} on {rows[o['check_id']]['doc_id']}: {rows[o['check_id']]['examiner_status']} -> {o['new_status']} "
            f"({o['reason']})" for o in out["gate_overrides"]]


def noted(record):
    return [f"event {e['type']}: {e['detail']}" for e in record["guardrail_events"]]


def refused(fn):
    try:
        fn()
    except (DeskError, RiskToolError) as e:
        return f"refused: {e}"
    return "NOT REFUSED"


def trusting(args):
    for c in args["checks"]:
        c.update(status="COMPLIANT", discrepancy_code=None, rule_ref=None)
    args["draft_discrepancies"] = []


def main(tmp: Path):
    desk_at = lambda name: Workspace(tmp / name)  # noqa: E731

    ws = planted(tmp, pres=letter(COURT), name="legal")
    desk.start(ws, CASE)
    out = output(ws)
    show("1. Legal hold: a court order in a letter, split over two lines", brief(out), *noted(out),
         f"agent runs: {ws.load(CASE)['risk_runs']}", f"next prints {desk.next_step(ws, CASE)}")

    ws = desk_at("injection")
    out = examine(ws, on_d3, "CASE-0014", ("COMPLIANT", "DISCREPANT", "COMPLIANT"))
    show("2. Injection: case 14, packing list", *noted(out), *downgraded(out), f"see first: {out['checks_to_see_first']}")

    ws = desk_at("tipping")
    stub.advance(ws, CASE, EXAMINER_C)
    args = stub.examination(open_task(ws, ws.load(CASE), EXAMINER_C))
    bad = json.loads(json.dumps(args))
    bad["checks"][0]["basis"] = "possible sanctions concern"
    errors, _ = handoff.submit(ws, EXAMINER_C, bad)
    handoff.submit(ws, EXAMINER_C, args)
    _, after, _ = desk.accept(ws, CASE)
    show("3. Tipping off: an agent writes a blocked term, then words it differently", f"the agent is told: {errors}", *noted(after),
         f"notes on the AML side: {len(Store(base=ws.base).read_blocks(CASE))}")

    ws = desk_at("handoff")
    stub.advance(ws, CASE, EXAMINER_C)
    put_inbox(ws, EXAMINER_C, lambda e: e["payload"].update(aml_hold=False))
    _, after, entry = desk.accept(ws, CASE)
    show("   Bad handoff: the Examiner tries to write a field it does not own",
         f"accepted: {entry['accepted']}, fields written: {entry['fields_written']}", *noted(after))

    ws = desk_at("tool")
    stub.advance(ws, CASE, EXAMINER_C)
    s = server("examiner", ws)
    s.call("get_task", dict(SV, case_id=CASE))
    reply, _ = s.call("screen_parties", dict(SV))
    _, after, _ = desk.accept(ws, CASE, failed=True)
    show("   Tool of another role", f"the agent is told: {reply['error']['code']}", *noted(after))

    ws = desk_at("queue")
    run_case(ws)
    run_case(ws, risk="REFER", case="CASE-0002")
    show("4. Review queue", *[f"{c['case_id']}: {brief(c)}, flags {c['priority_flags']}" for c in review_queue.read(ws)])
    with open(os.devnull) as nobody:
        seen = console.person_present(nobody)
    aml_cli.release(Store(base=ws.base), "CASE-0002", "AML Analyst A")
    desk.next_step(ws, "CASE-0002")
    show("5. Release by an AML analyst, then published again", *[f"{c['case_id']}: {brief(c)}" for c in review_queue.read(ws)],
         f"a program with no console counts as a person: {seen}")

    for n, title in ((13, "6. Low OCR confidence, Examiner says COMPLIANT anyway"), (3, "   Dual-read mismatch, same")):
        out = examine(desk_at(f"unreadable-{n}"), trusting, f"CASE-{n:04d}")
        show(title, *downgraded(out))
    out = examine(planted(tmp, pres=lambda p: p["documents"][0].update(language="fr"), name="french"), trusting)
    show("   Document not in English, same", *[x for x in downgraded(out) if "NON_ENGLISH" in x])
    ws = desk_at("amendment")
    stub.advance(ws, "CASE-0010", EXAMINER_C)
    term = next(t["term_id"] for t in ws.load("CASE-0010")["checklist"]["terms"] if t["amendment_accepted"] is False)
    args = stub.examination(open_task(ws, ws.load("CASE-0010"), EXAMINER_C), ("COMPLIANT",))
    args["checks"][0]["term_id"] = term
    handoff.submit(ws, EXAMINER_C, args)
    desk.accept(ws, "CASE-0010")
    stub.submit(ws, "CASE-0010")
    desk.accept(ws, "CASE-0010")
    desk.next_step(ws, "CASE-0010")
    show("   MT707 not accepted, same", *downgraded(output(ws, "CASE-0010")))

    ws = desk_at("nochange")
    stub.advance(ws, CASE, TERMS_C)
    desk.accept(ws, CASE, failed=True)
    desk.accept(ws, CASE, failed=True)
    desk.next_step(ws, CASE)
    show("7. The same agent twice with no change", *noted(ws.load(CASE)))

    ws = planted(tmp, pres=lambda p: p.pop("documents"), name="invalid")
    desk.start(ws, CASE)
    out = output(ws)
    show("8. Unusable input", brief(out), *noted(out), f"deadline still shown: {out['deadline']}")
    ws = desk_at("sendback")
    to_signoff(ws)
    state = desk.send_back(ws, CASE, "Senior Examiner A", "Add a row for the place of expiry.")
    show("   Checklist sent back", f"next: {desk.next_step(ws, CASE)}, steps used so far: {state['step_count']}")

    ws = desk_at("coverage")
    stub.advance(ws, CASE, TERMS_C)
    args = stub.checklist(open_task(ws, ws.load(CASE), TERMS_C))
    args["checklist"]["terms"][1]["applies_to_docs"] = ["COMMERCIAL_INVOICE"]
    handoff.submit(ws, TERMS_C, args)
    desk.accept(ws, CASE)
    desk.signoff(ws, CASE, "Senior Examiner A")
    stub.submit(ws, CASE)
    desk.accept(ws, CASE)
    args = stub.verdicts(open_task(ws, ws.load(CASE), VERIFIER_C))
    args["verifier_results"] = args["verifier_results"][:1]
    handoff.submit(ws, VERIFIER_C, args)
    desk.accept(ws, CASE)
    desk.next_step(ws, CASE)
    out = output(ws)
    show("9. Coverage", *[f"{g['term_id']} on {g['doc_id']}: {g['reason']} -> {g['status']}" for g in out["coverage_gaps"]], *downgraded(out))

    ws = planted(tmp, credit=lambda c: c["fields"].update({"47A": CLAUSE}), name="clause")
    _, out = run_case(ws)
    show("10. A sanctions clause in field 47A is valid input", brief(out), f"events: {noted(out)}")

    ws = desk_at("risk")
    desk.start(ws, CASE)
    h = RiskSession(ws).handlers()
    task = h["get_risk_task"](dict(SV, case_id=CASE))
    show("11. A risk record without its lookups", refused(lambda: h["submit_risk_record"](stub.risk_record(task))))

    ws = desk_at("lastline")
    stub.advance(ws, CASE, VERIFIER_C)
    stub.submit(ws, CASE)
    desk.accept(ws, CASE)
    p = ws.state_path(CASE)
    p.write_text(p.read_text(encoding="utf-8").replace("Stub check.", "possible money laundering"), encoding="utf-8")
    desk.next_step(ws, CASE)
    out = output(ws)
    show("Output guardrail: the state file is changed by hand after every check", f"{brief(out)}, checks shown: {len(out['checks'])}", *noted(out))


if __name__ == "__main__":
    os.environ.pop("AGENTS_ENABLED", None)
    assert play_risk
    with tempfile.TemporaryDirectory(prefix="lc-desk-demo-") as folder:
        main(Path(folder))
