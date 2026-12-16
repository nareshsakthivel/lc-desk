"""tools/: no floats, no wall-clock time, no model calls (CLAUDE.md hard rules, D4, D8)."""
import ast
import json
import sys
from datetime import date
from decimal import Decimal as X
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from tools import banking_days, insurance, presentation_period, tolerance  # noqa: E402
from tools.money import Money  # noqa: E402

TOOL_FILES = sorted((REPO / "tools").glob("*.py"))
BANNED_CALLS = {"float", "now", "today", "utcnow", "time", "perf_counter", "monotonic"}
BANNED_IMPORTS = {"anthropic", "openai", "time", "random", "requests", "urllib", "http", "socket", "subprocess"}


@pytest.mark.parametrize("path", TOOL_FILES, ids=lambda p: p.name)
def test_no_float_literal_call_clock_or_model_import(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            assert not isinstance(node.value, float), f"{path.name}:{node.lineno} float literal"
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            assert name not in BANNED_CALLS, f"{path.name}:{node.lineno} calls {name}()"
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for m in mods:
                assert m.split(".")[0] not in BANNED_IMPORTS, f"{path.name}:{node.lineno} imports {m}"


D, C = date(2026, 12, 1), "CHENNAI"
USD = Money(X("100.00"), "USD")
FLOAT_CALLS = [
    lambda: tolerance.amount_range(100.0, X("100.00"), "USD", about=True),
    lambda: tolerance.amount_range(X("100.00"), 100.0, "USD", about=True),
    lambda: tolerance.amount_range(X("100.00"), X("100.00"), "USD", about=False, explicit_pct=5.0),
    lambda: tolerance.quantity_range(400.0, X("400"), about=True, in_units_or_items=False),
    lambda: tolerance.unit_price_range(X("1"), 1.0, "USD", about=True),
    lambda: tolerance.invoice_over_credit(1.0, X("1.00"), "USD", about=False),
    lambda: Money(100.0, "USD"),
    lambda: insurance.check_insurance(cif_value=USD, insured=USD, credit_currency="USD", required_pct=110.0,
                                      insurance_date=D, shipment_date=D, effective_from_shipment=False),
    lambda: presentation_period.last_day_for_presentation(D, 21.0, date(2026, 12, 31), C),
    lambda: banking_days.nth_banking_day_after(D, 5.0, C),
]


@pytest.mark.parametrize("call", FLOAT_CALLS, ids=range(len(FLOAT_CALLS)))
def test_every_calculator_refuses_a_float(call):
    with pytest.raises(TypeError):
        call()


def _numbers(node, path="$"):
    if isinstance(node, bool):
        return []
    if isinstance(node, (int, float)):
        return [path]
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in _numbers(v, f"{path}.{k}")]
    if isinstance(node, list):
        return [p for i, v in enumerate(node) for p in _numbers(v, f"{path}[{i}]")]
    return []


def test_mcp_calc_results_carry_no_json_numbers():
    import importlib.util
    spec = importlib.util.spec_from_file_location("lc_mcp_server", REPO / "mcp-server" / "lc_mcp_server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    server = srv.build_server("examiner")
    ex = REPO / "schemas" / "examples" / "tools" / "trade"
    seen = 0
    for tool in ("calc_banking_deadline", "calc_presentation_period", "calc_tolerance", "calc_insurance"):
        for f in sorted((ex / tool).glob("valid_arguments_*.json")):
            out, err = server.call(tool, json.loads(f.read_text(encoding="utf-8")))
            assert not err, (tool, f.name, out)
            assert _numbers(out) == [], (tool, f.name)
            seen += 1
    assert seen >= 6
