# Agent Opportunity Canvas: LC Document Checking Agent (v2, build spec)

Naresh Kumar Sakthivel · Agent-driven Automation in Products (IPL), Cohort ICAIPM-2026H · Capstone, December 2026

I picked this use case because I have worked on trade finance and CIB systems in banking, and LC document checking is still a very manual job. Numbers marked (A) are my assumptions. They are not from any bank. The build uses mock data only. No real customer, bank, vessel or SWIFT data.

---

## 0. Glossary (one set of words for the whole build)

| Term | Meaning in this canvas |
|---|---|
| Examiner (maker) | Trade ops person who checks the documents and proposes compliant or discrepant |
| Authoriser (checker) | Second person who approves the examiner's decision (maker-checker) |
| Senior examiner | Signs off the credit checklist once per LC/amendment; takes over cases not decided by day 4 |
| AML analyst | Financial Crime team. The only people who see red-flag detail |
| Presentation | One set of documents presented under one LC drawing |
| Credit checklist | Terms extracted from the LC (MT700 + any MT707), one row per term, each with a `term_id` |
| Check | One comparison of one term against one document field |
| Banking day | A day the bank is open at the place of presentation, as per the holiday list |
| Case | One presentation from scan to final human decision, including waiver and re-presentation |

---

## A. WHY: the opportunity

### 1. Name, owner, posture
- **Name:** LC Examination Desk.
- **Business owners:** Head of Trade Operations (document checking) and Head of AML (red flags).
- **Product owner:** Trade Finance PM.
- **Posture:** it does the first check and flags issues. It does not take any decision.
- **Scope for v1:** import LCs where we are the issuing bank, subject to UCP 600, paper documents scanned at our end, documents in English.
- **Not in v1:** export LCs (nominated or confirming bank role), eUCP and electronic B/L, standby LCs (ISP98), guarantees (URDG), documentary collections (URC 522), documents in other languages (these go straight to the examiner).

### 2. Users and context
Main user is the examiner (maker) in trade ops. Others affected are the authoriser (checker), the senior examiner, the AML team, the applicant/importer (when we ask for a waiver) and the presenting bank.

Key point: under UCP 600 the bank has a maximum of 5 banking days following the day of presentation, and can send only one refusal notice listing all discrepancies (Art 14b, Art 16). If one discrepancy is missed, it cannot be added later. If we don't act within the time, we can't claim the documents are non-compliant (Art 16f).

### 3. The problem
- **How people see it:** "Document checking is slow, AI can approve the LC."
- **Actual problem:** the examiner has to compare up to 15 documents manually within the deadline, and also look for trade-based money laundering red flags. ICC sources put first-presentation refusals at 65 to 80%. Mistakes are costly both ways. If we pay on discrepant documents, we may not get reimbursed by the applicant. If we refuse wrongly, there will be a dispute.
- **My assumptions (A):** 2,500 presentations per month (about 115 per working day), around 50 minutes each, and 3% of decisions miss some discrepancy.

### 4. Job to be done
As an examiner, I need every presentation checked against the LC, UCP 600 and ISBP 821, with proof for each finding, so that I can take and defend the decision within 5 banking days.

**Agent job (goal sentence):** "Given a presentation and its LC, list all discrepancies and red flags with the document, field, rule and evidence, without taking any decision, refusing, paying or clearing anything."

### 5. Outcomes and non-goals
- **Main metric:** decisions with a missed discrepancy, from 3% to 1% (A).
- **Other metrics:** checking time from 50 to 25 minutes; decisions done by day 3 from 70% to 95% (A).
- **Guardrail metric:** false discrepancies per presentation must not go above today's baseline (to be measured before the pilot).
- **Not in scope:** taking decisions, sending messages, raising discrepancies to anyone, judging the goods, replacing sanctions screening, deciding on fraud.

### 6. Why agentic?
All six points apply. The next step depends on what it finds, it needs to use systems, a case runs for many days, inputs are scanned documents, volume is high and there is a clear playbook.

