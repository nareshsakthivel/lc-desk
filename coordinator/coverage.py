"""Did anyone look? Coverage of the checklist and of the Verifier's re-checks, and Intake's flags (D59, D63). Code only.

gaps()            a checklist term nobody checked on a document it applies to
not_verified()    a DISCREPANT or key-term check without a Verifier result that agrees with it
flag_overrides()  checks that rest on something Intake flagged, or on an amendment that is not accepted
"""
from __future__ import annotations

import re


def places(check: dict) -> list[tuple]:
    """Every (doc_id, evidence) a check speaks for."""
    return [(check["doc_id"], check["evidence"])] + [(a["doc_id"], a["evidence"]) for a in check.get("also_docs", [])]


def docs_of(check: dict) -> set:
    return {d for d, _ in places(check)}


# ---------------------------------------------------------------- terms x documents

def _order(term: dict) -> int:
    """MT700 first, then amendments in order."""
    return 0 if term["amendment_ref"] is None else int(term["amendment_ref"].split("-")[1])


def _later(term: dict, terms: list) -> list[str]:
    """Accepted amendment rows that replace this one. Only when the tag and category name a single row in the MT700:
    with several (46A, 47A) code can't tell which one was amended, so each row still needs its own check."""
    same = [t for t in terms if (t["swift_tag"], t["category"]) == (term["swift_tag"], term["category"])]
    if sum(1 for t in same if t["amendment_ref"] is None) > 1:
        return []
    return [t["term_id"] for t in same if t["amendment_accepted"] and _order(t) > _order(term)]


def gaps(checklist: dict, documents: list, checks: list) -> list[dict]:
    done = {(c["term_id"], d) for c in checks for d in docs_of(c)}
    cited = {t for t, _ in done}
    terms = checklist["terms"]
    out = []

    def gap(term_id, doc_id, reason):
        out.append({"term_id": term_id, "doc_id": doc_id, "reason": reason, "status": "EXAMINER_TO_CHECK"})

    pending = {}  # an MT707 that is not accepted needs one check, not one per document (D30.4)
    for t in terms:
        if t["amendment_accepted"] is False:
            pending.setdefault(t["amendment_ref"], []).append(t["term_id"])
            continue
        if not t["applies_to_docs"]:
            continue
        ids = [t["term_id"], *_later(t, terms)]
        docs = [d["doc_id"] for d in documents if d["type"] in t["applies_to_docs"]]
        for d in docs:
            if not any((i, d) in done for i in ids):
                gap(t["term_id"], d, "NOT_EXAMINED")
        if not docs and not t["non_documentary"] and not any(i in cited for i in ids):
            gap(t["term_id"], None, "NO_DOCUMENT_PRESENTED")
    for ids in pending.values():
        if not any(i in cited for i in ids):
            gap(ids[0], None, "NOT_EXAMINED")
    return out


# ---------------------------------------------------------------- the Verifier's re-checks

def not_verified(checklist: dict, checks: list, results: list, agrees, same_place) -> list[str]:
    """D30.2: every DISCREPANT check and every key term. A verdict counts only if it agrees with the check as it now stands."""
    key = {t["term_id"] for t in checklist["terms"] if t["key_term"]}
    out = []
    for c in checks:
        if c["status"] == "EXAMINER_TO_CHECK" or (c["status"] != "DISCREPANT" and c["term_id"] not in key):
            continue
        if not any(agrees(c, r) and (r["check_id"] == c["check_id"] or (r["check_id"] is None and same_place(c, r)))
                   for r in results):
            out.append(c["check_id"])
    return out


# ---------------------------------------------------------------- what Intake flagged

def _norm(text) -> str:
    return re.sub(r"\s+", " ", text or "").strip().upper()


def _lines_with(doc: dict, value: str) -> set:
    """(page, line) of every line that shows the as-read value."""
    want = _norm(value)
    if not want:
        return set()
    return {(p["page"], n) for p in doc["ocr_pages"] for n, line in enumerate(p["lines"], 1) if want in _norm(line)}


def touches(check: dict, doc: dict, name: str) -> bool:
    """Does this check rest on that field? By field name, by the value it quotes, or by the line it cites."""
    value = doc["fields"][name]["value"]
    for doc_id, ev in places(check):
        if doc_id != doc["doc_id"]:
            continue
        if check["field"] == name or (_norm(value) and _norm(value) in _norm(check["found"])):
            return True
        if ev and any((ev["page"], n) in _lines_with(doc, value) for n in range(ev["line_start"], ev["line_end"] + 1)):
            return True
    return False


def flagged_fields(documents: list) -> list[tuple]:
    return [(d, name, f["flags"]) for d in documents for name, f in d["fields"].items() if f["flags"]]


def flag_errors(documents: list, payload: dict) -> list[str]:
    """What the Examiner must hand in for every flagged field and every document not in English."""
    out = []
    for d, name, flags in flagged_fields(documents):
        if not any(touches(c, d, name) for c in payload["checks"]):
            out.append(f"FLAGGED_FIELD_UNCHECKED: {d['doc_id']} {name} is flagged {flags[0]}; add a check on that field")
        if not any(u["doc_id"] == d["doc_id"] and u["field"] in (name, None) for u in payload["unreadable_items"]):
            out.append(f"FLAGGED_FIELD_NOT_LISTED: {d['doc_id']} {name} must be in unreadable_items")
    for d in documents:
        if "NON_ENGLISH_DOCUMENT" in d["flags"] and not any(u["doc_id"] == d["doc_id"] for u in payload["unreadable_items"]):
            out.append(f"FLAGGED_FIELD_NOT_LISTED: {d['doc_id']} is not in English and must be in unreadable_items")
    return out


def flag_overrides(checklist: dict, documents: list, checks: list) -> list[dict]:
    """Set whatever status the Examiner gave, so the reason is always visible (D59)."""
    out = []
    pending = {t["term_id"] for t in checklist["terms"] if t["amendment_accepted"] is False}
    foreign = {d["doc_id"] for d in documents if "NON_ENGLISH_DOCUMENT" in d["flags"]}
    for c in checks:
        for d, name, flags in flagged_fields(documents):
            if touches(c, d, name):
                out += [{"check_id": c["check_id"], "reason": f} for f in flags]
        if docs_of(c) & foreign:
            out.append({"check_id": c["check_id"], "reason": "NON_ENGLISH_DOCUMENT"})
        if c["term_id"] in pending:
            out.append({"check_id": c["check_id"], "reason": "AMENDMENT_NOT_ACCEPTED"})
    return out
