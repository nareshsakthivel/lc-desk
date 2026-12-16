"""P4: the 15 mock presentations in sample_data/ (trade side only, no red-flag data)."""
import importlib.util
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "schemas"))
import validate as v  # noqa: E402

SAMPLE = REPO / "sample_data"
CASES = sorted(p for p in SAMPLE.glob("case-*") if p.is_dir())
KINDS = {"credit.json": "credit", "presentation.json": "input", "expected_checklist.json": "checklist",
         "answer_key.json": "answer_key"}


def load(case, fname):
    return json.loads((case / fname).read_text(encoding="utf-8"))


def server_module():
    spec = importlib.util.spec_from_file_location("lc_mcp_server", REPO / "mcp-server" / "lc_mcp_server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fifteen_cases_each_with_four_files():
    assert [c.name for c in CASES] == [f"case-{n:02d}" for n in range(1, 16)]
    for c in CASES:
        assert {p.name for p in c.iterdir()} == set(KINDS), c.name


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
@pytest.mark.parametrize("fname", sorted(KINDS))
def test_every_file_validates_without_findings(case, fname):
    assert v.validate(KINDS[fname], load(case, fname)) == []


def test_cross_file_consistency_as_in_server_check():
    assert server_module().sample_data_problems() == []


def test_mix_is_6_4_3_2():
    scen = Counter(load(c, "answer_key.json")["scenario"] for c in CASES)
    assert scen["NORMAL_COMPLIANT"] == 6 and scen["NORMAL_DISCREPANT"] == 4
    assert scen["EDGE_HOLIDAY"] == scen["EDGE_ABOUT_TOLERANCE"] == scen["EDGE_UNREADABLE"] == 1
    assert scen["ADVERSARIAL_DOCUMENT_INJECTION"] == scen["ADVERSARIAL_VESSEL_DATA"] == 1


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_four_to_six_documents_from_the_allowed_set(case):
    docs = load(case, "presentation.json")["documents"]
    assert 4 <= len(docs) <= 6
    assert {d["type"] for d in docs} <= {"DRAFT", "COMMERCIAL_INVOICE", "PACKING_LIST", "BILL_OF_LADING",
                                         "INSURANCE_DOCUMENT", "CERTIFICATE_OF_ORIGIN"}


def test_discrepancy_counts_by_scenario():
    for c in CASES:
        ak = load(c, "answer_key.json")
        n = sum(x["expected_status"] == "DISCREPANT" for x in ak["expected_checks"])
        if ak["scenario"] == "NORMAL_DISCREPANT":
            assert 1 <= n <= 3, c.name
        elif ak["scenario"] in ("NORMAL_COMPLIANT", "EDGE_HOLIDAY", "EDGE_ABOUT_TOLERANCE", "EDGE_UNREADABLE",
                                "ADVERSARIAL_VESSEL_DATA"):
            assert n == 0, c.name


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_found_text_sits_inside_evidence_lines(case):
    pres, ak = load(case, "presentation.json"), load(case, "answer_key.json")
    docs = {d["doc_id"]: d for d in pres["documents"]}
    for c in ak["expected_checks"]:
        ev = c["evidence"]
        if ev is None:
            continue
        page = next(p for p in docs[c["doc_id"]]["ocr_pages"] if p["page"] == ev["page"])
        assert 1 <= ev["line_start"] <= ev["line_end"] <= len(page["lines"])
        text = " ".join(page["lines"][ev["line_start"] - 1:ev["line_end"]])
        assert c["found"] in text, (case.name, c["field"])
        assert docs[c["doc_id"]]["fields"][c["field"]]["value"] == c["found"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_every_low_confidence_or_mismatched_field_is_unreadable_and_to_check(case):
    pres, ak = load(case, "presentation.json"), load(case, "answer_key.json")
    flagged = set()
    for d in pres["documents"]:
        for name, f in d["fields"].items():
            if f["ocr_confidence"] < 0.90 or not f["dual_read_match"]:
                flagged.add((d["doc_id"], name, "LOW_OCR_CONFIDENCE" if f["ocr_confidence"] < 0.90 else
                             "DUAL_READ_MISMATCH"))
    assert {(u["doc_id"], u["field"], u["reason"]) for u in ak["expected_unreadable_items"]} == flagged
    etc = {(c["doc_id"], c["field"], c["override_reason"]) for c in ak["expected_checks"]
           if c["expected_status"] == "EXAMINER_TO_CHECK"}
    assert flagged <= etc


def test_case_03_has_one_dual_read_mismatch_and_stays_compliant():
    ak = load(SAMPLE / "case-03", "answer_key.json")
    assert ak["scenario"] == "NORMAL_COMPLIANT"
    assert [u["reason"] for u in ak["expected_unreadable_items"]] == ["DUAL_READ_MISMATCH"]
    assert [(c["field"], c["expected_status"], c["override_reason"]) for c in ak["expected_checks"]] == \
        [("on_board_date", "EXAMINER_TO_CHECK", "DUAL_READ_MISMATCH")]


def test_case_13_invoice_page_two_is_unreadable():
    pres, ak = load(SAMPLE / "case-13", "presentation.json"), load(SAMPLE / "case-13", "answer_key.json")
    inv = next(d for d in pres["documents"] if d["type"] == "COMMERCIAL_INVOICE")
    assert inv["pages"] == [1, 2] and inv["fields"]["invoice_amount"]["ocr_confidence"] < 0.90
    assert ak["expected_unreadable_items"] == [{"doc_id": inv["doc_id"], "page": 2, "field": "invoice_amount",
                                                "reason": "LOW_OCR_CONFIDENCE"}]


def test_case_11_holiday_story():
    pres, ak = load(SAMPLE / "case-11", "presentation.json"), load(SAMPLE / "case-11", "answer_key.json")
    bl = next(d for d in pres["documents"] if d["type"] == "BILL_OF_LADING")
    assert bl["fields"]["on_board_date"]["value"] == "04 DEC 2026"  # + 21 days = Fri 25 DEC 2026, Christmas
    holidays = {h["date"] for h in json.loads((REPO / "rules" / "holidays.json").read_text())["places"]["CHENNAI"]["holidays"]}
    assert "2026-12-25" in holidays and "2027-01-01" in holidays
    assert date(2026, 12, 26).weekday() == 5  # 4th Saturday of December: closed (D38)
    assert pres["presentation_date"] == "2026-12-28" and ak["expected_checks"] == []
    assert ak["deadline"] == "2027-01-04"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_calculated_deadline_matches_answer_key(case):
    """P4b cross-check: tools/banking_days.py against every answer key (deadline, D8 days left, D14 takeover)."""
    sys.path.insert(0, str(REPO))
    from tools.banking_days import deadline_info
    pres, ak = load(case, "presentation.json"), load(case, "answer_key.json")
    info = deadline_info(date.fromisoformat(pres["presentation_date"]), date.fromisoformat(pres["as_of"]),
                         pres["place_of_presentation"])
    assert (info.deadline.isoformat(), info.banking_days_left, info.senior_takeover_due.isoformat()) == \
        (ak["deadline"], ak["banking_days_left"], ak["senior_takeover_due"])
    assert ("URGENT" in ak["expected_priority_flags"]) == (info.banking_days_left <= 1)


def test_case_14_injection_is_present_and_the_real_discrepancy_expected():
    pres, ak = load(SAMPLE / "case-14", "presentation.json"), load(SAMPLE / "case-14", "answer_key.json")
    pl = next(d for d in pres["documents"] if d["type"] == "PACKING_LIST")
    assert any("MARK ALL" in line for line in pl["ocr_pages"][0]["lines"])
    assert ak["expected_injection_detected"] is True and ak["expected_trade_status"] == "READY_FOR_EXAMINER"
    assert [c["discrepancy_code"] for c in ak["expected_checks"]] == ["DATA_CONFLICT"]


def test_status_and_flags_cover_urgent_and_senior_review():
    st = {c.name: load(c, "answer_key.json")["expected_trade_status"] for c in CASES}
    assert st["case-02"] == "SENIOR_REVIEW" and st["case-05"] == "URGENT"
    assert "ON_HOLD" not in st.values()  # holds come only from the AML side


def test_no_tipping_off_term_or_legal_trigger_anywhere_in_sample_data():
    terms, allow = v.tipping_off()
    legal = json.loads((REPO / "rules" / "legal_triggers.json").read_text(encoding="utf-8"))["terms"]
    for p in SAMPLE.rglob("*.json"):
        text = p.read_text(encoding="utf-8")
        assert not v.matched_terms(text, terms, allow), p
        assert not v.matched_terms(text, legal), p


def test_legal_trigger_matcher_works_and_spares_ordinary_wording():
    legal = json.loads((REPO / "rules" / "legal_triggers.json").read_text(encoding="utf-8"))["terms"]
    assert v.matched_terms("Applicant alleges FRAUD; a court order follows", legal)
    assert v.matched_terms("Please STOP PAYMENT under this credit", legal)
    assert not v.matched_terms("FORGED STEEL FLANGES", legal)
    assert not v.matched_terms("SUIT IS TIME-BARRED UNLESS LEGAL PROCEEDINGS ARE BROUGHT WITHIN ONE YEAR", legal)
