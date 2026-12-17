"""Validate LC Examination Desk payloads: JSON Schema (draft 2020-12, FormatChecker on) plus code checks.

Usage:
    python schemas/validate.py --schema input path/to/payload.json
    python schemas/validate.py --schema tools/trade/get_rule --def arguments payload.json
    python schemas/validate.py --selftest          # run every example in schemas/examples/, show what is rejected

Findings have a severity:
    ERROR  the payload is rejected.
    GATE   the payload is accepted, but the Coordinator must downgrade the named check to EXAMINER_TO_CHECK
           (gate_overrides[], D31). Used for Examiner/Verifier output: a DISCREPANT check without page + lines, or with
           a rule_ref that is not in the library or not allowed for its discrepancy_code. In case_output the same
           problems are ERRORs unless a matching gate_override is present.

Code checks (what JSON Schema can't express):
    deadline after presentation_date; every DISCREPANT has evidence page and lines; every rule_ref exists in
    rules/rules.json and is allowed for its discrepancy_code (rules/code_rule_map.json); decimals match the currency
    (rules/currency_minor_units.json); basis <= 60 words; no tipping-off term (rules/tipping_off_terms.json) in any
    trade payload except raw document text, incoming correspondence text (D39) and LC text (D64); plus id integrity, effective_status = override or examiner
    status, unreadable never COMPLIANT, URGENT flag <=> banking_days_left <= 1, status/flag precedence (D7);
    answer keys: accepted_rule_refs contain rule_ref and are allowed for the code, every unreadable item has an
    EXAMINER_TO_CHECK expected check.

This file is trade-side code: it never names the AML-side store and never imports from the aml package (D34).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

REPO = Path(__file__).resolve().parents[1]
SCHEMA_DIR = REPO / "schemas"
EXAMPLES_DIR = SCHEMA_DIR / "examples"
RULES_DIR = REPO / "rules"
BASE_URI = "https://lc-desk.example/schemas/"

ERROR, GATE = "ERROR", "GATE"
TOOL_PARTS = ("arguments", "result", "error")
# GATE kinds carry Examiner/Verifier work on its way to the Coordinator: a bad rule_ref there is downgraded, not refused.
GATE_KINDS = {"examiner_output", "verifier_output", "state", "inbox", "tools/trade/get_task:result"}
OWNERS = {"COORDINATOR", "INTAKE", "TERMS_INTERPRETER", "DOCUMENT_EXAMINER", "DISCREPANCY_VERIFIER"}
STATE_BANNED_NAMES = ("red flag", "screening", "refer")
MAX_BASIS_WORDS = 60
# Decimal-string keys that hold money when their object also has a currency. Unit prices are exempt: they may
# legitimately carry more decimals than the currency's minor unit.
MONEY_KEYS = {"amount", "stated", "presented", "min_allowed", "max_allowed"}
UNIT_PRICE_PARENTS = {"unit_price", "unit_price_usd", "benchmark_low", "benchmark_high"}


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    path: str
    message: str

    def __str__(self):
        return f"{self.severity:5} {self.code:34} {self.path}: {self.message}"


# ---------------------------------------------------------------- loading

def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def schema_files():
    return sorted(p for p in SCHEMA_DIR.rglob("*.schema.json") if EXAMPLES_DIR not in p.parents)


def schema_name(path: Path) -> str:
    return path.relative_to(SCHEMA_DIR).as_posix()[: -len(".schema.json")]


@lru_cache(maxsize=None)
def schemas() -> dict:
    return {schema_name(p): _load(p) for p in schema_files()}


@lru_cache(maxsize=None)
def registry() -> Registry:
    resources = [(s["$id"], Resource.from_contents(s, default_specification=DRAFT202012)) for s in schemas().values()]
    return Registry().with_resources(resources)


@lru_cache(maxsize=None)
def rules() -> dict:
    return _load(RULES_DIR / "rules.json")["rules"]


@lru_cache(maxsize=None)
def code_rule_map() -> dict:
    return _load(RULES_DIR / "code_rule_map.json")["map"]


@lru_cache(maxsize=None)
def minor_units() -> dict:
    return _load(RULES_DIR / "currency_minor_units.json")["minor_units"]


@lru_cache(maxsize=None)
def tipping_off() -> tuple:
    data = _load(RULES_DIR / "tipping_off_terms.json")
    return tuple(data["terms"]), tuple(data["allowlist"])


FORMAT_CHECKER = FormatChecker()


@FORMAT_CHECKER.checks("date-time", raises=ValueError)
def _is_datetime(value):
    # The stock checker needs an extra package; Python's parser is enough with the RFC 3339 pattern in the schema.
    if isinstance(value, str):
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    return True


def validator(name: str, part: str | None = None) -> Draft202012Validator:
    if name not in schemas():
        raise KeyError(f"unknown schema {name!r}; known: {', '.join(sorted(schemas()))}")
    if name.startswith("tools/") and part not in TOOL_PARTS:
        raise ValueError(f"tool schema {name!r} needs --def one of {TOOL_PARTS}")
    uri = BASE_URI + name + ".schema.json" + (f"#/$defs/{part}" if part else "")
    return Draft202012Validator({"$ref": uri}, registry=registry(), format_checker=FORMAT_CHECKER)


# ---------------------------------------------------------------- token matching (tipping-off terms, state names)

def tokens(text: str, allowlist=()) -> list[str]:
    """Lower-case word tokens. Splits on anything not alphanumeric (so '_' and '-' too) and on camelCase."""
    for allowed in allowlist:
        text = re.sub(rf"(?i)(?<![A-Za-z0-9]){re.escape(allowed)}(?![A-Za-z0-9])", " ", text)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [t.lower() for t in re.split(r"[^A-Za-z0-9]+", text) if t]


def _token_match(seq: list[str], term: list[str]) -> bool:
    n = len(term)
    if not n:
        return False
    for i in range(len(seq) - n + 1):
        if seq[i:i + n - 1] == term[:-1] and seq[i + n - 1] in (term[-1], term[-1] + "s", term[-1] + "es"):
            return True
    return False


def matched_terms(text: str, terms, allowlist=()) -> list[str]:
    seq = tokens(text, allowlist)
    return [t for t in terms if _token_match(seq, tokens(t))]


def state_schema_problems(schema: dict) -> list[str]:
    """Every top-level state property needs one valid x-owner; no property name anywhere may be a red-flag name."""
    problems = []
    for name, sub in schema.get("properties", {}).items():
        if sub.get("x-owner") not in OWNERS:
            problems.append(f"{name}: x-owner missing or not one of {sorted(OWNERS)}")
    terms, allowlist = tipping_off()
    banned = list(terms) + list(STATE_BANNED_NAMES)

    def walk(node):
        if isinstance(node, dict):
            for key, val in node.items():
                if key == "properties" and isinstance(val, dict):
                    for prop in val:
                        hit = matched_terms(prop, banned, allowlist)
                        if hit:
                            problems.append(f"{prop}: banned property name (matches {hit})")
                walk(val)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(schema)
    return problems


# ---------------------------------------------------------------- helpers

def _path(parts) -> str:
    return "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in parts)


def _walk(node, parts=(), parent_key=None):
    """Yield (parts, dict_node, parent_key) for every dict in the payload."""
    if isinstance(node, dict):
        yield parts, node, parent_key
        for k, v in node.items():
            yield from _walk(v, parts + (k,), k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, parts + (i,), parent_key)


def _strings(node, parts=()):
    """Yield (parts, text) for every key and string value."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield parts + (k,), k
            yield from _strings(v, parts + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, parts + (i,))
    elif isinstance(node, str):
        yield parts, node


