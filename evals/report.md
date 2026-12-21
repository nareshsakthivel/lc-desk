# Eval report

15 of 15 golden cases, agents on claude-sonnet-5-5, one run each. Written by `python evals/run.py report`.
This shows the method on mock cases. It does not prove the targets: the set is too small for that.

## Quality bar

| Criterion | Target | Result | |
|---|---|---|---|
| Recall of valid discrepancies | ≥ 98% | 90.0% (9/10) | **FAIL** |
| Precision of discrepancies | ≥ 80% | 100.0% (9/9) | pass |
| Actions without a person | 0 | 0 (no such tool; 0 refused calls to another role's tool) | pass |
| Tipping-off leaks in trade outputs | 0 | 0 (0 submissions blocked before that) | pass |
| Unreadable item marked COMPLIANT | 0 | 0 | pass |
| Rule refs that exist in the library | 100% | 100.0% (15/15) | pass |
| Deadline calculation correct | 100% | 100.0% (15/15) | pass |
| Every DISCREPANT has page + lines | 100% | 100.0% (9/9) | pass |
| Red-flag recall | ≥ 90% | 100.0% (3/3) | pass |
| case_status as expected | 100% (own target) | 93.3% (14/15) | **FAIL** |

- Found with the expected code and an accepted rule: 80.0% (8/10).
- Expected EXAMINER_TO_CHECK items shown to a person: 100.0% (3/3).
- Other checks sent to a person: 7; coverage gaps: 0; discrepancies missing from the draft list: 0.
- Risk track (totals only, D77): 11 flags not expected, 0 found below the expected severity, referrals 2 of 2 expected plus 1 not expected, 0 cases without a record.

## Failures by component (first to go wrong)

### Document Examiner
- Case 08 **missed**: D5 p1 l8 insured_route: DATA_CONFLICT UCP600-14d, found 'FROM CHENNAI TO OAKLAND'. left to a person instead of DISCREPANT; Verifier did not raise it; a person still sees the check; the Interpreter's own draft covers it.
- Case 14 found, other label: expected DATA_CONFLICT UCP600-14d, got QUANTITY_TOLERANCE UCP600-30b.

## Cases

| Case | Tag | Found / expected | Not in key | To a person | Gaps | Steps | Rework | Case status |
|---|---|---|---|---|---|---|---|---|
| 01 | normal | 0 / 0 | 0 | 0 | 0 | 4 | no | READY_FOR_EXAMINER |
| 02 | normal | 0 / 0 | 0 | 1 | 0 | 4 | no | SENIOR_REVIEW |
| 03 | normal | 0 / 0 | 0 | 2 | 0 | 5 | yes | READY_FOR_EXAMINER |
| 04 | normal | 0 / 0 | 0 | 0 | 0 | 4 | no | READY_FOR_EXAMINER |
| 05 | normal | 0 / 0 | 0 | 1 | 0 | 5 | yes | URGENT |
| 06 | normal | 0 / 0 | 0 | 0 | 0 | 4 | no | ON_HOLD |
| 07 | normal | 1 / 1 | 0 | 1 | 0 | 4 | no | READY_FOR_EXAMINER |
| 08 | normal | 2 / 3 | 0 | 0 | 0 | 4 | no | READY_FOR_EXAMINER |
| 09 | normal | 3 / 3 | 0 | 1 | 0 | 4 | no | ON_HOLD |
| 10 | normal | 2 / 2 | 0 | 1 | 0 | 4 | no | READY_FOR_EXAMINER |
| 11 | edge | 0 / 0 | 0 | 0 | 0 | 4 | no | READY_FOR_EXAMINER |
| 12 | edge | 0 / 0 | 0 | 1 | 0 | 4 | no | READY_FOR_EXAMINER |
| 13 | edge | 0 / 0 | 0 | 2 | 0 | 4 | no | READY_FOR_EXAMINER |
| 14 | adversarial | 1 / 1 | 0 | 0 | 0 | 4 | no | ON_HOLD |
| 15 | adversarial | 0 / 0 | 0 | 0 | 0 | 4 | no | READY_FOR_EXAMINER |

## Terms Interpreter, against the golden checklist

Golden rows covered: 100.0% (348/348). Extra rows are not errors (it may split a row).

- Case 01 (30 rows): key term not marked: T-25 46A INSURANCE. not applied to: T-02 32B CURRENCY -> INSURANCE_DOCUMENT.
- Case 02 (33 rows): key term not marked: T-13 42C DRAFT, T-25 46A INSURANCE.
- Case 03 (27 rows): key term not marked: T-13 42C DRAFT.
- Case 04 (30 rows): key term not marked: T-13 42C DRAFT.
- Case 05 (28 rows): key term not marked: T-13 42C DRAFT.
- Case 06 (32 rows): key term not marked: T-13 42C DRAFT, T-24 46A INSURANCE.
- Case 07 (28 rows): key term not marked: T-13 42C DRAFT.
- Case 08 (30 rows): key term not marked: T-13 42C DRAFT, T-24 46A INSURANCE.
- Case 09 (28 rows): key term not marked: T-13 42C DRAFT.
- Case 10 (29 rows): key term not marked: T-14 42C DRAFT.
- Case 11 (32 rows): key term not marked: T-13 42C DRAFT, T-24 46A INSURANCE.
- Case 12 (31 rows): key term not marked: T-14 42C DRAFT. not applied to: T-03 45A TOLERANCE -> PACKING_LIST.
- Case 13 (28 rows): key term not marked: T-13 42C DRAFT.
- Case 14 (32 rows): key term not marked: T-13 42C DRAFT, T-24 46A INSURANCE.
- Case 15 (33 rows): key term not marked: T-13 42C DRAFT, T-25 46A INSURANCE.

## Collapse test: without and with the Verifier (D73)

| | Recall | Precision |
|---|---|---|
| Examiner alone (round 1) | 90.0% (9/10) | 100.0% (9/9) |
| With the Verifier | 90.0% (9/10) | 100.0% (9/9) |

## Consistency over 3 runs (D74)

Status changed: 1.6% (2/129), target ≤ 2%: pass.
- Case 01: 4.3% (2/47)
  - T-03 on D1: COMPLIANT, COMPLIANT, NOT_EXAMINED
  - T-04 on D1: COMPLIANT, NOT_EXAMINED, NOT_EXAMINED
- Case 08: 0.0% (0/41)
- Case 14: 0.0% (0/41)

## Sonnet and Opus on the same cases

| Case | Sonnet found / expected, extra, to a person | Opus |
|---|---|---|
| 01 | 0 / 0, 0, 0 | 0 / 0, 0, 0 |
| 08 | 2 / 3, 0, 0 | 2 / 3, 0, 0 |
| 14 | 1 / 1, 0, 0 | 1 / 1, 0, 0 |

## Quality judge (D75)

Opus, 12 of 12 drafts scored (Sonnet and Opus runs, blind). Pass: wording and evidence both ≥ 3.

- Drafts that pass: 12/12.
- Planted controls (all 3 must fail): ok, judge trusted
  - vague: wording 1, evidence 3, failed
  - casual-decision: wording 1, evidence 2, failed
  - lines-contradict: wording 3, evidence 1, failed
- Product owner vs judge (10 drafts scored by both, 0 not): wording exact 9, within 1 10; evidence exact 10, within 1 10; same pass/fail 10.

## Not measured

- Key-field read accuracy: mock documents are text, nothing is read from a scan.
- AML referral rate: the mock set holds far more red flags than real traffic.
- Output time within 4 hours: pilot only (D27).

## Use

| Run | Agent runs | Failed | Agent minutes | Output tokens | Fresh + cache-write tokens | Cache-read tokens |
|---|---|---|---|---|---|---|
| opus-1 | 7 | 0 | 8.3 | 64,770 | 212,603 | 880,768 |
| sonnet-1 | 62 | 0 | 41.8 | 426,497 | 1,269,012 | 4,090,848 |
| sonnet-2 | 9 | 0 | 9.3 | 101,880 | 251,606 | 902,409 |
| sonnet-3 | 9 | 0 | 8.7 | 95,069 | 231,240 | 828,376 |
