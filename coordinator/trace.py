"""traces/<case_id>.jsonl: trade handoffs only (D24, D39). A line with a blocked term is refused, never written."""
from __future__ import annotations

import json

from coordinator.state import V, DeskError, Workspace, safe_message


def append(ws: Workspace, state: dict, event: str, component: str, versions: dict, *, step=None, fields_written=(),
           input_hash=None, output_hash=None, owned_hash=None, accepted=None, detail=None, elapsed_ms=0) -> None:
    line = {"schema_version": "1.0", "case_id": state["case_id"], "step": state["step_count"] if step is None else step,
            "event": event, "component": component, "fields_written": list(fields_written), "input_hash": input_hash,
            "output_hash": output_hash, "owned_hash": owned_hash, "accepted": accepted, "detail": detail,
            "versions": versions, "elapsed_ms": elapsed_ms}
    bad = [f for f in V.validate("trace", line) if f.severity == V.ERROR]
    if bad:
        raise DeskError("trace line refused: " + "; ".join(safe_message(f) for f in bad[:3]))
    ws.traces_dir.mkdir(parents=True, exist_ok=True)
    with (ws.traces_dir / f"{state['case_id']}.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
