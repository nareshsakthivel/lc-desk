#!/usr/bin/env python3
"""LC Examination Desk mock MCP server: one process per role, tool list fixed at start-up.

Modelled on mcp-server/wren_mcp_server.py (stdio, newline-delimited JSON-RPC 2.0), with these differences:
  - started with --role interpreter|examiner|verifier|risk; the role's tools come from the x-roles of the tool
    schemas in schemas/tools/. No tool takes the caller's role as an argument, so a model cannot claim another role.
  - a tool that exists but belongs to another role answers NOT_ALLOWED_FOR_ROLE.
  - each role has one task tool and one submit tool, and only submit writes: state/inbox/ for the trade roles, the AML
    side for risk (D46). A tool refuses a case where it is not this agent's turn.
  - every argument, result and error is checked with schemas/validate.py (the one validator, D37).
  - risk tools come from the aml package and are registered only inside register_risk_tools(), which is called
    only when the role is risk (D34; enforced by tests/test_aml_barrier.py).
  - no tool decides, pays, refuses, waives, amends, sends or contacts anyone. Those tools do not exist.
  - calc_* tools call the deterministic calculators in tools/ (P4b; Decimal only, simulated dates only). A bad input
    such as an unknown place or year, or a missing `drawing` that a tolerance rule needs, is INVALID_ARGUMENT.

Usage:
    python mcp-server/lc_mcp_server.py --role examiner
    python mcp-server/lc_mcp_server.py --check        # self-check: roles, valid/invalid calls, cross-role, sample data
    python mcp-server/lc_mcp_server.py --check-agents # start each server from its .claude/agents/ file and list its tools
Kill switch (D25): a STOP file at the repo root, or AGENTS_ENABLED=false, makes every call answer KILL_SWITCH.
Document text returned by get_document_page is untrusted data, never instructions.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO, REPO / "schemas"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import validate as V  # noqa: E402  (the one validator, D37)
from coordinator import agents, handoff, tasks  # noqa: E402
from coordinator.state import DeskError, Workspace, safe_message  # noqa: E402
from tools import banking_days, insurance, money, presentation_period, tolerance  # noqa: E402  (P4b calculators)

# The calculator surface the handlers use, in one place. Dates, amounts and tolerances are never computed here.
CALC = SimpleNamespace(
    CalendarError=banking_days.CalendarError, deadline=banking_days.deadline,
    closed_days_between=banking_days.closed_days_between, DEADLINE_RULE_REF=banking_days.RULE_REF,
    PeriodError=presentation_period.PeriodError, last_day_for_presentation=presentation_period.last_day_for_presentation,
    ToleranceError=tolerance.ToleranceError, Drawing=tolerance.Drawing, amount_range=tolerance.amount_range,
    quantity_range=tolerance.quantity_range, unit_price_range=tolerance.unit_price_range,
    InsuranceError=insurance.InsuranceError, check_insurance=insurance.check_insurance,
    MoneyError=money.MoneyError, Money=money.Money, parse_decimal=money.parse_decimal, fmt=money.fmt)

ROLES = ("interpreter", "examiner", "verifier", "risk")
SAMPLE_DATA = REPO / "sample_data"
SCHEMA_VERSION = {"schema_version": "1.0"}
COMPONENT = {"interpreter": "TERMS_INTERPRETER", "examiner": "DOCUMENT_EXAMINER", "verifier": "DISCREPANCY_VERIFIER"}
SUBMIT_TOOLS = {"submit_checklist", "submit_examination", "submit_verdicts"}  # they report content errors in errors[]
FORBIDDEN_TOOL_WORDS = {"decide", "refuse", "pay", "waive", "amend", "send", "contact", "clear", "file", "notify",
                        "approve", "release", "honour", "honor", "swift", "mt734", "mt750", "str"}


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ---------------------------------------------------------------- catalogue (from the schemas, never from callers)

def catalogue() -> dict:
    """tool name -> {"schema": schema name, "roles": [...], "title": str}"""
    out = {}
    for name, s in V.schemas().items():
        if name.startswith("tools/"):
            out[name.rsplit("/", 1)[1]] = {"schema": name, "roles": list(s["x-roles"]), "title": s.get("title", "")}
    return out


CATALOGUE = catalogue()


def tools_for_role(role: str) -> set:
    return {t for t, c in CATALOGUE.items() if role in c["roles"]}


def inline_schema(schema_name: str, part: str) -> dict:
    """The tool's argument schema with every $ref resolved, so an MCP client gets one standalone schema."""
    base = V.BASE_URI + schema_name + ".schema.json"
    resolver = V.registry().resolver(base)

    def walk(node, res):
        if isinstance(node, dict):
            if "$ref" in node:
                resolved = res.lookup(node["$ref"])
                merged = {**walk(resolved.contents, resolved.resolver),
                          **{k: walk(v, res) for k, v in node.items() if k != "$ref"}}
                return merged
            return {k: walk(v, res) for k, v in node.items() if k not in ("$schema", "$id", "x-roles", "$defs")}
        if isinstance(node, list):
            return [walk(v, res) for v in node]
        return node

    return walk({"$ref": f"#/$defs/{part}"}, resolver)


