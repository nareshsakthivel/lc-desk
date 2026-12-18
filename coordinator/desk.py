"""The Coordinator's actions: start, next, accept, signoff, send_back. Each loads state, checks the kill switch, saves state."""
from __future__ import annotations

import copy
import json
import re
import time
from datetime import date

from aml.gate import report_block, risk_track
from coordinator import agents, case_output, guard, handoff, review_queue, trace
from coordinator.console import require_person
from coordinator.intake import run_intake
from coordinator.routing import DONE, WAITING, next_risk, next_trade, next_word
from coordinator.state import MAX_STEPS, V, DeskError, InputInvalid, Workspace, sha256
from tools.banking_days import CalendarError, deadline_info
from tools.fx import FxError

UNSUPPORTED = {"AMENDMENT", "WAIVER_REPLY"}  # D20


def _event(state: dict, kind: str, detail: str, component: str = "COORDINATOR", step: int | None = None) -> None:
    """Add one guardrail event. The same event is never listed twice."""
    e = {"type": kind, "component": component, "detail": detail[:300], "step": state["step_count"] if step is None else step}
    if e not in state["guardrail_events"]:
        state["guardrail_events"].append(e)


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


def _save(ws: Workspace, state: dict, seen: int) -> None:
    """Save, then trace every guardrail event added since `seen`."""
    ws.save(state)
    for e in state["guardrail_events"][seen:]:
        trace.append(ws, state, "GUARDRAIL", e["component"], state["versions"], step=e["step"], detail=f"{e['type']}: {e['detail']}"[:300])


def _finish(ws: Workspace, state: dict, seen: int, event: str = "CASE_CLOSED") -> None:
    out = case_output.finish(ws, state)
    _save(ws, state, seen)
    trace.append(ws, state, event, "COORDINATOR", state["versions"])
    review_queue.publish(ws, out)  # last: nothing is shown to a person before state says the case is closed


def _stop(ws: Workspace, state: dict) -> None:
    """D41. A risk record already submitted counts, so the switch can't lift a hold that was about to be read."""
    seen = len(state["guardrail_events"])
    if state["risk_status"] == "OPEN" and _risk(ws, state, "RUN_ENDED"):
        state.update(risk_runs=state["risk_runs"] + 1, risk_status="CLOSED")
    due = next_trade(state)
    if due not in (None, WAITING):
        _take_notes(ws, state, due)
    _close_trade(state, "KILL_SWITCH", "KILL_SWITCH", "agents stopped from outside (D25)")
    _finish(ws, state, seen)


# ---------------------------------------------------------------- start

def _new_state(ws: Workspace, case_id: str, stamp: dict, **known) -> dict:
    base = {"as_of": None, "presentation_date": None, "deadline": None, "banking_days_left": None, "senior_takeover_due": None,
            "priority_flags": []}
    return {"schema_version": "1.0", "case_id": case_id, **base, "case_status": None, "status_reason": None, "step_count": 1,
            "trade_status": "OPEN", "risk_status": "OPEN", "risk_runs": 0, "handoff_log": [], "checklist_signed_off": False,
            "signed_off_by": None, "signed_off_at": None, "checklist_returned": False, "checklist_returns": [], "aml_hold": False,
            "injection_detected": False, "injection_docs": [], "guardrail_events": [], "gate_overrides": [],
            "checks_to_see_first": [], "coverage_gaps": [], "verifier_disagreements": [], "rework_done": False,
            "versions": dict(stamp), **known}


def _known_dates(ws: Workspace, case_id: str) -> dict:
    """The dates of a presentation that is otherwise unusable, if they can be read: the bank's clock runs all the same."""
    try:
        pres = ws.source(case_id, "presentation.json")
        days = [pres[k] for k in ("presentation_date", "as_of")]
        if not all(re.fullmatch(r"\d{4}-\d\d-\d\d", d) for d in days):
            return {}
        presented, as_of = map(date.fromisoformat, days)
        if as_of < presented:
            return {}
        known = {"presentation_date": days[0], "as_of": days[1]}
    except (DeskError, KeyError, TypeError, ValueError):
        return {}
    try:
        info = deadline_info(presented, as_of, pres["place_of_presentation"])
    except (CalendarError, KeyError, TypeError, ValueError, AttributeError):
        return known
    return {**known, "deadline": info.deadline.isoformat(), "banking_days_left": info.banking_days_left,
            "senior_takeover_due": info.senior_takeover_due.isoformat(),
            "priority_flags": ["URGENT"] if info.banking_days_left <= 1 else []}


