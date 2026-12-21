"""P9: the cost summary arithmetic (evals/cost.py). Synthetic runs; one check against the measured base run when it is on disk."""
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO)]
import cost as C  # noqa: E402


def run(agent, case, tin, cached, out, ok=True, usd=0.0):
    return {"agent": agent, "case_id": case, "ok": ok, "tokens_in": tin, "tokens_cached": cached, "tokens_out": out, "cost_usd": usd}


ROWS = [run("terms-interpreter", "CASE-0001", 1000, 2000, 500), run("document-examiner", "CASE-0001", 3000, 6000, 800),
        run("discrepancy-verifier", "CASE-0001", 2000, 4000, 600), run("trade-risk-reviewer", "CASE-0001", 1000, 1000, 100),
        run("terms-interpreter", "CASE-0002", 1000, 2000, 500), run("document-examiner", "CASE-0002", 3000, 6000, 800),
        run("document-examiner", "CASE-0002", 3000, 6000, 800),           # rework
        run("discrepancy-verifier", "CASE-0002", 2000, 4000, 600), run("trade-risk-reviewer", "CASE-0002", 1000, 1000, 100)]


def test_averages_are_per_case_and_rework_is_a_second_examiner_run():
    s = C.summary(ROWS)
    ex = s["components"]["document-examiner"]
    assert s["cases"] == 2 and s["reworked"] == 1 and s["retry_rate"] == D("0.5")
    assert ex["runs"] == D("1.5") and ex["tokens_in"] == D(4500) and ex["tokens_cached"] == D(9000) and ex["tokens_out"] == D(1200)
    assert s["runs_per_case"] == D(9) / 2
    assert s["components"]["terms-interpreter"]["runs"] == 1


def test_usd_uses_the_listed_prices_exactly():
    c = {"tokens_in": D(1_000_000), "tokens_cached": D(1_000_000), "tokens_out": D(1_000_000)}
    assert C.usd(c, D("0.10")) == D("2.50") + D("0.10") + D("10.00")
    assert C.usd(c, D("0.20")) == D("2.50") + D("0.20") + D("10.00")
    assert C.usd(c, D("0.10"), C.PRICE_IN) == D("2.00") + D("0.10") + D("10.00")


def test_the_cache_read_range_is_ordered_and_monthly_scales_with_volume_and_overhead():
    s = C.summary(ROWS)
    lo, hi = C.per_case(s, C.PRICE_READ[0]), C.per_case(s, C.PRICE_READ[1])
    assert 0 < lo < hi
    assert C.month(lo) == lo * 2500 and C.month(lo, 3) == lo * 7500 and C.month(lo, 3) == 3 * C.month(lo)


def test_no_float_in_the_money_path():
    s = C.summary(ROWS)
    assert all(isinstance(x, D) for x in (C.per_case(s, C.PRICE_READ[0]), C.month(C.per_case(s, C.PRICE_READ[1]), 3)))


def test_the_document_names_the_canvas_figure_the_assumptions_and_the_limits():
    text = C.render(C.summary(ROWS))
    for want in ("3,750-7,500", "0.50 to US$1.00", "to verify", "approximate", "95 per USD", "0.10", "0.20", "x3",
                 "No human review time, no hosting, no OCR", "retry rate of 50.0%"):
        assert want in text, want


def test_the_script_reads_only_the_base_run_file():
    src = (REPO / "evals" / "cost.py").read_text(encoding="utf-8")
    assert "aml_store" not in src and "mcp-logs" not in src and ".claude" not in src and "time.time" not in src


def test_write_goes_to_docs_cost_md(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "OUT", tmp_path / "COST.md")
    monkeypatch.setattr(C, "load", lambda path=C.RUNS: ROWS)
    assert C.main(["--write"]) == 0 and (tmp_path / "COST.md").read_text(encoding="utf-8").startswith("# Cost summary")


@pytest.mark.skipif(not C.RUNS.exists(), reason="evals/runs is not in git; the measured base run is not on this machine")
def test_the_measured_base_run():
    s = C.summary(C.load())
    assert s["cases"] == 15 and s["reworked"] == 2 and sum(c["failed"] for c in s["components"].values()) == 0
    assert D("4.1") < s["runs_per_case"] < D("4.2")