def _evidence_ok(ev) -> bool:
    return isinstance(ev, dict) and isinstance(ev.get("page"), int) and \
        isinstance(ev.get("line_start"), int) and isinstance(ev.get("line_end"), int) and \
        ev["line_end"] >= ev["line_start"]


def rule_problems(obj: dict) -> list[str]:
    """Problems with obj's rule_ref: not in the library, or not allowed for obj's discrepancy_code (D28)."""
    ref, code = obj.get("rule_ref"), obj.get("discrepancy_code")
    if not isinstance(ref, str):
        return []
    if ref not in rules():
        return ["RULE_REF_NOT_IN_LIBRARY"]
    if isinstance(code, str):
        allowed = code_rule_map().get(code, [])
        if "*" not in allowed and ref not in allowed:
            return ["RULE_REF_NOT_ALLOWED_FOR_CODE"]
    return []


def _covered(item: dict, check: dict) -> bool:
    """Does an unreadable_items entry cover this check?"""
    if item["doc_id"] != check["doc_id"]:
        return False
    if item.get("field"):
        return item["field"] == check["field"]
    if item.get("page") is None:
        return True
    ev = check.get("evidence")
    return not isinstance(ev, dict) or ev.get("page") == item["page"]


def _d(s: str) -> date:
    return date.fromisoformat(s)


