"""python -m coordinator start|next|accept|signoff|send-back CASE-0001, and sync-agents."""
from __future__ import annotations

import argparse
import os
import json
import sys

from coordinator import agents, desk
from coordinator.state import REPO, DeskError, Workspace


def _show(value) -> str:
    if isinstance(value, list):
        return f"[{len(value)} items]"
    if isinstance(value, dict):
        return f"{{{', '.join(f'{k}: {len(v)} items' if isinstance(v, list) else k for k, v in value.items())}}}"
    return json.dumps(value, ensure_ascii=False)


def diff(before: dict, after: dict) -> list[str]:
    """Changed top-level fields. handoff_log is left out: its new entry is printed in full."""
    out = []
    for k in [*after, *(k for k in before if k not in after)]:
        if k == "handoff_log" or before.get(k) == after.get(k):
            continue
        out.append(f"  {'+' if k not in before else '~'} {k}: "
                   + (f"{_show(before[k])} -> " if k in before else "") + _show(after.get(k)))
    return out


def report(before: dict, after: dict, entry: dict | None) -> None:
    print("state diff:")
    print("\n".join(diff(before, after)) or "  (no change)")
    if entry is not None:
        print("handoff_log entry:")
        print(json.dumps(entry, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m coordinator", description="LC Examination Desk: Case Coordinator (code, no model)")
    ap.add_argument("--base-dir", default=str(REPO), help="plumbing tests only: keep state, traces and the risk side elsewhere")
    ap.add_argument("--no-verifier", action="store_true", help="collapse test only: skip the Discrepancy Verifier (D18)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, text in (("start", "run Intake and open both tracks"), ("next", "print the agent to run, WAITING_FOR_SIGNOFF or DONE"),
                       ("accept", "take the waiting submission"), ("signoff", "senior examiner signs the checklist off"),
                       ("send-back", "senior examiner sends the draft checklist back with a note")):
        p = sub.add_parser(name, help=text)
        p.add_argument("case")
        if name == "accept":
            p.add_argument("--failed", action="store_true", help="the agent's run ended without a submission")
        if name in ("signoff", "send-back"):
            p.add_argument("--by", required=True, metavar="NAME")
        if name == "send-back":
            p.add_argument("--note", required=True, help="what the new draft must change")
    sub.add_parser("sync-agents", help="copy the model ID from coordinator/config.json into the agent files")
    a = ap.parse_args(argv)
    if a.no_verifier:
        os.environ["VERIFIER_ENABLED"] = "false"
    ws = Workspace(a.base_dir)
    try:
        if a.cmd == "start":
            state = desk.start(ws, a.case)
            report({}, state, state["handoff_log"][0])
        elif a.cmd == "next":
            print(desk.next_step(ws, a.case))
        elif a.cmd == "accept":
            report(*desk.accept(ws, a.case, a.failed))
        elif a.cmd == "signoff":
            desk.signoff(ws, a.case, a.by)
            print(f"checklist signed off for {a.case}")
        elif a.cmd == "send-back":
            state = desk.send_back(ws, a.case, a.by, a.note)
            print(f"checklist sent back for {a.case}; " + ("no steps left, the case goes to a person" if state["status_reason"]
                                                           else "run next to start the new draft"))
        else:
            print("updated: " + (", ".join(agents.sync()) or "nothing, all agent files already match"))
    except DeskError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
