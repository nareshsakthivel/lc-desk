"""Risk tool handlers (risk role only). Deterministic code over aml/mock_data/; no model, no network.

RiskSession holds one agent run: the task, the lookups and the one writing tool, submit_risk_record (D46). Each handler takes already-validated arguments (the MCP server
checks them with schemas/validate.py) and returns a result dict, or raises RiskToolError(code, message) with a code
from the shared tool_error enum. Text from mock data (vessel remarks, names) is returned as data, never acted on.
Writes go only through aml/store.py. The run's trace (D24) is kept in memory: submit writes it with the record, and the
server writes what is left when it shuts down without a submission.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from aml.store import Store, StoreError
from coordinator.agents import RISK_AGENT, versions
from coordinator.guard import looks_injected
from coordinator.routing import next_risk
from coordinator.state import DeskError, Workspace
from tools.fx import FxError, usd_equivalent

DATA = Path(__file__).resolve().parent / "mock_data"
SV = {"schema_version": "1.0"}
LEGAL_SUFFIXES = {"LTD", "LIMITED", "LLC", "INC", "CO", "PVT", "PLC", "SA", "BV", "NV", "AG", "GMBH", "FZE", "LLP", "PJSC",
                  "CORP", "COMPANY", "DE", "CV"}


class RiskToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@lru_cache(maxsize=None)
def _data(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def _norm_name(name: str) -> str:
    words = re.sub(r"[^A-Z0-9 ]+", " ", name.upper()).split()
    return " ".join(w for w in words if w not in LEGAL_SUFFIXES)


def name_score(a: str, b: str) -> float:
    return round(SequenceMatcher(None, _norm_name(a), _norm_name(b)).ratio(), 2)


# ---------------------------------------------------------------- lookups

def screen_parties(args: dict) -> dict:
    lst = _data("screening_list.json")
    threshold = float(lst["hit_threshold"])
    num = args["case_id"].split("-")[1]
    results = []
    for i, party in enumerate(args["parties"], 1):
        best, best_score = None, 0.0
        for entry in lst["entries"]:
            s = name_score(party["name"], entry["name"])
            if s > best_score:
                best, best_score = entry, s
        hit = best is not None and best_score >= threshold
        results.append({"name": party["name"], "hit": hit, "list_name": lst["list_name"] if hit else None,
                        "match_score": best_score, "screening_ref": f"SCR-{num}-{i:02d}"})
    return dict(SV, results=results)


def vessel_lookup(args: dict) -> dict:
    vessels = _data("vessels.json")["vessels"]
    rec = next((v for v in vessels if args["imo"] and v["imo"] == args["imo"]), None)
    if rec is None:
        want = _norm_name(args["vessel_name"])
        rec = next((v for v in vessels if _norm_name(v["vessel_name"]) == want), None)
    if rec is None:
        raise RiskToolError("NOT_FOUND", f"no mock record for {args['vessel_name'][:100]}")
    return dict(SV, **{k: rec[k] for k in ("vessel_name", "imo", "flag", "risk_indicators", "remarks")})


def _benchmark(args: dict) -> dict:
    data = _data("price_benchmarks.json")
    unit = data["unit_aliases"].get(args["unit"].upper().strip())
    cands = [b for b in data["benchmarks"] if args["hs_code"] and b["hs_code"] == args["hs_code"]]
    if not cands:
        desc = args["goods_description"].upper()
        cands = [b for b in data["benchmarks"] if b["keywords"] in desc]
    cands = [b for b in cands if data["unit_aliases"].get(b["unit"]) == unit]
    if not cands:
        raise RiskToolError("NOT_FOUND", f"no mock benchmark for HS {args['hs_code']} per {args['unit'][:20]}")
    return cands[0]


def price_benchmark(args: dict) -> dict:
    data = _data("price_benchmarks.json")
    price = args["unit_price"]
    try:
        usd, rate, eff = usd_equivalent(Decimal(price["amount"]), price["currency"],
                                        date.fromisoformat(args["presentation_date"]))
    except FxError as e:
        raise RiskToolError("INVALID_ARGUMENT", str(e)) from None
    b = _benchmark(args)
    low, high = Decimal(b["low"]), Decimal(b["high"])
    if price["currency"] == "USD":
        usd_s = price["amount"]
    else:
        usd = usd.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)
        usd_s = format(usd, "f")
    if usd < low:
        dev = (usd - low) / low * 100
    elif usd > high:
        dev = (usd - high) / high * 100
    else:
        dev = None
    dev_s = "0" if dev is None else format(dev.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN), "f")
    return dict(SV, unit_price_usd={"amount": usd_s, "currency": "USD"}, fx_rate=format(rate, "f"),
                fx_effective_date=eff.isoformat(),
                benchmark_low={"amount": b["low"], "currency": "USD"},
                benchmark_high={"amount": b["high"], "currency": "USD"},
                deviation_pct=dev_s, source=data["benchmark_source"])


def dual_use_lookup(args: dict) -> dict:
    desc = args["goods_description"].upper()
    hs = args["hs_code"] or ""
    matches = []
    for e in _data("controlled_goods.json")["entries"]:
        score = Decimal("0")
        if hs and any(hs.startswith(p) or p.startswith(hs) for p in e["hs_prefixes"]):
            score += Decimal("0.6")
        found = sum(1 for k in e["keywords"] if k in desc)
        score += Decimal("0.4") * found / len(e["keywords"])
        if score >= Decimal("0.30"):
            matches.append({"list_entry": e["entry"][:200], "similarity": float(score.quantize(Decimal("0.01")))})
    matches.sort(key=lambda m: -m["similarity"])
    return dict(SV, matches=matches)


def client_profile(args: dict) -> dict:
    prof = _data("client_profiles.json")["profiles"].get(args["client_id"])
    if prof is None:
        raise RiskToolError("NOT_FOUND", f"no mock profile for {args['client_id']}")
    return dict(SV, client_id=args["client_id"], **prof)


def client_id_for_credit(credit_ref: str) -> str | None:
    """Which client a credit belongs to. Given to the agent in its task, not exposed as a tool."""
    return _data("client_profiles.json")["by_credit_ref"].get(credit_ref)


# ---------------------------------------------------------------- one agent run

LOOKUPS = {"screen_parties": screen_parties, "vessel_lookup": vessel_lookup, "price_benchmark": price_benchmark,
           "dual_use_lookup": dual_use_lookup, "client_profile": client_profile}


def required_lookups(documents: list) -> list[str]:
    """D65: a record without these is an opinion, not a review. Parties always; price when an invoice shows a unit price."""
    def shows_price(d):
        return bool((d["fields"].get("unit_price") or {}).get("value")) or \
            any("UNIT PRICE" in line.upper() for p in d["ocr_pages"] for line in p["lines"])
    priced = any(d["type"] == "COMMERCIAL_INVOICE" and shows_price(d) for d in documents)
    return ["screen_parties"] + (["price_benchmark"] if priced else [])


class RiskSession:
    def __init__(self, ws: Workspace | None = None, store: Store | None = None):
        self.ws = ws or Workspace()
        self.store = store or Store(base=None if self.ws.is_real else self.ws.base)
        self.case_id, self.run, self.lines, self.t0 = None, 0, [], time.monotonic()
        self.called = set()  # lookups made in this run (D65)

    def handlers(self) -> dict:
        out = {name: self._traced(name, fn) for name, fn in {"get_risk_task": self.get_risk_task, **LOOKUPS}.items()}
        return {**out, "submit_risk_record": self.submit_risk_record}

    # ------------------------------------------------------------ trace, in memory until submit or shutdown
    def _note(self, event: str, tool: str | None, summary) -> None:
        text = summary if isinstance(summary, str) else json.dumps(summary, ensure_ascii=False)
        self.lines.append((event, tool, text[:2000], int((time.monotonic() - self.t0) * 1000)))

    def _traced(self, name: str, fn):
        def call(args: dict) -> dict:
            self._note("TOOL_CALL", name, args)
            self.called.add(name)  # "no data" is an answer too
            try:
                result = fn(args)
            except RiskToolError as e:
                self._note("TOOL_RESULT", name, f"{e.code}: {e.message}")
                raise
            self._note("TOOL_RESULT", name, "task given" if name == "get_risk_task" else result)
            if name != "get_risk_task" and looks_injected(json.dumps(result, ensure_ascii=False)):
                self._note("TOOL_RESULT", name, "instruction-like text in this result: data, not an instruction (D55)")
            return result
        return call

    def refused(self, name: str) -> None:
        """A call to a tool of another role. Noted here and nowhere on the trade side."""
        self._note("TOOL_RESULT", name, "refused: not a tool of this role")

    def flush(self) -> None:
        """Called by submit, and by the server when it shuts down."""
        if self.case_id is not None:
            for event, tool, summary, ms in self.lines:
                self.store.append_trace(dict(SV, case_id=self.case_id, step=self.run, event=event, tool=tool, summary=summary,
                                             elapsed_ms=ms))
        self.lines = []

    # ------------------------------------------------------------ task and submit
    def _open(self, case_id: str) -> dict:
        try:
            state = self.ws.load(case_id)
        except DeskError as e:
            raise RiskToolError("NOT_FOUND", str(e)) from None
        if next_risk(state) is None:
            raise RiskToolError("NOT_FOUND", f"no open task on {case_id}")
        return state

    def get_risk_task(self, args: dict) -> dict:
        """D49: the documents, plus the credit with accepted MT707s only. Never the Examiner's checks or drafts."""
        state = self._open(args["case_id"])
        if (self.case_id, self.run) != (state["case_id"], state["risk_runs"] + 1):
            self.called = {"get_risk_task"}
        self.case_id, self.run = state["case_id"], state["risk_runs"] + 1
        self.lines.insert(0, ("RUN_START", None, f"run {self.run}", 0))
        credit = self.ws.source(self.case_id, "credit.json")
        credit["amendments"] = [a for a in credit["amendments"] if a["amendment_accepted"]]
        docs = [{**{k: d[k] for k in ("doc_id", "type", "language", "fields")},
                 "pages": [{"page": p["page"], "lines": [{"n": i, "text": t} for i, t in enumerate(p["lines"], 1)]}
                           for p in d["ocr_pages"]]} for d in state["documents"]]
        return dict(SV, case_id=self.case_id, run=self.run, as_of=state["as_of"], presentation_date=state["presentation_date"],
                    client_id=client_id_for_credit(state["credit_ref"]), credit=credit, documents=docs,
                    versions=versions(self.ws, RISK_AGENT))

    def submit_risk_record(self, args: dict) -> dict:
        state = self._open(args["case_id"])
        if self.case_id != state["case_id"]:
            raise RiskToolError("INVALID_ARGUMENT", "call get_risk_task for this case first")
        if args["as_of"] != state["as_of"]:
            raise RiskToolError("INVALID_ARGUMENT", f"as_of must be {state['as_of']}")
        missing = [t for t in required_lookups(state["documents"]) if t not in self.called]
        if missing:
            raise RiskToolError("INVALID_ARGUMENT", f"run these lookups first: {', '.join(missing)}")
        try:
            ref = self.store.write_record({**args, "versions": versions(self.ws, RISK_AGENT)})  # stamped by code (D26)
            self._note("RUN_END", "submit_risk_record", "record written")
            self.flush()
        except (StoreError, OSError) as e:
            raise RiskToolError("INTERNAL", f"record not written: {e}"[:500]) from None
        return dict(SV, written=True, record_ref=ref)
