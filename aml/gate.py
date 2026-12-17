"""The one AML gate (D34, D45, D56): trade code's only access to the AML side. Three functions, and only a bool comes back.

get_hold(case_id)                        True: the case goes ON_HOLD with no reason shown.
    hold = (record says refer: true  OR  an alert exists)  AND  not released
    no record and no alert  ->  True   (fail closed, D33: an unscreened case is never worked)
risk_track(case_id, event, run, as_of)   True: the risk track is closed.
    OPENED      a new case: anything an earlier run left is archived                     -> False
    RUN_ENDED   is there a valid record from this run? Changes nothing                   -> True / False
    RUN_FAILED  the run ended without one. Logged; on run 3 an analyst alert is written  -> True on run 3, else False
report_block(case_id, ..., places)       True: the AML side has noted that a blocked term was stopped on the trade side.
    Kept apart from the D33 alerts, because those set a hold and this must not: a word an agent copied from a document says
    nothing about the case.

The Coordinator asks get_hold only after the risk track has closed (D32). True from risk_track says only that it ended:
a clean result, a referral and a third failure all look the same.
"""
from __future__ import annotations

from aml.store import Store, StoreError
from coordinator.state import MAX_RISK_RUNS, V

EVENTS = ("OPENED", "RUN_ENDED", "RUN_FAILED")


def get_hold(case_id: str, store: Store | None = None, base=None) -> bool:
    store = store or Store(base=base)
    try:
        if store.is_released(case_id):
            return False
        if store.has_alert(case_id):
            return True
        record = store.read_record(case_id)
    except (StoreError, OSError, ValueError):
        return True
    if record is None:
        return True
    return record.get("refer") is not False


def _finished(store: Store, case_id: str, run: int) -> bool:
    try:
        record, trace = store.read_record(case_id), store.read_trace(case_id)
    except (OSError, ValueError):
        return False
    ended = [t for t in trace if t["event"] == "RUN_END"]
    return record is not None and not V.rejected(V.validate("risk_output", record)) and bool(ended) and ended[-1]["step"] == run


def risk_track(case_id: str, event: str, run: int, as_of: str, store: Store | None = None, base=None) -> bool:
    if event not in EVENTS:
        raise ValueError(f"unknown event {event!r}")
    store = store or Store(base=base)
    if event == "OPENED":
        store.archive_case(case_id)
        return False
    if _finished(store, case_id, run):
        return True
    if event == "RUN_ENDED":
        return False
    store.append_trace({"schema_version": "1.0", "case_id": case_id, "step": run, "event": "RUN_FAILED", "tool": None,
                        "summary": "run ended without a valid record", "elapsed_ms": 0})
    if run < MAX_RISK_RUNS:
        return False
    store.write_alert({"schema_version": "1.0", "case_id": case_id, "as_of": as_of, "alert_type": "RISK_REVIEW_FAILED",
                       "attempts": MAX_RISK_RUNS})
    return True


def report_block(case_id: str, as_of: str, component: str, step: int, places: list[str], store: Store | None = None,
                 base=None) -> bool:
    store = store or Store(base=base)
    try:
        store.append_block({"schema_version": "1.0", "case_id": case_id, "as_of": as_of, "alert_type": "BLOCKED_TERM",
                            "component": component, "step": step, "places": list(places)})
    except (StoreError, OSError):
        return False
    return True
