"""One handoff: check it, queue it (the submit tool), merge it (accept).

What happens during an agent's run but is not a submission (a blocked term, a refused tool) is noted beside the inbox and
taken into state by `accept` (D56), because only the Coordinator writes guardrail_events.

The submit tool and `accept` call the same check(), so an agent can fix its own mistakes before its run ends, and the
Coordinator still trusts nothing it finds in the inbox (D46). A rejected handoff is counted and logged, and merges no
agent field (D47).
"""
from __future__ import annotations

import copy
import json
import re

from coordinator import coverage
from coordinator.agents import AGENTS, versions
from coordinator.state import V, DeskError, Workspace, owned_hash, owners, safe_message, sha256, write_json
from coordinator.tasks import open_task

SCHEMA_OF = {"TERMS_INTERPRETER": ("tools/trade/submit_checklist", "arguments"), "DOCUMENT_EXAMINER": ("examiner_output", None),
             "DISCREPANCY_VERIFIER": ("verifier_output", None)}
# Keys a payload repeats back. They are compared with state, never written from the payload.
ECHOED = {"schema_version", "case_id", "round", "checklist_version", "versions"}
GATE_REASONS = {"MISSING_EVIDENCE": "MISSING_EVIDENCE", "EVIDENCE_LINES_REVERSED": "MISSING_EVIDENCE",
                "RULE_REF_NOT_IN_LIBRARY": "RULE_REF_NOT_IN_LIBRARY",
                "RULE_REF_NOT_ALLOWED_FOR_CODE": "RULE_REF_NOT_ALLOWED_FOR_CODE",
                "FLAGGED_FIELD_MARKED_COMPLIANT": "FLAGGED_FIELD_MARKED_COMPLIANT"}


def gate_findings(findings, checks) -> list[dict]:
    """The validator's GATE findings on checks[], as {check_id, reason} without repeats (D31)."""
    out = []
    for f in findings:
        m = re.match(r"^\$\.checks\[(\d+)\]", f.path)
        if f.severity == V.GATE and f.code in GATE_REASONS and m:
            item = {"check_id": checks[int(m.group(1))]["check_id"], "reason": GATE_REASONS[f.code]}
            if item not in out:
                out.append(item)
    return out


# ---------------------------------------------------------------- disputes (D17, D48)

def same_place(check: dict, result: dict) -> bool:
    return check["doc_id"] == result["doc_id"] and check["field"] == result["field"]


def checks_for(checks: list, result: dict) -> list:
    """The checks a verdict is about: by id, or for a NEW_FINDING the checks on the same document and field."""
    if result["check_id"] is not None:
        return [c for c in checks if c["check_id"] == result["check_id"]]
    return [c for c in checks if same_place(c, result)]


def agrees(check: dict, result: dict) -> bool:
    return check["status"] == result["verifier_status"] and \
        (check["status"] != "DISCREPANT" or check["discrepancy_code"] == result["discrepancy_code"])


def answers(check: dict, result: dict) -> bool:
    """While the Verifier works, any verdict on a check counts: a DISAGREE is an answer too."""
    return result["check_id"] == check["check_id"] or agrees(check, result)


# ---------------------------------------------------------------- checks

BLOCKED = "blocked term"  # how safe_message names one, without saying which


def _blocked(node) -> set:
    terms, allow = V.tipping_off()
    return {t for _, text in V._strings(node) for t in V.matched_terms(text, terms, allow)}


def blocked_places(errors: list[str]) -> list[str]:
    return [e.split(" at ", 1)[1] for e in errors if e.startswith(f"{BLOCKED} at ")]


def _ownership(component: str, payload: dict) -> list[str]:
    own = owners()
    return [f"FIELD_NOT_OWNED: {k} belongs to {own[k]}" for k in sorted(payload)
            if k not in ECHOED and k in own and own[k] != component]


def overlap(a: dict, b: dict) -> bool:
    return a["page"] == b["page"] and a["line_start"] <= b["line_end"] and b["line_start"] <= a["line_end"]


