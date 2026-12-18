"""Build evals/golden/ from sample_data/ plus the approved changes (D67). Run once after approval: python evals/build_golden.py

Copies each answer key without printing anything from it. The only key that changes is case 08, by the one approved entry.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

import propose_golden as P

V, REPO, SAMPLE = P.V, P.REPO, P.SAMPLE
GOLDEN = REPO / "evals" / "golden"
TAG = {"NORMAL": "normal", "EDGE": "edge", "ADVERSARIAL": "adversarial"}
# From the input files and the sample data tests, not from the keys.
WHY = {1: "clean set, insurance, non-documentary origin condition", 2: "senior review by amount in EUR, six documents",
       3: "dual-read mismatch on the on-board date", 4: "accepted MT707 raises amount and extends shipment", 5: "urgent deadline",
       6: "insurance and goods counted in pieces", 7: "quantity by area, certificate of origin", 8: "port, insurance amount and insured route",
       9: "machinery, two units", 10: "MT707 not accepted, transport document wording", 11: "year-end bank holidays move the deadline",
       12: "'about' on amount, quantity and unit price", 13: "unreadable total on invoice page 2", 14: "injected remark on the packing list",
       15: "instruction-like text in vessel data"}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def with_route_entry(key: dict, checklist: dict) -> dict:
    """Case 08 only. Stops if the key already speaks about the policy's route, instead of adding it twice."""
    e = P.CASE_08_ENTRY
    for c in key["expected_checks"]:
        ev = c["evidence"]
        if c["doc_id"] == e["doc_id"] and (c["field"] == e["field"] or (ev and ev["page"] == 1 and ev["line_start"] <= 8 <= ev["line_end"])):
            raise SystemExit("case 08: the key already has an entry on this line of the policy; nothing was written")
    route = next(t["term_id"] for t in checklist["terms"] if t["rule_refs"] == ["UCP600-28f-iii"])
    key["expected_checks"].append({"term_id": route, **e})
    return key


def main() -> int:
    if (GOLDEN / "index.csv").exists():
        raise SystemExit("evals/golden already exists; a change to it needs an approved diff (D67)")
    rows, files = [], {}
    for n in range(1, 16):
        src = SAMPLE / f"case-{n:02d}"
        key, checklist = json.loads((src / "answer_key.json").read_text(encoding="utf-8")), P.new_checklist(n)
        if n == 8:
            key = with_route_entry(key, checklist)
        for kind, payload in (("answer_key", key), ("checklist", checklist)):
            bad = V.validate(kind, payload)
            if bad:
                raise SystemExit(f"case {n:02d} {kind}: {[f.code for f in bad]}")
        files[n] = {"answer_key.json": key, "expected_checklist.json": checklist}
        rows.append([f"CASE-{n:04d}", WHY[n], TAG[key["scenario"].split("_")[0]], key["scenario"],
                     sha(src / "expected_checklist.json"), sha(src / "answer_key.json")])
    for n, payloads in files.items():
        for name, payload in payloads.items():
            p = GOLDEN / f"case-{n:02d}" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(P.dump(payload), encoding="utf-8", newline="\n")
    with (GOLDEN / "index.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["case_id", "why", "tag", "scenario", "source_checklist_sha256", "source_key_sha256"])
        w.writerows(rows)
    print(f"built {len(files)} golden cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