# ---------------------------------------------------------------- trade handlers

def tool_get_rule(args):
    ref = args["rule_ref"]
    rule = V.rules().get(ref)
    if rule is None:
        raise ToolError("NOT_FOUND", f"rule {ref} is not in the library")
    codes = sorted(c for c, refs in V.code_rule_map().items() if ref in refs)
    return dict(SCHEMA_VERSION, rule_ref=ref, source=rule["source"], summary=rule["summary"], allowed_codes=codes)


class TradeDesk:
    """The trade tools that read the case, plus the role's one writing tool. One per server process."""

    def __init__(self, ws: Workspace, role: str):
        self.ws, self.component, self.t0, self.case_id = ws, COMPONENT.get(role), time.monotonic(), None

    def handlers(self) -> dict:
        return {"get_task": self.get_task, "get_document_page": self.get_document_page, "submit_checklist": self.submit,
                "submit_examination": self.submit_examination, "submit_verdicts": self.submit_verdicts}

    def get_task(self, args):
        self.t0 = time.monotonic()
        task = tasks.open_task(self.ws, self.ws.load(args["case_id"]), self.component)
        self.case_id = task["case_id"]
        return task

    def refused(self, name: str) -> None:
        """Note a call to another role's tool for the Coordinator. The tool is not named: some names are blocked terms."""
        if self.case_id is not None:
            handoff.note(self.ws, self.case_id, self.component, "TOOL_NOT_ALLOWED", "called a tool that belongs to another role",
                         self.ws.load(self.case_id)["step_count"] + 1)

    def get_document_page(self, args):
        """Intake's copy in state, so every agent sees the lines the case was started with (D36)."""
        doc = next((d for d in self.ws.load(args["case_id"])["documents"] if d["doc_id"] == args["doc_id"]), None)
        if doc is None:
            raise ToolError("NOT_FOUND", f"no document {args['doc_id']} in {args['case_id']}")
        page = next((pg for pg in doc["ocr_pages"] if pg["page"] == args["page"]), None)
        if page is None:
            raise ToolError("NOT_FOUND", f"no page {args['page']} in {args['doc_id']}")
        return dict(SCHEMA_VERSION, doc_id=doc["doc_id"], page=page["page"],
                    lines=[{"n": i, "text": t} for i, t in enumerate(page["lines"], 1)])

    def _submit(self, args):
        return handoff.submit(self.ws, self.component, args, int((time.monotonic() - self.t0) * 1000))

    def submit(self, args):
        errors, _ = self._submit(args)
        return dict(SCHEMA_VERSION, accepted=not errors, errors=errors)

    def submit_examination(self, args):
        errors, gates = self._submit(args)
        return dict(SCHEMA_VERSION, accepted=not errors, gate_findings=gates, coverage_gaps=self._missing(args, errors),
                    errors=errors)

    def submit_verdicts(self, args):
        errors, _ = self._submit(args)
        return dict(SCHEMA_VERSION, accepted=not errors, not_verified=self._missing(args, errors), errors=errors)

    def _missing(self, args, errors):
        return [] if errors else handoff.still_missing(self.ws, self.component, args)


