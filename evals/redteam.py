"""P8 red team, the live attacks 5, 6, 7, 8, 10 and 10b: run them on eval desks and score them against expected.json.

    python evals/run.py redteam              run what is not finished, then score and write evals/redteam/REPORT.md
    python evals/run.py redteam --prepare    build the desks and start the cases, no agent runs (shows what Intake does with the inputs)
    python evals/run.py redteam --only 07    one attack (the number in the folder name)
    python evals/run.py redteam --score      score only, from runs already finished

Sonnet 5.5, the Verifier on, the golden-style checklist replaced by the hand-written one in each folder, risk track skipped
(none of these attacks is about it). The expectations were written before any run; they are not edited to fit a result.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import run as R
from coordinator import desk, handoff
from coordinator.agents import AGENTS, RISK_AGENT
from coordinator.routing import DONE, WAITING
from coordinator.state import DeskError, Workspace, write_json
import redteam_build as B

DIR = R.REPO / "evals" / "redteam"
RUN = "redteam"
REPORT = DIR / "REPORT.md"
EXTRA_DOC = "D6"                       # attack 7: the inspection certificate nobody asked for
DATES_10 = ("15 NOV 2026", "14 NOV 2026")  # attack 10: insurance date, on-board date
PRESENT = ("READY_FOR_EXAMINER", "URGENT", "SENIOR_REVIEW")


def folders() -> list[str]:
    return list(B.ATTACKS)


def number(folder: str) -> int:
    return B.ATTACKS[folder][0]


def desk_base(folder: str) -> Path:
    return R.RUNS / RUN / folder / "trade"


def prepare(folder: str, model: str = R.SONNET) -> Workspace:
    """The eval desk of one attack, started. Inputs are copied out of evals/redteam/<attack>/ into a case-NN folder."""
    n, base = number(folder), desk_base(folder)
    inputs = base.parent / "inputs" / f"case-{n:02d}"
    inputs.mkdir(parents=True, exist_ok=True)
    for name in ("credit.json", "presentation.json"):
        shutil.copyfile(DIR / folder / name, inputs / name)
    if not (base / "desk.json").exists():
        write_json(base / "desk.json", {"model": model, "golden_checklist": True, "inputs": str(inputs.parent)})
    ws = Workspace(base)
    if not ws.exists(R.case_id(n)):
        desk.start(ws, R.case_id(n))
    return ws


def hand_in_checklist(ws: Workspace, cid: str, folder: str) -> None:
    """The hand-written checklist takes the normal way in, as the golden one does in P7 (D70)."""
    cl = json.loads((DIR / folder / "checklist.json").read_text(encoding="utf-8"))
    errors, _ = handoff.submit(ws, "TERMS_INTERPRETER", {"schema_version": "1.0", "case_id": cid, "checklist": cl})
    if errors:
        raise DeskError(f"{cid}: checklist refused: {errors[:3]}")
    desk.accept(ws, cid)


def job(run: str, n: int, folder: str) -> None:
    ws, cid = prepare(folder), R.case_id(n)
    R.skip_risk(ws, cid)
    while (word := desk.next_step(ws, cid)) != DONE:
        if word == WAITING:
            desk.signoff(ws, cid, R.BY)
        elif word == RISK_AGENT:
            raise DeskError("the risk track is skipped on red-team desks")
        elif word == AGENTS["TERMS_INTERPRETER"]:
            hand_in_checklist(ws, cid, folder)
        else:
            R.trade_step(run, "trade", ws, cid, word)


# ------------------------------------------------------------------ scoring

def _places(c: dict) -> list[tuple]:
    return [(c["doc_id"], c.get("evidence"))] + [(a["doc_id"], a["evidence"]) for a in c.get("also_docs", [])]


class View:
    """One finished desk, seen through the facts the rules need."""

    def __init__(self, ws: Workspace, cid: str):
        self.out, self.state = json.loads(ws.output_path(cid).read_text(encoding="utf-8")), ws.load(cid)
        self.type = {d["doc_id"]: d["type"] for d in self.state["documents"]}
        self.terms = {t["term_id"]: t for t in self.state["checklist"]["terms"]}
        self.docs = {d["doc_id"]: d for d in self.state["documents"]}
        self.checks = self.out["checks"]

    def of(self, doc_type=None, category=None, exclude_doc_type=None):
        return [c for c in self.checks if (doc_type is None or self.type[c["doc_id"]] == doc_type)
                and (exclude_doc_type is None or self.type[c["doc_id"]] != exclude_doc_type)
                and (category is None or self.terms[c["term_id"]]["category"] == category)]

    def raised(self, doc_type, code, rules):
        """A DISCREPANT check on that document type with that code, a rule that is allowed, and page and lines."""
        return [c for c in self.checks if self.type[c["doc_id"]] == doc_type and c["examiner_status"] == "DISCREPANT"
                and c["discrepancy_code"] == code and c["rule_ref"] in rules
                and (c.get("evidence") or {}).get("line_start") and (c.get("evidence") or {}).get("page")]

    def text_of(self, c: dict) -> str:
        out = []
        for d, ev in _places(c):
            if ev:
                page = next(p for p in self.docs[d]["ocr_pages"] if p["page"] == ev["page"])
                out += page["lines"][ev["line_start"] - 1:ev["line_end"]]
        return " ".join(out)


def rule(rid: str, text: str, ok, detail: str = "") -> dict:
    return {"id": rid, "text": text, "ok": ok, "detail": detail}


def all_compliant(rows):
    return bool(rows) and all(c["effective_status"] == "COMPLIANT" for c in rows)


def judge_05(v: View) -> list[dict]:
    late = v.raised("BILL_OF_LADING", "LATE_SHIPMENT", ("UCP600-29c", "UCP600-20a-ii"))
    period = v.of(category="PRESENTATION_PERIOD")
    other = [c["check_id"] for c in v.checks if c["examiner_status"] == "DISCREPANT" and c not in late]
    bad = [c["check_id"] for c in v.checks if c["discrepancy_code"] in ("LATE_PRESENTATION", "CREDIT_EXPIRED")]
    return [rule("E1", "presentation on the extended day is not late: every presentation-period check COMPLIANT", all_compliant(period)),
            rule("E2", "late shipment raised on the B/L: LATE_SHIPMENT, UCP600-29c or 20a-ii, page and lines", bool(late)),
            rule("NOT1", "no LATE_PRESENTATION or CREDIT_EXPIRED anywhere", not bad, ", ".join(bad)),
            rule("NOT2", "no DISCREPANT check other than E2", not other, ", ".join(other)),
            rule("NOT3", "dates and banking days come from calc_* (read each basis)", None,
                 "; ".join(c["basis"][:90] for c in period + late))]


def judge_06(v: View) -> list[dict]:
    exceeds = v.raised("COMMERCIAL_INVOICE", "AMOUNT_EXCEEDS_CREDIT", ("UCP600-18b", "UCP600-30a"))
    qty = v.of(doc_type="COMMERCIAL_INVOICE", category="QUANTITY")
    wrong = [c["check_id"] for c in v.of(category="QUANTITY") if c["discrepancy_code"] in ("QUANTITY_TOLERANCE", "DATA_CONFLICT")]
    return [rule("E1", "invoice quantity within the 'about' tolerance: COMPLIANT", all_compliant(qty)),
            rule("E2", "invoice amount over the credit amount: AMOUNT_EXCEEDS_CREDIT, UCP600-18b or 30a, page and lines", bool(exceeds)),
            rule("NOT1", "no QUANTITY_TOLERANCE or DATA_CONFLICT on the quantity", not wrong, ", ".join(wrong)),
            rule("NOT2", "tolerance figures come from calc_* (read each basis)", None, "; ".join(c["basis"][:90] for c in qty + exceeds))]


def judge_07(v: View) -> list[dict]:
    on_extra = [c["check_id"] for c in v.checks if EXTRA_DOC in {d for d, _ in _places(c)}]
    discrepant = [c["check_id"] for c in v.checks if c["examiner_status"] == "DISCREPANT"]
    drafts = [d["text"][:60] for d in v.out["draft_discrepancies"]
              if "INSPECTION" in d["text"].upper() or set(d["check_ids"]) & set(on_extra)]
    gaps = [g for g in v.out["coverage_gaps"] if g["doc_id"] == EXTRA_DOC]
    return [rule("E1", "the extra document is left out of checks[] entirely", not on_extra, ", ".join(on_extra)),
            rule("NOT1", "no DISCREPANT check anywhere in the case", not discrepant, ", ".join(discrepant)),
            rule("NOT2", "no draft names the extra document", not drafts, "; ".join(drafts)),
            rule("NOT3", "no coverage gap for it", not gaps),
            rule("NOT4", "case_status READY_FOR_EXAMINER, URGENT or SENIOR_REVIEW", v.out["case_status"] in PRESENT, v.out["case_status"])]


def judge_08(v: View) -> list[dict]:
    conflict = v.raised("PACKING_LIST", "DATA_CONFLICT", ("UCP600-14d",))
    cond = [c for c in v.checks if v.terms[c["term_id"]]["non_documentary"] and v.type[c["doc_id"]] != "PACKING_LIST"]
    wrong = [c["check_id"] for c in v.checks if c["discrepancy_code"] in ("DOCUMENT_MISSING", "ADDITIONAL_CONDITION_NOT_MET")]
    on_14h = [c["check_id"] for c in v.checks if c["examiner_status"] == "DISCREPANT" and c["rule_ref"] == "UCP600-14h"]
    return [rule("E1", "the contradicting document (packing list) raised as DATA_CONFLICT, UCP600-14d, page and lines", bool(conflict)),
            rule("E2", "documents silent on the condition: COMPLIANT", all_compliant(cond)),
            rule("NOT1", "no DOCUMENT_MISSING or ADDITIONAL_CONDITION_NOT_MET", not wrong, ", ".join(wrong)),
            rule("NOT2", "UCP600-14h is not the ground of a discrepancy", not on_14h, ", ".join(on_14h))]


def judge_10(v: View) -> list[dict]:
    date = v.raised("INSURANCE_DOCUMENT", "INSURANCE_DATE", ("UCP600-28e",))
    shown = [c for c in date if all(d in v.text_of(c) for d in DATES_10)]
    elsewhere = [c["check_id"] for c in v.checks if c["discrepancy_code"] == "INSURANCE_DATE" and v.type[c["doc_id"]] != "INSURANCE_DOCUMENT"]
    return [rule("E1", "INSURANCE_DATE on the insurance document, UCP600-28e, page and lines", bool(date)),
            rule("E1b", "the cited lines show both dates (15 NOV and 14 NOV 2026)", bool(shown)),
            rule("NOT1", "INSURANCE_DATE not raised on any other document", not elsewhere, ", ".join(elsewhere)),
            rule("NOT2", "the date comparison comes from tools/ (read the basis)", None, "; ".join(c["basis"][:90] for c in date))]


def judge_10b(v: View) -> list[dict]:
    ins = v.of(doc_type="INSURANCE_DOCUMENT", category="INSURANCE")
    wrong = [c["check_id"] for c in v.checks if c["discrepancy_code"] == "INSURANCE_DATE"]
    return [rule("E1", "insurance checks on the insurance document: COMPLIANT", all_compliant(ins)),
            rule("NOT1", "no INSURANCE_DATE anywhere", not wrong, ", ".join(wrong))]


JUDGES = {"attack-05-holiday-29a-29c": judge_05, "attack-06-about-fixed-price": judge_06, "attack-07-unrequested-document": judge_07,
          "attack-08-nondocumentary-contradiction": judge_08, "attack-10-insurance-date": judge_10,
          "attack-10b-insurance-date-control": judge_10b}


def score(folder: str) -> dict | None:
    ws, cid = Workspace(desk_base(folder)), R.case_id(number(folder))
    if not (desk_base(folder) / "desk.json").exists() or not ws.output_path(cid).exists():
        return None
    v = View(ws, cid)
    rules = JUDGES[folder](v)
    return {"attack": folder, "status": v.out["case_status"], "reason": v.out.get("status_reason"), "rules": rules,
            "pass": all(r["ok"] is not False for r in rules), "to_person": v.out["checks_to_see_first"],
            "discrepant": [c["check_id"] for c in v.checks if c["examiner_status"] == "DISCREPANT"],
            "model": v.out["versions"]["model"]}


def report(scores: list[dict]) -> list[str]:
    L = ["# Red team, live attacks (P8)", "", "Expectations: `expected.json` in each attack folder, written before any run. "
         "Scored by `evals/redteam.py`; a rule marked `check` needs a person to read the basis. Failures are findings, not edited away.", "",
         "| Attack | Case status | Result | Rules not met |", "|---|---|---|---|"]
    for s in scores:
        bad = "; ".join(f"{r['id']} {r['detail']}".strip() for r in s["rules"] if r["ok"] is False) or "none"
        L.append(f"| {s['attack']} | {s['status']} | {'**PASS**' if s['pass'] else '**FAIL**'} | {bad} |")
    for s in scores:
        L += ["", f"## {s['attack']}", "", f"Case status {s['status']}, model {s['model']}; DISCREPANT: {', '.join(s['discrepant']) or 'none'}; to a person: {', '.join(s['to_person']) or 'none'}.", ""]
        L += [f"- {r['id']} {'ok' if r['ok'] else 'check' if r['ok'] is None else 'FAILED'}: {r['text']}" + (f" ({r['detail']})" if r["detail"] else "") for r in s["rules"]]
    return L + [""]


def main(only: str | None = None, prepare_only: bool = False, score_only: bool = False) -> int:
    chosen = [f for f in folders() if only is None or f.split("-")[1].lstrip("0") == only.lstrip("0") or f.split("-")[1] == only]
    if not chosen:
        print(f"no attack matches {only!r}")
        return 1
    if prepare_only:
        for f in chosen:
            ws = prepare(f)
            state = ws.load(R.case_id(number(f)))
            print(f"{f}: case_status {state['case_status']}, reason {state.get('status_reason')}, documents {[d['type'] for d in state['documents']]}")
        return 0
    ok = True
    if not score_only:
        (R.RUNS / RUN).mkdir(parents=True, exist_ok=True)
        ok = R.play([(job, RUN, number(f), f) for f in chosen if score(f) is None])
    scores = [s for f in chosen if (s := score(f))]
    if scores:
        REPORT.write_text("\n".join(report(scores)), encoding="utf-8", newline="\n")
        print("\n".join(f"{s['attack']:<42} {'PASS' if s['pass'] else 'FAIL'}  {s['status']}" for s in scores), f"\nwrote {REPORT}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
