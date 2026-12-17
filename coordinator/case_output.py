"""Build the case record (canvas A4) from state: overrides, disputes, flags, status. Deterministic, no model.

P5 writes it to state/<case_id>.output.json. P6 publishes it to review_queue.json once every guardrail runs on it.
aml_hold is read here and nowhere else, after the risk track has ended (D32, D42).
"""
from __future__ import annotations

from datetime import date

from aml.gate import get_hold
from coordinator.handoff import agrees, checks_for, gate_findings
from coordinator.state import V, DeskError, Workspace, safe_message, write_json
from tools import fx
from tools.money import parse_decimal

SENIOR_REVIEW_USD = 1_000_000  # D9, D30.1
COPIED = ("schema_version", "case_id", "as_of", "presentation_date", "case_status", "priority_flags", "aml_hold", "deadline",
          "banking_days_left", "senior_takeover_due", "gate_overrides", "checks_to_see_first", "verifier_disagreements",
          "injection_detected", "guardrail_events", "versions")


def priority_flags(amount: str, currency: str, presentation_date: str, banking_days_left: int) -> list[str]:
    usd, _, _ = fx.usd_equivalent(parse_decimal(amount, "amount"), currency, date.fromisoformat(presentation_date))
    return (["URGENT"] if banking_days_left <= 1 else []) + (["SENIOR_REVIEW"] if usd >= SENIOR_REVIEW_USD else [])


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


def _status(state: dict) -> str:
    """D7 precedence. LEGAL_HOLD comes with the P6 guardrails."""
    if state["aml_hold"]:
        return "ON_HOLD"
    if state["status_reason"]:
        return "NEEDS_MANUAL"
    for flag in ("URGENT", "SENIOR_REVIEW"):
        if flag in state["priority_flags"]:
            return flag
    return "READY_FOR_EXAMINER"


def finish(ws: Workspace, state: dict) -> dict:
    """Close the case: fill the Coordinator's fields in state, then return the validated record. The caller saves state."""
    checks, disputes = state.get("checks", []), open_disputes(state)
    overrides = gate_findings(V.validate("state", state), checks)
    for r in disputes:
        for c in checks_for(checks, r):
            item = {"check_id": c["check_id"], "reason": "VERIFIER_DISPUTE_UNRESOLVED"}
            if item not in overrides:
                overrides.append(item)
    disputed = [o["check_id"] for o in overrides if o["reason"] == "VERIFIER_DISPUTE_UNRESOLVED"]
    # D52: open disputes, then other downgrades, then every check the Examiner itself left to a person.
    see_first = disputed + [o["check_id"] for o in overrides] + [c["check_id"] for c in checks if c["status"] == "EXAMINER_TO_CHECK"]
    # D41: the gate is asked only once the risk track has ended. A case stopped before that is NEEDS_MANUAL.
    hold = state["risk_status"] == "CLOSED" and get_hold(state["case_id"], base=None if ws.is_real else ws.base)
    state.update(
        gate_overrides=[{"check_id": o["check_id"], "new_status": "EXAMINER_TO_CHECK", "reason": o["reason"]} for o in overrides],
        checks_to_see_first=list(dict.fromkeys(see_first)),
        verifier_disagreements=[_disagreement(r) for r in disputes], aml_hold=hold, trade_status="CLOSED")
    if hold:
        state["status_reason"] = None  # ON_HOLD never shows a reason
    state["case_status"] = _status(state)

    downgraded = {o["check_id"] for o in overrides}
    out = {k: state[k] for k in COPIED}
    out["checks"] = []
    for c in checks:
        row = {k: v for k, v in c.items() if k != "status"}
        row["examiner_status"] = c["status"]
        row["effective_status"] = "EXAMINER_TO_CHECK" if c["check_id"] in downgraded else c["status"]
        out["checks"].append(row)
    out["draft_discrepancies"] = state.get("draft_discrepancies", [])
    out["unreadable_items"] = state.get("unreadable_items", [])
    if state["status_reason"]:
        out["status_reason"] = state["status_reason"]
    if any(e["type"] == "KILL_SWITCH" for e in state["guardrail_events"]):
        out["notice"] = V.kill_switch_notice()
    bad = [f for f in V.validate("case_output", out) if f.severity == V.ERROR]
    if bad:
        raise DeskError("case output refused: " + "; ".join(safe_message(f) for f in bad[:3]))
    write_json(ws.output_path(state["case_id"]), out)
    return out
