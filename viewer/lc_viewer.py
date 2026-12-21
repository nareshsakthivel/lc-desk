"""Read-only viewer for one desk folder: input on the left, the agents' work in the middle, the output on the right, and the trace below.

    python viewer/lc_viewer.py DESK_FOLDER [--port 8765]        then open http://127.0.0.1:8765/

DESK_FOLDER is an eval desk (state/, traces/, review_queue.json), the real desk's trade side, or a folder of replays
(CASE-NNNN/output.json and trace.jsonl). Standard library only. Binds to 127.0.0.1, answers GET only, starts no agent and
writes nothing. Every file it reads is built from a fixed name under the desk folder, the credit and presentation by exact
file name in the inputs folder that desk.json names, and runs.jsonl by exact name in the run folder above a desk. A file name
never comes from the request, and a link or junction that points elsewhere is refused. Trade side only: red-flag detail is
not here, and the only thing shown about a hold is aml_hold true or false (CLAUDE.md, information barrier). Mock data.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
CASE = re.compile(r"CASE-\d{4}")
STATE_FILE = re.compile(r"CASE-\d{4}\.json")
TOOL = {"TERMS_INTERPRETER": "submit_checklist", "DOCUMENT_EXAMINER": "submit_examination", "DISCREPANCY_VERIFIER": "submit_verdicts"}
AGENT = {"TERMS_INTERPRETER": "terms-interpreter", "DOCUMENT_EXAMINER": "document-examiner", "DISCREPANCY_VERIFIER": "discrepancy-verifier"}
RUN_FIELDS = ("agent", "ok", "seconds", "turns", "tokens_in", "tokens_cached", "tokens_out")
CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'"


class Refused(Exception):
    """A request for something this viewer does not serve."""


def span(doc_id, ev):
    return {"doc_id": doc_id, "page": ev["page"], "start": ev["line_start"], "end": ev["line_end"]} if ev and ev.get("line_start") else None


class Desk:
    def __init__(self, folder):
        self.base = Path(folder).resolve()
        if not self.base.is_dir():
            raise Refused(f"{folder} is not a folder")
        self.layout = "desk" if (self.base / "state").is_dir() else "replay"
        self.conf = self._conf()
        if not self.case_ids():
            raise Refused(f"{self.base}: no cases here (expected state/CASE-NNNN.json or CASE-NNNN/output.json)")

    # ------------------------------------------------------------ the one gate: fixed names, no redirects
    def _allowed(self, case: str | None) -> set[Path]:
        b = self.base
        ok = {b / "desk.json", b / "review_queue.json"}
        if case:
            ok |= {b / "state" / f"{case}.json", b / "state" / f"{case}.output.json", b / "traces" / f"{case}.jsonl", b / "round1.json",
                   b / case / "output.json", b / case / "trace.jsonl"}
            n = int(case.split("-")[1])
            d = self._inputs(n)
            if d:
                ok |= {d / "credit.json", d / "presentation.json"}
        run = self._run_dir()
        if run:
            ok.add(run / "runs.jsonl")
        return ok

    def _read(self, path: Path, case: str | None) -> str | None:
        if path not in self._allowed(case):
            raise Refused("not a file this viewer serves")
        if not path.is_file():
            return None
        if path.resolve() != path:
            raise Refused("a link or junction is not followed")
        return path.read_text(encoding="utf-8")

    def _json(self, path: Path, case: str | None):
        text = self._read(path, case)
        if text is None:
            return None
        try:
            return json.loads(text)
        except ValueError:
            return None

    def _conf(self) -> dict:
        p = self.base / "desk.json"
        if not p.is_file() or p.resolve() != p:
            return {}
        try:
            c = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return {}
        return c if isinstance(c, dict) else {}

    def _inputs(self, n: int) -> Path | None:
        if self.conf.get("inputs"):
            return Path(str(self.conf["inputs"])).resolve() / f"case-{n:02d}"
        if self.base == REPO:                         # the real desk's mock inputs
            return REPO / ("demo_data" if n >= 9001 else "sample_data") / f"case-{n:02d}"
        return None

    def _run_dir(self) -> Path | None:
        if self.layout == "desk" and self.base.name in ("trade", "interpreter") and self.base.parent.name.startswith("case-"):
            return self.base.parent.parent
        return None

    # ------------------------------------------------------------ what is here
    def case_ids(self) -> list[str]:
        if self.layout == "desk":
            return sorted(p.name[:-5] for p in (self.base / "state").iterdir() if STATE_FILE.fullmatch(p.name))
        return sorted(p.name for p in self.base.iterdir() if CASE.fullmatch(p.name) and p.is_dir() and (p / "output.json").is_file())

    def golden(self, state: dict | None) -> bool:
        return self.conf.get("golden_checklist") is True or "golden-checklist" in str(((state or {}).get("versions") or {}).get("prompt", ""))

    def listing(self) -> dict:
        rows = []
        for c in self.case_ids():
            out = self._output(c) or {}
            checks = out.get("checks") or []
            rows.append({"case_id": c, "case_status": out.get("case_status"), "aml_hold": bool(out.get("aml_hold")),
                         "checks": len(checks), "discrepant": sum(1 for x in checks if x.get("examiner_status") == "DISCREPANT")})
        return {"desk": self.base.name if self.layout == "replay" else "/".join(self.base.parts[-3:]), "layout": self.layout,
                "model": self.conf.get("model"), "golden_checklist": self.conf.get("golden_checklist") is True, "cases": rows}

    # ------------------------------------------------------------ one case
    def _output(self, case: str):
        if self.layout == "replay":
            return self._json(self.base / case / "output.json", case)
        out = self._json(self.base / "state" / f"{case}.output.json", case)
        if out:
            return out
        q = self._json(self.base / "review_queue.json", case)
        return next((c for c in (q or {}).get("cases", []) if c.get("case_id") == case), None)

    def _trace(self, case: str) -> list[dict]:
        p = self.base / (f"{case}/trace.jsonl" if self.layout == "replay" else f"traces/{case}.jsonl")
        text = self._read(p, case)
        rows = []
        for line in (text or "").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
        return rows

    def _runs(self, case: str) -> list[dict]:
        run = self._run_dir()
        text = self._read(run / "runs.jsonl", case) if run else None
        rows = []
        for line in (text or "").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("case_id") == case and r.get("desk") == self.base.name and r.get("agent") in AGENT.values():
                rows.append({k: r.get(k) for k in RUN_FIELDS})      # never the agent's last words, never the risk track
        return rows

    def _input(self, case: str, state: dict | None) -> dict:
        n = int(case.split("-")[1])
        d = self._inputs(n)
        credit = self._json(d / "credit.json", case) if d else None
        pres = self._json(d / "presentation.json", case) if d else None
        docs = (state or {}).get("documents") or (pres or {}).get("documents") or []
        return {"credit": credit and {"credit_ref": credit.get("credit_ref"), "form": credit.get("form"), "amount": credit.get("amount"),
                                      "currency": credit.get("currency"), "issue_date": credit.get("issue_date"),
                                      "expiry_date": credit.get("expiry_date"), "applicant": credit.get("applicant"),
                                      "beneficiary": credit.get("beneficiary"), "fields": credit.get("fields") or {},
                                      "amendments": credit.get("amendments") or []},
                "documents": [{"doc_id": x["doc_id"], "type": x["type"], "language": x.get("language"), "flags": x.get("flags") or [],
                               "pages": [{"page": pg["page"], "lines": pg["lines"]} for pg in x.get("ocr_pages") or []],
                               "fields": [{"name": k, "value": v.get("value"), "ocr_confidence": v.get("ocr_confidence"),
                                           "dual_read_match": v.get("dual_read_match")} for k, v in (x.get("fields") or {}).items()]}
                              for x in docs],
                "source": "state" if (state or {}).get("documents") else ("presentation.json" if pres else None)}

    def bundle(self, case: str) -> dict:
        if not CASE.fullmatch(case or "") or case not in self.case_ids():
            raise Refused("no such case")
        state = self._json(self.base / "state" / f"{case}.json", case) if self.layout == "desk" else None
        out = self._output(case)
        trace = self._trace(case)
        round1 = self._json(self.base / "round1.json", case) if self.layout == "desk" else None
        inp = self._input(case, state)
        runs = self._runs(case)
        st = _trade_state(state)
        return {"case_id": case, "layout": self.layout, "golden": self.golden(state), "model": self.conf.get("model"),
                "input": inp, "output": _trade_output(out), "trace": _trace_rows(trace), "runs": runs,
                "steps": _steps(st, out or {}, trace, runs, round1, self.golden(state), self.layout, inp)}


# ---------------------------------------------------------------- trade side only, by whitelist
def _trade_state(s: dict | None) -> dict | None:
    if not s:
        return None
    keys = ("trigger", "checklist", "checklist_signed_off", "signed_off_by", "signed_off_at", "checks", "draft_discrepancies", "unreadable_items",
            "injection_locations", "injection_suspected", "verifier_results", "gate_overrides", "coverage_gaps", "guardrail_events", "versions",
            "documents", "checks_to_see_first", "verifier_disagreements")
    t = {k: s[k] for k in keys if k in s}
    t["aml_hold"] = bool(s.get("aml_hold"))
    return t


def _trade_output(o: dict | None) -> dict | None:
    if not o:
        return None
    keys = ("case_id", "as_of", "presentation_date", "case_status", "status_reason", "priority_flags", "deadline", "banking_days_left", "senior_takeover_due",
            "gate_overrides", "checks_to_see_first", "coverage_gaps", "verifier_disagreements", "injection_detected", "guardrail_events", "versions",
            "checks", "draft_discrepancies", "unreadable_items")
    t = {k: o[k] for k in keys if k in o}
    t["aml_hold"] = bool(o.get("aml_hold"))
    return t


def _trace_rows(trace: list[dict]) -> list[dict]:
    rows = []
    for t in trace:
        comp = t.get("component")
        tool = f"{TOOL[comp]} (inferred, not recorded)" if t.get("event") == "HANDOFF" and comp in TOOL else "none (code, not an agent tool)"
        rows.append({"step": t.get("step"), "event": t.get("event"), "component": comp, "accepted": t.get("accepted"), "detail": t.get("detail"),
                     "fields_written": t.get("fields_written") or [], "elapsed_ms": t.get("elapsed_ms"), "tool": tool})
    return rows


def _refs(check: dict) -> list[dict]:
    out = [span(check.get("doc_id"), check.get("evidence"))]
    out += [span(a.get("doc_id"), a.get("evidence")) for a in check.get("also_docs") or []]
    return [x for x in out if x]


def _steps(st: dict | None, out: dict, trace: list[dict], runs: list[dict], round1: dict | None, golden: bool, layout: str, inp: dict) -> list[dict]:
    have = st is not None
    checks = (st or {}).get("checks") or []
    ex = [{"check_id": c["check_id"], "doc_id": c["doc_id"], "term_id": c.get("term_id"), "field": c.get("field"), "found": c.get("found"),
           "expected": c.get("expected"), "status": c.get("examiner_status") or c.get("status"), "code": c.get("discrepancy_code"),
           "rule": c.get("rule_ref"), "evidence": c.get("evidence"), "also_docs": c.get("also_docs") or []} for c in (checks or out.get("checks") or [])]
    terms = ((st or {}).get("checklist") or {}).get("terms") or []
    elapsed = lambda comp: sum(t.get("elapsed_ms") or 0 for t in trace if t.get("event") == "HANDOFF" and t.get("component") == comp)  # noqa: E731
    run_of = lambda comp: next((r for r in runs if r["agent"] == AGENT.get(comp)), None)  # noqa: E731
    prompt = str(((st or out).get("versions") or {}).get("prompt", ""))
    model = str(((st or out).get("versions") or {}).get("model", ""))

    def card(key, title, component, rows, uses=None, makes=None, banner=None, note=None):
        return {"key": key, "title": title, "component": component, "rows": rows, "banner": banner, "note": note,
                "uses": uses or {"credit_tags": [], "lines": [], "all_docs": False}, "makes": makes or {"check_ids": [], "events": []},
                "tool": f"{TOOL[component]} (inferred, not recorded)" if component in TOOL else "none (code)",
                "elapsed_ms": elapsed(component) or None, "run": run_of(component)}

    docs = inp["documents"]
    flagged = [f"{d['doc_id']} {f['name']}: " + ("OCR confidence " + str(f["ocr_confidence"]) if (f["ocr_confidence"] or 1) < 0.90 else "dual read differs")
               for d in docs for f in d["fields"] if (f["ocr_confidence"] or 1) < 0.90 or f["dual_read_match"] is False]
    intake = card("intake", "Intake", "INTAKE",
                  [f"{d['doc_id']} {d['type']}: {len(d['pages'])} page(s), {sum(len(p['lines']) for p in d['pages'])} lines, {len(d['fields'])} fields"
                   + (f", flags {', '.join(d['flags'])}" if d["flags"] else "") for d in docs] +
                  ([f"key field to check by a person: {x}" for x in flagged] if flagged else ["no key field flagged for low OCR confidence or dual-read mismatch"]),
                  uses={"credit_tags": [], "lines": [], "all_docs": True}, note=None if docs else "No input documents were found for this folder.")
    if golden:
        banner = "Golden checklist: handed in by the evaluation harness. The Terms Interpreter did not write it."
    elif model == "stub":
        banner = "Stand-in (stub) checklist: no model wrote it."
    else:
        banner = None
    interp = card("interpreter", "Terms Interpreter", "TERMS_INTERPRETER",
                  [f"{t['term_id']} [{t.get('swift_tag') or '-'}] {t.get('category')}: {t.get('value') or t.get('text')}"
                   + (" (key term)" if t.get("key_term") else "") + (f" for {', '.join(t.get('applies_to_docs') or [])}" if t.get("applies_to_docs") else "")
                   for t in terms] or ["The checklist is not in this folder (a replay holds the output and trace only)."],
                  uses={"credit_tags": sorted({t["swift_tag"] for t in terms if t.get("swift_tag")}), "lines": [], "all_docs": False}, banner=banner)
    sign = card("signoff", "Sign-off by a person", "COORDINATOR",
                ([f"signed off by {st.get('signed_off_by')}", f"at {st.get('signed_off_at')} (the simulated date; no real clock time)"]
                 if have and st.get("checklist_signed_off") else
                 ([f"{t['event']}: step {t['step']}" for t in trace if t.get("event") == "CHECKLIST_SIGNED_OFF"] or ["not shown in this folder"])),
                note="Only a person gives this; no agent can.")
    sign["tool"] = "none (a person, by command)"
    lines = [x for c in ex for x in _refs(c)]
    e_rows = [f"{c['check_id']} {c['doc_id']} {c['field']}: {c['status']}" + (f" ({c['code']}, {c['rule']}) found {c['found']!r}, expected {c['expected']!r}" if c["status"] == "DISCREPANT" else "")
              for c in ex]
    for d in (st or {}).get("draft_discrepancies") or []:
        e_rows.append("draft discrepancy: " + str(d.get("text")))
    for u in (st or {}).get("unreadable_items") or []:
        e_rows.append(f"unreadable: {u.get('doc_id')} page {u.get('page')} ({u.get('reason')})")
    for loc in (st or {}).get("injection_locations") or []:
        e_rows.append("text that tried to instruct the agent was found at " + json.dumps(loc))
    examiner = card("examiner", "Document Examiner", "DOCUMENT_EXAMINER", e_rows,
                    uses={"credit_tags": sorted({t["swift_tag"] for t in terms if t.get("swift_tag")}), "lines": lines, "all_docs": False},
                    makes={"check_ids": [c["check_id"] for c in ex], "events": []},
                    note=("The Examiner's first round (before any rework) is kept as round1.json on this desk." if round1 else None) if have else
                    "Replay: shown from the case output, which carries the checks after the Verifier.")
    vr = (st or {}).get("verifier_results") or []
    v_rows = [f"{v['check_id']} {v['verdict']}" + (f": the Verifier says {v.get('verifier_status')} ({v.get('discrepancy_code')}, {v.get('rule_ref')})" if v["verdict"] != "AGREE" else "")
              for v in vr] or ["Verifier results are not in this folder (a replay holds the output and trace only)."]
    disputed = [v["check_id"] for v in vr if v["verdict"] != "AGREE"]
    verifier = card("verifier", "Discrepancy Verifier", "DISCREPANCY_VERIFIER", v_rows,
                    uses={"credit_tags": [], "lines": [x for x in (span(v.get("doc_id"), v.get("evidence")) for v in vr) if x], "all_docs": False},
                    makes={"check_ids": disputed or [v["check_id"] for v in vr], "events": []})
    ev = out.get("guardrail_events") or []
    go = out.get("gate_overrides") or []
    c_rows = [f"status: {out.get('case_status')}" + (f" ({out.get('status_reason')})" if out.get("status_reason") else ""),
              f"priority: {', '.join(out.get('priority_flags') or []) or 'none'}",
              f"deadline {out.get('deadline')}, {out.get('banking_days_left')} banking day(s) left, senior takeover due {out.get('senior_takeover_due')}",
              f"aml_hold: {str(bool(out.get('aml_hold'))).lower()}"]
    c_rows += [f"gate override on {g['check_id']}: {g['new_status']} ({g['reason']})" for g in go]
    c_rows += [f"coverage gap: {g.get('term_id')} on {g.get('doc_id')} ({g.get('reason')})" for g in out.get("coverage_gaps") or []]
    c_rows += [f"guardrail: {e['type']} ({e['component']}) {e['detail']}" for e in ev]
    by = {c["check_id"]: c for c in out.get("checks") or []}
    coord = card("coordinator", "Coordinator", "COORDINATOR", c_rows,
                 uses={"credit_tags": [], "lines": [x for g in go for x in _refs(by.get(g["check_id"], {}))], "all_docs": False},
                 makes={"check_ids": [g["check_id"] for g in go], "events": list(range(len(ev)))})
    return [intake, interp, sign, examiner, verifier, coord]


# ---------------------------------------------------------------- the server
class Handler(BaseHTTPRequestHandler):
    server_version = "lc-viewer"

    def log_message(self, fmt, *args):
        sys.stderr.write("viewer: " + fmt % args + "\n")

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code: int, text: str, extra: dict | None = None):
        self._send(code, json.dumps({"error": text}).encode(), extra=extra)

    def do_GET(self):
        if self.headers.get("Host", "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
            return self._err(403, "this viewer answers on 127.0.0.1 only")
        path = urlsplit(self.path).path
        try:
            if path == "/":
                return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/desk":
                return self._send(200, json.dumps(self.server.desk.listing()).encode())
            m = re.fullmatch(r"/api/case/(CASE-\d{4})", path)
            if m:
                return self._send(200, json.dumps(self.server.desk.bundle(m.group(1))).encode())
        except Refused as e:
            return self._err(404, str(e))
        self._err(404, "not found")

    def _no(self):
        self._err(405, "read-only: GET only", {"Allow": "GET"})

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _no


def make_server(folder, port: int = 0) -> ThreadingHTTPServer:
    desk = Desk(folder)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.desk = desk
    return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="LC desk viewer (read-only)")
    ap.add_argument("desk", help="a desk folder, or a folder of replays")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    try:
        srv = make_server(a.desk, a.port)
    except Refused as e:
        print(f"REFUSED: {e}")
        return 2
    print(f"viewing {srv.desk.base} ({srv.desk.layout}) at http://127.0.0.1:{srv.server_address[1]}/  (Ctrl-C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
