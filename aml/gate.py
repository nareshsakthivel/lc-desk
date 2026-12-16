"""The one AML gate (D34): trade code's only access to the AML side.

get_hold(case_id) -> bool. True means the case goes ON_HOLD with no reason shown. Nothing else ever crosses.

    hold = (record says refer: true  OR  an alert exists)  AND  not released
    no record and no alert  ->  True   (fail closed, D33: an unscreened case is never worked)

The Coordinator asks only after the risk branch has finished (D32), so in normal runs a record or an alert exists.
"""
from __future__ import annotations

from aml.store import Store, StoreError


def get_hold(case_id: str, store: Store | None = None) -> bool:
    store = store or Store()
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