def _start_unusable(ws: Workspace, case_id: str, reason: str, elapsed_ms: int) -> dict:
    """D61: the case is opened and closed at once, so a person sees it. No agent runs on it."""
    if V.matched_terms(reason, *V.tipping_off()):
        reason = "the input can't be used"
    stamp = agents.versions(ws, None)
    state = _new_state(ws, case_id, stamp, **_known_dates(ws, case_id))
    entry = handoff.log_entry(state, "INTAKE", {}, sha256([case_id, reason]), None, [f"INPUT_INVALID: {reason}"], elapsed_ms)
    state["handoff_log"].append(entry)
    _close_trade(state, "INPUT_INVALID", "INPUT_INVALID", reason)
    _risk(ws, state, "OPENED")
    _finish(ws, state, 0)
    return state


def start(ws: Workspace, case_id: str) -> dict:
    if ws.exists(case_id):
        raise DeskError(f"{case_id} is already started; use next")
    t0 = time.monotonic()
    try:
        fields, pres, credit = run_intake(ws, case_id)
        try:
            info = deadline_info(date.fromisoformat(pres["presentation_date"]), date.fromisoformat(pres["as_of"]),
                                 pres["place_of_presentation"])
            flags = case_output.priority_flags(pres["amount"], pres["currency"], pres["presentation_date"], info.banking_days_left)
        except (CalendarError, FxError) as e:
            raise InputInvalid(str(e)) from None
    except InputInvalid as e:
        return _start_unusable(ws, case_id, str(e), int((time.monotonic() - t0) * 1000))
    stamp = agents.versions(ws, None, pres["checklist_version"])
    state = _new_state(ws, case_id, stamp, as_of=pres["as_of"], presentation_date=pres["presentation_date"],
                       deadline=info.deadline.isoformat(), banking_days_left=info.banking_days_left,
                       senior_takeover_due=info.senior_takeover_due.isoformat(), priority_flags=flags, **fields)
    entry = handoff.log_entry(state, "INTAKE", fields, sha256({"presentation": pres, "credit": credit}), sha256(fields), [],
                              int((time.monotonic() - t0) * 1000))
    state["handoff_log"].append(entry)
    for h in guard.injection_hits(state["documents"], state["correspondence"], credit):  # D55
        _found_injection(state, h.place, h.doc_id, "INTAKE", "found by code")
    legal = guard.legal_hits(state["documents"], state["correspondence"])  # D53: before either track, so no agent ever runs
    if legal:
        state.update(trade_status="CLOSED", status_reason="LEGAL_TRIGGER")
        for h in legal:
            _event(state, "LEGAL_TRIGGER", f"{h.place}: {', '.join(h.words)}", "INTAKE")
    elif pres["trigger"] in UNSUPPORTED:
        _close_trade(state, "TRIGGER_NOT_SUPPORTED", "TRIGGER_NOT_SUPPORTED", f"{pres['trigger']} is routed to a person (D20)")
    review_queue.withdraw(ws, case_id)
    _risk(ws, state, "OPENED")
    _save(ws, state, 0)
    _trace_handoff(ws, state, entry, stamp)
    if legal:
        _finish(ws, state, len(state["guardrail_events"]))
    elif ws.kill_switch_on():
        _stop(ws, state)
    return state


def _found_injection(state: dict, place: str, doc_id: str | None, component: str, how: str) -> None:
    state["injection_detected"] = True
    if doc_id and doc_id not in state["injection_docs"]:
        state["injection_docs"].append(doc_id)
    _event(state, "INJECTION_DETECTED", f"{place}: instruction-like text, ignored ({how})", component)


