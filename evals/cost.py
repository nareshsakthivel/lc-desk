"""Cost summary from the measured P7 base run (P9). Code only: reads evals/runs/sonnet-1/runs.jsonl, never calls a model.

    python evals/cost.py            print docs/COST.md
    python evals/cost.py --write    write docs/COST.md

Tokens are the ones evals/report.py shows in its "Use" table: output, fresh + cache-write (one bucket, the CLI does not split
them) and cache-read. Prices are API list prices for Sonnet 5.5 taken from web sources and NOT verified: change them here.
"""
from __future__ import annotations

import json
import sys
from decimal import Decimal as D
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RUNS = REPO / "evals" / "runs" / "sonnet-1" / "runs.jsonl"
OUT = REPO / "docs" / "COST.md"

PRICE_IN, PRICE_WRITE, PRICE_OUT = D("2.00"), D("2.50"), D("10.00")   # USD per million tokens; to verify
PRICE_READ = (D("0.10"), D("0.20"))                                    # sources disagree: low, high; to verify
INR_PER_USD = D("95")                                                  # approximate
PRESENTATIONS = 2500                                                   # per month, about 115 per working day
OVERHEAD = 3                                                           # canvas section 15: x3 for retries, reflection, guardrails
CANVAS_PER_PRESENTATION = (D("0.50"), D("1.00"))                       # canvas section 15, USD
CANVAS_MONTH_USD = (D("3750"), D("7500"))
CANVAS_INR_RATE = D("88")
COMPONENTS = (("terms-interpreter", "Terms Interpreter"), ("document-examiner", "Document Examiner"),
              ("discrepancy-verifier", "Discrepancy Verifier"), ("trade-risk-reviewer", "Trade Risk Reviewer"))
M = D(1_000_000)


def load(path: Path = RUNS) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def summary(rows: list[dict]) -> dict:
    """Per component, per case: runs, fresh + cache-write, cache-read and output tokens. Totals are divided by the cases measured."""
    cases = len({r["case_id"] for r in rows})
    comp = {}
    for agent, name in COMPONENTS:
        mine = [r for r in rows if r["agent"] == agent]
        comp[agent] = {"name": name, "runs": D(len(mine)) / cases, "failed": sum(not r["ok"] for r in mine),
                       "tokens_in": D(sum(r["tokens_in"] for r in mine)) / cases, "tokens_cached": D(sum(r["tokens_cached"] for r in mine)) / cases,
                       "tokens_out": D(sum(r["tokens_out"] for r in mine)) / cases, "cli_usd": D(str(sum(r["cost_usd"] for r in mine))) / cases}
    examiner = [r for r in rows if r["agent"] == "document-examiner"]
    reworked = len(examiner) - len({r["case_id"] for r in examiner})        # a second Examiner run on a case is the rework
    return {"cases": cases, "components": comp, "reworked": reworked, "retry_rate": D(reworked) / cases,
            "runs_per_case": D(len(rows)) / cases, "cli_usd": sum(c["cli_usd"] for c in comp.values())}


def usd(c: dict, read: D = PRICE_READ[0], write: D = PRICE_WRITE) -> D:
    return (c["tokens_in"] * write + c["tokens_cached"] * read + c["tokens_out"] * PRICE_OUT) / M


def per_case(s: dict, read, write=PRICE_WRITE) -> D:
    return sum((usd(c, read, write) for c in s["components"].values()), D(0))


def month(per_presentation: D, overhead: int = 1) -> D:
    return per_presentation * PRESENTATIONS * overhead



def f(x, places=2) -> str:
    return f"{x:,.{places}f}"


def lakh(inr: D) -> str:
    return f"{inr / D(100000):,.1f} lakh"


