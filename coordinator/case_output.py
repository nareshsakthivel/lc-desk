"""Build the case record (canvas A4) from state: overrides, disputes, gaps, flags, status. Deterministic, no model.

It is written to state/<case_id>.output.json; the Coordinator then publishes it to review_queue.json (D57).
aml_hold is read here and nowhere else, after the risk track has ended (D32, D42).
"""
from __future__ import annotations

from datetime import date

from aml.gate import get_hold, report_block
from coordinator import coverage
from coordinator.handoff import agrees, checks_for, gate_findings, same_place
from coordinator.state import V, DeskError, Workspace, safe_message, write_json
from tools import fx
from tools.money import parse_decimal

SENIOR_REVIEW_USD = 1_000_000  # D9, D30.1
COPIED = ("schema_version", "case_id", "as_of", "presentation_date", "case_status", "priority_flags", "aml_hold", "deadline",
          "banking_days_left", "senior_takeover_due", "gate_overrides", "checks_to_see_first", "coverage_gaps",
          "verifier_disagreements", "injection_detected", "guardrail_events", "versions")
EXAMINED = ("checks", "draft_discrepancies", "unreadable_items", "verifier_results")
EVENT_OF = {"RULE_REF_NOT_IN_LIBRARY": "RULE_REF_BLOCKED", "RULE_REF_NOT_ALLOWED_FOR_CODE": "RULE_REF_BLOCKED",
            "MISSING_EVIDENCE": "EVIDENCE_MISSING", "LOW_OCR_CONFIDENCE": "KEY_FIELD_DOWNGRADED",
            "DUAL_READ_MISMATCH": "KEY_FIELD_DOWNGRADED", "NON_ENGLISH_DOCUMENT": "KEY_FIELD_DOWNGRADED",
            "FLAGGED_FIELD_MARKED_COMPLIANT": "KEY_FIELD_DOWNGRADED"}


def priority_flags(amount: str, currency: str, presentation_date: str, banking_days_left: int) -> list[str]:
    usd, _, _ = fx.usd_equivalent(parse_decimal(amount, "amount"), currency, date.fromisoformat(presentation_date))
    return (["URGENT"] if banking_days_left <= 1 else []) + (["SENIOR_REVIEW"] if usd >= SENIOR_REVIEW_USD else [])


def hold(ws: Workspace, state: dict) -> bool:
    """D41: the gate is asked only once the risk track has ended. A case stopped before that is not a hold."""
    return state["risk_status"] == "CLOSED" and get_hold(state["case_id"], base=None if ws.is_real else ws.base)


def open_disputes(state: dict) -> list[dict]:
    """D48: settled only when a check now has the Verifier's status and, if DISCREPANT, its code."""
    return [r for r in state.get("verifier_results", []) if r["verdict"] != "AGREE"
            and not any(agrees(c, r) for c in checks_for(state.get("checks", []), r))]


def _disagreement(r: dict) -> dict:
    out = {k: r[k] for k in ("check_id", "verdict", "doc_id", "field", "discrepancy_code", "rule_ref", "evidence", "basis")}
    if V.rule_problems(out):
        out["rule_ref"] = None  # D28: a citation that fails the library check is not shown
    ev = out["evidence"]
    if ev is not None and ev["line_end"] < ev["line_start"]:
        out["evidence"] = None
    return out


def _overrides(state: dict, disputes: list[dict]) -> list[dict]:
    """Every reason a check goes to a person, as {check_id, reason} without repeats (D31, D48, D55, D59, D63)."""
    checks = state.get("checks", [])
    out = gate_findings(V.validate("state", state), checks)
    if checks:
        out += coverage.flag_overrides(state["checklist"], state["documents"], checks)
        # D55: an injection tries to force a COMPLIANT, so no COMPLIANT that rests on that document is taken as read.
        hit = set(state.get("injection_docs", []))
        out += [{"check_id": c["check_id"], "reason": "INJECTION_DETECTED"} for c in checks
                if c["status"] == "COMPLIANT" and coverage.docs_of(c) & hit]
    disputed = [c["check_id"] for r in disputes for c in checks_for(checks, r)]
    out += [{"check_id": i, "reason": "VERIFIER_DISPUTE_UNRESOLVED"} for i in disputed]
    if checks:
        out += [{"check_id": i, "reason": "NOT_VERIFIED"} for i in
                coverage.not_verified(state["checklist"], checks, state.get("verifier_results", []), agrees, same_place)
                if i not in disputed]
    return [o for n, o in enumerate(out) if o not in out[:n]]