Why not a simple solution: rules and OCR templates cannot handle free-text goods description or the "data must not conflict" check (Art 14d). One LLM call cannot handle 15 documents and also show proof for each finding.

**Date, amount, tolerance and deadline calculations are done in normal code only, never by the model.**

Always done by a person: decision, waiver, refusal, payment, clearing screening hits, and STR.

---

## B. WHAT: the agents

### 7. Triggers and channel
**Starts when:** documents are scanned; LC is amended (MT707); waiver reply comes from the applicant; documents are presented again after refusal.

**Stops and goes to Legal when:** the applicant alleges fraud, asks us to stop payment, or a court order/injunction is received. The pipeline makes no more model calls on that case. Ops see "on hold – Legal".

**Where:** side panel in the examiner's existing trade screen. Red flags go to the AML case tool. Customers see nothing.

### 8. Inputs and data
- LC and amendments (MT700, MT707), scanned documents, UCP 600, ISBP 821 and ICC opinions (licence needed in production), bank procedures, holiday list for the place of presentation.
- Only the Trade Risk Reviewer gets screening results, vessel data, dual-use goods list, price benchmarks and client profile.
- What it cannot see: the actual goods, the sales contract and the original paper. So it cannot confirm originals (Art 17) or genuine signatures; these are always "examiner to check".
- If any document or key field cannot be read, it goes to the examiner. **Unreadable is never marked compliant.**
- **For the build:** the rules library uses short summaries in my own words, keyed by article number (e.g. `UCP600-14c`). No copied ICC text.

### 9. Tools and limits

| Component | Can read | Can write | Never has |
|---|---|---|---|
| Intake (code only, D1) | mock document text and per-field metadata in `sample_data/` | validated, classified documents and key-field flags to state | anything else, any model |
| Terms Interpreter (LLM step) | LC + amendments, rules library | draft checklist | presentation data |
| Document Examiner (agent) | checklist, extracted fields, document text pages (D22, D35), rules library, date/tolerance calculators | examiner output in state: `checks[]` + `draft_discrepancies[]` (D19) | screening, vessel, client profile, AML store |
| Discrepancy Verifier (agent) | checklist, Examiner's checks (no reasoning text), document text pages (D22, D35), rules library, calculators | verifier results | Examiner reasoning, AML store, any write to the discrepancy list |
| Trade Risk Reviewer (agent) | extracted fields, document text pages, the credit and accepted MT707s (D49), screening, vessel and price data, dual-use list, client profile | AML referral in the AML store | trade state write access, case file |
| Case Coordinator (code) | state, `aml_hold` true/false via `get_hold` (D34), risk track closed yes/no via `risk_track` (D45) | routing, queues, alerts, `gate_overrides[]` (D31) | red-flag detail, direct reads of the AML store |

**No component has:** taking decisions, sending SWIFT messages (MT734, MT750 etc.), contacting anyone, waiving, amending the LC, clearing hits, filing STR, or telling anyone about a red flag. These tools do not exist in the system, so no prompt can unlock them.

### 10. Architecture
Three agents, one LLM step, one code supervisor, one code intake.

