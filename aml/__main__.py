"""python -m aml release CASE-0001 --by "<name>"    ends a hold (D15, D33, D58). An AML analyst runs it, never Claude.

It writes on the AML side only. The next `python -m coordinator next` on the case asks the gate again and publishes it
without the hold. It prints no reason and no record content.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aml.store import REPO, Store, StoreError
from coordinator.console import require_person
from coordinator.state import DeskError


def release(store: Store, case_id: str, by: str) -> None:
    """Refused unless there is a hold to end: a referral, or the alert after three failed runs."""
    by = by.strip()
    if not by:
        raise DeskError("--by needs a name")
    try:
        record, alert = store.read_record(case_id), store.read_alert(case_id)
        released = store.is_released(case_id)
    except (StoreError, OSError, ValueError):
        raise DeskError(f"can't read the file for {case_id}") from None
    if released:
        raise DeskError(f"{case_id} is already released")
    if alert is None and (record is None or record.get("refer") is False):
        raise DeskError(f"{case_id} has no hold to release")
    store.write_release(case_id, by, (alert or record)["as_of"])  # D8: the simulated date, never the clock


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m aml", description="LC Examination Desk: AML side, for the AML analyst only")
    ap.add_argument("--base-dir", default=str(REPO), help="plumbing tests only: another desk's folder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("release", help="end the hold on a case")
    p.add_argument("case")
    p.add_argument("--by", required=True, metavar="NAME")
    a = ap.parse_args(argv)
    base = Path(a.base_dir).resolve()
    real = base == REPO
    try:
        if real:
            require_person("release", a.case)
        release(Store(base=None if real else base), a.case, a.by)
    except DeskError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(f"released {a.case}; run python -m coordinator next {a.case} to publish it again")
    return 0


if __name__ == "__main__":
    sys.exit(main())
