"""Risk tool handlers (risk role only). Deterministic code over aml/mock_data/; no model, no network.

make_handlers(store) returns {tool_name: handler}. Each handler takes already-validated arguments (the MCP server
checks them with schemas/validate.py) and returns a result dict, or raises RiskToolError(code, message) with a code
from the shared tool_error enum. Text from mock data (vessel remarks, names) is returned as data, never acted on.
Writes go only through aml/store.py.
"""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from aml.store import Store, StoreError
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
    """For the P5 risk runner: which client (beneficiary) a credit belongs to. Not exposed as a tool."""
    return _data("client_profiles.json")["by_credit_ref"].get(credit_ref)


# ---------------------------------------------------------------- writers

def make_handlers(store: Store | None = None, scratch: bool = False) -> dict:
    store = store or Store(scratch=scratch)

    def write_aml_record(args: dict) -> dict:
        try:
            ref = store.write_record(args)
        except (StoreError, OSError) as e:
            raise RiskToolError("INTERNAL", f"record not written: {e}"[:500]) from None
        return dict(SV, written=True, record_ref=ref)

    def write_aml_trace(args: dict) -> dict:
        try:
            store.append_trace(args)
        except (StoreError, OSError) as e:
            raise RiskToolError("INTERNAL", f"trace not written: {e}"[:500]) from None
        return dict(SV, written=True)

    return {"screen_parties": screen_parties, "vessel_lookup": vessel_lookup, "price_benchmark": price_benchmark,
            "dual_use_lookup": dual_use_lookup, "client_profile": client_profile,
            "write_aml_record": write_aml_record, "write_aml_trace": write_aml_trace}
