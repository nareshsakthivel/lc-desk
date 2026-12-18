"""Proposed golden and mock data changes (D67), written as files and diffs for the product owner. Changes nothing else.

    python evals/propose_golden.py     writes evals/runs/proposal/

Reads credits, presentations and expected checklists. Never opens an answer key: the one proposed key entry (case 08) is
only printed here, and is added by evals/build_golden.py after approval.
"""
from __future__ import annotations

import copy
import difflib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "schemas")]
import validate as V  # noqa: E402

OUT = REPO / "evals" / "runs" / "proposal"
SAMPLE = REPO / "sample_data"
ITEMS = {"SETS", "PCS", "UNITS", "PAIRS"}                   # counted one by one: Art 30b can't apply
MEASURES = {"MT", "KGS", "SQM"}                             # weight or area: it can

# Approved in principle with the P7 plan: the policy for Chennai does not fit goods loaded at Nhava Sheva.
CASE_08_ENTRY = {
    "doc_id": "D5", "field": "insured_route", "found": "FROM CHENNAI TO OAKLAND", "expected": "FROM NHAVA SHEVA, WHERE THE B/L SHOWS LOADING",
    "expected_status": "DISCREPANT", "discrepancy_code": "DATA_CONFLICT", "rule_ref": "UCP600-14d", "accepted_rule_refs": ["UCP600-14d"],
    "evidence": {"page": 1, "line_start": 8, "line_end": 8}, "override_reason": None}


def load(n: int, name: str) -> dict:
    return json.loads((SAMPLE / f"case-{n:02d}" / name).read_text(encoding="utf-8"))


def dump(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def quantity(goods: str) -> tuple[str, str]:
    about, number, unit = re.match(r"(ABOUT )?(\d+) ([A-Z]+)", goods).groups()
    if about:
        return f"ABOUT {number} {unit}; 10% EITHER WAY (UCP600-30a), SO THE 5% TOLERANCE OF UCP600-30b CANNOT APPLY", "UCP600-30a"
    if unit in ITEMS:
        return f"{number} {unit}; 5% TOLERANCE OF UCP600-30b CANNOT APPLY (INDIVIDUAL ITEMS)", "UCP600-30b"
    assert unit in MEASURES, unit
    return f"{number} {unit}; 5% TOLERANCE OF UCP600-30b CAN APPLY ({'AREA' if unit == 'SQM' else 'WEIGHT'})", "UCP600-30b"


def new_checklist(n: int) -> dict:
    credit, old = load(n, "credit.json"), load(n, "expected_checklist.json")
    f, cl = credit["fields"], copy.deepcopy(old)
    cl["versions"]["rules"] = "R-0.2"
    goods = next(t for t in cl["terms"] if t["category"] == "GOODS_DESCRIPTION")

    def add(tag, cat, text, value, docs, rules, key):
        cl["terms"].append({**{k: None for k in goods}, "term_id": f"T-{len(cl['terms']) + 1:02d}", "swift_tag": tag, "category": cat,
                            "text": text, "value": value, "key_term": key, "applies_to_docs": docs, "source_message": "MT700",
                            "non_documentary": False, "rule_refs": rules})

    for t in cl["terms"]:
        if t["category"] == "PRESENTATION_PERIOD":
            t.update(text="FIELD 48 NOT STATED IN THE CREDIT", value="21 DAYS AFTER SHIPMENT (DEFAULT), NEVER AFTER EXPIRY",
                     applies_to_docs=["BILL_OF_LADING"], rule_refs=["UCP600-14c", "UCP600-6e", "UCP600-29a"])
        if t["non_documentary"] and "ORIGIN" in t["text"]:
            t.update(applies_to_docs=goods["applies_to_docs"], rule_refs=["UCP600-14h", "UCP600-14d"])
    value, rule = quantity(goods["text"])
    add("45A", "QUANTITY", goods["text"], value, ["COMMERCIAL_INVOICE", "PACKING_LIST", "BILL_OF_LADING"], [rule], True)
    bank, method = f["41D"].rsplit(" BY ", 1)
    name, place = bank.rsplit(", ", 1)
    add("41D", "OTHER", f["41D"], f"{name}; {place}; BY {method}", ["DRAFT"], ["UCP600-6d"], False)
    if any(t["category"] == "INSURANCE" for t in cl["terms"]):
        add("46A", "INSURANCE", f"44E {f['44E']}; 44F {f['44F']}", f"FROM {f['44E']} TO {f['44F']}", ["INSURANCE_DOCUMENT"], ["UCP600-28f-iii"], True)
    return cl


def new_presentation(n: int) -> dict:
    p = copy.deepcopy(load(n, "presentation.json"))
    for d in p["documents"]:
        lines = d["ocr_pages"][-1]["lines"]                 # at the end, so no line number in an answer key moves
        if d["type"] in ("COMMERCIAL_INVOICE", "PACKING_LIST"):
            lines.append("PRESENTED IN 3 FOLDS: 1 ORIGINAL AND 2 COPIES")
        if d["type"] == "INSURANCE_DOCUMENT":
            assured = next(x for x in lines if x.startswith("ASSURED: "))[9:]
            lines.append(f"ENDORSED IN BLANK BY {assured} (SIGNED)")
    return p


def main() -> int:
    diffs = {"golden_checklists": [], "mock_data": []}
    for n in range(1, 16):
        for name, kind, change, where in (("expected_checklist.json", "checklist", new_checklist, "golden_checklists"),
                                          ("presentation.json", "input", new_presentation, "mock_data")):
            old, new = load(n, name), change(n)
            assert dump(old) == (SAMPLE / f"case-{n:02d}" / name).read_text(encoding="utf-8"), "file is not in the layout dump() writes"
            assert V.validate(kind, new) == [], (n, name, [str(x) for x in V.validate(kind, new)])
            p = OUT / f"case-{n:02d}" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(dump(new), encoding="utf-8", newline="\n")
            rel = f"sample_data/case-{n:02d}/{name}"
            diffs[where] += difflib.unified_diff(dump(old).splitlines(True), dump(new).splitlines(True), rel, rel + " (proposed)", n=1)
    for where, text in diffs.items():
        (OUT / f"{where}.diff").write_text("".join(text), encoding="utf-8", newline="\n")
        added, gone = (sum(1 for x in text if x.startswith(c) and not x.startswith(c * 3)) for c in "+-")
        print(f"{where}.diff: +{added} -{gone} lines")
    (OUT / "case_08_key_entry.json").write_text(dump(CASE_08_ENTRY), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