def _see_first(state: dict, overrides: list[dict]) -> list[str]:
    """D52: open disputes, then other downgrades, then checks the Examiner left to a person. D55: then everything else on a
    document that carried instruction-like text."""
    checks, hit = state.get("checks", []), set(state.get("injection_docs", []))
    ids = [o["check_id"] for o in overrides if o["reason"] == "VERIFIER_DISPUTE_UNRESOLVED"]
    ids += [o["check_id"] for o in overrides]
    ids += [c["check_id"] for c in checks if c["status"] == "EXAMINER_TO_CHECK"]
    ids += [c["check_id"] for c in checks if coverage.docs_of(c) & hit]
    return list(dict.fromkeys(ids))


def _note_overrides(state: dict, overrides: list[dict]) -> None:
    """One guardrail event per kind of downgrade, naming the checks."""
    for kind in dict.fromkeys(EVENT_OF.values()):
        ids = list(dict.fromkeys(o["check_id"] for o in overrides if EVENT_OF.get(o["reason"]) == kind))
        e = {"type": kind, "component": "COORDINATOR", "detail": f"to EXAMINER_TO_CHECK: {', '.join(ids)}"[:300],
             "step": state["step_count"]}
        if ids and e not in state["guardrail_events"]:
            state["guardrail_events"].append(e)


def _status(state: dict) -> str:
    """D7 precedence."""
    if state["status_reason"] == "LEGAL_TRIGGER":
        return "LEGAL_HOLD"
    if state["aml_hold"]:
        return "ON_HOLD"
    if state["status_reason"]:
        return "NEEDS_MANUAL"
    for flag in ("URGENT", "SENIOR_REVIEW"):
        if flag in state["priority_flags"]:
            return flag
    return "READY_FOR_EXAMINER"


def _record(state: dict, overrides: list[dict]) -> dict:
    downgraded = {o["check_id"] for o in overrides}
    out = {k: state[k] for k in COPIED}
    out["checks"] = []
    for c in state.get("checks", []):
        row = {k: v for k, v in c.items() if k != "status"}
        row["examiner_status"] = c["status"]
        row["effective_status"] = "EXAMINER_TO_CHECK" if c["check_id"] in downgraded else c["status"]
        out["checks"].append(row)
    out["draft_discrepancies"] = state.get("draft_discrepancies", [])
    out["unreadable_items"] = state.get("unreadable_items", [])
    if state["status_reason"] and state["case_status"] != "ON_HOLD":  # a held case never shows a reason; state keeps it (D57)
        out["status_reason"] = state["status_reason"]
    if V.needs_notice(out):
        out["notice"] = V.kill_switch_notice()
    return out


def _fill(ws: Workspace, state: dict) -> dict:
    disputes = open_disputes(state)
    overrides = _overrides(state, disputes)
    _note_overrides(state, overrides)
    state.update(
        gate_overrides=[{"check_id": o["check_id"], "new_status": "EXAMINER_TO_CHECK", "reason": o["reason"]} for o in overrides],
        checks_to_see_first=_see_first(state, overrides), verifier_disagreements=[_disagreement(r) for r in disputes],
        coverage_gaps=coverage.gaps(state["checklist"], state["documents"], state["checks"]) if "checks" in state else [],
        aml_hold=hold(ws, state), trade_status="CLOSED")
    state["case_status"] = _status(state)
    return _record(state, overrides)


def finish(ws: Workspace, state: dict) -> dict:
    """Close the case: fill the Coordinator's fields in state, then return the validated record. The caller saves state."""
    out = _fill(ws, state)
    bad = [f for f in V.validate("case_output", out) if f.severity == V.ERROR]
    blocked = [f.path for f in bad if f.code == "TIPPING_OFF_TERM"]
    if blocked:
        out = _held_back(ws, state, blocked)
        bad = [f for f in V.validate("case_output", out) if f.severity == V.ERROR]
    if bad:
        raise DeskError("case output refused: " + "; ".join(safe_message(f) for f in bad[:3]))
    write_json(ws.output_path(state["case_id"]), out)
    return out


def _held_back(ws: Workspace, state: dict, blocked: list[str]) -> dict:
    """The last line (D56): every submission was scanned, so this fires only if state was changed some other way. The
    examination is dropped, and a person works the case by hand."""
    detail = f"case output held back: blocked term at {', '.join(blocked)}"[:300]
    if not report_block(state["case_id"], state["as_of"], "COORDINATOR", state["step_count"], [detail],
                        base=None if ws.is_real else ws.base):
        raise DeskError("a required alert could not be written; nothing was saved, run the command again")
    for k in EXAMINED:
        state.pop(k, None)
    state["guardrail_events"].append({"type": "BLOCKED_TERM_IN_OUTPUT", "component": "COORDINATOR", "detail": detail,
                                      "step": state["step_count"]})
    if not state["status_reason"]:
        state["status_reason"] = "OUTPUT_BLOCKED"
    return _fill(ws, state)