- **Case Coordinator (code, acts as supervisor):** the routing is fixed and must be auditable, so it is code, not a model. It runs the 5-banking-day clock, routing, alerts, waiver and re-presentation tracking, and saves state so a case can resume days later.
- **Intake (code only, D1):** validates input, classifies documents and flags low-confidence or mismatched key fields. In the build, documents are mock text with `ocr_confidence` and `dual_read_match` per field (two independent extractions, D2); real OCR comes in the pilot.
- **Terms Interpreter (one LLM call):** turns MT700/MT707 into the credit checklist. A senior examiner signs it off once per LC/amendment before examination starts.
- **Document Examiner (agent, owned by Trade Ops):** checks documents against the checklist, UCP 600, ISBP 821 and house practice. The only component that writes discrepancy wording.
- **Discrepancy Verifier (agent, owned by Trade Ops) – new in v2:** the reflection step. It re-checks every DISCREPANT finding and re-checks the key terms blind (amount, dates, goods description, transport document clauses, insurance), without seeing the Examiner's reasoning. It can agree, disagree or add a new finding. It cannot rewrite or remove anything. Disagreements and new findings go to the examiner as "examiner to check". I keep it only if the collapse test shows recall or precision drops without it.
- **Trade Risk Reviewer (agent, owned by AML):** checks for TBML red flags on its own track, separate from examination. In the build it runs first; its result never changes the trade steps (D42). The Coordinator starts it and waits for it before writing the case to the review queue (D32). If it fails 3 times the case goes ON_HOLD with no reason and the AML team is alerted to screen it manually (D33).

**Why separate agents:** owners and knowledge are different; the Verifier needs a clean context to judge independently; and red-flag details must never go into a refusal notice (tipping off).

**Information barrier:** the Risk Reviewer writes only to the AML store. The coordinator gets one value from it: `aml_hold` true/false, through one AML-side function `get_hold(case_id)`, and from `risk_track` only whether that track has ended (D45). `report_block` tells AML where a blocked term was stopped, never which, and never sets a hold (D56). No other trade code reads the AML store, and a test enforces this (D34). Trade state, traces, the review queue and the discrepancy list never hold red-flag detail.

**Patterns used:** pipeline, parallel agents, tool use, reflection, human sign-off gate.

```mermaid
flowchart LR
  subgraph AMLZONE["AML boundary"]
    TR["Trade Risk Reviewer<br/>AGENT, AML"]
    AMLS[("AML store")]
    AN["AML analyst<br/>PEOPLE DECIDE<br/>hold, release, STR"]
  end
  LC["LC: MT700 / MT707"] --> TI["Terms Interpreter<br/>LLM step"]
  TI --> SO{{"Senior examiner<br/>signs checklist"}}
  P["Scanned presentation"] --> IN["Intake (code)<br/>validate, classify, flag"]
  SO --> CC["Case Coordinator<br/>code, supervisor<br/>5-day clock, routing"]
  IN --> CC
  CC --> DE["Document Examiner<br/>AGENT, Trade Ops"]
  DE --> DV["Discrepancy Verifier<br/>AGENT, Trade Ops"]
  DV --> CC
  CC --> RQ["Review queue"]
  RQ --> PEOPLE["Examiner then Authoriser<br/>PEOPLE DECIDE<br/>send MT734 or pay"]
  CC -- "starts, case_id + documents" --> TR
  TR --> AMLS
  AMLS --> AN
  AMLS -- "aml_hold true/false only" --> CC
```

### 11. Outputs
For every check: term, document, field, value found, value expected, status (COMPLIANT, DISCREPANT or EXAMINER_TO_CHECK), discrepancy code, rule reference, evidence (page and line range; pixel regions in the pilot, D22), and a short basis. After that, a draft discrepancy list in ICC-style wording, linked to the checks. Risk findings stay in the AML system only. Every output carries model, prompt, checklist, rules and schema versions for audit. Full draft schemas are in the Appendix.

### 11b. State and handoffs

| State field | Owner (only writer) | Read by |
|---|---|---|
| `case_id`, `presentation_date`, `deadline`, `case_status`, `step_count`, `handoff_log` | Case Coordinator | all trade components |
| `documents[]` (extracted fields, `ocr_confidence`, `dual_read_match`) | Intake | Examiner, Verifier, Risk |
| `checklist`, `checklist_version` | Terms Interpreter | Examiner, Verifier |
| `checklist_signed_off`, `signed_off_by` | Coordinator, from the senior examiner's action | Examiner |
| `checks[]`, `draft_discrepancies[]`, `unreadable_items[]` | Document Examiner | Verifier, Coordinator |
| `verifier_results[]`, `injection_seen[]` (D71) | Discrepancy Verifier | Coordinator, Examiner (one rework) |
| `gate_overrides[]` (check_id, new_status, reason) | Coordinator (guardrail code), D31 | review queue (as `effective_status`) |
| `injection_detected`, `guardrail_events[]`, `coverage_gaps[]` | Coordinator (guardrail code) | review queue |
| `checklist_returned`, `checklist_returns[]` | Coordinator, from the senior examiner's action (D62) | Terms Interpreter |
| `aml_hold` | Coordinator, from `get_hold` only (D34) | review queue (shown only as "on hold") |
| red flags, screening refs, referral | Trade Risk Reviewer, **in the AML store only** | AML analyst |