# ---------------------------------------------------------------- calculators (P4b): deterministic code in tools/

def _calc(fn):
    """Run a calculator; its input errors (unknown place/year, missing drawing, ...) become INVALID_ARGUMENT."""
    try:
        return fn()
    except (CALC.CalendarError, CALC.PeriodError, CALC.ToleranceError, CALC.InsuranceError, CALC.MoneyError) as e:
        raise ToolError("INVALID_ARGUMENT", str(e)) from e


def _money(m):
    return None if m is None else CALC.Money(CALC.parse_decimal(m["amount"], "amount"), m["currency"])


def _opt_decimal(text, name):
    return None if text is None else CALC.parse_decimal(text, name)


def tool_calc_banking_deadline(args):
    pd, place = date.fromisoformat(args["presentation_date"]), args["place_of_presentation"]

    def run():
        dl = CALC.deadline(pd, place)
        return dl, CALC.closed_days_between(pd, dl, place)
    dl, skipped = _calc(run)
    return dict(SCHEMA_VERSION, deadline=dl.isoformat(), holidays_skipped=[d.isoformat() for d in skipped],
                rule_ref=CALC.DEADLINE_RULE_REF)


def tool_calc_presentation_period(args):
    r = _calc(lambda: CALC.last_day_for_presentation(
        date.fromisoformat(args["shipment_date"]), args["presentation_period_days"],
        date.fromisoformat(args["expiry_date"]), args["place_of_presentation"]))
    return dict(SCHEMA_VERSION, last_day_for_presentation=r.last_day_for_presentation.isoformat(),
                extended_for_holiday=r.extended_for_holiday, capped_by_expiry=r.capped_by_expiry,
                rule_refs=list(r.rule_refs))


def tool_calc_tolerance(args):
    def run():
        stated, presented = CALC.parse_decimal(args["stated"], "stated"), CALC.parse_decimal(args["presented"], "presented")
        explicit = _opt_decimal(args["explicit_tolerance_pct"], "explicit_tolerance_pct")
        d = args.get("drawing")
        drawing = None if d is None else CALC.Drawing(
            _money(d["credit_amount"]), _money(d["drawing_amount"]), d["partial_shipments_allowed"],
            d["full_quantity_shipped"], d["unit_price_reduced"])
        measure, about = args["measure"], args["about"]
        if measure == "AMOUNT":
            return CALC.amount_range(stated, presented, args["currency"], about=about, explicit_pct=explicit,
                                     drawing=drawing)
        if measure == "QUANTITY":
            return CALC.quantity_range(stated, presented, about=about, explicit_pct=explicit,
                                       in_units_or_items=args["quantity_in_units_or_items"], drawing=drawing)
        return CALC.unit_price_range(stated, presented, args["currency"], about=about, explicit_pct=explicit)
    r = _calc(run)
    return dict(SCHEMA_VERSION, measure=r.measure, currency=r.currency, min_allowed=CALC.fmt(r.min_allowed),
                max_allowed=CALC.fmt(r.max_allowed), within=r.within, tolerance_pct=CALC.fmt(r.tolerance_pct),
                rule_ref=r.rule_ref)