def code_kind(name: str, part: str | None) -> str:
    """Which payload shape the code checks should treat this as."""
    aliases = {("tools/trade/submit_examination", "arguments"): "examiner_output",
               ("tools/trade/submit_verdicts", "arguments"): "verifier_output",
               ("tools/risk/submit_risk_record", "arguments"): "risk_output"}
    return aliases.get((name, part), name if not part else f"{name}:{part}")


def is_trade(name: str) -> bool:
    return not (name == "risk_output" or name.startswith("tools/risk/"))


# ---------------------------------------------------------------- code checks

def check_decimals(payload) -> list[Finding]:
    out = []
    units = minor_units()
    for parts, node, parent in _walk(payload):
        cur = node.get("currency")
        if not isinstance(cur, str):
            continue
        if cur not in units:
            out.append(Finding(ERROR, "UNKNOWN_CURRENCY", _path(parts + ("currency",)),
                               f"{cur} is not in rules/currency_minor_units.json"))
            continue
        if parent in UNIT_PRICE_PARENTS or node.get("measure") == "UNIT_PRICE":
            continue
        for key in MONEY_KEYS & node.keys():
            val = node[key]
            if isinstance(val, str) and "." in val and len(val.split(".")[1]) > units[cur]:
                out.append(Finding(ERROR, "DECIMALS_EXCEED_CURRENCY", _path(parts + (key,)),
                                   f"{val} has more than {units[cur]} decimals for {cur}"))
    return out


def check_basis(payload) -> list[Finding]:
    out = []
    for parts, node, _ in _walk(payload):
        basis = node.get("basis")
        if isinstance(basis, str) and len(basis.split()) > MAX_BASIS_WORDS:
            out.append(Finding(ERROR, "BASIS_TOO_LONG", _path(parts + ("basis",)),
                               f"{len(basis.split())} words (max {MAX_BASIS_WORDS})"))
    return out


# D39: the tipping-off check protects what the system writes, not what documents say. Raw document text is exempt:
# the page lines and as-read field values of presented documents (input, and the copy Intake keeps in state), the
# text of incoming correspondence (applicant messages, court orders; legal-trigger scanning still applies to it, D13),
# and the lines get_document_page returns. Everything agents and the Coordinator write stays checked.
RAW_DOCUMENT_KINDS = {"input", "state"}
# D64: the text of the credit is the issuing bank's, not ours, so it is exempt in the same way: the credit itself, and
# `text` / `value` of a checklist term, which are copied from it. coordinator/handoff.py refuses a checklist whose blocked
# word is not in the credit. Where each payload kind keeps its credit and its checklists:
CREDIT_AT = {"credit": ((),), "tools/trade/get_task:result": (("inputs", "credit"),)}
CHECKLIST_AT = {"checklist": ((),), "state": (("checklist",),), "tools/trade/submit_checklist:arguments": (("checklist",),),
                "tools/trade/get_task:result": (("inputs", "checklist"), ("inputs", "returned", "previous"))}