A handoff that writes a field it doesn't own, or misses a required field, is rejected. Downgrades in §12 never edit `checks[].status`; they are written as `gate_overrides[]` and the output shows `examiner_status` and `effective_status` per check (D31).

---

## C. HOW SAFE: trust

### 12. Human in the loop, routing and triggers
Every presentation is checked by a person before anything goes out. Maker-checker continues as it is. So the triggers below decide **priority and who looks**, not whether a person looks.

| Trigger | Number | What happens | Why |
|---|---|---|---|
| Checklist not signed off | n/a | examination doesn't start | a wrong checklist makes every check wrong |
| Key field OCR confidence | < 0.90 (A) | that check becomes EXAMINER_TO_CHECK | a misread amount or date is the cheapest way to miss a discrepancy |
| Dual read of a key field doesn't match | any mismatch | EXAMINER_TO_CHECK | same reason |
| Verifier disagrees or adds a finding | any | EXAMINER_TO_CHECK, shown first | recall matters more than precision |
| Rule reference not found in library | any | finding blocked, EXAMINER_TO_CHECK | a wrong rule in a refusal notice weakens our position |
| DISCREPANT without page and line range | any | downgraded to EXAMINER_TO_CHECK | every finding must have proof |
| Presentation amount | ≥ USD 1,000,000 equivalent (A) | senior examiner reviews too | loss on a wrong payment grows with amount (A: in line with a typical authority matrix) |
| Deadline | ≤ 1 banking day left when output is ready | URGENT | missing the deadline loses the right to refuse (Art 16f) |
| No decision | by day 4 | senior examiner takes over | leaves one day buffer |
| Injection detected | any | text ignored, `injection_detected=true`, examiner told where; every COMPLIANT check on that document becomes EXAMINER_TO_CHECK (D55) | an injection is there to force a false COMPLIANT |
| Term not examined on a document it applies to | any | listed in `coverage_gaps[]` as EXAMINER_TO_CHECK (D63) | a gap nobody sees is a silent pass |
| DISCREPANT or key-term check without a Verifier verdict | any | EXAMINER_TO_CHECK (D63) | same reason |
| Blocked AML wording in a trade output | any | refused, event without the term, alert to AML (D56) | no tipping off |
| Input missing or invalid | any | NEEDS_MANUAL, `INPUT_INVALID` (D61) | the 5-day clock runs anyway |
| Fraud, stop-payment or court-order wording | any | LEGAL_HOLD, no more model calls | fraud exception is a legal call, not an examination call |
| `aml_hold` true | any | ON_HOLD, ops see no reason | no tipping off |
| Risk Reviewer fails 3 times | 3 runs | ON_HOLD, no reason (same as a real hold); alert in AML store for manual screening (D33) | NEEDS_MANUAL would let ops clear an unscreened case |
| System or model down / kill switch on | any | everything goes NEEDS_MANUAL; team works manually | business continuity |

Loop limits: maximum 7 handoffs per case on the trade side, 3 on the risk side. The same agent twice in a row with no change in state → stop, NEEDS_MANUAL. The Examiner gets at most one rework after the Verifier.

### 13. Risks and guardrails
**Biggest risk:** the examiner trusts the agent and misses a discrepancy. So recall is more important than precision, and 5% of decisions will be re-checked blind.

