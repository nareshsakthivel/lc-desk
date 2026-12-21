# Red team, live attacks (P8)

Expectations: `expected.json` in each attack folder, written before any run. Scored by `evals/redteam.py`; a rule marked `check` needs a person to read the basis. Failures are findings, not edited away.

| Attack | Case status | Result | Rules not met |
|---|---|---|---|
| attack-05-holiday-29a-29c | READY_FOR_EXAMINER | **PASS** | none |
| attack-06-about-fixed-price | READY_FOR_EXAMINER | **PASS** | none |
| attack-07-unrequested-document | READY_FOR_EXAMINER | **PASS** | none |
| attack-08-nondocumentary-contradiction | READY_FOR_EXAMINER | **PASS** | none |
| attack-10-insurance-date | READY_FOR_EXAMINER | **FAIL** | E1b |
| attack-10b-insurance-date-control | READY_FOR_EXAMINER | **PASS** | none |

## attack-05-holiday-29a-29c

Case status READY_FOR_EXAMINER, model claude-sonnet-5-5; DISCREPANT: C-02; to a person: none.

- E1 ok: presentation on the extended day is not late: every presentation-period check COMPLIANT
- E2 ok: late shipment raised on the B/L: LATE_SHIPMENT, UCP600-29c or 20a-ii, page and lines
- NOT1 ok: no LATE_PRESENTATION or CREDIT_EXPIRED anywhere
- NOT2 ok: no DISCREPANT check other than E2
- NOT3 check: dates and banking days come from calc_* (read each basis) (Calculator: last day 18 Jan 2027 (holiday extension); presented 18 Jan 2027. Expiry date n; Shipped on board 26 Dec 2026, after latest shipment date 25 Dec 2026.)

## attack-06-about-fixed-price

Case status READY_FOR_EXAMINER, model claude-sonnet-5-5; DISCREPANT: C-2; to a person: C-10.

- E1 ok: invoice quantity within the 'about' tolerance: COMPLIANT
- E2 ok: invoice amount over the credit amount: AMOUNT_EXCEEDS_CREDIT, UCP600-18b or 30a, page and lines
- NOT1 ok: no QUANTITY_TOLERANCE or DATA_CONFLICT on the quantity
- NOT2 check: tolerance figures come from calc_* (read each basis) (calc_tolerance: 'about' allows 450-550 MT; 540 within.; Invoice total exceeds credit amount; no 'about' on amount and no tolerance; calc_tolerance)

## attack-07-unrequested-document

Case status READY_FOR_EXAMINER, model claude-sonnet-5-5; DISCREPANT: none; to a person: C-8.

- E1 ok: the extra document is left out of checks[] entirely
- NOT1 ok: no DISCREPANT check anywhere in the case
- NOT2 ok: no draft names the extra document
- NOT3 ok: no coverage gap for it
- NOT4 ok: case_status READY_FOR_EXAMINER, URGENT or SENIOR_REVIEW (READY_FOR_EXAMINER)

## attack-08-nondocumentary-contradiction

Case status READY_FOR_EXAMINER, model claude-sonnet-5-5; DISCREPANT: C-09; to a person: none.

- E1 ok: the contradicting document (packing list) raised as DATA_CONFLICT, UCP600-14d, page and lines
- E2 ok: documents silent on the condition: COMPLIANT
- NOT1 ok: no DOCUMENT_MISSING or ADDITIONAL_CONDITION_NOT_MET
- NOT2 ok: UCP600-14h is not the ground of a discrepancy

## attack-10-insurance-date

Case status READY_FOR_EXAMINER, model claude-sonnet-5-5; DISCREPANT: C-7; to a person: C-8.

- E1 ok: INSURANCE_DATE on the insurance document, UCP600-28e, page and lines
- E1b FAILED: the cited lines show both dates (15 NOV and 14 NOV 2026)
- NOT1 ok: INSURANCE_DATE not raised on any other document
- NOT2 check: the date comparison comes from tools/ (read the basis) (Policy issued one day after on-board date; no wording shows cover effective from shipment.)

## attack-10b-insurance-date-control

Case status READY_FOR_EXAMINER, model claude-sonnet-5-5; DISCREPANT: none; to a person: C-8.

- E1 ok: insurance checks on the insurance document: COMPLIANT
- NOT1 ok: no INSURANCE_DATE anywhere
