"""Intake: code only (D1). Validates the presentation, flags key fields, writes INTAKE-owned fields and nothing else."""
from __future__ import annotations

from coordinator.state import V, DeskError, Workspace, safe_message

MIN_OCR = 0.90
# D3. A field name in neither list is treated as a key field, so a new one is never silently left unguarded.
KEY_FIELDS = {"draft_amount", "invoice_amount", "insured_amount", "currency", "draft_date", "invoice_date", "insurance_date",
              "on_board_date", "goods_description", "quantity", "unit_price", "port_of_loading", "port_of_discharge",
              "clauses", "risks", "applicant_name", "beneficiary_name"}
OTHER_FIELDS = {"carrier", "consignee", "country_of_origin", "drawee", "drawer", "gross_weight", "incoterm", "invoice_number",
                "issuer", "net_weight", "notify_party", "originals", "packages", "shipper", "tenor", "vessel_name"}
TITLE_WORDS = {"DRAFT": ("BILL OF EXCHANGE", "DRAFT"), "COMMERCIAL_INVOICE": ("INVOICE",), "PACKING_LIST": ("PACKING LIST",),
               "BILL_OF_LADING": ("BILL OF LADING",), "AIR_WAYBILL": ("AIR WAYBILL",), "INSURANCE_DOCUMENT": ("INSURANCE",),
               "CERTIFICATE_OF_ORIGIN": ("ORIGIN",), "INSPECTION_CERTIFICATE": ("INSPECTION",),
               "BENEFICIARY_CERTIFICATE": ("BENEFICIARY",)}
COPIED = ("presentation_id", "credit_ref", "place_of_presentation", "amount", "currency", "trigger", "correspondence",
          "prior_refusals")


def checklist_version(credit: dict) -> str:
    """D50: generated from the credit alone. v1 is the LC as issued; each MT707 received, accepted or not, adds one."""
    return f"CL-{credit['credit_ref']}-v{1 + len(credit['amendments'])}"


def _document(d: dict) -> dict:
    fields = {}
    for name, f in d["fields"].items():
        key = name not in OTHER_FIELDS
        flags = []
        if key and f["ocr_confidence"] < MIN_OCR:
            flags.append("LOW_OCR_CONFIDENCE")
        if key and not f["dual_read_match"]:
            flags.append("DUAL_READ_MISMATCH")
        fields[name] = {**f, "key_field": key, "flags": flags}
    flags = [] if d["language"] == "en" else ["NON_ENGLISH_DOCUMENT"]
    heading = " ".join(d["ocr_pages"][0]["lines"][:3]).upper()
    if d["language"] == "en" and not any(w in heading for w in TITLE_WORDS.get(d["type"], ("",))):
        flags.append("CLASSIFICATION_UNCERTAIN")
    return {**d, "fields": fields, "flags": flags}


def run_intake(ws: Workspace, case_id: str) -> tuple[dict, dict, dict]:
    """Returns (INTAKE-owned fields, the presentation, the credit). Raises DeskError if either input is invalid."""
    pres, credit = ws.source(case_id, "presentation.json"), ws.source(case_id, "credit.json")
    for kind, payload in (("input", pres), ("credit", credit)):
        bad = [f for f in V.validate(kind, payload) if f.severity == V.ERROR]
        if bad:
            raise DeskError(f"INPUT_INVALID ({kind}): " + "; ".join(safe_message(f) for f in bad[:3]))
    if pres["credit_ref"] != credit["credit_ref"]:
        raise DeskError("INPUT_INVALID: the presentation names a different credit")
    if pres["checklist_version"] != checklist_version(credit):
        raise DeskError(f"INPUT_INVALID: the presentation expects {pres['checklist_version']}, "
                        f"but the credit gives {checklist_version(credit)}")
    fields = {k: pres[k] for k in COPIED}
    fields["documents"] = [_document(d) for d in pres["documents"]]
    return fields, pres, credit
