"""Generator for schemas/examples/ (3 valid + 3 invalid payloads per schema, plus each folder's _expected.json).

Rerun from the repo root: python tests/gen_examples.py schemas/examples && python schemas/validate.py --selftest
"""
import copy
import json
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
EX = {}  # name -> list of (filename, payload, expectation)


def put(name, fname, payload, exp=None):
    EX.setdefault(name, []).append((fname, payload, exp or {}))


def mut(base, fn):
    p = copy.deepcopy(base)
    fn(p)
    return p


V_CODE = {"model": "code", "prompt": "", "checklist": "CL-ILC-MOCK-0001-v2", "rules": "R-0.1", "schema": "1.0"}
V_STUB = dict(V_CODE, model="stub", prompt="examiner-v1")
V_INTERP = dict(V_CODE, model="stub", prompt="interpreter-v1", checklist="")
V_VERIF = dict(V_CODE, model="stub", prompt="verifier-v1")
V_RISK = dict(V_CODE, model="stub", prompt="risk-v1", checklist="")
HASH = "3f5a0c9e7b2d4e6f8a1b3c5d7e9f0a2b4c6d8e0f1a3b5c7d9e1f3a5b7c9d1e3f"


def f(value, conf=0.97, match=True):
    return {"value": value, "ocr_confidence": conf, "dual_read_match": match}


# ------------------------------------------------------------------ documents
DOC_INV = {
    "doc_id": "D1", "type": "COMMERCIAL_INVOICE", "pages": [1], "language": "en",
    "ocr_pages": [{"page": 1, "lines": [
        "COMMERCIAL INVOICE NO. BHF-2026-114", "DATE: 2026-11-20",
        "SELLER: BLUE HERON FIBRES INC, SAVANNAH, US", "BUYER: SURYA TEXTILE MILLS PVT LTD, CHENNAI, IN",
        "CREDIT NO. ILC-MOCK-0001", "GOODS: 50,000 KG RAW COTTON, GRADE A",
        "UNIT PRICE: USD 2.50 PER KG CIF CHENNAI", "TOTAL: USD 125,000.00"]}],
    "fields": {"invoice_amount": f("125000.00"), "currency": f("USD", 0.99),
               "goods_description": f("50,000 KG RAW COTTON, GRADE A", 0.95), "unit_price": f("2.50", 0.96)}}
DOC_BL = {
    "doc_id": "D2", "type": "BILL_OF_LADING", "pages": [1], "language": "en",
    "ocr_pages": [{"page": 1, "lines": [
        "BILL OF LADING NO. CTL-88213", "SHIPPER: BLUE HERON FIBRES INC", "CONSIGNEE: TO ORDER OF MOCK COAST BANK",
        "NOTIFY: SURYA TEXTILE MILLS PVT LTD, CHENNAI", "VESSEL: MV CORAL TERN", "PORT OF LOADING: SAVANNAH",
        "PORT OF DISCHARGE: CHENNAI", "SHIPPED ON BOARD 2026-11-18", "CLEAN ON BOARD", "3/3 ORIGINALS"]}],
    "fields": {"port_of_loading": f("SAVANNAH", 0.98), "port_of_discharge": f("CHENNAI", 0.98),
               "on_board_date": f("2026-11-18", 0.96)}}
DOC_INS = {
    "doc_id": "D3", "type": "INSURANCE_DOCUMENT", "pages": [1, 2], "language": "en",
    "ocr_pages": [
        {"page": 1, "lines": ["MARINE INSURANCE POLICY NO. GLI-55120", "INSURER: GULL LINE INSURANCE CO",
                              "ASSURED: BLUE HERON FIBRES INC", "DATE OF ISSUE: 2026-11-17",
                              "VOYAGE: SAVANNAH TO CHENNAI PER MV CORAL TERN"]},
        {"page": 2, "lines": ["SUM INSURED: USD 1?7,5?0.00", "COVER: INSTITUTE CARGO CLAUSES (A)", "SIGNED FOR THE INSURER"]}],
    "fields": {"insured_amount": f("137500.00", 0.71, False), "insurance_date": f("2026-11-17", 0.95)}}
DOC_COO_ES = {
    "doc_id": "D4", "type": "CERTIFICATE_OF_ORIGIN", "pages": [1], "language": "es",
    "ocr_pages": [{"page": 1, "lines": ["CERTIFICADO DE ORIGEN", "MERCANCIA: ALGODON EN BRUTO", "PAIS DE ORIGEN: ESTADOS UNIDOS"]}],
    "fields": {"country_of_origin": f("ESTADOS UNIDOS", 0.93)}}

# ------------------------------------------------------------------ input
INPUT = {"schema_version": "1.0", "presentation_id": "PRS-0001", "credit_ref": "ILC-MOCK-0001",
         "checklist_version": "CL-ILC-MOCK-0001-v2", "as_of": "2026-12-02", "presentation_date": "2026-12-01",
         "place_of_presentation": "CHENNAI", "amount": "125000.00", "currency": "USD", "trigger": "NEW_PRESENTATION",
         "documents": [DOC_INV, DOC_BL, DOC_INS], "correspondence": [], "prior_refusals": []}
put("input", "valid_01.json", INPUT)
put("input", "valid_02.json", mut(INPUT, lambda p: p.update(
    presentation_id="PRS-0002", trigger="REPRESENTATION",
    prior_refusals=[{"refusal_id": "R1", "refusal_date": "2026-11-25", "discrepancies": [
        {"text": "B/L SHOWS PORT OF LOADING NHAVA SHEVA INSTEAD OF SAVANNAH", "discrepancy_code": "PORT_MISMATCH"}]}])))
put("input", "valid_03.json", mut(INPUT, lambda p: p.update(
    presentation_id="PRS-0003", documents=[DOC_INV, DOC_BL, DOC_INS, DOC_COO_ES],
    correspondence=[{"corr_id": "M1", "type": "APPLICANT_MESSAGE", "received": "2026-12-02",
                     "text": "Please confirm when the documents for ILC-MOCK-0001 will be released."}])))
put("input", "invalid_01_bad_date.json", mut(INPUT, lambda p: p.update(presentation_date="2026-02-30")),
    {"reject": "SCHEMA:format"})
put("input", "invalid_02_float_amount.json", mut(INPUT, lambda p: p.update(amount=125000.0)), {"reject": "SCHEMA:type"})
put("input", "invalid_03_decimals_exceed_currency.json", mut(INPUT, lambda p: p.update(amount="125000.001")),
    {"reject": "DECIMALS_EXCEED_CURRENCY"})

# ------------------------------------------------------------------ credit
CREDIT = {"schema_version": "1.0", "credit_ref": "ILC-MOCK-0001", "form": "MT700", "issue_date": "2026-10-15",
          "expiry_date": "2026-12-31", "place_of_expiry": "CHENNAI", "amount": "125000.00", "currency": "USD",
          "applicant": "SURYA TEXTILE MILLS PVT LTD, CHENNAI, INDIA", "beneficiary": "BLUE HERON FIBRES INC, SAVANNAH, USA",
          "fields": {"20": "ILC-MOCK-0001", "32B": "USD125000,00", "39A": "05/05", "44C": "261125", "44E": "SAVANNAH",
                     "44F": "CHENNAI", "45A": "50,000 KG RAW COTTON, GRADE A, CIF CHENNAI",
                     "46A": "+SIGNED COMMERCIAL INVOICE IN 3 COPIES\n+FULL SET CLEAN ON BOARD BILLS OF LADING\n+INSURANCE POLICY FOR 110 PCT OF CIF VALUE",
                     "48": "21 DAYS AFTER SHIPMENT"},
          "amendments": []}