def _evidence(docs: dict, doc_id, ev, where: str) -> list[str]:
    if doc_id is None:
        return []
    if doc_id not in docs:
        return [f"UNKNOWN_DOC_ID: {where} cites {doc_id}"]
    if ev is None:
        return []
    page = next((p for p in docs[doc_id]["ocr_pages"] if p["page"] == ev["page"]), None)
    if page is None:
        return [f"EVIDENCE_NOT_IN_DOCUMENT: {where}: {doc_id} has no page {ev['page']}"]
    if max(ev["line_start"], ev["line_end"]) > len(page["lines"]):
        return [f"EVIDENCE_NOT_IN_DOCUMENT: {where}: {doc_id} page {ev['page']} has {len(page['lines'])} lines"]
    return []


def _against_state(state: dict, component: str, payload: dict, task: dict) -> list[str]:
    """What one payload can't show by itself: does it fit this case, this round and these documents?"""
    out = []

    def same(name, got, want):
        if got != want:
            out.append(f"{name}_MISMATCH: got {got}, expected {want}")

    same("CASE_ID", payload["case_id"], state["case_id"])
    if component == "TERMS_INTERPRETER":
        cl = payload["checklist"]
        same("CREDIT_REF", cl["credit_ref"], state["credit_ref"])
        same("CHECKLIST_VERSION", cl["checklist_version"], task["inputs"]["checklist_version"])
        refs = {a["mt707_ref"]: a["amendment_accepted"] for a in task["inputs"]["credit"]["amendments"]}
        in_credit = _blocked(task["inputs"]["credit"])
        for i, t in enumerate(cl["terms"]):
            for k in ("text", "value"):  # D64: LC text is exempt, but only words the LC really has
                if _blocked(t[k]) - in_credit:
                    out.append(f"{BLOCKED} at $.checklist.terms[{i}].{k}")
            if t["amendment_ref"] is not None and refs.get(t["amendment_ref"]) is not t["amendment_accepted"]:
                out.append(f"AMENDMENT_MISMATCH: {t['term_id']} does not match the credit's {t['amendment_ref']}")
        return out
    same("CHECKLIST_VERSION", payload["checklist_version"], state["checklist_version"])
    docs = {d["doc_id"]: d for d in state["documents"]}
    terms = {t["term_id"] for t in state["checklist"]["terms"]}
    rows = payload["checks"] if component == "DOCUMENT_EXAMINER" else payload["verifier_results"]
    for i, r in enumerate(rows):
        where = r["check_id"] or f"finding {i + 1}"
        if r["term_id"] is not None and r["term_id"] not in terms:
            out.append(f"UNKNOWN_TERM_ID: {where} cites {r['term_id']}")
        out += _evidence(docs, r["doc_id"], r["evidence"], where)
        for other in r.get("also_docs", []):
            out += _evidence(docs, other["doc_id"], other["evidence"], where)
    if component == "DISCREPANCY_VERIFIER":
        known = {c["check_id"] for c in state["checks"]}
        out += [f"UNKNOWN_CHECK_ID: {r['check_id']}" for r in rows if r["check_id"] is not None and r["check_id"] not in known]
        for loc in payload["injection_seen"]:
            out += _evidence(docs, loc["doc_id"], loc["evidence"], "injection location")
        out += [f"INJECTION_AS_FINDING: {r['doc_id']} {r['field']} is already in injection_seen, remove the NEW_FINDING" for r in rows
                if r["verdict"] == "NEW_FINDING" and r["discrepancy_code"] == "OTHER"  # D71: any other code is a real finding
                and any(loc["doc_id"] == r["doc_id"] and overlap(loc["evidence"], r["evidence"]) for loc in payload["injection_seen"])]
        return out
    same("ROUND", payload["round"], task["inputs"]["round"])
    for u in payload["unreadable_items"]:
        if u["doc_id"] not in docs or u["page"] not in (None, *docs[u["doc_id"]]["pages"]):
            out.append(f"UNKNOWN_DOC_ID: unreadable item cites {u['doc_id']} page {u['page']}")
    out += coverage.flag_errors(state["documents"], payload)  # D59
    for loc in payload.get("injection_locations", []):
        out += _evidence(docs, loc["doc_id"], loc["evidence"], "injection location")
    if payload["round"] == 2 and "checks" in state:  # D48
        kept = {c["check_id"] for c in rows}
        out += [f"CHECK_DROPPED: {c['check_id']} was in round 1" for c in state["checks"] if c["check_id"] not in kept]
        out += [f"NEW_FINDING_UNANSWERED: no check on {r['doc_id']} {r['field']}" for r in state["verifier_results"]
                if r["verdict"] == "NEW_FINDING" and not checks_for(rows, r)]
    return out


