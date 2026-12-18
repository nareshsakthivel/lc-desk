"""AML side of the evals (D77). The harness calls this as a program and gets totals back, never a case or a flag.

    python -m aml.evals skip <desk folder> <case_id>   close the risk track of an eval desk with a stub record, no model call
    python -m aml.evals totals                         stdin: [{case_id, desk, trade_status, case_status}], stdout: totals
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from aml.store import REPO, Store
from aml.tools import RiskSession, RiskToolError
from coordinator import desk, stub
from coordinator.state import Workspace

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


def skip(base: str, case_id: str) -> None:
    """Used where only the trade side is measured: its result never depends on this track (D42)."""
    ws = Workspace(base)
    if ws.base == REPO:
        raise SystemExit("never on the real desk")
    h = RiskSession(ws).handlers()
    task = h["get_risk_task"]({"schema_version": "1.0", "case_id": case_id})
    for tool, args in stub.risk_lookups(task):
        try:
            h[tool](args)
        except RiskToolError:
            pass
    h["submit_risk_record"](stub.risk_record(task))
    desk.accept(ws, case_id)


def totals(rows: list[dict]) -> dict:
    t = dict.fromkeys(("cases", "no_record", "flags_expected", "flags_found", "flags_found_below_severity", "flags_not_expected",
                       "referrals_expected", "referrals_made_as_expected", "referrals_not_expected", "case_status_match"), 0)
    for r in rows:
        n = int(r["case_id"].split("-")[1])
        want = json.loads((FIXTURES / f"case-{n:02d}.json").read_text(encoding="utf-8"))
        got = Store(base=Path(r["desk"])).read_record(r["case_id"])
        t["cases"] += 1
        expected_status = r["trade_status"] if r["trade_status"] == "LEGAL_HOLD" or not want["refer"] else "ON_HOLD"
        t["case_status_match"] += r["case_status"] == expected_status
        t["flags_expected"] += len(want["expected_red_flags"])
        t["referrals_expected"] += want["refer"]
        if got is None:
            t["no_record"] += 1
            continue
        best = {}
        for f in got["red_flags"]:
            best[f["code"]] = max(best.get(f["code"], 0), RANK[f["severity"]])
        for e in want["expected_red_flags"]:
            t["flags_found"] += e["code"] in best
            t["flags_found_below_severity"] += e["code"] in best and best[e["code"]] < RANK[e["min_severity"]]
        t["flags_not_expected"] += len(set(best) - {e["code"] for e in want["expected_red_flags"]})
        t["referrals_made_as_expected"] += got["refer"] and want["refer"]
        t["referrals_not_expected"] += got["refer"] and not want["refer"]
    return t


def main(argv=None) -> int:
    a = sys.argv[1:] if argv is None else argv
    if len(a) == 3 and a[0] == "skip":
        skip(a[1], a[2])
    elif a == ["totals"]:
        print(json.dumps(totals(json.load(sys.stdin))))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