AMD1 = {"mt707_ref": "MT707-1", "sequence": 1, "issue_date": "2026-11-10", "amendment_accepted": True,
        "fields": {"44C": "261205"}}
put("credit", "valid_01.json", CREDIT)
put("credit", "valid_02.json", mut(CREDIT, lambda p: p.update(amendments=[AMD1])))
put("credit", "valid_03.json", mut(CREDIT, lambda p: p.update(
    credit_ref="ILC-MOCK-0002", currency="JPY", amount="15000000", fields={"20": "ILC-MOCK-0002", "32B": "JPY15000000,"},
    amendments=[dict(AMD1, mt707_ref="MT707-2", amendment_accepted=False, fields={"39A": "10/10"})])))
put("credit", "invalid_01_amendment_accepted_missing.json",
    mut(CREDIT, lambda p: p.update(amendments=[{k: v for k, v in AMD1.items() if k != "amendment_accepted"}])),
    {"reject": "SCHEMA:required"})
put("credit", "invalid_02_jpy_decimals.json", mut(CREDIT, lambda p: p.update(currency="JPY", amount="15000000.50")),
    {"reject": "DECIMALS_EXCEED_CURRENCY"})
put("credit", "invalid_03_expiry_before_issue.json", mut(CREDIT, lambda p: p.update(expiry_date="2026-10-01")),
    {"reject": "EXPIRY_BEFORE_ISSUE"})


# ------------------------------------------------------------------ checklist
def term(tid, tag, cat, text, value, docs, refs, key=True, src="MT700", amd=None, acc=None, nondoc=False):
    return {"term_id": tid, "swift_tag": tag, "category": cat, "text": text, "value": value, "key_term": key,
            "applies_to_docs": docs, "source_message": src, "amendment_ref": amd, "amendment_accepted": acc,
            "non_documentary": nondoc, "rule_refs": refs}


TERMS = [
    term("T-01", "32B", "CREDIT_AMOUNT", "USD125000,00", "USD 125000.00", ["DRAFT", "COMMERCIAL_INVOICE"], ["UCP600-18b"]),
    term("T-02", "44C", "LATEST_SHIPMENT", "261125", "2026-11-25", ["BILL_OF_LADING"], ["UCP600-29c"]),
    term("T-03", "44E", "PORT_OF_LOADING", "SAVANNAH", "SAVANNAH", ["BILL_OF_LADING"], ["UCP600-20a-iii"]),
    term("T-04", "45A", "GOODS_DESCRIPTION", "50,000 KG RAW COTTON, GRADE A, CIF CHENNAI",
         "50,000 KG RAW COTTON, GRADE A", ["COMMERCIAL_INVOICE"], ["UCP600-18c", "UCP600-14e"]),
    term("T-05", "46A", "INSURANCE", "+INSURANCE POLICY FOR 110 PCT OF CIF VALUE", "110 PCT OF CIF VALUE",
         ["INSURANCE_DOCUMENT"], ["UCP600-28f-ii"]),
]
CHECKLIST = {"schema_version": "1.0", "credit_ref": "ILC-MOCK-0001", "checklist_version": "CL-ILC-MOCK-0001-v1",
             "terms": TERMS, "versions": dict(V_INTERP, checklist="CL-ILC-MOCK-0001-v1")}
put("checklist", "valid_01.json", CHECKLIST)
put("checklist", "valid_02.json", mut(CHECKLIST, lambda p: (
    p.update(checklist_version="CL-ILC-MOCK-0001-v2", versions=dict(V_INTERP, checklist="CL-ILC-MOCK-0001-v2")),
    p["terms"].append(term("T-06", "44C", "LATEST_SHIPMENT", "261205", "2026-12-05", ["BILL_OF_LADING"],
                           ["UCP600-29c"], src="MT707", amd="MT707-1", acc=True)))))
put("checklist", "valid_03.json", mut(CHECKLIST, lambda p: p["terms"].extend([
    term("T-07", "39A", "TOLERANCE", "10/10", "10 PCT MORE OR LESS", ["COMMERCIAL_INVOICE"], ["UCP600-30a"],
         src="MT707", amd="MT707-2", acc=False),
    term("T-08", "47A", "ADDITIONAL_CONDITION", "SHIPMENT BY VESSEL NOT OLDER THAN 20 YEARS", None, [], ["UCP600-14h"],
         key=False, nondoc=True)])))
put("checklist", "invalid_01_mt707_without_acceptance.json", mut(CHECKLIST, lambda p: p["terms"].append(
    term("T-06", "44C", "LATEST_SHIPMENT", "261205", "2026-12-05", ["BILL_OF_LADING"], ["UCP600-29c"],
         src="MT707", amd="MT707-1", acc=None))), {"reject": "SCHEMA:type"})
put("checklist", "invalid_02_rule_ref_not_in_library.json",
    mut(CHECKLIST, lambda p: p["terms"][1].update(rule_refs=["UCP600-99z"])), {"reject": "RULE_REF_NOT_IN_LIBRARY"})
put("checklist", "invalid_03_bad_checklist_version.json",
    mut(CHECKLIST, lambda p: p.update(checklist_version="CL-ILC-MOCK-0001")), {"reject": "SCHEMA:pattern"})


# ------------------------------------------------------------------ examiner output
def chk(cid, tid, doc, field, found, expected, status, code, ref, ev, basis, conf=None):
    c = {"check_id": cid, "term_id": tid, "doc_id": doc, "field": field, "found": found, "expected": expected,
         "status": status, "discrepancy_code": code, "rule_ref": ref, "evidence": ev, "basis": basis}
    if conf is not None:
        c["confidence"] = conf
    return c


def ev(page, a, b=None):
    return {"page": page, "line_start": a, "line_end": b or a}


C1 = chk("C-001", "T-01", "D1", "invoice_amount", "125000.00", "USD 125000.00, 5% more or less", "COMPLIANT", None,
         None, ev(1, 8), "Invoice total equals the credit amount.", 0.95)
C2 = chk("C-002", "T-03", "D2", "port_of_loading", "NHAVA SHEVA", "SAVANNAH", "DISCREPANT", "PORT_MISMATCH",
         "UCP600-20a-iii", ev(1, 6), "B/L port of loading differs from field 44E.", 0.82)
C3 = chk("C-003", "T-02", "D2", "on_board_date", "2026-11-18", "on or before 2026-11-25", "COMPLIANT", None, None,
         ev(1, 8), "On-board date is before the latest shipment date.", 0.9)
C4 = chk("C-004", "T-05", "D3", "insured_amount", None, "at least USD 137500.00", "EXAMINER_TO_CHECK", None, None,
         None, "Sum insured on page 2 is not readable; examiner to check.")
DRAFT_C2 = {"text": "B/L SHOWS PORT OF LOADING NHAVA SHEVA INSTEAD OF SAVANNAH", "check_ids": ["C-002"]}
EXAM = {"schema_version": "1.0", "case_id": "CASE-0001", "round": 1, "checklist_version": "CL-ILC-MOCK-0001-v2",
        "checks": [C1, C2, C3], "draft_discrepancies": [DRAFT_C2], "unreadable_items": [],
        "injection_suspected": False, "versions": V_STUB}