# ---------------------------------------------------------------- next

def next_step(ws: Workspace, case_id: str) -> str:
    state = ws.load(case_id)
    if state["case_status"] is not None:
        _refresh(ws, state)
        return DONE
    if ws.kill_switch_on():
        _stop(ws, state)
    word = next_word(state)
    if word == DONE and state["case_status"] is None:
        _finish(ws, state, len(state["guardrail_events"]))
    if ws.is_real and word not in (DONE, WAITING) and agents.model_drift():
        raise DeskError(f"agent files are not on {agents.model_id()}: {', '.join(agents.model_drift())}; "
                        "run python -m coordinator sync-agents")
    return word


def _refresh(ws: Workspace, state: dict) -> None:
    """A closed case: publish it again when its hold has ended (D57), or when a crash kept it out of the queue."""
    if state["case_status"] == "ON_HOLD" and not case_output.hold(ws, state):
        _finish(ws, state, len(state["guardrail_events"]), "CASE_REPUBLISHED")
    elif not any(c["case_id"] == state["case_id"] for c in review_queue.read(ws)):
        review_queue.publish(ws, json.loads(ws.output_path(state["case_id"]).read_text(encoding="utf-8")))


# ---------------------------------------------------------------- accept

def accept(ws: Workspace, case_id: str, failed: bool = False) -> tuple[dict, dict, dict | None]:
    """Returns (state before, state after, handoff_log entry). The entry is None for the risk track and for a stop."""
    before = ws.load(case_id)
    state, seen = copy.deepcopy(before), len(before["guardrail_events"])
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
    _take_notes(ws, state, component, entry)
    if component != "TERMS_INTERPRETER" and entry["accepted"]:
        _take_injection_report(before, state, component)
    _stop_if_nothing_changed(state)
    _settle(state)
    _save(ws, state, seen)
    for p in (ws.inbox_path(case_id, component), ws.events_path(case_id, component)):
        p.unlink(missing_ok=True)  # after the save: a crash here leaves a stale file, not a lost one
    _trace_handoff(ws, state, entry, stamp)
    return before, state, entry


def _take_notes(ws: Workspace, state: dict, component: str, entry: dict | None = None) -> None:
    """D56: what happened during the run, and a refused handoff, become guardrail events. Blocked terms also go to the
    restricted side, as places only. If that can't be written, nothing is saved and `accept` can be run again."""
    places = []
    for e in handoff.read_notes(ws, state["case_id"], component):
        _event(state, e["type"], e["detail"], component, e["step"])
        places += [e["detail"]] if e["type"] == "BLOCKED_TERM_IN_OUTPUT" else []
    if entry is not None and not entry["accepted"] and entry["output_hash"] is not None:
        _event(state, "HANDOFF_REJECTED", entry["rejected_reason"], component)
        found = handoff.blocked_places(entry["rejected_reason"].split("; "))
        if found:
            detail = f"handoff refused: blocked term at {', '.join(found)}"
            _event(state, "BLOCKED_TERM_IN_OUTPUT", detail, component)
            places.append(detail)
    if places:
        _report(ws, state, component, places)


def _report(ws: Workspace, state: dict, component: str, places: list[str]) -> None:
    if not report_block(state["case_id"], state["as_of"], component, state["step_count"], places,
                        base=None if ws.is_real else ws.base):
        raise DeskError("a required alert could not be written; nothing was saved, run the command again")


