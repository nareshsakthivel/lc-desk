"""Fixed routing (D42). Two tracks, two functions, no shared inputs: the risk track never changes what trade does next."""
from __future__ import annotations

import os

from coordinator.agents import AGENTS, RISK_AGENT

WAITING, DONE = "WAITING_FOR_SIGNOFF", "DONE"


def wants_rework(state: dict) -> bool:
    """D17: any DISAGREE or NEW_FINDING gives the Examiner its one rework."""
    return any(r["verdict"] != "AGREE" for r in state.get("verifier_results", []))


def verifier_on() -> bool:
    """D18: off only for the collapse test. A case closed without it shows NOT_VERIFIED on every check that needed one."""
    return os.environ.get("VERIFIER_ENABLED", "").strip().lower() != "false"


def next_trade(state: dict) -> str | None:
    """The trade component due next, WAITING, or None when the trade track is closed."""
    if state["trade_status"] == "CLOSED":
        return None
    if "checklist" not in state or state.get("checklist_returned"):
        return "TERMS_INTERPRETER"
    if not state["checklist_signed_off"]:
        return WAITING
    if "checks" not in state:
        return "DOCUMENT_EXAMINER"
    if "verifier_results" not in state:
        return "DISCREPANCY_VERIFIER" if verifier_on() else None
    if wants_rework(state) and not state.get("rework_done"):
        return "DOCUMENT_EXAMINER"
    return None


def next_risk(state: dict) -> str | None:
    return RISK_AGENT if state["risk_status"] == "OPEN" and state.get("case_status") is None else None


def next_word(state: dict) -> str:
    """The one word `next` prints: risk first, then trade. Running the tracks in parallel later changes only this."""
    if state.get("case_status") is not None:
        return DONE
    if next_risk(state):
        return RISK_AGENT
    trade = next_trade(state)
    return DONE if trade is None else AGENTS.get(trade, trade)