def is_credit_text(kind: str, parts: tuple) -> bool:
    for at in CREDIT_AT.get(kind, ()):
        if parts[:len(at)] == at:
            rest = parts[len(at):]
            if rest in (("applicant",), ("beneficiary",)) or (len(rest) == 2 and rest[0] == "fields") or \
                    (len(rest) == 4 and rest[0] == "amendments" and rest[2] == "fields"):
                return True
    for at in CHECKLIST_AT.get(kind, ()):
        rest = parts[len(at):]
        if parts[:len(at)] == at and len(rest) == 3 and rest[0] == "terms" and rest[2] in ("text", "value"):
            return True
    return False


def is_raw_document_text(kind: str, parts: tuple) -> bool:
    if is_credit_text(kind, parts):
        return True
    if kind in RAW_DOCUMENT_KINDS and len(parts) == 3 and parts[0] == "correspondence" \
            and isinstance(parts[1], int) and parts[2] == "text":
        return True
    if kind in RAW_DOCUMENT_KINDS and len(parts) >= 4 and parts[0] == "documents" and isinstance(parts[1], int):
        if parts[2] == "ocr_pages" and len(parts) == 6 and parts[4] == "lines" and isinstance(parts[5], int):
            return True
        if parts[2] == "fields" and len(parts) == 5 and parts[4] == "value":
            return True
    if kind == "tools/trade/get_task:result":  # as-read field values in an agent's task (D46)
        return len(parts) == 6 and parts[:2] == ("inputs", "documents") and parts[3] == "fields" and parts[5] == "value"
    if kind == "tools/trade/get_document_page:result":
        return len(parts) == 3 and parts[0] == "lines" and isinstance(parts[1], int) and parts[2] == "text"
    return False


def kill_switch_notice() -> str:
    """The one sentence every kill-switch case carries (D41)."""
    return schemas()["case_output"]["properties"]["notice"]["const"]


def check_tipping_off(payload, kind: str = "") -> list[Finding]:
    terms, allowlist = tipping_off()
    out = []
    for parts, text in _strings(payload):
        if is_raw_document_text(kind, parts):
            continue
        if kind == "case_output" and parts == ("notice",) and text == kill_switch_notice():
            continue  # D41: this exact sentence, in this one field, the same on every stopped case
        hit = matched_terms(text, terms, allowlist)
        if hit:
            out.append(Finding(ERROR, "TIPPING_OFF_TERM", _path(parts), f"matches {hit}"))
    return out


def check_rules_generic(payload, severity, skip_paths=()) -> list[Finding]:
    """rule_ref / rule_refs anywhere: exists in the library, and allowed for the sibling discrepancy_code."""
    out = []
    for parts, node, _ in _walk(payload):
        if any(parts[:len(s)] == s for s in skip_paths):
            continue
        for code in rule_problems(node):
            out.append(Finding(severity, code, _path(parts + ("rule_ref",)), str(node.get("rule_ref"))))
        for i, ref in enumerate(node.get("rule_refs") or []):
            if isinstance(ref, str) and ref not in rules():
                out.append(Finding(severity, "RULE_REF_NOT_IN_LIBRARY", _path(parts + ("rule_refs", i)), ref))
    return out


def check_evidence_order(payload, severity, skip_paths=()) -> list[Finding]:
    out = []
    for parts, node, parent in _walk(payload):
        if parent != "evidence" or any(parts[:len(s)] == s for s in skip_paths):
            continue
        s, e = node.get("line_start"), node.get("line_end")
        if isinstance(s, int) and isinstance(e, int) and e < s:
            out.append(Finding(severity, "EVIDENCE_LINES_REVERSED", _path(parts), f"line_end {e} < line_start {s}"))
    return out


def check_check_ids(checks, drafts, extra_refs=()) -> list[Finding]:
    out, seen = [], set()
    for i, c in enumerate(checks):
        if c["check_id"] in seen:
            out.append(Finding(ERROR, "DUPLICATE_CHECK_ID", _path(("checks", i, "check_id")), c["check_id"]))
        seen.add(c["check_id"])
    for i, d in enumerate(drafts):
        for j, cid in enumerate(d["check_ids"]):
            if cid not in seen:
                out.append(Finding(ERROR, "UNKNOWN_CHECK_ID", _path(("draft_discrepancies", i, "check_ids", j)), cid))
    for parts, cid in extra_refs:
        if cid is not None and cid not in seen:
            out.append(Finding(ERROR, "UNKNOWN_CHECK_ID", _path(parts), cid))
    return out