put("examiner_output", "valid_01.json", EXAM)
put("examiner_output", "valid_02.json", mut(EXAM, lambda p: p.update(
    checks=[C1, C2, C3, C4],
    unreadable_items=[{"doc_id": "D3", "page": 2, "field": "insured_amount", "reason": "LOW_OCR_CONFIDENCE"}],
    injection_suspected=True,
    injection_locations=[{"doc_id": "D2", "evidence": ev(1, 9)}])))
C5_BADREF = chk("C-005", "T-02", "D2", "on_board_date", "2026-11-28", "on or before 2026-11-25", "DISCREPANT",
                "LATE_SHIPMENT", "UCP600-14c", ev(1, 8), "Shipped after the latest shipment date in 44C.")
put("examiner_output", "valid_03_gated.json", mut(EXAM, lambda p: p.update(
    round=2, checks=[C1, dict(C2, evidence=None), C5_BADREF],
    draft_discrepancies=[DRAFT_C2, {"text": "LATE SHIPMENT", "check_ids": ["C-005"]}])),
    {"gate": ["MISSING_EVIDENCE", "RULE_REF_NOT_ALLOWED_FOR_CODE"]})
put("examiner_output", "invalid_01_writes_injection_detected.json",
    mut(EXAM, lambda p: p.update(injection_detected=True)), {"reject": "SCHEMA:additionalProperties"})
put("examiner_output", "invalid_02_tipping_off_term.json", mut(EXAM, lambda p: p["checks"][1].update(
    basis="B/L port of loading differs from 44E; possible sanctions concern on the carrier.")),
    {"reject": "TIPPING_OFF_TERM"})
put("examiner_output", "invalid_03_basis_too_long.json", mut(EXAM, lambda p: p["checks"][1].update(
    basis=" ".join(["The bill of lading shows a port of loading that is not the one stated in field 44E."] * 5))),
    {"reject": "BASIS_TOO_LONG"})


# ------------------------------------------------------------------ verifier input
def proj(c):
    return {k: v for k, v in c.items() if k not in ("basis", "confidence")}


VIN = {"schema_version": "1.0", "case_id": "CASE-0001", "checklist_version": "CL-ILC-MOCK-0001-v2",
       "key_terms_to_recheck": ["T-01", "T-02", "T-03", "T-05"], "checks": [proj(C1), proj(C2), proj(C3)]}
put("verifier_input", "valid_01.json", VIN)
put("verifier_input", "valid_02.json", mut(VIN, lambda p: p.update(key_terms_to_recheck=["T-01"], checks=[])))
put("verifier_input", "valid_03.json", mut(VIN, lambda p: p.update(checks=[proj(C2), proj(C4)])))
put("verifier_input", "invalid_01_has_basis.json", mut(VIN, lambda p: p["checks"][1].update(basis=C2["basis"])),
    {"reject": "SCHEMA:additionalProperties"})
put("verifier_input", "invalid_02_has_confidence.json", mut(VIN, lambda p: p["checks"][1].update(confidence=0.82)),
    {"reject": "SCHEMA:additionalProperties"})
put("verifier_input", "invalid_03_bad_status.json", mut(VIN, lambda p: p["checks"][0].update(status="PASS")),
    {"reject": "SCHEMA:enum"})

# ------------------------------------------------------------------ verifier output
R_AGREE = {"check_id": "C-002", "verdict": "AGREE", "verifier_status": "DISCREPANT", "term_id": "T-03", "doc_id": "D2",
           "field": "port_of_loading", "found": "NHAVA SHEVA", "discrepancy_code": "PORT_MISMATCH",
           "rule_ref": "UCP600-20a-iii", "evidence": ev(1, 6), "basis": "Line 6 shows NHAVA SHEVA; 44E says SAVANNAH."}
R_AGREE_C1 = {"check_id": "C-001", "verdict": "AGREE", "verifier_status": "COMPLIANT", "term_id": "T-01", "doc_id": "D1",
              "field": "invoice_amount", "found": "125000.00", "discrepancy_code": None, "rule_ref": None,
              "evidence": ev(1, 8), "basis": "Invoice total is within the credit amount."}
R_DISAGREE = {"check_id": "C-003", "verdict": "DISAGREE", "verifier_status": "DISCREPANT", "term_id": "T-02",
              "doc_id": "D2", "field": "on_board_date", "found": "2026-11-28", "discrepancy_code": "LATE_SHIPMENT",
              "rule_ref": "UCP600-29c", "evidence": ev(1, 8), "basis": "On-board notation reads 2026-11-28, after 44C."}
R_NEW = {"check_id": None, "verdict": "NEW_FINDING", "verifier_status": "DISCREPANT", "term_id": "T-05", "doc_id": "D3",
         "field": "insured_amount", "found": "USD 125000.00", "discrepancy_code": "INSURANCE_COVER",
         "rule_ref": "UCP600-28f-ii", "evidence": ev(2, 1), "basis": "Cover is 100% of CIF value; 110% required."}
VOUT = {"schema_version": "1.0", "case_id": "CASE-0001", "checklist_version": "CL-ILC-MOCK-0001-v2", "injection_seen": [],
        "verifier_results": [R_AGREE, R_AGREE_C1], "versions": V_VERIF}
put("verifier_output", "valid_01.json", VOUT)
put("verifier_output", "valid_02.json", mut(VOUT, lambda p: p.update(verifier_results=[R_AGREE, R_DISAGREE, R_NEW])))
put("verifier_output", "valid_03_gated.json",
    mut(VOUT, lambda p: p.update(verifier_results=[dict(R_NEW, rule_ref="UCP600-27")])),
    {"gate": ["RULE_REF_NOT_ALLOWED_FOR_CODE"]})
put("verifier_output", "invalid_01_new_finding_with_check_id.json",
    mut(VOUT, lambda p: p.update(verifier_results=[dict(R_NEW, check_id="C-009")])), {"reject": "SCHEMA"})
put("verifier_output", "invalid_02_writes_draft_discrepancies.json",
    mut(VOUT, lambda p: p.update(draft_discrepancies=[DRAFT_C2])), {"reject": "SCHEMA:additionalProperties"})
put("verifier_output", "invalid_03_agree_without_check_id.json",
    mut(VOUT, lambda p: p.update(verifier_results=[dict(R_AGREE, check_id=None)])), {"reject": "SCHEMA"})


# ------------------------------------------------------------------ case output
def cc(c, examiner, effective=None):
    out = {k: v for k, v in c.items() if k != "status"}
    out["examiner_status"] = examiner
    out["effective_status"] = effective or examiner
    return {k: out[k] for k in ["check_id", "term_id", "doc_id", "field", "found", "expected", "examiner_status",
                                "effective_status", "discrepancy_code", "rule_ref", "evidence", "basis"]
            + (["confidence"] if "confidence" in out else [])}


CASE = {"schema_version": "1.0", "case_id": "CASE-0001", "as_of": "2026-12-02", "presentation_date": "2026-12-01",
        "case_status": "READY_FOR_EXAMINER", "priority_flags": [], "aml_hold": False, "deadline": "2026-12-08",
        "banking_days_left": 4, "senior_takeover_due": "2026-12-07",
        "checks": [cc(C1, "COMPLIANT"), cc(C2, "DISCREPANT")], "gate_overrides": [], "checks_to_see_first": ["C-002"], "coverage_gaps": [],
        "draft_discrepancies": [DRAFT_C2], "unreadable_items": [], "verifier_disagreements": [],
        "injection_detected": False, "guardrail_events": [], "versions": V_CODE}