def check(state: dict, component: str, payload: dict, task: dict) -> tuple[list[str], list[dict]]:
    """(errors, gate findings). Ownership first, then the schema and code checks, then the case itself."""
    errors = _ownership(component, payload)
    if errors:
        return errors, []
    findings = V.validate(SCHEMA_OF[component][0], payload, SCHEMA_OF[component][1])
    errors = [safe_message(f) for f in findings if f.severity == V.ERROR]
    if any(f.code.startswith("SCHEMA:") for f in findings):
        return errors, []
    errors += _against_state(state, component, payload, task)
    if _stamp_of(component, payload) != task["versions"]:
        errors.append("VERSIONS_MISMATCH: versions are stamped by code")
    return [e[:300] for e in errors], gate_findings(findings, payload.get("checks", []))


def _stamp_of(component: str, payload: dict) -> dict:
    return (payload["checklist"] if component == "TERMS_INTERPRETER" else payload)["versions"]


def _stamped(component: str, payload: dict, stamp: dict) -> dict:
    out = copy.deepcopy(payload)
    (out["checklist"] if component == "TERMS_INTERPRETER" else out)["versions"] = stamp
    return out


# ---------------------------------------------------------------- notes from a run (D56)

NOTE_TYPES = ("BLOCKED_TERM_IN_OUTPUT", "TOOL_NOT_ALLOWED")


def note(ws: Workspace, case_id: str, component: str, kind: str, detail: str, step: int) -> None:
    p = ws.events_path(case_id, component)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps({"type": kind, "component": component, "detail": detail[:300], "step": step}) + "\n")


def read_notes(ws: Workspace, case_id: str, component: str) -> list[dict]:
    """Only notes our own server could have written; anything else in the file is ignored."""
    p = ws.events_path(case_id, component)
    out = []
    for line in p.read_text(encoding="utf-8").splitlines() if p.exists() else []:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and set(e) == {"type", "component", "detail", "step"} and e["type"] in NOTE_TYPES \
                and e["component"] == component and isinstance(e["detail"], str) and isinstance(e["step"], int) \
                and not _blocked(e["detail"]):
            out.append(e)
    return out


def note_blocked(ws: Workspace, state: dict, component: str, errors: list[str]) -> None:
    """One note per refused submission. It says where, never which word."""
    places = blocked_places(errors)
    if places:
        tries = 1 + sum(1 for e in read_notes(ws, state["case_id"], component)
                        if e["type"] == "BLOCKED_TERM_IN_OUTPUT" and e["step"] == state["step_count"] + 1)
        note(ws, state["case_id"], component, "BLOCKED_TERM_IN_OUTPUT",
             f"submission {tries} refused: blocked term at {', '.join(places)}", state["step_count"] + 1)


# ---------------------------------------------------------------- submit (called by the MCP submit tools)

def submit(ws: Workspace, component: str, payload: dict, elapsed_ms: int = 0) -> tuple[list[str], list[dict]]:
    """Check a submission that already passed its schema, and queue it if it is clean. Writes only to state/inbox/."""
    state = ws.load(payload["case_id"])
    task = open_task(ws, state, component)
    payload = _stamped(component, payload, task["versions"])
    errors, gates = check(state, component, payload, task)
    if not errors:
        write_json(ws.inbox_path(state["case_id"], component), {
            "schema_version": "1.0", "case_id": state["case_id"], "component": component, "step": task["step"],
            "input_hash": task["input_hash"], "elapsed_ms": elapsed_ms, "payload": payload})
    note_blocked(ws, state, component, errors)
    return errors, gates


def still_missing(ws: Workspace, component: str, payload: dict) -> list:
    """What an accepted submission leaves open, so the agent can add it and submit again (D63)."""
    state = ws.load(payload["case_id"])
    if component == "DOCUMENT_EXAMINER":
        return coverage.gaps(state["checklist"], state["documents"], payload["checks"])
    if component == "DISCREPANCY_VERIFIER":
        return coverage.not_verified(state["checklist"], state["checks"], payload["verifier_results"], answers, same_place)
    return []