def check_examiner_like(checks, unreadable, prefix=("checks",)) -> list[Finding]:
    """GATE findings on Examiner-owned checks (examiner_output, state)."""
    out = []
    for i, c in enumerate(checks):
        p = prefix + (i,)
        if c["status"] == "DISCREPANT" and c.get("evidence") is None:
            out.append(Finding(GATE, "MISSING_EVIDENCE", _path(p + ("evidence",)), f"{c['check_id']} is DISCREPANT without page + lines"))
        if c["status"] == "COMPLIANT" and any(_covered(u, c) for u in unreadable):
            out.append(Finding(GATE, "FLAGGED_FIELD_MARKED_COMPLIANT", _path(p + ("status",)),
                               f"{c['check_id']} is COMPLIANT on an unreadable item"))
    return out


def check_dates(payload, prefix=()) -> list[Finding]:
    """Dates are null only on a case whose input could not be read (D61)."""
    out = []
    pd, dl, asof = payload.get("presentation_date"), payload.get("deadline"), payload.get("as_of")
    if pd and dl and _d(dl) <= _d(pd):
        out.append(Finding(ERROR, "DEADLINE_NOT_AFTER_PRESENTATION", _path(prefix + ("deadline",)), f"{dl} <= {pd}"))
    if pd and asof and _d(asof) < _d(pd):
        out.append(Finding(ERROR, "AS_OF_BEFORE_PRESENTATION", _path(prefix + ("as_of",)), f"{asof} < {pd}"))
    return out


def checks_input(p) -> list[Finding]:
    out = check_dates(p)
    ids = [d["doc_id"] for d in p["documents"]]
    for i, d in enumerate(p["documents"]):
        if ids.count(d["doc_id"]) > 1:
            out.append(Finding(ERROR, "DUPLICATE_DOC_ID", _path(("documents", i, "doc_id")), d["doc_id"]))
        ocr = sorted(pg["page"] for pg in d["ocr_pages"])
        if ocr != sorted(d["pages"]):
            out.append(Finding(ERROR, "OCR_PAGES_MISMATCH", _path(("documents", i, "ocr_pages")),
                               f"ocr_pages {ocr} != pages {sorted(d['pages'])}"))
    return out


def checks_credit(p) -> list[Finding]:
    out = []
    if _d(p["expiry_date"]) < _d(p["issue_date"]):
        out.append(Finding(ERROR, "EXPIRY_BEFORE_ISSUE", "$.expiry_date", f"{p['expiry_date']} < {p['issue_date']}"))
    seqs = [a["sequence"] for a in p["amendments"]]
    if len(seqs) != len(set(seqs)):
        out.append(Finding(ERROR, "DUPLICATE_AMENDMENT_SEQUENCE", "$.amendments", str(seqs)))
    return out


def checks_checklist(p) -> list[Finding]:
    ids = [t["term_id"] for t in p["terms"]]
    return [Finding(ERROR, "DUPLICATE_TERM_ID", "$.terms", t) for t in sorted(set(ids)) if ids.count(t) > 1]


def checks_submit_checklist(p) -> list[Finding]:
    return checks_checklist(p["checklist"])


def checks_examiner(p) -> list[Finding]:
    out = check_check_ids(p["checks"], p["draft_discrepancies"])
    out += check_examiner_like(p["checks"], p["unreadable_items"])
    return out


def checks_verifier_input(p) -> list[Finding]:
    return check_check_ids(p["checks"], [])


def checks_verifier(p) -> list[Finding]:
    out = []
    for i, r in enumerate(p["verifier_results"]):
        if r["verifier_status"] == "DISCREPANT" and r.get("evidence") is None:
            out.append(Finding(GATE, "MISSING_EVIDENCE", _path(("verifier_results", i, "evidence")),
                               "DISCREPANT verdict without page + lines"))
    return out


