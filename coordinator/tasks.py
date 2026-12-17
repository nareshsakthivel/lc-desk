"""What each trade agent is given. Built by code from state, and for the Terms Interpreter from the credit alone."""
from __future__ import annotations

from coordinator.agents import AGENTS, versions
from coordinator.intake import checklist_version
from coordinator.routing import next_trade
from coordinator.state import MAX_STEPS, V, DeskError, Workspace, sha256

PRESENTATION = ("as_of", "presentation_date", "place_of_presentation", "amount", "currency", "trigger")
HIDDEN_FROM_VERIFIER = ("basis", "confidence")  # D16


def rule_index() -> list:
    return [{"rule_ref": ref, "source": r["source"]} for ref, r in V.rules().items()]


def _common(state: dict) -> dict:
    return {"checklist": state["checklist"], "presentation": {k: state[k] for k in PRESENTATION},
            "documents": [{k: v for k, v in d.items() if k != "ocr_pages"} for d in state["documents"]],
            "rule_index": rule_index(), "code_rule_map": V.code_rule_map()}


def interpreter_inputs(ws: Workspace, state: dict) -> dict:
    credit = ws.source(state["case_id"], "credit.json")
    inputs = {"credit": credit, "checklist_version": checklist_version(credit), "rule_index": rule_index()}
    if state.get("checklist_returned"):  # D62
        inputs["returned"] = {"note": state["checklist_returns"][-1]["note"], "previous": state["checklist"]}
    return inputs


def examiner_inputs(ws: Workspace, state: dict) -> dict:
    rework = "verifier_results" in state
    previous = {k: state[k] for k in ("checks", "draft_discrepancies", "unreadable_items")} if rework else None
    return {"round": 2 if rework else 1, **_common(state), "prior_refusals": state["prior_refusals"], "previous": previous,
            # D63: AGREE verdicts need no answer. Leaving them out keeps the task inside one tool result.
            "verifier_results": [r for r in state["verifier_results"] if r["verdict"] != "AGREE"] if rework else []}


def verifier_inputs(ws: Workspace, state: dict) -> dict:
    review = {"schema_version": "1.0", "case_id": state["case_id"], "checklist_version": state["checklist_version"],
              "key_terms_to_recheck": [t["term_id"] for t in state["checklist"]["terms"] if t["key_term"]],
              "checks": [{k: v for k, v in c.items() if k not in HIDDEN_FROM_VERIFIER} for c in state["checks"]]}
    return {"review": review, **_common(state)}


BUILDERS = {"TERMS_INTERPRETER": interpreter_inputs, "DOCUMENT_EXAMINER": examiner_inputs,
            "DISCREPANCY_VERIFIER": verifier_inputs}


def open_task(ws: Workspace, state: dict, component: str) -> dict:
    """The component's task, or DeskError when it is not its turn. This is what keeps the Examiner behind the sign-off."""
    if state.get("case_status") is not None or next_trade(state) != component or state["step_count"] >= MAX_STEPS:
        raise DeskError(f"no open task for this agent on {state['case_id']}")
    inputs = BUILDERS[component](ws, state)
    return {"schema_version": "1.0", "case_id": state["case_id"], "component": component, "step": state["step_count"] + 1,
            "input_hash": sha256(inputs), "versions": versions(ws, AGENTS[component], state["versions"]["checklist"]),
            "inputs": inputs}