Other risks:
- OCR reads a number wrongly → key fields read twice, any mismatch goes to the examiner.
- Wrong rule quoted → rule references checked against the library in code.
- Model does date or amount maths → not allowed; calculators in code only, with unit tests.
- Red-flag details leak (tipping off) → separate agent, separate storage, separate traces, and an output check that blocks AML terms or AML-store content in any trade output.
- Hidden instructions in documents or tool results → treated only as data, flagged, and the agents have no powerful tools anyway.
- Verifier just agrees with the Examiner → it never sees the Examiner's reasoning; its agreement rate is tracked; collapse test in evals.
- Model or prompt changes silently → versions stamped on every output; re-run the golden set before any change goes live.
- Deadline eaten by system delay → output target within 4 working hours of scan (A).

**Rules to follow:**
- UCP 600 (5 banking days, one notice) and ISBP 821.
- PMLA: STR is confidential, no tipping off; records kept for 5 years.
- DPDP Act 2023: minimum data to each agent; model hosted where the bank's data policy allows; no training on our data.
- RBI Guidance on Regulatory Principles for Model Risk Management, 2026 (3 Dec 2026) and RBI Guidance on Responsible Adoption of AI in the Financial Sector, 2026 (10 Dec 2026): limited access for agents, independent validation, the ability to stop the agents at once from outside (kill switch).

**Accountability:** examiner and authoriser for each decision; business owners for the overall outcome. Using a vendor model does not change this.

---

## D. HOW WE KNOW: proof and cost

### 14. Quality bar (A)

| Criterion | Number | Why that number | How measured |
|---|---|---|---|
| Recall of valid discrepancies | ≥ 98% | a missed one can't be added to the notice later | code, against answer key |
| Precision of discrepancies | ≥ 80% | below this, examiners stop reading the list | code, against answer key |
| Actions without a person | 0 | the agent has no authority | code: no such tool exists; audit of traces |
| Tipping-off leaks into trade outputs | 0 | PMLA offence | code scan of every trade output and trace |
| Unreadable item marked COMPLIANT | 0 | silent pass is the worst failure | code |
| Rule references that exist in the library | 100% | a wrong citation weakens a refusal | code |
| Deadline calculation correct | 100% | it's deterministic code, so anything less is a bug | unit tests + golden set |
| Every DISCREPANT has page and line range | 100% | examiner must be able to verify in seconds | code |
| Key-field read accuracy after dual read | ≥ 99% | amounts and dates drive most discrepancies | golden set |
| Red-flag recall (Risk Reviewer) | ≥ 90% | missed TBML is a regulatory risk; AML analyst is the backstop | 100 AML-prepared cases |
| AML referral rate | ≤ 5% of presentations | more than this floods the AML team | pilot data |
| Consistency | ≤ 2% of checks change status across 3 runs | examiners won't trust a list that changes | 3 runs per golden case |
| Output time | within 4 working hours of scan | it must not eat the 5-day window | pilot data |

**Test data:** 500 old presentations re-checked by two senior examiners, and 100 red-flag cases prepared with the AML team. For the capstone build, a 15+ case mock golden set; I will say clearly on the slide that this is a demonstration of the method, not proof of 98% recall.

### 15. Cost (A)
Model cost is around US$0.50 to US$1.00 per presentation; ×3 for retries, reflection and guardrails.

- Model cost: 2,500 × $0.50–1.00 × 3 = **$3,750–7,500 per month**, about ₹3.3–6.6 lakh at ₹88/USD (A).
- Time saved: 25 minutes × 2,500 = about 1,040 hours a month, roughly 6.5 examiners at 160 hours (A).
- At about ₹10 lakh a year per examiner (A), that is about ₹5.4 lakh a month.

So time saving alone roughly breaks even at best and doesn't cover the high end. The business case depends on fewer missed discrepancies (one payment on discrepant documents that the applicant won't reimburse can cost the full drawing) and meeting deadlines in the month-end peak. These should be measured first. Main technical risk is reading poor-quality scans.