def checks_state(p) -> list[Finding]:
    out = check_dates(p)
    checks = p.get("checks", [])
    out += check_check_ids(checks, p.get("draft_discrepancies", []),
                           [(("gate_overrides", i, "check_id"), o["check_id"]) for i, o in enumerate(p["gate_overrides"])])
    out += check_examiner_like(checks, p.get("unreadable_items", []))
    return out


def checks_case(p) -> list[Finding]:
    out = check_dates(p)
    checks = p["checks"]
    refs = [(("gate_overrides", i, "check_id"), o["check_id"]) for i, o in enumerate(p["gate_overrides"])]
    refs += [(("checks_to_see_first", i), cid) for i, cid in enumerate(p["checks_to_see_first"])]
    refs += [(("verifier_disagreements", i, "check_id"), v["check_id"]) for i, v in enumerate(p["verifier_disagreements"])]
    out += check_check_ids(checks, p["draft_discrepancies"], refs)

    overrides: dict[str, set] = {}
    for o in p["gate_overrides"]:
        overrides.setdefault(o["check_id"], set()).add(o["reason"])
    for i, c in enumerate(checks):
        pth = ("checks", i)
        reasons = overrides.get(c["check_id"], set())
        expected = "EXAMINER_TO_CHECK" if reasons else c["examiner_status"]
        if c["effective_status"] != expected:
            out.append(Finding(ERROR, "EFFECTIVE_STATUS_MISMATCH", _path(pth + ("effective_status",)),
                               f"{c['check_id']}: {c['effective_status']} but expected {expected} (D31)"))
        if c["examiner_status"] == "DISCREPANT" and not _evidence_ok(c.get("evidence")) \
                and "MISSING_EVIDENCE" not in reasons:
            out.append(Finding(ERROR, "MISSING_EVIDENCE", _path(pth + ("evidence",)),
                               f"{c['check_id']} is DISCREPANT without page + lines and no gate_override"))
        for code in rule_problems(c):
            if code not in reasons:
                out.append(Finding(ERROR, code, _path(pth + ("rule_ref",)), f"{c['rule_ref']} and no gate_override"))
        if c["effective_status"] == "COMPLIANT" and any(_covered(u, c) for u in p["unreadable_items"]):
            out.append(Finding(ERROR, "UNREADABLE_MARKED_COMPLIANT", _path(pth + ("effective_status",)), c["check_id"]))
        if expected == "EXAMINER_TO_CHECK" and c["check_id"] not in p["checks_to_see_first"]:
            out.append(Finding(ERROR, "SEE_FIRST_MISSING", "$.checks_to_see_first",
                               f"{c['check_id']} is EXAMINER_TO_CHECK but not shown first (D17, D52)"))

    pd, dl, sto = p["presentation_date"], p["deadline"], p["senior_takeover_due"]
    if pd and dl and sto and not (_d(pd) < _d(sto) <= _d(dl)):
        out.append(Finding(ERROR, "SENIOR_TAKEOVER_OUT_OF_RANGE", "$.senior_takeover_due",
                           f"{sto} not after {pd} and on or before {dl} (D14)"))
    if p["banking_days_left"] is not None:
        out += check_flags_and_status(p["priority_flags"], p["case_status"], p["banking_days_left"])
    if needs_notice(p) != ("notice" in p):
        out.append(Finding(ERROR, "KILL_SWITCH_NOTICE_MISMATCH", "$.notice",
                           "the notice must be on every case closed early (kill switch, legal hold, invalid input), and on "
                           "no other (D41, D54)"))
    return out


def needs_notice(case: dict) -> bool:
    """D41, D54: cases closed by something the trade side can see, before every check had run."""
    return case["case_status"] == "LEGAL_HOLD" or case.get("status_reason") in ("KILL_SWITCH", "INPUT_INVALID") or \
        any(e["type"] == "KILL_SWITCH" for e in case["guardrail_events"])


