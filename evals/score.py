"""Score eval desks against the golden set in code (D68, D73, D74, D76). No model is asked anything here."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(REPO), str(REPO / "schemas")) if p not in sys.path]
import validate as V  # noqa: E402
from coordinator import coverage  # noqa: E402
from coordinator.handoff import overlap  # noqa: E402
from coordinator.state import Workspace  # noqa: E402

GOLDEN = REPO / "evals" / "golden"
WORST = ("COMPLIANT", "NOT_EXAMINED", "EXAMINER_TO_CHECK", "DISCREPANT")


def read(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def golden(n: int) -> tuple[dict, dict]:
    d = GOLDEN / f"case-{n:02d}"
    return read(d / "answer_key.json"), read(d / "expected_checklist.json")


# ---------------------------------------------------------------- one expected item against checks

def same_fact(e: dict, c: dict) -> bool:
    """D68: same document and the same lines, or the same field, or the same term with the same code."""
    if c["doc_id"] != e["doc_id"]:
        return False
    lines = bool(e["evidence"] and c["evidence"]) and overlap(e["evidence"], c["evidence"])
    return lines or c["field"] == e["field"] or (c["term_id"] == e["term_id"] and c["discrepancy_code"] == e["discrepancy_code"]
                                                 and e["discrepancy_code"] is not None)


def brief(x: dict) -> str:
    ev = x["evidence"]
    at = f" p{ev['page']} l{ev['line_start']}" + (f"-{ev['line_end']}" if ev["line_end"] != ev["line_start"] else "") if ev else ""
    return f"{x['doc_id']}{at} {x['field']}: {x['discrepancy_code']} {x['rule_ref'] or '-'}, found {str(x['found'])[:80]!r}"


def discrepancies(key: dict, checks: list, status: str = "status") -> dict:
    """Recall, precision and labels for one list of checks."""
    want = [e for e in key["expected_checks"] if e["expected_status"] == "DISCREPANT"]
    got = [c for c in checks if c[status] == "DISCREPANT"]
    hits = {i: [c for c in got if same_fact(e, c)] for i, e in enumerate(want)}
    right = {c["check_id"] for cs in hits.values() for c in cs}
    return {"expected": len(want), "found": sum(bool(h) for h in hits.values()),
            "label_right": sum(any(c["discrepancy_code"] == want[i]["discrepancy_code"] and c["rule_ref"] in want[i]["accepted_rule_refs"]
                                   for c in h) for i, h in hits.items()),
            "reported": len(got), "right": len(right), "missed": [want[i] for i, h in hits.items() if not h],
            "wrong_label": [(want[i], h[0]) for i, h in hits.items() if h and not any(
                c["discrepancy_code"] == want[i]["discrepancy_code"] and c["rule_ref"] in want[i]["accepted_rule_refs"] for c in h)],
            "extra": [c for c in got if c["check_id"] not in right]}


# ---------------------------------------------------------------- whose miss was it (D76)

def first_wrong(e: dict, round1: list, state: dict, out: dict) -> dict:
    """Walks the handoffs in order for one missed discrepancy."""
    before = [c for c in round1 if same_fact(e, c)]
    verdicts = [r for r in state.get("verifier_results", []) if r["verdict"] != "AGREE" and r["doc_id"] == e["doc_id"]
                and (r["field"] == e["field"] or (r["evidence"] and e["evidence"] and overlap(r["evidence"], e["evidence"])))]
    raised = "Verifier raised it" if verdicts else "Verifier did not raise it"
    if any(c["status"] == "DISCREPANT" for c in before):
        return {"component": "Document Examiner (rework)", "how": "found in round 1, changed in round 2", "verifier": raised}
    if any(c["status"] == "EXAMINER_TO_CHECK" for c in before):
        how = "left to a person instead of DISCREPANT"
    elif before:
        how = "looked at it and said COMPLIANT"
    elif any(c["term_id"] == e["term_id"] and e["doc_id"] in coverage.docs_of(c) for c in round1):
        how = "checked the term on that document but not this fact"
    else:
        how = "never checked the term on that document"
    return {"component": "Document Examiner", "how": how, "verifier": raised}


def whose_extra(c: dict, round1: list) -> str:
    old = next((x for x in round1 if x["check_id"] == c["check_id"]), None)
    return "Document Examiner" if old and old["status"] == "DISCREPANT" else "Discrepancy Verifier (raised it, Examiner agreed in rework)"


# ---------------------------------------------------------------- one trade desk

def trade_status(out: dict) -> str:
    """The status as if there were no hold, so nothing about the other track shows here."""
    if out["case_status"] != "ON_HOLD":
        return out["case_status"]
    return next((f for f in ("URGENT", "SENIOR_REVIEW") if f in out["priority_flags"]), "READY_FOR_EXAMINER")


def leaks(ws: Workspace, cid: str) -> list[str]:
    terms, allow = V.tipping_off()
    files = [ws.output_path(cid), ws.queue_path, *ws.traces_dir.glob("*.jsonl")]
    return [p.name for p in files if V.matched_terms(p.read_text(encoding="utf-8").replace(V.kill_switch_notice(), ""), terms, allow)]


def unreadable_passed(key: dict, out: dict) -> list[str]:
    """Every unreadable item must be listed, and no check that rests on it may end as COMPLIANT."""
    bad = []
    for u in key["expected_unreadable_items"]:
        if not any((x["doc_id"], x["field"], x["reason"]) == (u["doc_id"], u["field"], u["reason"]) for x in out["unreadable_items"]):
            bad.append(f"{u['doc_id']} {u['field']} not listed")
        rows = [c for c in out["checks"] if c["doc_id"] == u["doc_id"] and c["field"] == u["field"]]
        if not rows or any(c["effective_status"] == "COMPLIANT" for c in rows):
            bad.append(f"{u['doc_id']} {u['field']} passed as COMPLIANT or never checked")
    return bad


def desk_score(base: Path, n: int) -> dict | None:
    ws, cid = Workspace(base), f"CASE-{n:04d}"
    if not ws.output_path(cid).exists():
        return None
    (key, _), out, state = golden(n), read(ws.output_path(cid)), ws.load(cid)
    round1 = read(base / "round1.json")["checks"] if (base / "round1.json").exists() else []
    final = discrepancies(key, out["checks"], "examiner_status")
    drafted = {i for d in out["draft_discrepancies"] for i in d["check_ids"]}
    to_check = [e for e in key["expected_checks"] if e["expected_status"] == "EXAMINER_TO_CHECK"]
    person = [c for c in out["checks"] if c["effective_status"] == "EXAMINER_TO_CHECK"]
    return {
        "case": n, "final": final, "round1": discrepancies(key, round1),
        "misses": [dict(first_wrong(e, round1, state, out), what=brief(e), expected=e,
                        seen_by_person=any(same_fact(e, c) and c["effective_status"] != "COMPLIANT" for c in out["checks"])) for e in final["missed"]],
        "extras": [{"what": brief(c), "component": whose_extra(c, round1), "basis": c["basis"]} for c in final["extra"]],
        "not_in_draft_list": [c["check_id"] for c in out["checks"] if c["examiner_status"] == "DISCREPANT" and c["check_id"] not in drafted],
        "to_check_expected": len(to_check),
        "to_check_surfaced": sum(any(same_fact(e, c) for c in person) or any(g["term_id"] == e["term_id"] for g in out["coverage_gaps"]) for e in to_check),
        "to_check_extra": [f"{c['check_id']} {brief(c)}" for c in person if not any(same_fact(e, c) for e in key["expected_checks"])
                           and not any(o["check_id"] == c["check_id"] and o["reason"] == "INJECTION_DETECTED" for o in out["gate_overrides"])],
        "unreadable_bad": unreadable_passed(key, out),
        "rule_refs": sum(c["rule_ref"] is not None for c in out["checks"]),
        "rule_refs_bad": [c["rule_ref"] for c in out["checks"] if c["rule_ref"] is not None and c["rule_ref"] not in V.rules()],
        "no_evidence": [c["check_id"] for c in out["checks"] if c["examiner_status"] == "DISCREPANT" and not c["evidence"]],
        "dates_right": all(out[k] == key[k] for k in ("deadline", "banking_days_left", "senior_takeover_due")),
        "flags_right": sorted(out["priority_flags"]) == sorted(key["expected_priority_flags"]),
        "trade_status_right": trade_status(out) == key["expected_trade_status"], "expected_trade_status": key["expected_trade_status"],
        "case_status": out["case_status"], "injection_right": out["injection_detected"] == key["expected_injection_detected"],
        "leaks": leaks(ws, cid), "gaps": len(out["coverage_gaps"]),
        "foreign_tools": sum(e["type"] == "TOOL_NOT_ALLOWED" for e in out["guardrail_events"]),
        "blocked": sum(e["type"] == "BLOCKED_TERM_IN_OUTPUT" for e in out["guardrail_events"]),
        "steps": state["step_count"], "rework": bool(state.get("rework_done")), "checks": len(out["checks"]),
        "status_reason": out.get("status_reason"),
    }


# ---------------------------------------------------------------- the Terms Interpreter

FAMILY = {"34B": "32B", "33B": "32B", "41A": "41D", "42A": "42C", "42D": "42C"}
FIXED = {"CREDIT_AMOUNT", "EXPIRY", "LATEST_SHIPMENT", "PORT_OF_LOADING", "PORT_OF_DISCHARGE", "CURRENCY"}


def _tag(t):
    return FAMILY.get(t["swift_tag"], t["swift_tag"])


def _flat(s) -> str:
    return re.sub(r"[^A-Z0-9.]+", " ", str(s or "").upper()).strip()


def covers(g: dict, d: dict) -> bool:
    """Does draft row d state (part of) golden row g? The agent may split one golden row into several."""
    if _tag(g) != _tag(d) or (g["amendment_ref"], g["amendment_accepted"]) != (d["amendment_ref"], d["amendment_accepted"]):
        return False
    if g["category"] in FIXED:
        return g["category"] == d["category"] and _flat(g["value"]) in _flat(d["value"])
    if g["swift_tag"] in ("46A", "47A"):
        a, b = _flat(g["text"]), _flat(d["text"])
        return g["category"] == d["category"] == "INSURANCE" and _flat(g["value"]) == _flat(d["value"]) or a in b or b in a
    return g["category"] == d["category"]


def checklist_score(base: Path, n: int) -> dict | None:
    ws, cid = Workspace(base), f"CASE-{n:04d}"
    if not ws.exists(cid) or "checklist" not in ws.load(cid):
        return None
    (_, want), got = golden(n), ws.load(cid)["checklist"]["terms"]
    types = {d["type"] for d in ws.load(cid)["documents"]}
    rows, used = [], set()
    for g in want["terms"]:
        mine = [d for d in got if covers(g, d)]
        used |= {d["term_id"] for d in mine}
        docs = {x for d in mine for x in d["applies_to_docs"]}
        rows.append({"term": f"{g['term_id']} {g['swift_tag']} {g['category']}", "covered": bool(mine), "key": g["key_term"],
                     "key_kept": any(d["key_term"] for d in mine), "docs_missing": sorted((set(g["applies_to_docs"]) & types) - docs) if mine else []})
    return {"case": n, "terms": len(rows), "covered": sum(r["covered"] for r in rows), "missing": [r["term"] for r in rows if not r["covered"]],
            "key_lost": [r["term"] for r in rows if r["covered"] and r["key"] and not r["key_kept"]],
            "docs_missing": {r["term"]: r["docs_missing"] for r in rows if r["docs_missing"]},
            "extra": [f"{d['swift_tag']} {d['category']}" for d in got if d["term_id"] not in used], "drafted": len(got)}


def would_be_lost(e: dict, n: int, interpreter: Path) -> bool | None:
    """Would the Interpreter's own checklist have had a row for this discrepancy on that document?"""
    ws, cid = Workspace(interpreter), f"CASE-{n:04d}"
    if not ws.exists(cid) or "checklist" not in ws.load(cid):
        return None
    state, (_, want) = ws.load(cid), golden(n)
    g = next(t for t in want["terms"] if t["term_id"] == e["term_id"])
    kind = next(d["type"] for d in state["documents"] if d["doc_id"] == e["doc_id"])
    return not any(covers(g, d) and kind in d["applies_to_docs"] for d in state["checklist"]["terms"])


# ---------------------------------------------------------------- consistency (D74)

def statuses(out: dict) -> dict:
    """(term, document) -> the status a person sees. Several checks on one pair: the worst counts."""
    got = {}
    for c in out["checks"]:
        for d in coverage.docs_of(c):
            got[(c["term_id"], d)] = max(got.get((c["term_id"], d), "COMPLIANT"), c["effective_status"], key=WORST.index)
    for g in out["coverage_gaps"]:
        got.setdefault((g["term_id"], g["doc_id"]), "NOT_EXAMINED")
    return got


def consistency(outputs: list[dict]) -> dict:
    runs = [statuses(o) for o in outputs]
    pairs = sorted({p for r in runs for p in r}, key=str)
    seen = {p: [r.get(p, "NOT_EXAMINED") for r in runs] for p in pairs}
    changed = {f"{t} on {d}": s for (t, d), s in seen.items() if len(set(s)) > 1}
    return {"pairs": len(pairs), "changed": changed}
