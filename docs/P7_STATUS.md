# P7 closing note

P7 is done and merged to master at 1682bc3. Results are in evals/report.md; eval runs are in evals/runs/ (gitignored).

Results (Sonnet 5.5, base run on 15 cases):
- Recall 90% (9 of 10), target 98%: **fails**.
- Precision 100%.
- Consistency 1.6% of checks changed status (2 of 129), target 2% or less: passes.
- Opus and Sonnet gave identical results on cases 01, 08 and 14.
- Quality judge valid: 3 of 3 planted controls failed, 12 of 12 drafts pass. It agrees with the human sheet on pass or fail for 10 of 10.
- Tipping-off leaks in trade outputs: 0.

Findings (do not change prompts or golden keys to fix these without asking the owner):
- Case 08 missed the insured-route conflict (DATA_CONFLICT 14d): left to a person instead of DISCREPANT.
- The Interpreter never marks 42C DRAFT as a key term (15 of 15 cases) and misses 46A INSURANCE in 7.
- The Verifier adds nothing on this set (collapse test identical).
- Risk track had 11 flags and 1 referral not expected (totals only, D77).

Open items:
- Case 14 label: the desk found QUANTITY_TOLERANCE 30b where the golden key says DATA_CONFLICT 14d. That is the golden key's call. The key is not changed.
- The human sheet scores began as Claude's suggestions, so the judge-agreement figure is a rough check, not independent.

Next is P8 (red team), then P9 (cost summary, DEMO.md, deck).

Run evals from PowerShell, not Claude Code. Use Sonnet (claude-sonnet-5-5). Keep weekly usage at 93% or lower.