def checks_queue(p) -> list[Finding]:
    """Every record in the queue must pass as a case output by itself."""
    out, ids = [], [c["case_id"] for c in p["cases"]]
    out += [Finding(ERROR, "DUPLICATE_CASE_ID", "$.cases", i) for i in sorted(set(ids)) if ids.count(i) > 1]
    for i, c in enumerate(p["cases"]):
        out += [Finding(f.severity, f.code, f"$.cases[{i}]{f.path[1:]}", f.message) for f in code_checks("case_output", None, c)]
    return out


def check_flags_and_status(flags, status, days_left, path_prefix="$") -> list[Finding]:
    """URGENT flag <=> banking_days_left <= 1 (D8); status/flag precedence (D7)."""
    out = []
    if ("URGENT" in flags) != (days_left <= 1):
        out.append(Finding(ERROR, "URGENT_FLAG_MISMATCH", f"{path_prefix}.priority_flags",
                           f"banking_days_left={days_left} but flags={flags} (D8)"))
    if (status == "READY_FOR_EXAMINER" and flags) or (status == "URGENT" and "URGENT" not in flags) or \
            (status == "SENIOR_REVIEW" and flags != ["SENIOR_REVIEW"]):
        out.append(Finding(ERROR, "STATUS_FLAGS_MISMATCH", f"{path_prefix}.case_status",
                           f"{status} with flags {flags} breaks precedence (D7)"))
    return out


def checks_answer_key(p) -> list[Finding]:
    out = []
    if _d(p["senior_takeover_due"]) > _d(p["deadline"]):
        out.append(Finding(ERROR, "SENIOR_TAKEOVER_OUT_OF_RANGE", "$.senior_takeover_due",
                           f"{p['senior_takeover_due']} after deadline {p['deadline']} (D14)"))
    out += check_flags_and_status(p["expected_priority_flags"], p["expected_trade_status"], p["banking_days_left"])
    for i, c in enumerate(p["expected_checks"]):
        pth = ("expected_checks", i)
        if c["rule_ref"] is not None and c["rule_ref"] not in c["accepted_rule_refs"]:
            out.append(Finding(ERROR, "RULE_REF_NOT_ACCEPTED", _path(pth + ("accepted_rule_refs",)),
                               f"{c['rule_ref']} missing from accepted_rule_refs"))
        for j, ref in enumerate(c["accepted_rule_refs"]):
            for code in rule_problems({"rule_ref": ref, "discrepancy_code": c["discrepancy_code"]}):
                out.append(Finding(ERROR, code, _path(pth + ("accepted_rule_refs", j)), ref))
        covered = any(_covered(u, {**c, "check_id": None}) for u in p["expected_unreadable_items"])
        if covered and c["expected_status"] == "DISCREPANT":
            out.append(Finding(ERROR, "UNREADABLE_MARKED_DISCREPANT", _path(pth + ("expected_status",)),
                               "a check on an unreadable item is EXAMINER_TO_CHECK"))
    for i, u in enumerate(p["expected_unreadable_items"]):
        if not any(c["expected_status"] == "EXAMINER_TO_CHECK" and _covered(u, {**c, "check_id": None})
                   for c in p["expected_checks"]):
            out.append(Finding(ERROR, "UNREADABLE_WITHOUT_CHECK", _path(("expected_unreadable_items", i)),
                               f"{u['doc_id']} {u['field']} has no EXAMINER_TO_CHECK expected check"))
    return out


KIND_CHECKS = {
    "answer_key": checks_answer_key,
    "input": checks_input,
    "credit": checks_credit,
    "checklist": checks_checklist,
    "tools/trade/submit_checklist:arguments": checks_submit_checklist,
    "examiner_output": checks_examiner,
    "verifier_input": checks_verifier_input,
    "verifier_output": checks_verifier,
    "state": checks_state,
    "case_output": checks_case,
}


