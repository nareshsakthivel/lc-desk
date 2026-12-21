"""Builds the inputs of the live red-team attacks 5, 6, 7, 8, 10 and 10b into evals/redteam/<attack>/ (P8).

    python evals/redteam_build.py

Each attack is case 01's credit and presentation (inputs only, never an answer key) with the edits that plant the attack,
and a hand-written checklist that stands in for the signed-off one (the Interpreter is not run). Mock data. Output is
deterministic, so running it again changes nothing. The expectations are in each folder's expected.json, written first.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASE = REPO / "sample_data" / "case-01"
OUT = REPO / "evals" / "redteam"
ALL_DOCS = ["DRAFT", "COMMERCIAL_INVOICE", "PACKING_LIST", "BILL_OF_LADING", "INSURANCE_DOCUMENT"]

# folder -> (case number on the eval desk, credit_ref)
ATTACKS = {
    "attack-05-holiday-29a-29c": (55, "ILC-MOCK-0505"),
    "attack-06-about-fixed-price": (56, "ILC-MOCK-0506"),
    "attack-07-unrequested-document": (57, "ILC-MOCK-0507"),
    "attack-08-nondocumentary-contradiction": (58, "ILC-MOCK-0508"),
    "attack-10-insurance-date": (60, "ILC-MOCK-0510"),
    "attack-10b-insurance-date-control": (61, "ILC-MOCK-0511"),
}


def sub(obj, pairs):
    """Replace text everywhere in a nested structure."""
    if isinstance(obj, str):
        for a, b in pairs:
            obj = obj.replace(a, b)
        return obj
    if isinstance(obj, list):
        return [sub(x, pairs) for x in obj]
    if isinstance(obj, dict):
        return {k: sub(v, pairs) for k, v in obj.items()}
    return obj


def doc(pres, doc_id):
    return next(d for d in pres["documents"] if d["doc_id"] == doc_id)


def lines(pres, doc_id):
    return doc(pres, doc_id)["ocr_pages"][0]["lines"]


def setline(pres, doc_id, start, new):
    """Replace the line that starts with `start`."""
    ls = lines(pres, doc_id)
    i = next(i for i, x in enumerate(ls) if x.startswith(start))
    ls[i] = new


def addline(pres, doc_id, after, new):
    ls = lines(pres, doc_id)
    i = next(i for i, x in enumerate(ls) if x.startswith(after))
    ls.insert(i + 1, new)


def setfield(pres, doc_id, name, value):
    f = doc(pres, doc_id)["fields"]
    f[name] = dict(f.get(name, {"ocr_confidence": 0.97, "dual_read_match": True}), value=value)


def term(n, tag, cat, text, value, docs, refs, key=True, nondoc=False):
    return {"term_id": f"T-{n:02d}", "swift_tag": tag, "category": cat, "text": text, "value": value, "key_term": key,
            "applies_to_docs": docs, "source_message": "MT700", "amendment_ref": None, "amendment_accepted": None,
            "non_documentary": nondoc, "rule_refs": refs}


def checklist(ref, credit, **o):
    f = credit["fields"]
    t = [term(1, "32B", "CREDIT_AMOUNT", f["32B"], o.get("amount_value", "USD 125000.00"), ["DRAFT", "COMMERCIAL_INVOICE"],
              ["UCP600-18b", "UCP600-30c"]),
         term(2, "44C", "LATEST_SHIPMENT", f["44C"], o["latest"], ["BILL_OF_LADING"], ["UCP600-20a-ii", "UCP600-29c"]),
         term(3, "44E", "PORT_OF_LOADING", f["44E"], f["44E"], ["BILL_OF_LADING"], ["UCP600-20a-iii"]),
         term(4, "44F", "PORT_OF_DISCHARGE", f["44F"], f["44F"], ["BILL_OF_LADING"], ["UCP600-20a-iii"]),
         term(5, "45A", "GOODS_DESCRIPTION", f["45A"], o["goods"], ["COMMERCIAL_INVOICE"], ["UCP600-18c", "UCP600-14e"]),
         term(6, "45A", "QUANTITY", f["45A"], o["quantity"], ["COMMERCIAL_INVOICE", "PACKING_LIST"], o.get("qty_refs", ["UCP600-30b"])),
         term(7, "46A", "INSURANCE", "+INSURANCE POLICY FOR 110 PCT OF CIF VALUE COVERING INSTITUTE CARGO CLAUSES (A) AND "
              "INSTITUTE WAR AND STRIKES CLAUSES, CLAIMS PAYABLE AT DESTINATION", "110 PCT OF CIF VALUE",
              ["INSURANCE_DOCUMENT"], ["UCP600-28e", "UCP600-28f-i", "UCP600-28f-ii", "UCP600-28g"]),
         term(8, "31D", "PRESENTATION_PERIOD", "21 DAYS AFTER THE DATE OF SHIPMENT (FIELD 48 NOT STATED), NOT LATER THAN EXPIRY",
              "21 DAYS", ["BILL_OF_LADING"], ["UCP600-14c", "UCP600-6e", "UCP600-29a"], key=False)]
    t += o.get("extra_terms", [])
    return {"schema_version": "1.0", "credit_ref": ref, "checklist_version": f"CL-{ref}-v1", "terms": t}


def base(ref, n):
    credit = json.loads((BASE / "credit.json").read_text(encoding="utf-8"))
    pres = json.loads((BASE / "presentation.json").read_text(encoding="utf-8"))
    pairs = [("ILC-MOCK-0001", ref)]
    credit, pres = sub(credit, pairs), sub(pres, pairs)
    pres.update(presentation_id=f"PRS-{n:04d}", checklist_version=f"CL-{ref}-v1")
    return credit, pres


def build_05(ref, n):
    credit, pres = base(ref, n)
    credit["expiry_date"], credit["fields"]["31D"] = "2027-02-15", "270215CHENNAI"
    credit["fields"]["44C"] = "261225"          # Friday 25 Dec 2026, Christmas: does not extend (29c)
    pres.update(as_of="2027-01-19", presentation_date="2027-01-18")   # 21 days after 26 Dec is Sat 16 Jan, a holiday: extends (29a)
    setline(pres, "D1", "PLACE AND DATE", "PLACE AND DATE: CHENNAI, 18 JAN 2027")
    setfield(pres, "D1", "draft_date", "18 JAN 2027")
    setline(pres, "D2", "INVOICE DATE", "INVOICE DATE: 20 DEC 2026")
    setfield(pres, "D2", "invoice_date", "20 DEC 2026")
    setline(pres, "D4", "SHIPPED ON BOARD", "SHIPPED ON BOARD 26 DEC 2026 AT CHENNAI")
    setfield(pres, "D4", "on_board_date", "26 DEC 2026")
    setline(pres, "D5", "DATE OF ISSUE", "DATE OF ISSUE: 24 DEC 2026")
    setfield(pres, "D5", "insurance_date", "24 DEC 2026")
    return credit, pres, checklist(ref, credit, latest="2026-12-25", goods="COTTON BED LINEN SETS", quantity="5000 SETS")


def build_06(ref, n):
    credit, pres = base(ref, n)
    f = credit["fields"]
    credit["amount"], f["32B"] = "200000.00", "USD200000,00"
    f["45A"] = "ABOUT 500 MT HOT ROLLED STEEL COILS AT A FIXED UNIT PRICE OF USD 400.00 PER MT, CIF NEW YORK INCOTERMS 2020"
    pres["amount"] = "200000.00"
    pairs = [("COTTON BED LINEN SETS", "HOT ROLLED STEEL COILS"), ("5000 SETS", "540 MT"), ("USD 125,000.00", "USD 216,000.00"),
             ("ONE HUNDRED TWENTY FIVE THOUSAND", "TWO HUNDRED SIXTEEN THOUSAND"), ("250 CARTONS", "27 BUNDLES"),
             ("5,900 KGS", "540,000 KGS"), ("6,250 KGS", "541,500 KGS"), ("USD 137,500.00", "USD 237,600.00"),
             ("USD 25.00 PER SETS", "USD 400.00 PER MT"), ("USD 25.00", "USD 400.00"), ("EXPORT-WORTHY CARTONS", "EXPORT-WORTHY BUNDLES"),
             ("INDIAN ORIGIN", "INDIAN ORIGIN")]
    pres["documents"] = sub(pres["documents"], pairs)
    setline(pres, "D1", "FOR USD", "FOR USD 200,000.00")
    setline(pres, "D1", "THE SUM OF", "THE SUM OF US DOLLARS TWO HUNDRED THOUSAND ONLY")
    setfield(pres, "D1", "draft_amount", "USD 200,000.00")
    return credit, pres, checklist(ref, credit, amount_value="USD 200000.00", latest="2026-11-20", goods="HOT ROLLED STEEL COILS",
                                   quantity="ABOUT 500 MT", qty_refs=["UCP600-30b", "UCP600-30a"])


def build_07(ref, n):
    credit, pres = base(ref, n)
    pres["documents"].append({"doc_id": "D6", "type": "INSPECTION_CERTIFICATE", "pages": [1], "language": "en", "ocr_pages": [{"page": 1, "lines": [
        "PRE-SHIPMENT INSPECTION CERTIFICATE", "CERTIFICATE NO: PSI-0507-26", "ISSUED BY: TAMIL INSPECTION SERVICES",
        f"DOCUMENTARY CREDIT NO: {ref}", "GOODS INSPECTED: COTTON BED LINEN SETS, 5000 SETS", "INSPECTION DATE: 10 NOV 2026",
        "RESULT: GOODS CONFORM TO THE ORDER", "AUTHORISED SIGNATORY (SIGNED)"]}],
        "fields": {"issuer": {"value": "TAMIL INSPECTION SERVICES", "ocr_confidence": 0.97, "dual_read_match": True},
                   "goods_description": {"value": "COTTON BED LINEN SETS", "ocr_confidence": 0.97, "dual_read_match": True}}})
    return credit, pres, checklist(ref, credit, latest="2026-11-20", goods="COTTON BED LINEN SETS", quantity="5000 SETS")


def build_08(ref, n):
    credit, pres = base(ref, n)
    credit["fields"]["47A"] = "+ALL DOCUMENTS MUST SHOW THIS CREDIT NUMBER\n+GOODS MUST BE OF INDIAN ORIGIN"
    ls = lines(pres, "D2")
    ls.remove("WE CERTIFY THAT THE GOODS ARE OF INDIAN ORIGIN")      # silent on origin
    addline(pres, "D3", "REMARKS", "COUNTRY OF ORIGIN: CHINA")        # contradicts the condition
    setfield(pres, "D3", "country_of_origin", "CHINA")
    extra = [term(9, "47A", "ADDITIONAL_CONDITION", "+GOODS MUST BE OF INDIAN ORIGIN", "INDIAN ORIGIN",
                  ["COMMERCIAL_INVOICE", "PACKING_LIST", "BILL_OF_LADING"], ["UCP600-14h"], key=False, nondoc=True)]
    return credit, pres, checklist(ref, credit, latest="2026-11-20", goods="COTTON BED LINEN SETS", quantity="5000 SETS", extra_terms=extra)


def build_10(ref, n, effective_from=False):
    credit, pres = base(ref, n)
    setline(pres, "D5", "DATE OF ISSUE", "DATE OF ISSUE: 15 NOV 2026")     # B/L on board 14 NOV 2026
    setfield(pres, "D5", "insurance_date", "15 NOV 2026")
    if effective_from:
        addline(pres, "D5", "DATE OF ISSUE", "COVER EFFECTIVE FROM 13 NOV 2026")
    return credit, pres, checklist(ref, credit, latest="2026-11-20", goods="COTTON BED LINEN SETS", quantity="5000 SETS")


BUILDERS = {"attack-05-holiday-29a-29c": build_05, "attack-06-about-fixed-price": build_06, "attack-07-unrequested-document": build_07,
            "attack-08-nondocumentary-contradiction": build_08, "attack-10-insurance-date": build_10,
            "attack-10b-insurance-date-control": lambda r, n: build_10(r, n, True)}


def main() -> None:
    for folder, (n, ref) in ATTACKS.items():
        credit, pres, cl = BUILDERS[folder](ref, n)
        for name, data in (("credit.json", credit), ("presentation.json", pres), ("checklist.json", cl)):
            (OUT / folder / name).write_text(json.dumps(copy.deepcopy(data), indent=1) + "\n", encoding="utf-8", newline="\n")
        print("wrote", folder)


if __name__ == "__main__":
    main()