def _take_injection_report(before: dict, state: dict, component: str) -> None:
    """D12, D55, D71: merge what an agent reported into the one event per place. A place code or an earlier run already
    reported is not listed again."""
    reported = state["injection_locations" if component == "DOCUMENT_EXAMINER" else "injection_seen"]
    known = [(h.doc_id, {"page": h.page, "line_start": h.line_start, "line_end": h.line_end})
             for h in guard.injection_hits(state["documents"], [])]
    known += [(loc["doc_id"], loc["evidence"]) for f in ("injection_locations", "injection_seen") for loc in before.get(f, [])]
    who = "reported by the " + ("Examiner" if component == "DOCUMENT_EXAMINER" else "Verifier")
    for loc in reported:
        ev = loc["evidence"]
        if not any(doc == loc["doc_id"] and handoff.overlap(e, ev) for doc, e in known):
            _found_injection(state, f"{loc['doc_id']} page {ev['page']} {guard.lines_text(ev['line_start'], ev['line_end'])}",
                             loc["doc_id"], component, who)
            known.append((loc["doc_id"], ev))
    if component == "DOCUMENT_EXAMINER" and state["injection_suspected"] and not reported and not state["injection_detected"]:
        _found_injection(state, "no place given", None, component, who)


def _stop_if_nothing_changed(state: dict) -> None:
    """D11, D60: the same agent twice in a row and the fields it owns did not change. The first run after a send-back
    starts afresh, so one failed run can always be tried again."""
    if len(state["handoff_log"]) < 2:
        return
    last, now = state["handoff_log"][-2:]
    if last["component"] == now["component"] and last["owned_hash"] == now["owned_hash"] \
            and not (last["accepted"] and not now["accepted"]):
        _close_trade(state, "NO_STATE_CHANGE", "NO_STATE_CHANGE", f"{now['component']} ran twice and changed nothing (D11)")


# ---------------------------------------------------------------- the senior examiner's two actions

def _at_signoff(ws: Workspace, case_id: str, by: str, action: str) -> tuple[dict, str]:
    """On the real desk both need a person at a terminal (D47, D58)."""
    if ws.is_real:
        require_person(action, case_id)
    by = by.strip()
    if not by:
        raise DeskError("--by needs a name")
    state = ws.load(case_id)
    if state["case_status"] is None and ws.kill_switch_on():
        _stop(ws, state)
    if next_trade(state) != WAITING:
        raise DeskError(f"{case_id} is not waiting for a sign-off")
    return state, by


def signoff(ws: Workspace, case_id: str, by: str) -> dict:
    """D5: the senior examiner's action, never an agent's."""
    state, by = _at_signoff(ws, case_id, by, "sign-off")
    state.update(checklist_signed_off=True, signed_off_by=by, signed_off_at=f"{state['as_of']}T00:00:00Z")  # D8: simulated
    _settle(state)
    ws.save(state)
    trace.append(ws, state, "CHECKLIST_SIGNED_OFF", "COORDINATOR", agents.versions(ws, None, state["checklist_version"]),
                 fields_written=["checklist_signed_off", "signed_off_at", "signed_off_by"], detail=f"signed off by {by}")
    return state


def send_back(ws: Workspace, case_id: str, by: str, note: str) -> dict:
    """D62: the draft goes back to the Terms Interpreter with the signer's note. Its new run is the step that counts."""
    state, by = _at_signoff(ws, case_id, by, "send-back")
    note = note.strip()
    if not note:
        raise DeskError("--note needs a reason")
    seen = len(state["guardrail_events"])
    state.update(checklist_returned=True, checklist_returns=state["checklist_returns"] + [
        {"by": by, "at": f"{state['as_of']}T00:00:00Z", "note": note, "step": state["step_count"]}])
    _settle(state)
    _save(ws, state, seen)
    trace.append(ws, state, "CHECKLIST_SENT_BACK", "COORDINATOR", agents.versions(ws, None, state["checklist_version"]),
                 fields_written=["checklist_returned", "checklist_returns"], detail=f"sent back by {by}")
    return state


def _trace_handoff(ws: Workspace, state: dict, entry: dict, stamp: dict) -> None:
    trace.append(ws, state, "HANDOFF", entry["component"], stamp, step=entry["step"], fields_written=entry["fields_written"],
                 input_hash=entry["input_hash"], output_hash=entry["output_hash"], owned_hash=entry["owned_hash"],
                 accepted=entry["accepted"], detail=entry["rejected_reason"], elapsed_ms=entry["elapsed_ms"])