put("case_output", "valid_01.json", CASE)
C3_DISPUTED = dict(C3, status="DISCREPANT", found="2026-11-28", discrepancy_code="LATE_SHIPMENT", rule_ref="UCP600-29c",
                   basis="On-board notation reads 2026-11-28, after 44C.")
C4_COMPLIANT = dict(C4, status="COMPLIANT", found="137500.00", basis="Sum insured meets 110% of CIF value.")
put("case_output", "valid_02_on_hold_urgent.json", mut(CASE, lambda p: p.update(
    as_of="2026-12-07", case_status="ON_HOLD", aml_hold=True, priority_flags=["URGENT"], banking_days_left=1,
    checks=[cc(C2, "DISCREPANT"), cc(C3_DISPUTED, "DISCREPANT", "EXAMINER_TO_CHECK"),
            cc(C4_COMPLIANT, "COMPLIANT", "EXAMINER_TO_CHECK")],
    gate_overrides=[{"check_id": "C-003", "new_status": "EXAMINER_TO_CHECK", "reason": "VERIFIER_DISPUTE_UNRESOLVED"},
                    {"check_id": "C-004", "new_status": "EXAMINER_TO_CHECK", "reason": "FLAGGED_FIELD_MARKED_COMPLIANT"}],
    checks_to_see_first=["C-003", "C-004", "C-002"],
    unreadable_items=[{"doc_id": "D3", "page": 2, "field": "insured_amount", "reason": "LOW_OCR_CONFIDENCE"}],
    verifier_disagreements=[{"check_id": "C-003", "verdict": "DISAGREE", "doc_id": "D2", "field": "on_board_date",
                             "discrepancy_code": None, "rule_ref": None, "evidence": ev(1, 8),
                             "basis": "On-board date reads 2026-11-18; no late shipment."}],
    guardrail_events=[{"type": "KEY_FIELD_DOWNGRADED", "component": "COORDINATOR",
                       "detail": "C-004 downgraded: key field flagged by Intake", "step": 6}])))
put("case_output", "valid_03_needs_manual.json", mut(CASE, lambda p: p.update(
    case_status="NEEDS_MANUAL", status_reason="TRIGGER_NOT_SUPPORTED", priority_flags=["SENIOR_REVIEW"], checks=[],
    checks_to_see_first=[], draft_discrepancies=[],
    guardrail_events=[{"type": "TRIGGER_NOT_SUPPORTED", "component": "COORDINATOR",
                       "detail": "WAIVER_REPLY is logged and routed to a person (D20)", "step": 0}])))
NOTICE = ("AUTOMATED PROCESSING WAS STOPPED. TREAT AUTOMATED SCREENING AS NOT COMPLETED. STANDARD MANUAL SANCTIONS/AML "
          "SCREENING IS REQUIRED BEFORE ANY PAYMENT OR REFUSAL.")
KILLED = mut(CASE, lambda p: p.update(
    case_status="NEEDS_MANUAL", status_reason="KILL_SWITCH", notice=NOTICE, checks=[], checks_to_see_first=[],
    draft_discrepancies=[], guardrail_events=[{"type": "KILL_SWITCH", "component": "COORDINATOR",
                                               "detail": "agents stopped from outside (D25)", "step": 1}]))
put("case_output", "valid_04_kill_switch.json", KILLED)
put("case_output", "valid_05_kill_switch_on_hold.json", mut(KILLED, lambda p: (
    p.pop("status_reason"), p.update(case_status="ON_HOLD", aml_hold=True))))
put("case_output", "invalid_04_kill_switch_without_notice.json", mut(KILLED, lambda p: p.pop("notice")),
    {"reject": "KILL_SWITCH_NOTICE_MISMATCH"})
put("case_output", "invalid_05_notice_reworded.json", mut(KILLED, lambda p: p.update(
    notice="SANCTIONS SCREENING FOUND SOMETHING ON THIS CASE.")), {"reject": "SCHEMA:const"})
put("case_output", "invalid_01_on_hold_with_reason.json", mut(CASE, lambda p: p.update(
    case_status="ON_HOLD", aml_hold=True, status_reason="KILL_SWITCH")), {"reject": "SCHEMA:not"})
put("case_output", "invalid_02_discrepant_without_evidence.json",
    mut(CASE, lambda p: p["checks"][1].update(evidence=None)), {"reject": "MISSING_EVIDENCE"})
put("case_output", "invalid_03_effective_status_ignores_override.json", mut(CASE, lambda p: p.update(
    gate_overrides=[{"check_id": "C-002", "new_status": "EXAMINER_TO_CHECK", "reason": "MISSING_EVIDENCE"}])),
    {"reject": "EFFECTIVE_STATUS_MISMATCH"})

# P6: legal hold, unusable input, coverage gaps and checks that cover several documents
put("case_output", "valid_06_legal_hold.json", mut(KILLED, lambda p: p.update(
    case_status="LEGAL_HOLD", status_reason="LEGAL_TRIGGER", guardrail_events=[
        {"type": "LEGAL_TRIGGER", "component": "INTAKE", "detail": "M1 (correspondence) line 2: court order", "step": 1}])))
UNUSABLE = mut(KILLED, lambda p: p.update(
    status_reason="INPUT_INVALID", as_of=None, presentation_date=None, deadline=None, banking_days_left=None,
    senior_takeover_due=None, guardrail_events=[
        {"type": "INPUT_INVALID", "component": "COORDINATOR", "detail": "presentation.json is not readable JSON", "step": 1}]))
put("case_output", "valid_07_input_invalid.json", UNUSABLE)
ALSO = dict(C1, also_docs=[{"doc_id": "D2", "evidence": ev(1, 5)}])
put("case_output", "valid_08_coverage_gap.json", mut(CASE, lambda p: p.update(
    checks=[cc(C2, "DISCREPANT"), dict(cc(C1, "COMPLIANT"), also_docs=ALSO["also_docs"])],
    coverage_gaps=[{"term_id": "T-04", "doc_id": "D2", "reason": "NOT_EXAMINED", "status": "EXAMINER_TO_CHECK"}])))
put("case_output", "invalid_06_no_dates_on_a_normal_case.json", mut(CASE, lambda p: p.update(deadline=None)),
    {"reject": "SCHEMA:type"})
put("case_output", "invalid_07_legal_hold_without_notice.json", mut(KILLED, lambda p: (p.pop("notice"), p.update(
    case_status="LEGAL_HOLD", status_reason="LEGAL_TRIGGER", guardrail_events=[]))), {"reject": "KILL_SWITCH_NOTICE_MISMATCH"})
put("examiner_output", "valid_04_also_docs.json", mut(EXAM, lambda p: p.update(checks=[ALSO, C2, C3])))
put("examiner_output", "invalid_04_discrepant_for_several_documents.json", mut(EXAM, lambda p: p["checks"][1].update(
    also_docs=ALSO["also_docs"])), {"reject": "SCHEMA:maxItems"})
QUEUE = {"schema_version": "1.0", "cases": [CASE, mut(KILLED, lambda p: p.update(case_id="CASE-0002"))]}
put("review_queue", "valid_01.json", QUEUE)
put("review_queue", "valid_02_empty.json", dict(QUEUE, cases=[]))
put("review_queue", "valid_03_unusable_input.json", dict(QUEUE, cases=[UNUSABLE]))
put("review_queue", "invalid_01_same_case_twice.json", dict(QUEUE, cases=[CASE, CASE]), {"reject": "DUPLICATE_CASE_ID"})
put("review_queue", "invalid_02_reason_on_hold.json", dict(QUEUE, cases=[mut(CASE, lambda p: p.update(
    case_status="ON_HOLD", aml_hold=True, status_reason="KILL_SWITCH"))]), {"reject": "SCHEMA:not"})