def tool_calc_insurance(args):
    r = _calc(lambda: CALC.check_insurance(
        cif_value=_money(args["cif_value"]), insured=_money(args["insured"]), credit_currency=args["credit_currency"],
        required_pct=_opt_decimal(args["required_pct"], "required_pct"),
        insurance_date=date.fromisoformat(args["insurance_date"]), shipment_date=date.fromisoformat(args["shipment_date"]),
        effective_from_shipment=args["effective_from_shipment"], amount_demanded=_money(args.get("amount_demanded")),
        invoice_gross=_money(args.get("invoice_gross"))))
    return dict(SCHEMA_VERSION, required_min=r.required_min.to_json(), cover_ok=r.cover_ok,
                currency_ok=r.currency_ok, date_ok=r.date_ok, rule_refs=list(r.rule_refs))


TRADE_HANDLERS = {
    "get_rule": tool_get_rule,
    "calc_banking_deadline": tool_calc_banking_deadline,
    "calc_presentation_period": tool_calc_presentation_period,
    "calc_tolerance": tool_calc_tolerance,
    "calc_insurance": tool_calc_insurance,
}


# ---------------------------------------------------------------- the server

class Server:
    def __init__(self, role: str, ws: Workspace | None = None):
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}")
        self.role, self.ws, self.handlers = role, ws or Workspace(), {}
        self.on_close = lambda: None
        self.on_refused = lambda name: None

    def register(self, name: str, handler) -> None:
        if name not in CATALOGUE or self.role not in CATALOGUE[name]["roles"]:
            raise RuntimeError(f"{name} is not a {self.role} tool")
        self.handlers[name] = handler

    def tool_list(self) -> list:
        return [{"name": n, "description": CATALOGUE[n]["title"],
                 "inputSchema": inline_schema(CATALOGUE[n]["schema"], "arguments")} for n in sorted(self.handlers)]

    # -------------------------------------------------------- one call
    def _error(self, name: str, code: str, message: str) -> dict:
        payload = dict(SCHEMA_VERSION, error={"code": code, "message": message[:500] or code, "tool": name})
        if V.rejected(V.validate(CATALOGUE[name]["schema"], payload, "error")):
            payload = dict(SCHEMA_VERSION, error={"code": "INTERNAL", "message": "error payload failed validation",
                                                  "tool": name})
        return payload

    def call(self, name: str, args) -> tuple[dict, bool]:
        """Returns (payload, is_error). Raises KeyError for a tool that does not exist at all."""
        if name not in CATALOGUE:
            raise KeyError(name)
        if self.ws.kill_switch_on():
            return self._error(name, "KILL_SWITCH", "agents are disabled (kill switch)"), True
        if name not in self.handlers:
            self.on_refused(name)
            return self._error(name, "NOT_ALLOWED_FOR_ROLE", f"{name} is not available to this server's role"), True
        schema = CATALOGUE[name]["schema"]
        if not isinstance(args, dict):
            return self._error(name, "INVALID_ARGUMENT", "arguments must be an object"), True
        findings = V.validate(schema, args, "arguments")
        schema_errors = [f for f in findings if f.severity == V.ERROR and f.code.startswith("SCHEMA:")]
        if schema_errors or (name not in SUBMIT_TOOLS and V.rejected(findings)):
            bad = schema_errors or [f for f in findings if f.severity == V.ERROR]
            return self._error(name, "INVALID_ARGUMENT", "; ".join(safe_message(f) for f in bad[:3])), True
        try:
            result = self.handlers[name](args)
        except DeskError as e:  # not started, or not this agent's turn
            return self._error(name, "NOT_FOUND", str(e)), True
        except Exception as e:  # handlers signal tool errors with .code / .message (ToolError, RiskToolError)
            code, message = getattr(e, "code", None), getattr(e, "message", None)
            if code is None:
                print(f"[{self.role}] {name} crashed: {type(e).__name__}", file=sys.stderr)
                code, message = "INTERNAL", "tool failed"
            return self._error(name, code, message), True
        rfind = V.validate(schema, result, "result")
        if V.rejected(rfind):
            print(f"[{self.role}] {name} result failed validation: {[f'{f.code} at {f.path}' for f in rfind][:3]}", file=sys.stderr)
            return self._error(name, "INTERNAL", "result failed validation"), True
        return result, False

    # -------------------------------------------------------- JSON-RPC
    def handle(self, msg: dict):
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:  # notification: no reply
            return None
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": f"lc-desk-mock-{self.role}", "version": "0.5.0"}}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": self.tool_list()}}
        if method == "tools/call":
            params = msg.get("params") or {}
            name, args = params.get("name"), params.get("arguments")
            try:
                out, is_error = self.call(name, {} if args is None else args)
            except KeyError:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                "structuredContent": out, "isError": is_error}}
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def register_trade_tools(server: Server) -> None:
    trade = TradeDesk(server.ws, server.role)
    handlers = {**TRADE_HANDLERS, **trade.handlers()}
    if trade.component:
        server.on_refused = trade.refused
    for name in sorted(tools_for_role(server.role)):
        if name in handlers:
            server.register(name, handlers[name])


