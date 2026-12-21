# Cost summary (P9)

Measured on the P7 base run: 15 golden cases, one run each, Sonnet 5.5 agents (`evals/runs/sonnet-1/runs.jsonl`). Calculated by `python evals/cost.py`; tests in `tests/test_cost.py`. Prices are API list prices from web sources: **all to verify**. INR at 95 per USD, approximate.

## 1. Tokens per component per case

Averages over the cases (a component's total divided by the number of cases). Fresh + cache-write is one bucket, as in `evals/report.py`.

| Component | Agent runs | Output tokens | Fresh + cache-write tokens | Cache-read tokens |
|---|---|---|---|---|
| Terms Interpreter | 1.00 | 9,837 | 17,924 | 34,381 |
| Document Examiner | 1.13 | 9,389 | 28,018 | 104,295 |
| Discrepancy Verifier | 1.00 | 7,101 | 27,271 | 100,028 |
| Trade Risk Reviewer | 1.00 | 2,107 | 11,387 | 34,020 |
| **All four** | **4.13** | **28,433** | **84,601** | **272,723** |

Handoffs for a typical case: 4.13 agent runs (Interpreter 1, Examiner 1.13, Verifier 1, Risk Reviewer 1), plus Intake, which is code and costs nothing. Rework (a second Examiner run) happened in 2 of 15 cases: a measured retry rate of 13.3%. No run failed. The Interpreter runs once per credit, not once per presentation; it is counted per case here, which is conservative.

## 2. USD per case

| Cache-read price (per million, to verify) | Per case | Per case in INR (approx.) |
|---|---|---|
| 0.10 | USD 0.523 | INR 49.7 |
| 0.20 | USD 0.550 | INR 52.3 |

Input and cache-write tokens are one bucket, priced at the cache-write rate (2.50) as an upper bound. At the plain input rate (2.00) the range would be USD 0.481 to 0.508. Output 10.00 per million.
Cross-check: the CLI reported USD 0.650 per case for the same runs. That is above this range because it uses its own price table, which was not checked against the prices here; if it is the right one, every figure below is about 1.18x higher at most.

| Per component (USD per case) | Cache-read low | Cache-read high |
|---|---|---|
| Terms Interpreter | 0.147 | 0.150 |
| Document Examiner | 0.174 | 0.185 |
| Discrepancy Verifier | 0.149 | 0.159 |
| Trade Risk Reviewer | 0.053 | 0.056 |

## 3 and 4. Monthly cost at 2,500 presentations (about 115 per working day)

| | USD per month | INR per month (approx.) |
|---|---|---|
| Measured, cache-read 0.10 | 1,308 | 124,238 (1.2 lakh) |
| Measured, cache-read 0.20 | 1,376 | 130,715 (1.3 lakh) |
| Conservative, x3, cache-read 0.10 | 3,923 | 372,713 (3.7 lakh) |
| Conservative, x3, cache-read 0.20 | 4,128 | 392,144 (3.9 lakh) |
| For reference: CLI-reported cost, measured / x3 | 1,625 / 4,874 | 154,358 / 463,073 |

The measured figure already contains the retries that happened (rework in 2 of 15 cases). The x3 case follows the canvas assumption for retries, reflection and guardrails.

## 5. Against canvas section 15

Canvas section 15: model cost "around US$0.50 to US$1.00 per presentation; x3 for retries, reflection and guardrails", so 2,500 x $0.50-1.00 x 3 = **$3,750-7,500 per month**, about INR 3.3-6.6 lakh at INR 88 per USD.

| | Per presentation (USD) | Per month (USD) |
|---|---|---|
| Canvas | 0.50-1.00 | 3,750-7,500 (with x3) |
| Measured | 0.523-0.550 | 1,308-1,376 |
| Measured with x3 | 1.569-1.651 | 3,923-4,128 |

Measured, cache-read 0.10-0.20: USD 0.523-0.550 per presentation, inside the canvas range of 0.50-1.00 and near its low end. Per month, with the canvas x3: USD 3,923-4,128 against its 3,750-7,500, again near the low end. Without the x3, USD 1,308-1,376. The mock documents are short text, so scans and longer credits would use more tokens; that is not measured.

## 6. What this does not cover

No human review time, no hosting, no OCR or scan-reading cost, and API list prices only (no discounts, no batch pricing). Mock text documents, one run per case, 15 cases: it shows the method, not a forecast.