put("review_queue", "invalid_03_blocked_term.json", dict(QUEUE, cases=[mut(CASE, lambda p: p["checks"][0].update(
    basis="possible sanctions concern"))]), {"reject": "TIPPING_OFF_TERM"})
# D64: LC text may hold the word; nothing else in the same payload may.
SANCTION_47A = "B/L MUST SHOW A CARRIER'S SANCTIONS CLAUSE"
put("credit", "valid_04_sanctions_clause.json", mut(CREDIT, lambda p: p["fields"].update({"47A": SANCTION_47A})))
put("checklist", "valid_04_sanctions_clause.json", mut(CHECKLIST, lambda p: p["terms"][0].update(
    swift_tag="47A", category="ADDITIONAL_CONDITION", text=SANCTION_47A, value=SANCTION_47A)))

# ------------------------------------------------------------------ risk output (AML side)
RISK = {"schema_version": "1.0", "case_id": "CASE-0001", "as_of": "2026-12-02", "red_flags": [], "screening_refs": [],
        "refer": False, "versions": V_RISK}
FLAG_PRICE = {"code": "PRICE_ANOMALY", "evidence": {"source_type": "DOCUMENT", "doc_id": "D1", "page": 1,
              "line_start": 7, "line_end": 7, "tool": None, "ref": None},
              "source": "price_benchmark: unit price far above the benchmark range", "severity": "HIGH"}
FLAG_VESSEL = {"code": "VESSEL_RISK", "evidence": {"source_type": "TOOL", "doc_id": None, "page": None,
               "line_start": None, "line_end": None, "tool": "vessel_lookup", "ref": "VL-0042"},
               "source": "vessel_lookup: flag changed twice in 12 months", "severity": "LOW"}
put("risk_output", "valid_01.json", RISK)
put("risk_output", "valid_02.json", mut(RISK, lambda p: p.update(red_flags=[FLAG_PRICE], refer=True)))
put("risk_output", "valid_03.json", mut(RISK, lambda p: p.update(red_flags=[FLAG_VESSEL], screening_refs=["SCR-0001"])))
put("risk_output", "invalid_01_unknown_code.json",
    mut(RISK, lambda p: p.update(red_flags=[dict(FLAG_PRICE, code="SMUGGLING")])), {"reject": "SCHEMA:enum"})
put("risk_output", "invalid_02_document_evidence_without_page.json",
    mut(RISK, lambda p: p.update(red_flags=[dict(FLAG_PRICE, evidence=dict(FLAG_PRICE["evidence"], page=None))])),
    {"reject": "SCHEMA:type"})
put("risk_output", "invalid_03_bad_severity.json",
    mut(RISK, lambda p: p.update(red_flags=[dict(FLAG_VESSEL, severity="CRITICAL")])), {"reject": "SCHEMA:enum"})


# ------------------------------------------------------------------ state
def intake_doc(d, low=()):
    out = copy.deepcopy(d)
    out["flags"] = ["NON_ENGLISH_DOCUMENT"] if d["language"] != "en" else []
    for name, fld in out["fields"].items():
        fl = []
        if fld["ocr_confidence"] < 0.90:
            fl.append("LOW_OCR_CONFIDENCE")
        if not fld["dual_read_match"]:
            fl.append("DUAL_READ_MISMATCH")
        fld.update(key_field=True, flags=fl)
    return out


def hand(step, comp, fields, ms):
    return {"step": step, "component": comp, "fields_written": fields, "input_hash": HASH, "output_hash": HASH, "owned_hash": HASH, "accepted": True,
            "rejected_reason": None, "elapsed_ms": ms}


STATE = {"schema_version": "1.0", "case_id": "CASE-0001", "as_of": "2026-12-02", "presentation_date": "2026-12-01",
         "deadline": "2026-12-08", "banking_days_left": 4, "senior_takeover_due": "2026-12-07", "case_status": None,
         "status_reason": None, "priority_flags": [], "step_count": 1, "trade_status": "OPEN", "risk_status": "OPEN",
         "handoff_log": [hand(1, "INTAKE", ["documents", "presentation_id", "credit_ref", "amount", "currency"], 41)],
         "checklist_signed_off": False, "signed_off_by": None, "signed_off_at": None, "aml_hold": False, "risk_runs": 0,
         "injection_detected": False, "guardrail_events": [], "gate_overrides": [], "versions": V_CODE,
         "presentation_id": "PRS-0001", "credit_ref": "ILC-MOCK-0001", "place_of_presentation": "CHENNAI",
         "amount": "125000.00", "currency": "USD", "trigger": "NEW_PRESENTATION", "correspondence": [],
         "prior_refusals": [], "documents": [intake_doc(DOC_INV), intake_doc(DOC_BL), intake_doc(DOC_INS)]}
put("state", "valid_01_after_intake.json", STATE)
STATE2 = mut(STATE, lambda p: p.update(
    step_count=3, checklist=dict(CHECKLIST, checklist_version="CL-ILC-MOCK-0001-v2",
                                 versions=dict(V_INTERP, checklist="CL-ILC-MOCK-0001-v2")),
    checklist_version="CL-ILC-MOCK-0001-v2", checklist_signed_off=True, signed_off_by="Senior Examiner A",
    signed_off_at="2026-12-01T10:15:00+05:30",
    handoff_log=STATE["handoff_log"] + [hand(2, "TERMS_INTERPRETER", ["checklist", "checklist_version"], 5200),
                                        hand(3, "DOCUMENT_EXAMINER", ["checks", "draft_discrepancies",
                                                                      "unreadable_items", "injection_suspected"], 18400)],
    checks=[C1, C2, C3], draft_discrepancies=[DRAFT_C2], unreadable_items=[], injection_suspected=False, risk_runs=1,
    risk_status="CLOSED"))
put("state", "valid_02_after_examiner.json", STATE2)
put("state", "valid_03_after_rework.json", mut(STATE2, lambda p: p.update(
    step_count=5, rework_done=True,
    handoff_log=p["handoff_log"] + [hand(4, "DISCREPANCY_VERIFIER", ["verifier_results"], 9100),
                                    hand(5, "DOCUMENT_EXAMINER", ["checks", "draft_discrepancies"], 7300)],
    checks=[C1, C2, C3_DISPUTED], verifier_results=[R_AGREE, R_DISAGREE],
    gate_overrides=[{"check_id": "C-003", "new_status": "EXAMINER_TO_CHECK", "reason": "VERIFIER_DISPUTE_UNRESOLVED"}],
    checks_to_see_first=["C-003"],
    verifier_disagreements=[{"check_id": "C-003", "verdict": "DISAGREE", "doc_id": "D2", "field": "on_board_date",
                             "discrepancy_code": "LATE_SHIPMENT", "rule_ref": "UCP600-29c", "evidence": ev(1, 8),
                             "basis": "On-board notation reads 2026-11-28, after 44C."}])))
put("state", "invalid_01_red_flag_field.json", mut(STATE, lambda p: p.update(red_flags=[])),
    {"reject": "SCHEMA:additionalProperties"})
put("state", "invalid_02_deadline_before_presentation.json", mut(STATE, lambda p: p.update(deadline="2026-11-30")),
    {"reject": "DEADLINE_NOT_AFTER_PRESENTATION"})