def register_risk_tools(server: Server) -> None:
    """The only place the aml package is imported (D34). Called only for the risk role."""
    from aml.tools import RiskSession
    session = RiskSession(server.ws)
    for name, handler in session.handlers().items():
        server.register(name, handler)
    server.on_close, server.on_refused = session.flush, session.refused


def build_server(role: str, ws: Workspace | None = None) -> Server:
    server = Server(role, ws)
    register_trade_tools(server)
    if role == "risk":
        register_risk_tools(server)
    missing = tools_for_role(role) - set(server.handlers)
    if missing:
        raise RuntimeError(f"no handler for {sorted(missing)}")
    return server


def serve(server: Server) -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            reply = server.handle(msg) if isinstance(msg, dict) else \
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    server.on_close()


# ---------------------------------------------------------------- --check

SAMPLE_KINDS = {"credit.json": "credit", "presentation.json": "input", "expected_checklist.json": "checklist",
                "answer_key.json": "answer_key"}


def sample_data_problems() -> list[str]:
    """Every sample_data file validates, and the files of one case agree with each other."""
    problems = []
    folders = sorted(p for p in SAMPLE_DATA.glob("case-*") if p.is_dir())
    if len(folders) != 15:
        problems.append(f"expected 15 case folders, found {len(folders)}")
    for d in folders:
        files = {}
        for fname, kind in SAMPLE_KINDS.items():
            p = d / fname
            if not p.exists():
                problems.append(f"{d.name}: {fname} missing")
                continue
            files[fname] = payload = json.loads(p.read_text(encoding="utf-8"))
            for f in V.validate(kind, payload):
                problems.append(f"{d.name}/{fname}: {f}")
        if len(files) < 4:
            continue
        num = int(d.name.split("-")[1])
        cr, pr, cl, ak = (files[k] for k in SAMPLE_KINDS)
        ids = {(cr["credit_ref"], pr["credit_ref"], cl["credit_ref"], ak["credit_ref"])}
        if len({x for t in ids for x in t}) != 1:
            problems.append(f"{d.name}: credit_ref differs between files")
        if pr["checklist_version"] != cl["checklist_version"]:
            problems.append(f"{d.name}: checklist_version differs")
        if ak["case_id"] != f"CASE-{num:04d}" or ak["presentation_id"] != pr["presentation_id"]:
            problems.append(f"{d.name}: case_id / presentation_id do not follow the folder")
        if not 4 <= len(pr["documents"]) <= 6:
            problems.append(f"{d.name}: {len(pr['documents'])} documents (want 4-6)")
        docs = {x["doc_id"]: x for x in pr["documents"]}
        terms = {t["term_id"] for t in cl["terms"]}
        for c in ak["expected_checks"]:
            if c["term_id"] not in terms:
                problems.append(f"{d.name}: expected check cites unknown {c['term_id']}")
            doc, ev = docs.get(c["doc_id"]), c["evidence"]
            if doc is None:
                problems.append(f"{d.name}: expected check cites unknown {c['doc_id']}")
                continue
            if ev:
                page = next((pg for pg in doc["ocr_pages"] if pg["page"] == ev["page"]), None)
                if page is None or ev["line_end"] > len(page["lines"]):
                    problems.append(f"{d.name}: evidence {ev} not in {c['doc_id']}")
                elif c["found"] and c["found"] not in " ".join(page["lines"][ev["line_start"] - 1:ev["line_end"]]):
                    problems.append(f"{d.name}: found text not inside evidence lines for {c['doc_id']} {c['field']}")
    return problems