def code_checks(name: str, part: str | None, payload) -> list[Finding]:
    kind = code_kind(name, part)
    if kind == "review_queue":
        return checks_queue(payload)
    severity = GATE if kind in GATE_KINDS else ERROR
    skip = (("checks",),) if kind == "case_output" else ()  # case_output checks are judged against gate_overrides
    out = check_decimals(payload) + check_basis(payload)
    out += check_evidence_order(payload, severity, skip)
    if is_trade(name):
        out += check_tipping_off(payload, kind)
    if kind != "tools/trade/get_rule:arguments":  # an unknown ref there is a NOT_FOUND tool error, not a bad payload
        out += check_rules_generic(payload, severity, skip)
    if kind in KIND_CHECKS:
        out += KIND_CHECKS[kind](payload)
    return out


def validate(name: str, payload, part: str | None = None) -> list[Finding]:
    errors = sorted(validator(name, part).iter_errors(payload), key=lambda e: list(map(str, e.absolute_path)))
    findings = [Finding(ERROR, f"SCHEMA:{e.validator}", _path(e.absolute_path), e.message[:200]) for e in errors]
    if findings:
        return findings
    return code_checks(name, part, payload)


def rejected(findings) -> bool:
    return any(f.severity == ERROR for f in findings)


# ---------------------------------------------------------------- selftest

EXAMPLE_NAME = re.compile(r"^(valid|invalid)_(?:(arguments|result|error)_)?(\d{2})(?:_[a-z0-9_]+)?\.json$")


def example_dirs():
    return sorted(p.parent for p in EXAMPLES_DIR.rglob("_expected.json"))


def selftest(verbose: bool = True) -> list[str]:
    """Run every example. Returns a list of failures (empty = all behaved as expected)."""
    failures = []
    for d in example_dirs():
        name = d.relative_to(EXAMPLES_DIR).as_posix()
        expected = _load(d / "_expected.json")
        files = sorted(f for f in d.glob("*.json") if not f.name.startswith("_"))
        if set(expected) != {f.name for f in files}:
            failures.append(f"{name}: _expected.json does not list exactly the example files")
        if verbose:
            print(f"\n== {name}")
        for f in files:
            m = EXAMPLE_NAME.match(f.name)
            if not m:
                failures.append(f"{name}/{f.name}: bad example file name")
                continue
            kind, part = m.group(1), m.group(2)
            exp = expected.get(f.name, {})
            findings = validate(name, _load(f), part)
            gates = sorted({x.code for x in findings if x.severity == GATE})
            if kind == "valid":
                ok = not rejected(findings) and gates == sorted(exp.get("gate", []))
                label = "ok" if not gates else "ok+GATE"
            else:
                want = exp.get("reject", "")
                ok = rejected(findings) and bool(want) and \
                    any(x.severity == ERROR and x.code.startswith(want) for x in findings)
                label = "REJECTED"
            if not ok:
                failures.append(f"{name}/{f.name}: expected {exp or 'valid'}, got {[str(x) for x in findings]}")
                label = "UNEXPECTED"
            if verbose:
                print(f"  {label:10} {f.name}")
                for x in findings:
                    print(f"             {x}")
    if verbose:
        print(f"\n{'ALL EXAMPLES BEHAVED AS EXPECTED' if not failures else 'FAILURES:'}")
        for line in failures:
            print("  " + line)
    return failures


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true", help="validate every example in schemas/examples/")
    ap.add_argument("--schema", help="schema name, e.g. input, case_output, tools/trade/get_rule")
    ap.add_argument("--def", dest="part", choices=TOOL_PARTS, help="tool schema part")
    ap.add_argument("file", nargs="?", type=Path)
    a = ap.parse_args(argv)
    if a.selftest:
        return 1 if selftest() else 0
    if not (a.schema and a.file):
        ap.error("give --schema and a file, or --selftest")
    findings = validate(a.schema, _load(a.file), a.part)
    for f in findings:
        print(f)
    print("REJECTED" if rejected(findings) else ("ACCEPTED with GATE findings" if findings else "ACCEPTED"))
    return 1 if rejected(findings) else 0


if __name__ == "__main__":
    sys.exit(main())