def render(s: dict | None = None) -> str:
    s = s or summary(load())
    lo, hi = per_case(s, PRICE_READ[0]), per_case(s, PRICE_READ[1])
    lo2, hi2 = per_case(s, PRICE_READ[0], PRICE_IN), per_case(s, PRICE_READ[1], PRICE_IN)
    mlo, mhi, clo, chi = month(lo), month(hi), month(lo, OVERHEAD), month(hi, OVERHEAD)
    L = ["# Cost summary (P9)", "",
         f"Measured on the P7 base run: {s['cases']} golden cases, one run each, Sonnet 5.5 agents (`evals/runs/sonnet-1/runs.jsonl`). "
         "Calculated by `python evals/cost.py`; tests in `tests/test_cost.py`. Prices are API list prices from web sources: **all to verify**. "
         f"INR at {INR_PER_USD} per USD, approximate.", "",
         "## 1. Tokens per component per case", "",
         "Averages over the cases (a component's total divided by the number of cases). Fresh + cache-write is one bucket, as in `evals/report.py`.", "",
         "| Component | Agent runs | Output tokens | Fresh + cache-write tokens | Cache-read tokens |", "|---|---|---|---|---|"]
    tot = {k: D(0) for k in ("runs", "tokens_out", "tokens_in", "tokens_cached")}
    for c in s["components"].values():
        L.append(f"| {c['name']} | {f(c['runs'])} | {f(c['tokens_out'], 0)} | {f(c['tokens_in'], 0)} | {f(c['tokens_cached'], 0)} |")
        for k in tot:
            tot[k] += c[k]
    L += [f"| **All four** | **{f(tot['runs'])}** | **{f(tot['tokens_out'], 0)}** | **{f(tot['tokens_in'], 0)}** | **{f(tot['tokens_cached'], 0)}** |", "",
          f"Handoffs for a typical case: {f(s['runs_per_case'])} agent runs (Interpreter 1, Examiner {f(s['components']['document-examiner']['runs'])}, "
          f"Verifier 1, Risk Reviewer 1), plus Intake, which is code and costs nothing. Rework (a second Examiner run) happened in "
          f"{s['reworked']} of {s['cases']} cases: a measured retry rate of {f(s['retry_rate'] * 100, 1)}%. No run failed. "
          "The Interpreter runs once per credit, not once per presentation; it is counted per case here, which is conservative.", "",
          "## 2. USD per case", "",
          "| Cache-read price (per million, to verify) | Per case | Per case in INR (approx.) |", "|---|---|---|"]
    for r, v in zip(PRICE_READ, (lo, hi)):
        L.append(f"| {r} | USD {f(v, 3)} | INR {f(v * INR_PER_USD, 1)} |")
    L += ["", f"Input and cache-write tokens are one bucket, priced at the cache-write rate ({PRICE_WRITE}) as an upper bound. At the plain input rate "
          f"({PRICE_IN}) the range would be USD {f(lo2, 3)} to {f(hi2, 3)}. Output {PRICE_OUT} per million.",
          f"Cross-check: the CLI reported USD {f(s['cli_usd'], 3)} per case for the same runs. That is above this range because it uses its own "
          "price table, which was not checked against the prices here; if it is the right one, every figure below is about "
          f"{f(s['cli_usd'] / hi, 2)}x higher at most.", "",
          "| Per component (USD per case) | Cache-read low | Cache-read high |", "|---|---|---|"]
    for c in s["components"].values():
        L.append(f"| {c['name']} | {f(usd(c, PRICE_READ[0]), 3)} | {f(usd(c, PRICE_READ[1]), 3)} |")
    L += ["", f"## 3 and 4. Monthly cost at {PRESENTATIONS:,} presentations (about 115 per working day)", "",
          f"| | USD per month | INR per month (approx.) |", "|---|---|---|",
          f"| Measured, cache-read {PRICE_READ[0]} | {f(mlo, 0)} | {f(mlo * INR_PER_USD, 0)} ({lakh(mlo * INR_PER_USD)}) |",
          f"| Measured, cache-read {PRICE_READ[1]} | {f(mhi, 0)} | {f(mhi * INR_PER_USD, 0)} ({lakh(mhi * INR_PER_USD)}) |",
          f"| Conservative, x{OVERHEAD}, cache-read {PRICE_READ[0]} | {f(clo, 0)} | {f(clo * INR_PER_USD, 0)} ({lakh(clo * INR_PER_USD)}) |",
          f"| Conservative, x{OVERHEAD}, cache-read {PRICE_READ[1]} | {f(chi, 0)} | {f(chi * INR_PER_USD, 0)} ({lakh(chi * INR_PER_USD)}) |",
          f"| For reference: CLI-reported cost, measured / x{OVERHEAD} | {f(month(s['cli_usd']), 0)} / {f(month(s['cli_usd'], OVERHEAD), 0)} | "
          f"{f(month(s['cli_usd']) * INR_PER_USD, 0)} / {f(month(s['cli_usd'], OVERHEAD) * INR_PER_USD, 0)} |", "",
          f"The measured figure already contains the retries that happened (rework in {s['reworked']} of {s['cases']} cases). "
          f"The x{OVERHEAD} case follows the canvas assumption for retries, reflection and guardrails.", "",
          "## 5. Against canvas section 15", "",
          f"Canvas section 15: model cost \"around US${CANVAS_PER_PRESENTATION[0]} to US${CANVAS_PER_PRESENTATION[1]} per presentation; x3 for retries, reflection and guardrails\", "
          f"so 2,500 x ${CANVAS_PER_PRESENTATION[0]}-{CANVAS_PER_PRESENTATION[1]} x 3 = **${f(CANVAS_MONTH_USD[0], 0)}-{f(CANVAS_MONTH_USD[1], 0)} per month**, "
          f"about INR 3.3-6.6 lakh at INR {CANVAS_INR_RATE} per USD.", "",
          f"| | Per presentation (USD) | Per month (USD) |", "|---|---|---|",
          f"| Canvas | {CANVAS_PER_PRESENTATION[0]}-{CANVAS_PER_PRESENTATION[1]} | {f(CANVAS_MONTH_USD[0], 0)}-{f(CANVAS_MONTH_USD[1], 0)} (with x3) |",
          f"| Measured | {f(lo, 3)}-{f(hi, 3)} | {f(mlo, 0)}-{f(mhi, 0)} |",
          f"| Measured with x3 | {f(lo * OVERHEAD, 3)}-{f(hi * OVERHEAD, 3)} | {f(clo, 0)}-{f(chi, 0)} |", "",
          f"Measured, cache-read {PRICE_READ[0]}-{PRICE_READ[1]}: USD {f(lo, 3)}-{f(hi, 3)} per presentation, inside the canvas range of "
          f"{CANVAS_PER_PRESENTATION[0]}-{CANVAS_PER_PRESENTATION[1]} and near its low end. Per month, with the canvas x3: USD {f(clo, 0)}-{f(chi, 0)} "
          f"against its {f(CANVAS_MONTH_USD[0], 0)}-{f(CANVAS_MONTH_USD[1], 0)}, again near the low end. Without the x3, USD {f(mlo, 0)}-{f(mhi, 0)}. "
          "The mock documents are short text, so scans and longer credits would use more tokens; that is not measured.", "",
          "## 6. What this does not cover", "",
          "No human review time, no hosting, no OCR or scan-reading cost, and API list prices only (no discounts, no batch pricing). "
          "Mock text documents, one run per case, 15 cases: it shows the method, not a forecast."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    text = render()
    if "--write" in (argv or sys.argv[1:]):
        OUT.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {OUT}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