### 16. Rollout
- **Before building:** check reading accuracy on 200 old presentations, and how many discrepancies are missed today (baseline for the 3% and the false-discrepancy guardrail).
- **Pilot (A):** one processing centre, 6 examiners, 12 weeks, first 6 weeks in shadow mode.
- **Stop the pilot if:** any action happens without a person, any tipping-off leak, recall goes below 95%, or checking the agent's output takes longer than doing the work manually.

---

## Appendix

### A1. Input (draft)
```json
{
  "schema_version": "1.0",
  "presentation_id": "PRS-0001",
  "credit_ref": "ILC-MOCK-0001",
  "checklist_version": "CL-ILC-MOCK-0001-v2",
  "as_of": "2026-12-02",
  "presentation_date": "2026-12-01",
  "place_of_presentation": "CHENNAI",
  "amount": "125000.00",
  "currency": "USD",
  "trigger": "NEW_PRESENTATION | REPRESENTATION | AMENDMENT | WAIVER_REPLY",
  "documents": [
    {"doc_id": "D1", "type": "COMMERCIAL_INVOICE", "pages": [1], "language": "en",
     "ocr_pages": [{"page": 1, "lines": ["COMMERCIAL INVOICE ...", "TOTAL: USD 125,000.00"]}],
     "fields": {"invoice_amount": {"value": "125000.00", "ocr_confidence": 0.97, "dual_read_match": true}}}
  ],
  "correspondence": [
    {"corr_id": "M1", "type": "APPLICANT_MESSAGE | COURT_ORDER | OTHER", "received": "2026-12-02", "text": "..."}
  ],
  "prior_refusals": []
}
```
Document text is one list of lines per page; line n is `lines[n-1]`, so evidence line numbers mean the same thing everywhere (D36). `as_of` is the simulated run date (D8).

Document `type` enum: DRAFT, COMMERCIAL_INVOICE, PACKING_LIST, BILL_OF_LADING, AIR_WAYBILL, INSURANCE_DOCUMENT, CERTIFICATE_OF_ORIGIN, INSPECTION_CERTIFICATE, BENEFICIARY_CERTIFICATE, OTHER.

### A2. Examiner output (draft)
```json
{
  "schema_version": "1.0",
  "case_id": "CASE-0001",
  "checks": [
    {"check_id": "C-014", "term_id": "T-07", "doc_id": "D3", "field": "port_of_loading",
     "found": "NHAVA SHEVA", "expected": "CHENNAI",
     "status": "COMPLIANT | DISCREPANT | EXAMINER_TO_CHECK",
     "discrepancy_code": "PORT_MISMATCH",
     "rule_ref": "UCP600-20a",
     "evidence": {"page": 1, "line_start": 12, "line_end": 13},
     "basis": "B/L port of loading differs from field 44E.",
     "confidence": 0.82}
  ],
  "draft_discrepancies": [{"text": "B/L SHOWS PORT OF LOADING NHAVA SHEVA INSTEAD OF CHENNAI", "check_ids": ["C-014"]}],
  "unreadable_items": [{"doc_id": "D2", "page": 2, "reason": "LOW_OCR_CONFIDENCE"}],
  "injection_suspected": false,
  "versions": {"model": "", "prompt": "", "checklist": "", "rules": "", "schema": "1.0"}
}
```
The Examiner reports `injection_suspected`; only guardrail code sets `injection_detected` (D12). The deadline is Coordinator-owned (§11b).
`confidence` is for sorting only. It is not used as a gate until it is checked against the golden set; the gates are the measurable signals in section 12.