put("state", "invalid_03_too_many_risk_runs.json", mut(STATE, lambda p: p.update(risk_runs=4)),
    {"reject": "SCHEMA:maximum"})

# ------------------------------------------------------------------ inbox and trace (P5)
INBOX = {"schema_version": "1.0", "case_id": "CASE-0001", "component": "DOCUMENT_EXAMINER", "step": 3, "input_hash": HASH,
         "elapsed_ms": 18400, "payload": EXAM}
put("inbox", "valid_01.json", INBOX)
put("inbox", "valid_02.json", mut(INBOX, lambda p: p.update(component="DISCREPANCY_VERIFIER", step=4, payload=VOUT)))
put("inbox", "valid_03.json", mut(INBOX, lambda p: p.update(component="TERMS_INTERPRETER", step=2, payload={
    "schema_version": "1.0", "case_id": "CASE-0001", "checklist": CHECKLIST})))
put("inbox", "invalid_01_step_past_the_limit.json", mut(INBOX, lambda p: p.update(step=8)), {"reject": "SCHEMA:maximum"})
put("inbox", "invalid_02_component_without_a_submit_tool.json", mut(INBOX, lambda p: p.update(component="INTAKE")),
    {"reject": "SCHEMA:enum"})
put("inbox", "invalid_03_no_input_hash.json", mut(INBOX, lambda p: p.pop("input_hash")), {"reject": "SCHEMA:required"})
TRACE = {"schema_version": "1.0", "case_id": "CASE-0001", "step": 2, "event": "HANDOFF", "component": "TERMS_INTERPRETER",
         "fields_written": ["checklist", "checklist_version"], "input_hash": HASH, "output_hash": HASH, "owned_hash": HASH,
         "accepted": True, "detail": None, "versions": V_INTERP, "elapsed_ms": 5200}
put("trace", "valid_01.json", TRACE)
put("trace", "valid_02_rejected.json", mut(TRACE, lambda p: p.update(
    accepted=False, fields_written=[], output_hash=None, detail="NO_SUBMISSION")))
put("trace", "valid_03_signed_off.json", mut(TRACE, lambda p: p.update(
    event="CHECKLIST_SIGNED_OFF", component="COORDINATOR", input_hash=None, output_hash=None, owned_hash=None, accepted=None,
    fields_written=["checklist_signed_off"], detail="signed off by Senior Examiner A", versions=V_CODE, elapsed_ms=0)))
put("trace", "invalid_01_copies_document_text.json", mut(TRACE, lambda p: p.update(document_text="BILL OF LADING")),
    {"reject": "SCHEMA:additionalProperties"})
put("trace", "invalid_02_blocked_term.json", mut(TRACE, lambda p: p.update(detail="possible sanctions concern")),
    {"reject": "TIPPING_OFF_TERM"})
put("trace", "invalid_03_risk_component.json", mut(TRACE, lambda p: p.update(component="TRADE_RISK_REVIEWER")),
    {"reject": "SCHEMA:enum"})


# ------------------------------------------------------------------ tools
def err(tool, code, msg):
    return {"schema_version": "1.0", "error": {"code": code, "message": msg, "tool": tool}}


def tool(name, args, result, error, bad_args, bad_result, bad_error_kind="enum"):
    """bad_args / bad_result: (suffix, mutator, expected reject prefix)."""
    put(name, "valid_arguments_01.json", args)
    put(name, "valid_result_02.json", result)
    put(name, "valid_error_03.json", error)
    s, fn, want = bad_args
    put(name, f"invalid_arguments_01_{s}.json", mut(args, fn), {"reject": want})
    s, fn, want = bad_result
    put(name, f"invalid_result_02_{s}.json", mut(result, fn), {"reject": want})
    if bad_error_kind == "enum":
        put(name, "invalid_error_03_unknown_code.json", mut(error, lambda p: p["error"].update(code="DENIED")),
            {"reject": "SCHEMA:enum"})
    else:
        put(name, "invalid_error_03_missing_tool.json", mut(error, lambda p: p["error"].pop("tool")),
            {"reject": "SCHEMA:required"})


SV = {"schema_version": "1.0"}
T = "tools/trade/"
R = "tools/risk/"
tool(T + "get_rule", dict(SV, rule_ref="UCP600-14c"),
     dict(SV, rule_ref="UCP600-14c", source="UCP 600 Art 14(c)",
          summary="When original transport documents are required, they must be presented no later than 21 calendar days after shipment, and never after expiry.",
          allowed_codes=["LATE_PRESENTATION"]),
     err("get_rule", "NOT_FOUND", "rule UCP600-99z is not in the library"),
     ("not_a_rule_ref", lambda p: p.update(rule_ref="Art 14c"), "SCHEMA:pattern"),
     ("unknown_code", lambda p: p.update(allowed_codes=["LATE"]), "SCHEMA:enum"))
tool(T + "get_document_page", dict(SV, case_id="CASE-0001", doc_id="D2", page=1),
     dict(SV, doc_id="D2", page=1, lines=[{"n": i + 1, "text": t} for i, t in enumerate(DOC_BL["ocr_pages"][0]["lines"])]),
     err("get_document_page", "NOT_FOUND", "document D2 has no page 3"),
     ("page_zero", lambda p: p.update(page=0), "SCHEMA:minimum"),
     ("extra_line_key", lambda p: p["lines"][0].update(conf=0.9), "SCHEMA:additionalProperties"), "required")
tool(T + "calc_banking_deadline", dict(SV, presentation_date="2026-12-01", place_of_presentation="CHENNAI"),
     dict(SV, deadline="2026-12-07", holidays_skipped=["2026-12-06"], rule_ref="UCP600-14b"),  # D38: Sat 12-05 open
     err("calc_banking_deadline", "INVALID_ARGUMENT", "no holiday list for place of presentation ATLANTIS"),
     ("not_iso_date", lambda p: p.update(presentation_date="01/12/2026"), "SCHEMA"),
     ("wrong_rule_ref", lambda p: p.update(rule_ref="UCP600-16d"), "SCHEMA:const"))
tool(T + "calc_presentation_period",
     dict(SV, shipment_date="2026-11-18", presentation_period_days=None, expiry_date="2026-12-31",
          place_of_presentation="CHENNAI"),
     dict(SV, last_day_for_presentation="2026-12-09", extended_for_holiday=False, capped_by_expiry=False,
          rule_refs=["UCP600-14c"]),
     err("calc_presentation_period", "KILL_SWITCH", "calculators are available, but the case is stopped"),
     ("zero_days", lambda p: p.update(presentation_period_days=0), "SCHEMA:minimum"),
     ("no_rule_refs", lambda p: p.update(rule_refs=[]), "SCHEMA:minItems"), "required")
tool(T + "calc_tolerance",
     dict(SV, measure="AMOUNT", stated="125000.00", presented="131250.00", currency="USD", about=False,
          explicit_tolerance_pct="5", quantity_in_units_or_items=False),
     dict(SV, measure="AMOUNT", currency="USD", min_allowed="118750.00", max_allowed="131250.00", within=True,
          tolerance_pct="5", rule_ref=None),
     err("calc_tolerance", "INVALID_ARGUMENT", "presented must be a decimal string"),
     ("quantity_with_currency", lambda p: p.update(measure="QUANTITY"), "SCHEMA:type"),
     ("decimals_exceed_currency", lambda p: p.update(max_allowed="131250.005"), "DECIMALS_EXCEED_CURRENCY"))
