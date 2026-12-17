"""The Coordinator's four actions: start, next, accept, signoff. Each one loads state, checks the kill switch, saves state."""
from __future__ import annotations

import copy
import sys
import time
from datetime import date

from aml.gate import risk_track
from coordinator import agents, case_output, handoff, trace
from coordinator.intake import run_intake
from coordinator.routing import DONE, WAITING, next_risk, next_trade, next_word
from coordinator.state import MAX_STEPS, DeskError, Workspace, owned_hash, sha256
from tools.banking_days import CalendarError, deadline_info
from tools.fx import FxError

UNSUPPORTED = {"AMENDMENT", "WAIVER_REPLY"}  # D20


def _event(state: dict, kind: str, detail: str) -> None:
    state["guardrail_events"].append({"type": kind, "component": "COORDINATOR", "detail": detail, "step": state["step_count"]})


def _close_trade(state: dict, reason: str, kind: str, detail: str) -> None:
    state.update(trade_status="CLOSED", status_reason=reason)
    _event(state, kind, detail)


def _settle(state: dict) -> None:
    """After any change: stop at the step limit, then bring trade_status in line with the routing."""
    due = next_trade(state)
    if due not in (None, WAITING) and state["step_count"] >= MAX_STEPS:
        _close_trade(state, "HANDOFF_LIMIT", "LOOP_LIMIT", f"{MAX_STEPS} trade handoffs used with work still to do (D10)")
    else:
        state["trade_status"] = {None: "CLOSED", WAITING: WAITING}.get(due, "OPEN")


def _risk(ws: Workspace, state: dict, event: str) -> bool:
    return risk_track(state["case_id"], event, state["risk_runs"] + 1, state["as_of"], base=None if ws.is_real else ws.base)


def _finish(ws: Workspace, state: dict) -> None:
    case_output.finish(ws, state)
    ws.save(state)
    trace.append(ws, state, "CASE_CLOSED", "COORDINATOR", state["versions"])


def _stop(ws: Workspace, state: dict) -> None:
    """D41. A risk record already submitted counts, so the switch can't lift a hold that was about to be read."""
    if state["risk_status"] == "OPEN" and _risk(ws, state, "RUN_ENDED"):
        state.update(risk_runs=state["risk_runs"] + 1, risk_status="CLOSED")
    _close_trade(state, "KILL_SWITCH", "KILL_SWITCH", "agents stopped from outside (D25)")
    _finish(ws, state)


# ---------------------------------------------------------------- actions

def start(ws: Workspace, case_id: str) -> dict:
    if ws.exists(case_id):
        raise DeskError(f"{case_id} is already started; use next")
    t0 = time.monotonic()
    fields, pres, credit = run_intake(ws, case_id)
    try:
        info = deadline_info(date.fromisoformat(pres["presentation_date"]), date.fromisoformat(pres["as_of"]),
                             pres["place_of_presentation"])
        flags = case_output.priority_flags(pres["amount"], pres["currency"], pres["presentation_date"], info.banking_days_left)
    except (CalendarError, FxError) as e:
        raise DeskError(f"INPUT_INVALID: {e}") from None
    stamp = agents.versions(ws, None, pres["checklist_version"])
    state = {"schema_version": "1.0", "case_id": case_id, "as_of": pres["as_of"], "presentation_date": pres["presentation_date"],
             "deadline": info.deadline.isoformat(), "banking_days_left": info.banking_days_left,
             "senior_takeover_due": info.senior_takeover_due.isoformat(), "case_status": None, "status_reason": None,
             "priority_flags": flags, "step_count": 1, "trade_status": "OPEN", "risk_status": "OPEN", "risk_runs": 0,
             "handoff_log": [], "checklist_signed_off": False, "signed_off_by": None, "signed_off_at": None, "aml_hold": False,
             "injection_detected": False, "guardrail_events": [], "gate_overrides": [], "checks_to_see_first": [],
             "verifier_disagreements": [], "rework_done": False, "versions": dict(stamp), **fields}
    entry = handoff.log_entry(state, "INTAKE", fields, sha256({"presentation": pres, "credit": credit}), sha256(fields), [],
                              int((time.monotonic() - t0) * 1000))
    state["handoff_log"].append(entry)
    if pres["trigger"] in UNSUPPORTED:
        _close_trade(state, "TRIGGER_NOT_SUPPORTED", "TRIGGER_NOT_SUPPORTED", f"{pres['trigger']} is routed to a person (D20)")
    _risk(ws, state, "OPENED")
    ws.save(state)
    _trace_handoff(ws, state, entry, stamp)
    if ws.kill_switch_on():
        _stop(ws, state)
    return state


