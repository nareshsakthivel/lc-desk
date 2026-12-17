"""review_queue.json: one record per closed case, for a person to work from (D32, D57). The Coordinator is the only writer."""
from __future__ import annotations

import json

from coordinator.state import V, DeskError, Workspace, safe_message, write_json

PRECEDENCE = ("LEGAL_HOLD", "ON_HOLD", "NEEDS_MANUAL", "URGENT", "SENIOR_REVIEW", "READY_FOR_EXAMINER")  # D7


def read(ws: Workspace) -> list[dict]:
    p = ws.queue_path
    return json.loads(p.read_text(encoding="utf-8"))["cases"] if p.exists() else []


def _write(ws: Workspace, cases: list[dict]) -> None:
    # An unknown deadline sorts before every known one: it may be today.
    cases = sorted(cases, key=lambda c: (PRECEDENCE.index(c["case_status"]), c["deadline"] or "", c["case_id"]))
    queue = {"schema_version": "1.0", "cases": cases}
    bad = [f for f in V.validate("review_queue", queue) if f.severity == V.ERROR]
    if bad:
        raise DeskError("queue not written: " + "; ".join(safe_message(f) for f in bad[:3]))
    write_json(ws.queue_path, queue)


def publish(ws: Workspace, out: dict) -> None:
    _write(ws, [c for c in read(ws) if c["case_id"] != out["case_id"]] + [out])


def withdraw(ws: Workspace, case_id: str) -> None:
    """A case that is started again leaves the queue until it is finished, so nobody works from an old result."""
    cases = read(ws)
    if any(c["case_id"] == case_id for c in cases):
        _write(ws, [c for c in cases if c["case_id"] != case_id])
