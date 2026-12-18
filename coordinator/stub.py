"""Stand-in agents for plumbing tests and the server's --check only (D4). Fixed outputs, no judgement, stamped "stub".

Never run against the real desk, and never used for eval results.
"""
from __future__ import annotations

from coordinator import desk, handoff
from coordinator.routing import WAITING, next_risk, next_trade
from coordinator.state import DeskError, Workspace
from coordinator.tasks import open_task

SV = {"schema_version": "1.0"}
CATEGORIES = {"32B": "CREDIT_AMOUNT", "44C": "LATEST_SHIPMENT", "44E": "PORT_OF_LOADING", "45A": "GOODS_DESCRIPTION"}


def checklist(task: dict) -> dict:
    credit = task["inputs"]["credit"]
    rows = [("MT700", None, None, credit["fields"])]
    rows += [("MT707", a["mt707_ref"], a["amendment_accepted"], a["fields"]) for a in credit["amendments"]]
    terms = []
    for source, ref, accepted, fields in rows:
        for tag, text in fields.items():
            terms.append({"term_id": f"T-{len(terms) + 1:02d}", "swift_tag": tag, "category": CATEGORIES.get(tag, "OTHER"),
                          "text": text, "value": None, "key_term": tag in CATEGORIES, "applies_to_docs": [],
                          "source_message": source, "amendment_ref": ref, "amendment_accepted": accepted,
                          "non_documentary": False, "rule_refs": []})
    return dict(SV, case_id=task["case_id"], checklist=dict(
        SV, credit_ref=credit["credit_ref"], checklist_version=task["inputs"]["checklist_version"], terms=terms,
        versions=task["versions"]))


def make_check(n: int, task: dict, doc_id: str, field: str, status: str = "COMPLIANT") -> dict:
    bad = status == "DISCREPANT"
    return {"check_id": f"C-{n:03d}", "term_id": task["inputs"]["checklist"]["terms"][0]["term_id"], "doc_id": doc_id,
            "field": field, "found": None, "expected": None, "status": status,
            "discrepancy_code": "DATA_CONFLICT" if bad else None, "rule_ref": "UCP600-14d" if bad else None,
            "evidence": {"page": 1, "line_start": 1, "line_end": 1}, "basis": "Stub check.", "confidence": 0.5}


def examination(task: dict, statuses=("COMPLIANT", "DISCREPANT"), settle: bool = True) -> dict:
    """Round 1: one check per status. Round 2: keeps them all and, if settle, adopts every Verifier verdict."""
    i = task["inputs"]
    fields = [(d["doc_id"], f) for d in i["documents"] for f in d["fields"]]
    flagged = [(d["doc_id"], f, v["flags"][0]) for d in i["documents"] for f, v in d["fields"].items() if v["flags"]]
    unreadable = [{"doc_id": d, "page": None, "field": f, "reason": why} for d, f, why in flagged]
    unreadable += [{"doc_id": d["doc_id"], "page": None, "field": None, "reason": "NON_ENGLISH_DOCUMENT"}
                   for d in i["documents"] if "NON_ENGLISH_DOCUMENT" in d["flags"]]
    if i["round"] == 1:
        checks = [make_check(n, task, *fields[n - 1], status) for n, status in enumerate(statuses, 1)]
        checks += [make_check(len(checks) + n, task, d, f, "EXAMINER_TO_CHECK") for n, (d, f, _) in enumerate(flagged, 1)]
    else:
        checks = [dict(c) for c in i["previous"]["checks"]]
        for r in i["verifier_results"]:
            if r["verdict"] == "NEW_FINDING":
                checks.append(make_check(len(checks) + 1, task, r["doc_id"], r["field"]))
            if settle and r["verdict"] != "AGREE":
                for c in handoff.checks_for(checks, r):
                    c.update(status=r["verifier_status"], discrepancy_code=r["discrepancy_code"], rule_ref=r["rule_ref"])
    drafts = [{"text": "STUB DISCREPANCY", "check_ids": [c["check_id"]]} for c in checks if c["status"] == "DISCREPANT"]
    return dict(SV, case_id=task["case_id"], round=i["round"], checklist_version=i["checklist"]["checklist_version"], checks=checks,
                draft_discrepancies=drafts, unreadable_items=unreadable, injection_suspected=False, versions=task["versions"])


def verdicts(task: dict, verdict: str = "AGREE") -> dict:
    """AGREE with everything; DISAGREE with the first check; or add one NEW_FINDING."""
    results = []
    for c in task["inputs"]["review"]["checks"]:
        results.append({k: c[k] for k in ("check_id", "term_id", "doc_id", "field", "found", "discrepancy_code", "rule_ref",
                                          "evidence")} | {"verdict": "AGREE", "verifier_status": c["status"], "basis": "Stub verdict."})
    bad = {"verifier_status": "DISCREPANT", "discrepancy_code": "DATA_CONFLICT", "rule_ref": "UCP600-14d"}
    if verdict == "DISAGREE":
        results[0].update(verdict="DISAGREE", **bad)
    elif verdict == "NEW_FINDING":
        last = task["inputs"]["documents"][-1]
        results.append(dict(results[0], **bad, verdict="NEW_FINDING", check_id=None, doc_id=last["doc_id"],
                            field=list(last["fields"])[-1]))
    return dict(SV, case_id=task["case_id"], checklist_version=task["inputs"]["review"]["checklist_version"],
                verifier_results=results, injection_seen=[], versions=task["versions"])


def risk_lookups(task: dict) -> list[tuple]:
    """The calls a record needs before it is taken (D65), as (tool, arguments)."""
    return [("screen_parties", dict(SV, case_id=task["case_id"], parties=[
                {"name": "STUB PARTY LTD", "role": "APPLICANT", "country": None}])),
            ("price_benchmark", dict(SV, goods_description="STUB GOODS", hs_code="000000", unit="PCS",
                                     unit_price={"amount": "1.00", "currency": "USD"}, presentation_date=task["presentation_date"]))]


def risk_record(task: dict) -> dict:
    return dict(SV, case_id=task["case_id"], as_of=task["as_of"], red_flags=[], screening_refs=[], refer=False,
                versions=task["versions"])


PAYLOAD = {"TERMS_INTERPRETER": checklist, "DOCUMENT_EXAMINER": examination, "DISCREPANCY_VERIFIER": verdicts}


def submit(ws: Workspace, case_id: str, **options) -> str:
    """Play the trade agent that is due: take its task, submit a fixed output. Returns the component."""
    if ws.is_real:
        raise DeskError("the stub never runs on the real desk (D4)")
    state = ws.load(case_id)
    component = next_trade(state)
    task = open_task(ws, state, component)
    errors, _ = handoff.submit(ws, component, PAYLOAD[component](task, **options))
    if errors:
        raise DeskError("stub submission refused: " + "; ".join(errors))
    return component


def advance(ws: Workspace, case_id: str, to: str) -> None:
    """Start a test case and bring its trade track to the point where `to` is due. The risk track is left closed."""
    if ws.is_real:
        raise DeskError("the stub never runs on the real desk (D4)")
    state = desk.start(ws, case_id)
    while next_risk(state):
        _, state, _ = desk.accept(ws, case_id, failed=True)
    while next_trade(state) != to:
        if next_trade(state) == WAITING:
            state = desk.signoff(ws, case_id, "Stub Senior Examiner")
        else:
            submit(ws, case_id)
            _, state, _ = desk.accept(ws, case_id)