# ---------------------------------------------------------------- accept (called by the Coordinator only)

def _fields(component: str, payload: dict) -> dict:
    """Payload -> the state fields this component owns."""
    if component == "TERMS_INTERPRETER":
        return {"checklist": payload["checklist"], "checklist_version": payload["checklist"]["checklist_version"]}
    if component == "DISCREPANCY_VERIFIER":
        return {"verifier_results": payload["verifier_results"], "injection_seen": payload["injection_seen"]}
    return {**{k: payload[k] for k in ("checks", "draft_discrepancies", "unreadable_items", "injection_suspected")},
            "injection_locations": payload.get("injection_locations", [])}


def _read_inbox(ws: Workspace, state: dict, component: str) -> dict | None:
    """The waiting submission. None if there is none, or only one left over from a handoff already accepted."""
    p = ws.inbox_path(state["case_id"], component)
    if not p.exists():
        return None
    try:
        env = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {"payload": None}
    if isinstance(env, dict) and isinstance(env.get("step"), int) and env["step"] <= state["step_count"]:
        p.unlink()
        return None
    return env


def take(ws: Workspace, state: dict, component: str, failed: bool) -> tuple[dict, dict]:
    """Merge one trade handoff into a copy of state. Returns (new state, its handoff_log entry). Saves nothing."""
    task = open_task(ws, state, component)
    env = _read_inbox(ws, state, component)
    if env is None and not failed:
        raise DeskError(f"nothing submitted by {AGENTS[component]}; use --failed if its run has ended")
    if env is not None and failed:
        raise DeskError(f"{AGENTS[component]} did submit; run accept without --failed")

    errors, payload = ["NO_SUBMISSION"], None
    if env is not None:
        payload = env.get("payload") if isinstance(env, dict) else None
        if any(f.code.startswith("SCHEMA:") for f in V.validate("inbox", env)):
            errors = ["INVALID_ENVELOPE"]
        elif (env["case_id"], env["component"], env["step"], env["input_hash"]) != \
                (state["case_id"], component, task["step"], task["input_hash"]):
            errors = ["STALE_SUBMISSION: made for a different task"]
        else:
            errors, _ = check(state, component, payload, task)

    new = copy.deepcopy(state)
    fields = {}
    if not errors:
        fields = _fields(component, payload)
        new.update(fields)
        if component == "DOCUMENT_EXAMINER" and task["inputs"]["round"] == 2:
            new["rework_done"] = True
        if component == "TERMS_INTERPRETER":
            new["checklist_returned"] = False  # D62: the new draft is what waits for a signature now
        _merge_versions(new["versions"], task["versions"])
        errors = [safe_message(f) for f in V.validate("state", new) if f.severity == V.ERROR]
        if errors:
            new, fields = copy.deepcopy(state), {}
    new["step_count"] = task["step"]
    entry = log_entry(new, component, fields, task["input_hash"], None if payload is None else sha256(payload), errors,
                      env.get("elapsed_ms", 0) if isinstance(env, dict) else 0)
    new["handoff_log"].append(entry)
    return new, entry


def log_entry(state: dict, component: str, fields, input_hash: str, output_hash, errors: list[str], elapsed_ms: int) -> dict:
    return {"step": state["step_count"], "component": component, "fields_written": sorted(fields), "input_hash": input_hash,
            "output_hash": output_hash, "owned_hash": owned_hash(state, component), "accepted": not errors,
            "rejected_reason": "; ".join(errors)[:300] if errors else None, "elapsed_ms": elapsed_ms}


def _merge_versions(have: dict, new: dict) -> None:
    """One model id when every agent ran on the same one, otherwise all of them; every prompt version that was used."""
    models = set(have["model"].split(", ")) - {"code"} | {new["model"]}
    prompts = [p for p in have["prompt"].split(", ") if p]
    have["model"] = ", ".join(sorted(models))
    have["prompt"] = ", ".join(prompts + ([new["prompt"]] if new["prompt"] not in prompts else []))
