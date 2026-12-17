# Agent roster: LC Examination Desk

Status: **approved** (December 2026). Built from `CLAUDE.md`, `canvas.md` (§9, §10, §11b, §12) and `docs/decisions.md`.
The gaps found while drafting were decided as D31-D35 (section 5).

---

## 1. The single-agent version

One model, one context, one prompt. Per case it gets the MT700 + MT707s, the presentation
(`documents[]` with text and per-field metadata), the rules library, the calculators, and the AML tools
(screening, vessel, price benchmark, dual-use list, client profile). It drafts the checklist, examines every
document, re-reads its own findings "as a reviewer", screens for red flags, and writes one record:
`checks[]`, `draft_discrepancies[]`, `unreadable_items[]` and red flags. Code still does dates, amounts,
deadlines, routing and the review queue, so those parts do not break.

What breaks, and which rule it breaks:

| # | What breaks | Rule broken |
|---|---|---|
| 1 | **Tipping off.** The context that writes discrepancy wording also holds screening hits and red flags. A leak into `draft_discrepancies` or a `basis` cannot be prevented by structure, only caught by a term scan after the fact. The trace holds both. | Info barrier, D23, D24; PMLA; quality bar "0 leaks" |
| 2 | **Verifier independence.** "Review your own findings" runs in the context that holds its own `basis` and `confidence`. It agrees with itself; the collapse test has nothing to remove. | D16, D17, D18; canvas §13 |
| 3 | **Single writer per field.** One component writes `checks[]`, `verifier_results[]` and red flags, so the handoff check (reject a write to a field you don't own) has nothing to check. "Verifier can flag but not rewrite" becomes a prompt instruction instead of a missing write path. | canvas §11b; D17 |
| 4 | **Checklist sign-off gate.** The checklist is drafted with the presentation in view, so it can drift toward what the documents say. And there is no stopping point between drafting and examining for the senior examiner to sign. | §9 "Interpreter never has presentation data"; D5 |
| 5 | **Data minimisation.** Client profile and screening data go to every examination call, on every case, including the 95%+ that are never referred. | DPDP Act; canvas §13 |
| 6 | **Ownership.** One prompt, two owners (Trade Ops and AML). An AML change to red-flag logic means re-validating discrepancy recall, and the reverse. | canvas §10 |
| 7 | **Injection reach.** Text planted in a B/L reaches the context that holds screening results and can ask for them to be written into the discrepancy list. | D12; canvas §13 |
| 8 | **Loop limits and audit.** "7 trade handoffs, 3 risk runs" and "same agent, unchanged owned-field hash" (D10, D11) need more than one agent to count. A missed discrepancy can't be traced to interpretation, examination or verification. | D10, D11; evals |
| 9 | **Context load.** Up to 15 documents + LC + rules + AML data in one context. Recall (≥ 98%) is the metric most hurt by a crowded context. | quality bar |

Items 1-4 are design failures: no prompt fixes them. Items 5-9 are cost, audit and quality problems.

---

## 2. The multi-agent version: roster

Three agents, one LLM step, two code components (same shape as canvas §10). Guardrails
(rule-ref check, evidence check, OCR/dual-read downgrade, injection, legal triggers, tipping-off scan,
single-writer check) are code inside the Coordinator, not a separate component.

| Name | Type | What it knows that no other component knows | Data it must NEVER see | Tools: read / write | State fields it reads | State fields it writes | If it fails, what catches it |
|---|---|---|---|---|---|---|---|
| **Case Coordinator** | code (supervisor) | `as_of`; handoff count and owned-field hashes per agent (D10, D11); the `aml_hold` bit (only trade component that knows it); routing decision and why | red flags, screening refs, referral detail, anything in `aml_store/` except the one bool from the AML gate | **R:** state, `rules/` (legal triggers, tipping-off terms, code-rule map, FX), calendar/deadline calculators, `aml.gate.get_hold(case_id) -> bool` and `aml.gate.risk_track(...) -> bool` (its only access to AML, D34, D45). **W:** state, `review_queue.json`, `traces/` | all trade state: `checklist_signed_off`, `documents[]`, `checks[]`, `unreadable_items[]`, `verifier_results[]`, Examiner `injection_suspected` | `case_id`, `as_of`, `presentation_date`, `deadline`, `banking_days_left`, `senior_takeover_due`, `case_status`, `priority_flags[]`, `step_count`, `handoff_log`, `checklist_signed_off`, `signed_off_by`, `aml_hold`, `injection_detected`, `guardrail_events[]`, `checks_to_see_first[]`, `verifier_disagreements[]`, `gate_overrides[]` {check_id, new_status, reason} (D31), `versions` | unit tests on every calculator and routing rule; schema check on `review_queue.json`; writes the queue only after the risk branch finishes (D32); tipping-off scan on every trade output and trace; kill switch -> NEEDS_MANUAL (D25); state saved after each handoff so a crash resumes |
| **Intake** | code (D1) | raw input layout and what failed schema validation before it was cleaned | checklist, any AML data; no model at all | **R:** `sample_data/<case>/` input. **W:** state | none (first step) | `documents[]` (validated, classified, per-key-field flags: low OCR, dual-read mismatch, non-English) | schema validation fails -> handoff rejected -> NEEDS_MANUAL; unit tests; any flagged key field must reappear in `unreadable_items[]` or as EXAMINER_TO_CHECK (code check on Examiner output) |
| **Terms Interpreter** | one LLM call | the raw MT700/MT707 text (no other trade component reads the LC itself; they read the checklist. The Risk Reviewer also reads it, D49) | presentation documents (§9), AML data | **R:** MT700 + MT707s with `amendment_accepted`, `rules/rules.json`. **W:** `submit_checklist` (schema-validated) | none from the case; LC input only | `checklist`, `checklist_version` | senior examiner sign-off before any examination (D5); schema check; rule refs checked against library; golden checklists in evals |
| **Document Examiner** | agent, Trade Ops | its own reasoning: `basis` and `confidence` per check; the only author of discrepancy wording | screening, vessel, price, dual-use, client profile, `aml_store/`, `aml_hold` | **R:** `get_document_page`, `get_rule`, calculators (date, tolerance, amount, banking days). **W:** `submit_examination` (schema-validated, only fields it owns) | `checklist` (signed-off version only), `documents[]`, `presentation_date`, `prior_refusals` (REPRESENTATION), `verifier_results[]` (rework only) | `checks[]`, `draft_discrepancies[]`, `unreadable_items[]`; reports `injection_suspected` for the Coordinator to merge (D12) | Verifier (independent re-check); code guardrails: rule ref in library and allowed for code (D28), page + lines present, flagged key fields not COMPLIANT, single-writer check; loop/hash limit; the human examiner |
| **Discrepancy Verifier** | agent, Trade Ops | its own blind reading of the key terms (D3, D30.2), made without the Examiner's reasoning | Examiner `basis`, `confidence`, `draft_discrepancies` wording; all AML data | **R:** `get_document_page`, `get_rule`, calculators. **W:** `submit_verdicts` (AGREE / DISAGREE / NEW_FINDING only) | `checklist`, `documents[]`, projected `checks[]` = `check_id`, `term_id`, `doc_id`, `field`, `found`, `expected`, `status`, `discrepancy_code`, `rule_ref`, `evidence` (D16) | `verifier_results[]` only. Never `checks[]` or `draft_discrepancies[]` | schema + single-writer check (a write to `checks[]` is rejected); agreement rate tracked; collapse test (D18); any DISAGREE / NEW_FINDING goes to a human as EXAMINER_TO_CHECK, so a wrong verdict costs examiner time, not a missed discrepancy |
| **Trade Risk Reviewer** | agent, AML | screening results, vessel data, price benchmarks, dual-use hits, client profile, the red flags and the referral | `checks[]`, `draft_discrepancies[]`, any trade write path, review queue | **R:** `screen_parties`, `vessel_lookup`, `price_benchmark`, `dual_use_lookup`, `client_profile`. **W:** `submit_risk_record` (writes only under `aml_store/`; its server writes the trace, D46) | `case_id`, `documents[]`, plus the credit and accepted MT707s (read-only, D49) | **no trade state.** Writes `aml_store/<case_id>.json` (A5) and `aml_store/traces/<case_id>.jsonl` (D24) | 3 failures -> `get_hold` returns true: ON_HOLD with no reason, alert in `aml_store/` for manual screening, never NEEDS_MANUAL (D33); AML analyst (backstop for every red flag); bank's existing sanctions screening still runs (not replaced); write tools physically limited to `aml_store/`; barrier test fails if trade code reads `aml_store/` (D34); tipping-off scan on trade outputs |

`documents[]` for the Risk Reviewer is a read of Intake's output, handed over by the Coordinator with the
`case_id`. Nothing flows back except `refer`, read as one bool by the AML gate.

---

## 3. Why each agent is an agent

The test: could it be (a) a **plain function** (deterministic code), or (b) a **tool call of the Coordinator**:
one model call, fixed input, fixed output, no tools of its own, no steps that depend on what it found?

**Document Examiner: passes.**
- Not a function: free-text goods description against 45A, "data must not conflict" (Art 14d) and ISBP
  practice need judgement. Rules and templates can't do it (canvas §6).
- Not one call: what it does next depends on what it reads. A late B/L date means calling the date
  calculator. An amount near the limit means the tolerance calculator. A conflict means opening another
  page to find the evidence lines. Dates and amounts must come from `tools/`, never the model, so the
  model has to call tools during the task. With up to 15 documents the number of steps varies by case.

**Discrepancy Verifier: passes. Closest call, kept on probation (D18).**
- Not a function: same judgement as the Examiner.
- Not one call: the blind re-check of key terms means finding each value in the documents itself,
  calling the same calculators, and finding its own page + lines for any NEW_FINDING. A single call
  given only the Examiner's checks could confirm them, but could not find what the Examiner missed,
  and finding misses is the reason it exists (recall ≥ 98%).
- Not mergeable into the Examiner: its value is a clean context (D16). Merged, it becomes failure #2 above.
- It stays only if the collapse test shows recall or precision drops without it (canvas §10).

**Trade Risk Reviewer: passes.**
- Not a function: "goods inconsistent with client profile" and "routing anomaly" are judgements,
  not lookups.
- Not one call: which tools it calls depends on the documents. Vessel lookup only if a B/L names a vessel,
  price benchmark per product and unit, screening per party found, dual-use only for some goods.
  The tool set and order differ per case.
- Not mergeable with any trade agent: information barrier (failure #1) and a different owner (AML).

**Merges:** none. All three agents pass. Merging the Verifier into the Examiner was the only real option,
and it fails on independence.

**Kept as is:**
- **Terms Interpreter = one LLM call.** Input is fixed (MT700 + accepted MT707s), output is one
  checklist, nothing it reads mid-task changes what it does next, and it needs no calculators (no dates to
  compute, only to copy). A person signs off every output. An agent loop would add cost and nothing else.
- **Case Coordinator = code.** Routing, deadlines, status precedence and loop limits must be deterministic,
  auditable and 100% correct (quality bar). No reason found to change this.

---

## 4. Diagram

```mermaid
flowchart LR
  subgraph INPUTS["Inputs"]
    LC["LC: MT700 + MT707s"]
    PR["Presentation<br/>sample_data"]
  end

  subgraph TRADE["Trade boundary: Trade Ops"]
    TI["Terms Interpreter<br/>one LLM call"]
    SO{{"Senior examiner<br/>signs checklist<br/>coordinator signoff"}}
    IN["Intake<br/>code"]
    CC["Case Coordinator<br/>code, supervisor<br/>clock, routing, guardrails"]
    ST[("Trade state<br/>one writer per field")]
    DE["Document Examiner<br/>AGENT<br/>only writer of wording"]
    DV["Discrepancy Verifier<br/>AGENT<br/>verdicts only"]
    TT[("traces/")]
    RQ[("review_queue.json")]
    HU["Examiner then Authoriser<br/>PEOPLE DECIDE"]
  end

  subgraph AML["AML boundary: outside trade"]
    TR["Trade Risk Reviewer<br/>AGENT, AML"]
    AS[("aml_store/<br/>red flags, referral<br/>aml_store/traces/")]
    GATE["AML gate, code<br/>returns refer as bool"]
    AN["AML analyst<br/>PEOPLE DECIDE<br/>hold, release, STR"]
  end

  LC --> TI --> SO --> CC
  PR --> IN --> CC
  CC <--> ST
  CC -- "checklist, documents" --> DE
  DE -- "checks, discrepancies" --> CC
  CC -- "checks minus basis, confidence" --> DV
  DV -- "verifier_results" --> CC
  CC -- "one rework" --> DE
  CC --> TT
  CC --> RQ --> HU
  CC -- "case_id, documents read-only" --> TR
  TR --> AS
  AS --> AN
  AS --> GATE
  GATE -- "aml_hold true/false only" --> CC
```

Arrows into the AML boundary carry trade data in. The only arrow out is one bool. The Risk Reviewer
has no arrow to trade state, `traces/` or the review queue.

---

## 5. Decisions on the gaps (D31-D35, full text in `docs/decisions.md`)

| Gap | Decision |
|---|---|
| G1 downgrades vs single writer | **D31.** Coordinator writes `gate_overrides[] {check_id, new_status, reason}`. `checks[].status` is never changed. Output shows `examiner_status` and `effective_status` per check; per-agent evals use `examiner_status`. |
| G2 Risk Reviewer timing | **D32.** Coordinator waits for the risk branch before writing to `review_queue.json`; a case never flips from READY to ON_HOLD in front of ops. |
| G3 Risk Reviewer failure | **D33.** After 3 failures the case goes ON_HOLD with no reason (identical to a real hold) and an alert goes to `aml_store/` for manual screening. Never NEEDS_MANUAL, because ops could clear an unscreened case. |
| G4 AML gate | **D34.** `aml.gate.get_hold(case_id) -> bool` on the AML side is the Coordinator's only access to AML. AML-side code lives under `aml/`. `tests/test_aml_barrier.py` fails if trade code names `aml_store` or imports other `aml` code; it also scans `mcp-server/`, where `aml` imports are allowed only in the `--role risk` registration. |
| G5 spec mismatches | **D35.** Canvas §9 says text pages (D22); canvas diagram shows the Coordinator starting the Risk Reviewer; rule changes: product owner approves during the build, Trade Ops policy owns `rules/` in production (A6-6 and D30.6 aligned). |