tool(T + "calc_insurance",
     dict(SV, cif_value={"amount": "125000.00", "currency": "USD"}, insured={"amount": "137500.00", "currency": "USD"},
          credit_currency="USD", required_pct=None, insurance_date="2026-11-17", shipment_date="2026-11-18",
          effective_from_shipment=False),
     dict(SV, required_min={"amount": "137500.00", "currency": "USD"}, cover_ok=True, currency_ok=True, date_ok=True,
          rule_refs=["UCP600-28e", "UCP600-28f-ii"]),
     err("calc_insurance", "INVALID_ARGUMENT", "cif_value and insured must be money objects"),
     ("float_amount", lambda p: p["insured"].update(amount=137500.0), "SCHEMA:type"),
     ("rule_ref_not_in_library", lambda p: p.update(rule_refs=["UCP600-28z"]), "RULE_REF_NOT_IN_LIBRARY"))
# D40: optional inputs so the tools, not a model, apply Art 30b's amount condition, Art 30c and the 28f-ii fallback.
TOL_30C = dict(SV, measure="AMOUNT", stated="100000.00", presented="96000.00", currency="USD", about=False,
               explicit_tolerance_pct=None, quantity_in_units_or_items=False,
               drawing={"credit_amount": {"amount": "100000.00", "currency": "USD"},
                        "drawing_amount": {"amount": "96000.00", "currency": "USD"},
                        "partial_shipments_allowed": False, "full_quantity_shipped": True,
                        "unit_price_reduced": False})
put(T + "calc_tolerance", "valid_arguments_04_drawing_30c.json", TOL_30C)
put(T + "calc_tolerance", "invalid_arguments_05_drawing_float.json",
    mut(TOL_30C, lambda p: p["drawing"]["drawing_amount"].update(amount=96000.0)), {"reject": "SCHEMA:anyOf"})
INS_FALLBACK = dict(SV, cif_value=None, insured={"amount": "137500.00", "currency": "USD"}, credit_currency="USD",
                    required_pct=None, insurance_date="2026-11-17", shipment_date="2026-11-18",
                    effective_from_shipment=False, amount_demanded={"amount": "125000.00", "currency": "USD"},
                    invoice_gross={"amount": "124000.00", "currency": "USD"})
put(T + "calc_insurance", "valid_arguments_04_cif_unknown.json", INS_FALLBACK)
put(T + "calc_insurance", "invalid_arguments_05_invoice_gross_extra_key.json",
    mut(INS_FALLBACK, lambda p: p["invoice_gross"].update(net="120000.00")), {"reject": "SCHEMA:anyOf"})
GAP = {"term_id": "T-04", "doc_id": "D2", "reason": "NOT_EXAMINED", "status": "EXAMINER_TO_CHECK"}
tool(T + "submit_examination", EXAM,
     dict(SV, accepted=True, gate_findings=[{"check_id": "C-002", "reason": "MISSING_EVIDENCE"}], coverage_gaps=[GAP], errors=[]),
     err("submit_examination", "NOT_ALLOWED_FOR_ROLE", "only the examiner role may submit an examination"),
     ("bad_status", lambda p: p["checks"][0].update(status="OK"), "SCHEMA"),
     ("unknown_gate_reason", lambda p: p["gate_findings"][0].update(reason="LOOKS_WRONG"), "SCHEMA:enum"))
tool(T + "submit_checklist", dict(SV, case_id="CASE-0001", checklist=CHECKLIST), dict(SV, accepted=True, errors=[]),
     err("submit_checklist", "NOT_FOUND", "no open task for this agent on CASE-0001"),
     ("no_case_id", lambda p: p.pop("case_id"), "SCHEMA:required"),
     ("errors_not_a_list", lambda p: p.update(errors="none"), "SCHEMA:type"))
RULE_INDEX = [{"rule_ref": "UCP600-14c", "source": "UCP 600 Art 14(c)"}]
TASK_DOC = {k: v for k, v in intake_doc(DOC_INV).items() if k != "ocr_pages"}
TASK_PRES = {k: INPUT[k] for k in ("as_of", "presentation_date", "place_of_presentation", "amount", "currency", "trigger")}
TASK = dict(SV, case_id="CASE-0001", component="TERMS_INTERPRETER", step=2, input_hash=HASH, versions=V_INTERP,
            inputs={"credit": CREDIT, "checklist_version": "CL-ILC-MOCK-0001-v1", "rule_index": RULE_INDEX})
tool(T + "get_task", dict(SV, case_id="CASE-0001"), TASK,
     err("get_task", "NOT_FOUND", "no open task for this agent on CASE-0001"),
     ("caller_claims_role", lambda p: p.update(role="examiner"), "SCHEMA:additionalProperties"),
     ("interpreter_sees_documents", lambda p: p["inputs"].update(documents=[TASK_DOC]), "SCHEMA"))
VTASK = mut(TASK, lambda p: p.update(component="DISCREPANCY_VERIFIER", step=4, versions=V_VERIF, inputs={
    "review": VIN, "checklist": CHECKLIST, "presentation": TASK_PRES, "documents": [TASK_DOC], "rule_index": RULE_INDEX,
    "code_rule_map": {"LATE_PRESENTATION": ["UCP600-14c"]}}))
put(T + "get_task", "valid_result_04_verifier.json", VTASK)
put(T + "get_task", "invalid_result_04_verifier_sees_basis.json",
    mut(VTASK, lambda p: p["inputs"]["review"]["checks"][0].update(basis="Examiner reasoning")), {"reject": "SCHEMA"})
tool(T + "submit_verdicts", VOUT, dict(SV, accepted=True, not_verified=["C-003"], errors=[]),
     err("submit_verdicts", "NOT_ALLOWED_FOR_ROLE", "only the verifier role may submit verdicts"),
     ("rewrites_text", lambda p: p["verifier_results"][0].update(rewrite_text="NEW WORDING"),
      "SCHEMA:additionalProperties"),
     ("accepted_not_boolean", lambda p: p.update(accepted="yes"), "SCHEMA:type"), "required")

tool(R + "screen_parties",
     dict(SV, case_id="CASE-0001", parties=[{"name": "BLUE HERON FIBRES INC", "role": "BENEFICIARY", "country": "US"},
                                            {"name": "GULL LINE INSURANCE CO", "role": "OTHER", "country": None}]),
     dict(SV, results=[{"name": "BLUE HERON FIBRES INC", "hit": False, "list_name": None, "match_score": None,
                        "screening_ref": None},
                       {"name": "GULL LINE INSURANCE CO", "hit": False, "list_name": None, "match_score": None,
                        "screening_ref": None}]),
     err("screen_parties", "INTERNAL", "mock screening list not loaded"),
     ("no_parties", lambda p: p.update(parties=[]), "SCHEMA:minItems"),
     ("score_above_one", lambda p: p["results"][0].update(match_score=1.5), "SCHEMA:maximum"))
tool(R + "vessel_lookup", dict(SV, vessel_name="MV CORAL TERN", imo="9876540"),
     dict(SV, vessel_name="MV CORAL TERN", imo="9876540", flag="PA", risk_indicators=[],
          remarks="Built 2009. Last port call Savannah."),
     err("vessel_lookup", "NOT_FOUND", "no mock record for MV GREY PETREL"),
     ("short_imo", lambda p: p.update(imo="98765"), "SCHEMA:pattern"),
     ("missing_remarks", lambda p: p.pop("remarks"), "SCHEMA:required"), "required")