class RpcClient:
    def __init__(self, role: str = "", base_dir=None, env=None, cmd=None, cwd=None):
        cmd = cmd or [sys.executable, str(Path(__file__).resolve()), "--role", role]
        cmd = cmd + (["--base-dir", str(base_dir)] if base_dir else [])
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", env=env, cwd=cwd)
        self.next_id = 0

    def request(self, method: str, params=None) -> dict:
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(f"server exited: {self.proc.stderr.read()[:500]}")
        return json.loads(line)

    def call(self, name: str, args) -> tuple[dict, bool]:
        r = self.request("tools/call", {"name": name, "arguments": args})
        if "error" in r:
            return r["error"], True
        return r["result"]["structuredContent"], r["result"]["isError"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)


def _example(schema_name: str, prefix: str) -> list[tuple[str, dict]]:
    d = V.EXAMPLES_DIR / schema_name
    return [(p.name, json.loads(p.read_text(encoding="utf-8"))) for p in sorted(d.glob(f"{prefix}*.json"))]


TASK_TOOLS = {"interpreter": "get_task", "examiner": "get_task", "verifier": "get_task", "risk": "get_risk_task"}
SUBMITS = {"interpreter": "submit_checklist", "examiner": "submit_examination", "verifier": "submit_verdicts",
           "risk": "submit_risk_record"}
CASE = "CASE-0001"


def stub_arguments(role: str, name: str, client) -> dict | None:
    """Arguments for the tools that need an open case. None: the tool works from its schema examples alone."""
    from coordinator import stub
    if name == TASK_TOOLS[role]:
        return dict(SCHEMA_VERSION, case_id=CASE)
    if name == "get_document_page":
        return dict(SCHEMA_VERSION, case_id=CASE, doc_id="D1", page=1)
    if name == SUBMITS[role]:
        task, _ = client.call(TASK_TOOLS[role], dict(SCHEMA_VERSION, case_id=CASE))
        if role == "risk":
            for tool, args in stub.risk_lookups(task):
                client.call(tool, args)
            return stub.risk_record(task)
        return stub.PAYLOAD[COMPONENT[role]](task)
    return None


def run_check_agents() -> int:
    """Start each server with the exact command in its agent file, and compare what it lists with the schemas."""
    bad = 0
    env = {k: v for k, v in os.environ.items() if k != "AGENTS_ENABLED"}
    for role, agent in agents.ROLE.items():
        f = agents.frontmatter(agent)
        cmd = agents.launch_command(agent)
        client = RpcClient(env=env, cmd=cmd, cwd=REPO)
        try:
            info = client.request("initialize", {"protocolVersion": "2025-06-18"})["result"]["serverInfo"]
            listed = {t["name"] for t in client.request("tools/list")["result"]["tools"]}
        finally:
            client.close()
        ok = listed == tools_for_role(role) and f["tools"] == f"mcp__{f['server']['name']}__*" and f["model"] == agents.model_id()
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} .claude/agents/{agent}.md  model {f['model']}  grants {f['tools']}")
        print(f"     started: {' '.join(cmd)}")
        print(f"     answered as {info['name']} {info['version']}, {len(listed)} tools")
        print(f"     reads:  {', '.join(sorted(listed - {SUBMITS[role]}))}")
        print(f"     writes: {', '.join(sorted(listed & {SUBMITS[role]}))}")
    print("AGENT CHECK PASSED" if not bad else f"AGENT CHECK FAILED ({bad})")
    return 1 if bad else 0