def next_step(ws: Workspace, case_id: str) -> str:
    state = ws.load(case_id)
    if state["case_status"] is None and ws.kill_switch_on():
        _stop(ws, state)
    word = next_word(state)
    if word == DONE and state["case_status"] is None:
        _finish(ws, state)
    if ws.is_real and word not in (DONE, WAITING) and agents.model_drift():
        raise DeskError(f"agent files are not on {agents.model_id()}: {', '.join(agents.model_drift())}; "
                        "run python -m coordinator sync-agents")
    return word


def accept(ws: Workspace, case_id: str, failed: bool = False) -> tuple[dict, dict, dict | None]:
    """Returns (state before, state after, handoff_log entry). The entry is None for the risk track and for a stop."""
    before = ws.load(case_id)
    state = copy.deepcopy(before)
    if state["case_status"] is not None:
        raise DeskError(f"{case_id} is closed")
    if ws.kill_switch_on():
        _stop(ws, state)
        return before, state, None
    if next_risk(state):
        closed = _risk(ws, state, "RUN_FAILED" if failed else "RUN_ENDED")
        if not closed and not failed:
            raise DeskError("nothing submitted for this run; use --failed if the run has ended")
        state.update(risk_runs=state["risk_runs"] + 1, risk_status="CLOSED" if closed else "OPEN")
        ws.save(state)
        return before, state, None
    component = next_trade(state)
    if component in (None, WAITING):
        raise DeskError(f"no agent is due on {case_id}: {next_word(state)}")
    stamp = agents.versions(ws, agents.AGENTS[component], state["versions"]["checklist"])
    state, entry = handoff.take(ws, state, component, failed)
    _settle(state)
    ws.save(state)
    ws.inbox_path(case_id, component).unlink(missing_ok=True)  # after the save: a crash here leaves a stale file, not a lost one
    _trace_handoff(ws, state, entry, stamp)
    return before, state, entry


def signoff(ws: Workspace, case_id: str, by: str) -> dict:
    """D5: the senior examiner's action, never an agent's. On the real desk it needs a person at a terminal (D47)."""
    if ws.is_real and not sys.stdin.isatty():
        raise DeskError("sign-off needs a person at an interactive terminal")
    by = by.strip()
    if not by:
        raise DeskError("--by needs a name")
    state = ws.load(case_id)
    if state["case_status"] is None and ws.kill_switch_on():
        _stop(ws, state)
    if next_trade(state) != WAITING:
        raise DeskError(f"{case_id} is not waiting for a sign-off")
    state.update(checklist_signed_off=True, signed_off_by=by, signed_off_at=f"{state['as_of']}T00:00:00Z")  # D8: simulated
    _settle(state)
    ws.save(state)
    trace.append(ws, state, "CHECKLIST_SIGNED_OFF", "COORDINATOR", agents.versions(ws, None, state["checklist_version"]),
                 fields_written=["checklist_signed_off", "signed_off_at", "signed_off_by"], detail=f"signed off by {by}")
    return state


def _trace_handoff(ws: Workspace, state: dict, entry: dict, stamp: dict) -> None:
    trace.append(ws, state, "HANDOFF", entry["component"], stamp, step=entry["step"], fields_written=entry["fields_written"],
                 input_hash=entry["input_hash"], output_hash=entry["output_hash"], owned_hash=entry["owned_hash"],
                 accepted=entry["accepted"], detail=entry["rejected_reason"], elapsed_ms=entry["elapsed_ms"])