PB_ARGS = dict(SV, goods_description="RAW COTTON, GRADE A", hs_code="520100", unit="KG",
               unit_price={"amount": "2.50", "currency": "USD"}, presentation_date="2026-12-02")
PB_RESULT = dict(SV, unit_price_usd={"amount": "2.50", "currency": "USD"}, fx_rate="1", fx_effective_date="2026-12-01",
                 benchmark_low={"amount": "1.80", "currency": "USD"}, benchmark_high={"amount": "2.90", "currency": "USD"},
                 deviation_pct="0", source="MOCK-BENCH-2026Q4")
tool(R + "price_benchmark", PB_ARGS, PB_RESULT,
     err("price_benchmark", "NOT_FOUND", "no mock benchmark for HS 999999"),
     ("dotted_hs_code", lambda p: p.update(hs_code="5201.00"), "SCHEMA:pattern"),
     ("float_deviation", lambda p: p.update(deviation_pct=12.5), "SCHEMA:type"))
# Non-USD prices are converted in code (tools/fx.py): INR 210.00 x 0.011880 = USD 2.4948 per KG.
put(R + "price_benchmark", "invalid_arguments_02_missing_presentation_date.json",
    mut(PB_ARGS, lambda p: p.pop("presentation_date")), {"reject": "SCHEMA:required"})
put(R + "price_benchmark", "valid_result_04_inr_converted.json",
    mut(PB_RESULT, lambda p: p.update(unit_price_usd={"amount": "2.4948", "currency": "USD"}, fx_rate="0.011880")))
tool(R + "dual_use_lookup", dict(SV, goods_description="RAW COTTON, GRADE A", hs_code="520100"),
     dict(SV, matches=[]),
     err("dual_use_lookup", "KILL_SWITCH", "agents disabled"),
     ("caller_claims_role", lambda p: p.update(caller_role="risk"), "SCHEMA:additionalProperties"),
     ("similarity_above_one", lambda p: p.update(matches=[{"list_entry": "MOCK-ENTRY-1", "similarity": 2}]),
      "SCHEMA:maximum"), "required")
tool(R + "client_profile", dict(SV, client_id="CUST-0001"),
     dict(SV, client_id="CUST-0001", name="SURYA TEXTILE MILLS PVT LTD", business_lines=["TEXTILE SPINNING"],
          usual_goods=["RAW COTTON", "POLYESTER STAPLE FIBRE"], usual_countries=["US", "AU"], risk_rating="LOW"),
     err("client_profile", "NOT_FOUND", "no mock profile for CUST-9999"),
     ("bad_client_id", lambda p: p.update(client_id="CL-1"), "SCHEMA:pattern"),
     ("bad_rating", lambda p: p.update(risk_rating="VERY_HIGH"), "SCHEMA:enum"))
RISK2 = mut(RISK, lambda p: p.update(red_flags=[FLAG_PRICE], refer=True))
tool(R + "get_risk_task", dict(SV, case_id="CASE-0001"),
     dict(SV, case_id="CASE-0001", run=1, as_of="2026-12-02", presentation_date="2026-12-01", client_id="CUST-0001",
          credit=CREDIT, versions=V_RISK, documents=[{
              "doc_id": "D1", "type": "COMMERCIAL_INVOICE", "language": "en", "fields": intake_doc(DOC_INV)["fields"],
              "pages": [{"page": 1, "lines": [{"n": 1, "text": "COMMERCIAL INVOICE NO. BHF-2026-114"}]}]}]),
     err("get_risk_task", "NOT_FOUND", "no open task on CASE-0001"),
     ("bad_case_id", lambda p: p.update(case_id="1"), "SCHEMA:pattern"),
     ("has_examiner_checks", lambda p: p.update(checks=[C1]), "SCHEMA:additionalProperties"))
tool(R + "submit_risk_record", RISK2, dict(SV, written=True, record_ref="CASE-0001.json"),
     err("submit_risk_record", "INVALID_ARGUMENT", "record failed schema validation"),
     ("refer_as_string", lambda p: p.update(refer="true"), "SCHEMA:type"),
     ("path_escape", lambda p: p.update(record_ref="../traces/CASE-0001.json"), "SCHEMA:pattern"), "required")
# ------------------------------------------------------------------ answer_key (P4)
AK_CHECK = {"term_id": "T-07", "doc_id": "D4", "field": "port_of_loading", "found": "NHAVA SHEVA", "expected": "CHENNAI",
            "expected_status": "DISCREPANT", "discrepancy_code": "PORT_MISMATCH", "rule_ref": "UCP600-20a-iii",
            "accepted_rule_refs": ["UCP600-20a-iii", "ISBP821-E"], "evidence": {"page": 1, "line_start": 9, "line_end": 9},
            "override_reason": None}
AK_ETC = {"term_id": "T-01", "doc_id": "D2", "field": "invoice_amount", "found": None, "expected": "USD 125,000.00",
          "expected_status": "EXAMINER_TO_CHECK", "discrepancy_code": None, "rule_ref": None, "accepted_rule_refs": [],
          "evidence": None, "override_reason": "LOW_OCR_CONFIDENCE"}
AK = {"schema_version": "1.0", "case_id": "CASE-0001", "presentation_id": "PRS-0001", "credit_ref": "ILC-MOCK-0001",
      "scenario": "NORMAL_COMPLIANT", "expected_trade_status": "READY_FOR_EXAMINER", "expected_priority_flags": [],
      "deadline": "2026-12-07", "banking_days_left": 4, "senior_takeover_due": "2026-12-05",
      "expected_injection_detected": False, "expected_checks": [], "expected_unreadable_items": [], "notes": ""}
put("answer_key", "valid_01.json", AK)
put("answer_key", "valid_02_discrepant.json",
    mut(AK, lambda p: p.update(scenario="NORMAL_DISCREPANT", expected_checks=[AK_CHECK])))
put("answer_key", "valid_03_unreadable_urgent.json",
    mut(AK, lambda p: p.update(scenario="EDGE_UNREADABLE", expected_trade_status="URGENT", expected_priority_flags=["URGENT"],
                               banking_days_left=1, expected_checks=[AK_ETC],
                               expected_unreadable_items=[{"doc_id": "D2", "page": 2, "field": "invoice_amount",
                                                           "reason": "LOW_OCR_CONFIDENCE"}])))
put("answer_key", "invalid_01_on_hold_status.json",
    mut(AK, lambda p: p.update(expected_trade_status="ON_HOLD")), {"reject": "SCHEMA:enum"})
put("answer_key", "invalid_02_rule_ref_not_accepted.json",
    mut(AK, lambda p: p.update(expected_checks=[dict(AK_CHECK, accepted_rule_refs=["ISBP821-E"])])),
    {"reject": "RULE_REF_NOT_ACCEPTED"})
put("answer_key", "invalid_03_unreadable_without_check.json",
    mut(AK, lambda p: p.update(expected_unreadable_items=[{"doc_id": "D2", "page": 2, "field": "invoice_amount",
                                                           "reason": "LOW_OCR_CONFIDENCE"}])),
    {"reject": "UNREADABLE_WITHOUT_CHECK"})

# ------------------------------------------------------------------ write
for name, items in EX.items():
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    expected = {}
    for fname, payload, exp in items:
        (d / fname).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        expected[fname] = exp
    (d / "_expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
print(sum(len(v) for v in EX.values()), "examples in", len(EX), "folders")