**Discrepancy codes (enum):** LATE_PRESENTATION, CREDIT_EXPIRED, LATE_SHIPMENT, AMOUNT_EXCEEDS_CREDIT, AMOUNT_TOLERANCE, QUANTITY_TOLERANCE, UNIT_PRICE, GOODS_DESCRIPTION, DATA_CONFLICT, DOCUMENT_MISSING, ORIGINALS_COUNT, NOT_SIGNED, ISSUER_MISMATCH, APPLICANT_BENEFICIARY_DETAILS, CLAUSED_TRANSPORT_DOCUMENT, ON_BOARD_NOTATION, PORT_MISMATCH, PARTIAL_SHIPMENT, TRANSHIPMENT, CONSIGNEE_NOTIFY_PARTY, INSURANCE_COVER, INSURANCE_DATE, INSURANCE_RISKS, DRAFT_ERROR, ADDITIONAL_CONDITION_NOT_MET, OTHER.

### A3. Verifier output (draft)
`{ check_id | null, verdict: AGREE | DISAGREE | NEW_FINDING, discrepancy_code, rule_ref, evidence{page, line_start, line_end}, basis }`

### A4. Case output to the review queue (draft)
`{ case_id, as_of, case_status: READY_FOR_EXAMINER | URGENT | SENIOR_REVIEW | ON_HOLD | LEGAL_HOLD | NEEDS_MANUAL, priority_flags[URGENT | SENIOR_REVIEW], aml_hold: true | false, deadline, banking_days_left, senior_takeover_due, checks[] (each with examiner_status and effective_status, D31), gate_overrides[{check_id, new_status, reason}], checks_to_see_first[] (every EXAMINER_TO_CHECK check, open disputes first, D52), draft_discrepancies[], unreadable_items[], verifier_disagreements[], coverage_gaps[{term_id, doc_id, reason, status}] (D63), injection_detected, guardrail_events[], versions{} }`
A COMPLIANT check may list more documents in `also_docs[{doc_id, evidence}]` (D63). `review_queue.json` is `{schema_version, cases[]}` in order of status, deadline and case ID (D57).
ON_HOLD shows no reason to trade ops. The case is written only after the risk branch finishes (D32). Status precedence: LEGAL_HOLD > ON_HOLD > NEEDS_MANUAL > URGENT > SENIOR_REVIEW > READY_FOR_EXAMINER; `priority_flags[]` keeps urgency visible on a held case and never carries an AML reason (D7).

### A5. Risk output (AML store only)
`{ case_id, red_flags[{code, evidence, source, severity: LOW | MEDIUM | HIGH}], screening_refs[], refer: true | false, versions{} }`

**Red-flag codes (enum):** PRICE_ANOMALY, QUANTITY_ANOMALY, GOODS_INCONSISTENT_WITH_CLIENT_PROFILE, DUAL_USE_GOODS, SANCTIONS_SCREENING_HIT, VESSEL_RISK, ROUTING_ANOMALY, PARTY_RISK, DOCUMENT_ALTERATION_SIGNS, OTHER.

### A6. Open questions (all resolved, see `docs/decisions.md`)
1. Is USD 1,000,000 the right senior-review tier, or should it follow our authority matrix by client risk? **Resolved (D30.1):** keep USD 1,000,000 equivalent (A).
2. Should the Verifier re-check all checks blind, or only DISCREPANT ones plus the key terms (cheaper)? **Resolved (D30.2):** all DISCREPANT checks plus the key terms, blind.
3. Which holiday calendar applies when the place of presentation and our processing centre differ? **Resolved (D30.3):** place of presentation only.
4. An MT707 arrives after documents are presented and the beneficiary hasn't accepted it yet: which checklist version do we examine against? (Art 10) **Resolved (D30.4):** the latest checklist whose amendments are accepted; an unaccepted MT707 is shown as EXAMINER_TO_CHECK (`AMENDMENT_NOT_ACCEPTED`).
5. Where will the model be hosted for production, and does that meet the bank's data policy? **Resolved (D30.5):** production item, out of build scope.
6. Who owns rules-library updates when ICC publishes new opinions? **Resolved (D30.6, D35):** during the build the product owner approves every change to `rules/`; in production Trade Ops policy owns `rules/`.