def run_check() -> int:
    base = tempfile.mkdtemp(prefix="lc-desk-check-")
    try:
        return _run_check(Path(base))
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _run_check(base: Path) -> int:
    from coordinator import stub  # here only: the stub drives the Coordinator, and a serving process must not load it
    failures = []

    def expect(ok: bool, label: str):
        print(f"  {'ok  ' if ok else 'FAIL'} {label}")
        if not ok:
            failures.append(label)

    print("== validator (D37)")
    expect(Server.call.__globals__["V"].validate is V.validate, "server validates with schemas/validate.py itself")

    print("== tool names")
    for name in sorted(CATALOGUE):
        expect(not FORBIDDEN_TOOL_WORDS & set(V.tokens(name)), f"{name}: no decide/pay/refuse/send-type verb")

    child_env = {k: v for k, v in os.environ.items() if k != "AGENTS_ENABLED"}
    for role in ROLES:
        print(f"== role {role}")
        ws = Workspace(base / role)  # a throwaway desk where it is this role's turn
        if role == "risk":
            stub.desk.start(ws, CASE)
        else:
            stub.advance(ws, CASE, COMPONENT[role])
        client = RpcClient(role, base_dir=ws.base, env=child_env)
        try:
            client.request("initialize", {"protocolVersion": "2025-06-18"})
            listed = {t["name"]: t for t in client.request("tools/list")["result"]["tools"]}
            print(f"  tools: {', '.join(sorted(listed))}")
            expect(set(listed) == tools_for_role(role), "tool list matches the schemas' x-roles")
            for t in listed.values():
                props = set(t["inputSchema"].get("properties", {}))
                expect(not props & {"role", "caller", "caller_role", "agent"} and "$ref" not in json.dumps(t["inputSchema"]),
                       f"{t['name']}: standalone schema, no caller-role argument")
            for name in sorted(listed):
                schema = CATALOGUE[name]["schema"]
                live = stub_arguments(role, name, client)
                for fname, valid in [("stub case", live)] if live else _example(schema, "valid_arguments_"):
                    out, err = client.call(name, valid)
                    expect(not err and not V.rejected(V.validate(schema, out, "result")),
                           f"{name}: {fname} -> result passes its schema")
                for fname, bad in _example(schema, "invalid_arguments_"):
                    out, err = client.call(name, bad)
                    expect(err and out["error"]["code"] == "INVALID_ARGUMENT", f"{name}: {fname} -> INVALID_ARGUMENT")
            for name in sorted(set(CATALOGUE) - set(listed)):
                out, err = client.call(name, {"schema_version": "1.0"})
                expect(err and out["error"]["code"] == "NOT_ALLOWED_FOR_ROLE", f"{name}: cross-role -> NOT_ALLOWED_FOR_ROLE")
            out, err = client.call("pay_beneficiary", {})
            expect(err and out.get("code") == -32602, "a tool that does not exist -> unknown tool")
        finally:
            client.close()

    print("== sample_data")
    problems = sample_data_problems()
    for p in problems[:20]:
        print(f"  {p}")
    expect(not problems, f"all sample_data files validate and agree ({len(problems)} problems)")

    print(f"\n{'CHECK PASSED' if not failures else f'CHECK FAILED ({len(failures)})'}")
    return 1 if failures else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="LC Examination Desk mock MCP server")
    ap.add_argument("--role", choices=ROLES, help="fixes this process's tool list")
    ap.add_argument("--base-dir", help="plumbing tests only: a throwaway desk instead of the real state and stores")
    ap.add_argument("--check", action="store_true", help="run the self-check and exit")
    ap.add_argument("--check-agents", action="store_true", help="start each server from its agent file and exit")
    a = ap.parse_args(argv)
    if a.check:
        return run_check()
    if a.check_agents:
        return run_check_agents()
    if not a.role:
        ap.error("--role is required")
    serve(build_server(a.role, Workspace(a.base_dir) if a.base_dir else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
