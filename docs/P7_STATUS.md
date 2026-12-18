# P7 status, 2026-12-18

Done: P0-P6 on master. P7 harness, golden set, Sonnet base run on all 15 cases, consistency on cases 08 and 14 (0 of 82 status changes).
Results: evals/report.md. Eval runs are in evals/runs/ (gitignored); a copy is in C:\Users\dell\lc-desk-private\evals-runs-2026-12-18.

Findings so far (do not change prompts or golden keys to fix these without asking the owner):
- Recall 9/10: case 08 insured route (DATA_CONFLICT 14d) left to a person instead of DISCREPANT.
- Case 14: found as QUANTITY_TOLERANCE 30b, key says DATA_CONFLICT 14d.
- Case status 14/15 vs table all yes: the table hides ON_HOLD (report.py:121 vs aml/evals.py:45).
- Interpreter never marks 42C DRAFT as a key term (15 of 15 cases); 46A INSURANCE in 7.
- Verifier adds nothing on this set (collapse test identical).
- Risk track: 11 flags not expected, 1 referral not expected (totals only, D77).
- Cost table in the report lists only sonnet-1.

To do after the weekly reset (Mon 6:30 AM): consistency on case 01, Opus on 01/08/14, build and run the judge, fix the status column and cost table, review, commit P7 to master.
Run evals from PowerShell, not Claude Code. Use Sonnet (claude-sonnet-5-5). Keep weekly usage at 93% or lower.
