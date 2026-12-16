# Build decisions (D1-D40)

Answers to the ambiguities found when turning `canvas.md` into `CLAUDE.md` (December 2026).
The canvas has been updated to match. This file records **why** each thing is the way it is.
Format: **Decision** / **Why** / **Affects**.

## Inputs and build environment

**D1. Intake is code only, no OCR, no model.**
- Decision: `sample_data/` already holds text plus `ocr_confidence` and `dual_read_match` per field. Intake validates input, classifies documents and flags low-confidence or mismatched key fields.
- Why: the build uses mock text documents; real OCR is a pilot concern. Removes a model from the trust boundary. Changes canvas §9, §10 ("code + small model").
- Affects: `agents/` Intake, canvas §9, §10, diagram.

**D2. Dual read = two independent extractions of the same field.**
- Decision: in the mock world it is simulated by the `dual_read_match` flag in sample data.
- Why: no real OCR (D1), but the trigger logic must still be exercised.
- Affects: Intake, sample data.

**D3. Key fields.**
- Decision: amount, currency, all dates (issue, expiry, latest shipment, shipment, presentation, insurance), goods description, quantity, unit price, ports of loading/discharge, B/L on-board notation and clauses, insurance amount/risks, applicant and beneficiary names. The Verifier's blind re-check list is a subset.
- Why: these drive most discrepancies; the OCR < 0.90 and dual-read triggers apply only to them.
- Affects: Intake, Verifier, schemas.

**D4. Model calls: Path A, one interface, stub mode for plumbing only.**
- Decision: agent runs use Claude Code subagents on the Pro plan (Path A). Every model call goes through one interface. A deterministic stub mode exists only for plumbing tests, never for eval results. Model per agent for an API path is decided in P9.
- Why: no API key; one interface keeps the later API switch to one place.
- Affects: `agents/`, `evals/`.

**D5. Checklist sign-off is a CLI step.**
- Decision: `python orchestrator.py signoff <case_id> --by "<name>"` sets `checklist_signed_off`, `signed_off_by` and a timestamp, and logs it to the trace.
- Why: simulates the senior examiner's action with an audit trail.
- Affects: orchestrator, state.

**D6. `mcp-server/wren_mcp_server.py` is reference only.**
- Decision: it is the course's reference MCP server. P4 models `lc_mcp_server.py` on it. Never edit it, never use it at runtime.
- Why: course material, not part of the product.
- Affects: P4.

## Routing and status

**D7. `case_status` precedence and `priority_flags[]`.**
- Decision: LEGAL_HOLD > ON_HOLD > NEEDS_MANUAL > URGENT > SENIOR_REVIEW > READY_FOR_EXAMINER. Add `priority_flags[]` (URGENT, SENIOR_REVIEW) so a held case still shows urgency. Never put an AML reason in flags.
- Why: one status field, several triggers can fire at once; urgency must not be hidden by a hold.
- Affects: coordinator, canvas A4, schemas.

**D8. Banking days left and simulated time.**
- Decision: `banking_days_left` = banking days after `as_of` up to and including the deadline. URGENT when <= 1. `as_of` is a simulated date passed into each run; never wall-clock time.
- Why: deterministic, testable deadline logic (quality bar: 100% correct).
- Affects: `tools/` calendar, coordinator.

**D9. FX for the USD 1,000,000 tier.**
- Decision: mock dated table in `rules/fx_rates.json`. Convert the presentation amount, not the LC amount.
- Why: risk is on what we would pay on this drawing.
- Affects: `tools/`, `rules/`.

**D10. What counts as a handoff.**
- Decision: each time a component writes state and control passes to the next. Coordinator steps don't count. Normal path Intake, Interpreter, Examiner, Verifier, Examiner rework = 5; cap 7. Risk side: max 3 Risk Reviewer invocations including retries.
- Why: makes the canvas §12 loop limits countable.
- Affects: coordinator.

**D11. "No state change".**
- Decision: hash of the fields that agent owns, before vs after. Same agent twice in a row with equal hashes -> NEEDS_MANUAL.
- Why: precise and cheap to compute.
- Affects: coordinator.

**D12. Injection detection ownership.**
- Decision: guardrail code is the only writer of `injection_detected` in state. The Examiner may report `injection_suspected` in its output; the coordinator merges it. Injection adds a `guardrail_event` and puts the case's checks first, but does not change `case_status`.
- Why: single writer per field (§11b); injection affects priority, not status.
- Affects: guardrails, coordinator, Examiner schema.

**D13. Legal triggers and `correspondence[]`.**
- Decision: fraud, stop-payment and court-order wording come from a keyword/regex list in `rules/legal_triggers.json`, applied in code to all document text and to a new optional input field `correspondence[]` (applicant messages, court orders).
- Why: applicant messages and court orders were not in the input; detection must be deterministic.
- Affects: guardrails, canvas A1, schemas.

**D14. Day-4 senior takeover.**
- Decision: in scope as a computed field `senior_takeover_due` from deadline and `as_of`, unit-tested with simulated dates. No real clock.
- Why: keeps the rule testable without humans or time passing.
- Affects: `tools/`, coordinator, canvas A4.

**D15. `aml_hold` in the build.**
- Decision: Risk Reviewer `refer: true` sets `aml_hold = true` automatically (standing in for the analyst's hold). Release via `python orchestrator.py aml-release <case_id>`.
- Why: no AML analyst in the mock build.
- Affects: coordinator, orchestrator.

## Agents

**D16. What the Verifier sees.**
- Decision: field, found, expected, status, discrepancy_code, rule_ref, evidence. Never `basis` or `confidence`.
- Why: clean context for independent judgement (canvas §10, §13).
- Affects: Verifier input builder.

**D17. Examiner rework.**
- Decision: any DISAGREE or NEW_FINDING triggers the one rework. The Examiner may add a NEW_FINDING to `draft_discrepancies` only with its own evidence in that rework. Anything still disputed after rework becomes EXAMINER_TO_CHECK. The Verifier never writes `draft_discrepancies`.
- Why: Examiner stays the only writer of discrepancy wording; recall over precision.
- Affects: Examiner, coordinator.

**D18. Verifier switch.**
- Decision: always on; `VERIFIER_ENABLED=false` (and `--no-verifier`) for the collapse test.
- Why: canvas §10 keeps the Verifier only if the collapse test justifies it.
- Affects: config, evals.

**D19. "Case file draft notes".**
- Decision: means the examiner output (`checks[]` + `draft_discrepancies[]`) in state. No separate store.
- Why: wording in canvas §9 suggested a second store.
- Affects: canvas §9.

**D20. Triggers supported in the build.**
- Decision: NEW_PRESENTATION and REPRESENTATION fully supported. REPRESENTATION re-examines all documents and shows `prior_refusals` so the Examiner can confirm whether each cited discrepancy is cured. AMENDMENT and WAIVER_REPLY are stubs: logged and routed to NEEDS_MANUAL with a reason.
- Why: build scope.
- Affects: coordinator, Examiner.

**D21. Non-English documents.**
- Decision: EXAMINER_TO_CHECK, `unreadable_items` reason `NON_ENGLISH_DOCUMENT`.
- Why: out of v1 scope (canvas §1), but must never pass silently.
- Affects: Intake, schemas.

## Outputs, guardrails, evals

**D22. Evidence for text documents.**
- Decision: `evidence = {page, line_start, line_end}`. Pixel regions come with real OCR in the pilot.
- Why: mock documents are text (D1).
- Affects: canvas A2, A3, schemas.

**D23. Tipping-off term list.**
- Decision: `rules/tipping_off_terms.json`, case-insensitive: every red-flag code from A5 plus AML, money laundering, TBML, suspicious, STR, FIU, sanction, sanctions, OFAC, screening hit, dual-use, red flag, referral, aml_store.
- Why: makes the zero-leak check deterministic.
- Affects: guardrails, evals.

**D24. Risk traces.**
- Decision: `aml_store/traces/<case_id>.jsonl`.
- Why: information barrier; trade `traces/` never hold red-flag detail.
- Affects: Risk Reviewer.

**D25. Kill switch.**
- Decision: a file named `STOP` at the repo root OR env `AGENTS_ENABLED=false`. Either stops all model calls and routes every case to NEEDS_MANUAL.
- Why: RBI guidance requires stopping agents at once from outside (canvas §13).
- Affects: model interface, coordinator.

**D26. `versions.model` values.**
- Decision: `"code"` for code-only components, `"stub"` for stubbed runs, else the real model id.
- Why: audit must show which outputs a model produced.
- Affects: all outputs.

**D27. What is measured in the build.**
- Decision: consistency on 5 cases x 3 runs (saves Pro usage), not every golden case as in canvas §14. Output time is pilot-only, but elapsed time per handoff is recorded in traces.
- Why: Pro plan limits.
- Affects: evals, traces.

**D28. Rules library format.**
- Decision: `rules/rules.json` keyed by `rule_ref` (e.g. `UCP600-14c`), each with a short own-words summary. `rules/code_rule_map.json` maps each `discrepancy_code` to its allowed `rule_ref`s; code checks the pairing.
- Why: "rule refs exist in library: 100%" must be code-checked.
- Affects: `rules/`, guardrails.

**D29. Presentation cut-off time.**
- Decision: no cut-off logic in the build; `presentation_date` is taken as given. **Pilot item.**
- Why: needs real branch cut-off times.
- Affects: pilot backlog.

**D30. Canvas A6 open questions (none blocking).**
- D30.1 (A6-1): keep USD 1,000,000 equivalent (A).
- D30.2 (A6-2): Verifier re-checks all DISCREPANT checks plus the key terms (D3) blind.
- D30.3 (A6-3): use the holiday list for `place_of_presentation` only.
- D30.4 (A6-4): examine against the latest checklist whose amendments are accepted (`amendment_accepted` flag). An unaccepted MT707 is ignored for checking and shown as EXAMINER_TO_CHECK, reason `AMENDMENT_NOT_ACCEPTED`.
- D30.5 (A6-5): hosting is a production item, out of build scope.
- D30.6 (A6-6): during the build the product owner approves every change to `rules/`; in production Trade Ops policy owns `rules/` (D35). Ask first before changing it (also a CLAUDE.md rule).

## Roster decisions (December 2026, from `docs/roster.md` gaps G1-G5)

**D31. Gate overrides instead of rewriting checks (G1).**
- Decision: the Coordinator writes `gate_overrides[]`, each `{check_id, new_status, reason}`. The Examiner's `checks[].status` is never changed by anyone else. The final output shows `examiner_status` and `effective_status` per check (effective = override if one exists, else examiner status). Per-agent evals score `examiner_status`.
- Why: canvas §12 downgrades (bad rule ref, no page + lines, OCR < 0.90, dual-read mismatch, still disputed after rework) would otherwise make the Coordinator a second writer of an Examiner field (§11b). Keeping both statuses also keeps the Examiner's own accuracy measurable.
- Affects: coordinator, schemas (A4), evals, canvas §11b, §12.

**D32. Coordinator waits for the risk branch (G2).**
- Decision: the Coordinator writes the case to `review_queue.json` only after the risk branch has finished (result or failure, D33). Trade-side work still runs in parallel with it.
- Why: a case must never appear as READY and then flip to ON_HOLD in front of ops; the flip itself would tip off.
- Affects: coordinator, canvas §10.

**D33. Risk Reviewer failure = hold (G3).**
- Decision: if the Risk Reviewer fails 3 times (D10), `get_hold` returns true: the case goes ON_HOLD with no reason shown, identical to a real hold. An alert is written to `aml_store/` for an AML analyst to screen the case manually. Release is the same `aml-release` step (D15). Never NEEDS_MANUAL.
- Why: ops could work and clear a NEEDS_MANUAL case that was never screened. Fail closed, and look the same as a real hold so the failure says nothing.
- Affects: AML gate, Risk Reviewer runner, coordinator, canvas §12.

**D34. One AML gate, test-enforced (G4).**
- Decision: `aml.gate.get_hold(case_id) -> bool`, on the AML side, is the Coordinator's only access to AML. It returns true/false only. All AML-side code (gate, Risk Reviewer runner, AML store writers) lives under `aml/`. `tests/test_aml_barrier.py` fails if any trade-side Python file names `aml_store` or imports anything from `aml` other than `aml.gate.get_hold`.
- P4 rule: risk tools live in `aml/`; the MCP server imports them only when started with `--role risk`. The test scans `mcp-server/` too and allows `aml` imports there only inside `register_risk_tools`, called only under a `risk` role check; `aml_store` may not appear in `mcp-server/` at all.
- Why: the information barrier must be checked by code, not by convention.
- Affects: `aml/`, coordinator, tests.

**D35. Spec alignment (G5).**
- Decision: (1) canvas §9 says text pages, not page images (see D22). (2) The canvas diagram shows the Coordinator starting the Risk Reviewer (so the 3-run cap is counted in one place). (3) Rule changes: during the build the product owner approves; in production Trade Ops policy owns `rules/`. A6-6 and D30.6 now say the same.
- Why: the three files disagreed with each other.
- Affects: canvas §9, §10, A6; D30.6; CLAUDE.md.

## Schema decisions (December 2026, step P3)

**D36. Document text is lines per page.**
- Decision: each input document carries `ocr_pages: [{page, lines: [string]}]` instead of one `ocr_text` string. Line n of a page is `lines[n-1]`, counted from 1. `get_document_page` returns the same lines, numbered.
- Why: evidence is page + line range (D22). If every component split one string itself, line numbers could differ between the Examiner, the Verifier and the examiner's screen.
- Affects: `schemas/input.schema.json`, Intake, `get_document_page`, canvas A1, CLAUDE.md input example.

## Mock world and MCP server (December 2026, step P4)

**D37. The MCP server validates with `schemas/validate.py`, not a stdlib-only validator.**
- Decision: `mcp-server/lc_mcp_server.py` imports `schemas/validate.py` and checks every tool argument, result and error with it. There is no second, hand-written validator. `--check` asserts the server's validator is `validate.validate` itself.
- Why: a stdlib-only mini validator would cover only part of JSON Schema (no `$ref`, `allOf`/`if-then`, `format`). It would also lack the code checks: rule-ref pairing, decimals per currency, tipping-off terms, GATE severity. It would then quietly accept payloads that validate.py rejects, and the two would drift. One validator means one place to fix. The cost is that the server needs the `requirements.txt` environment (`jsonschema`, already a dependency). The reference server's "standard library only" was a course setup convenience, not a product need.
- Affects: `mcp-server/`, `--check`, tests.

**D38. Chennai weekly bank closures: Sunday plus the 2nd and 4th Saturday.**
- Decision: `rules/holidays.json` (mock) closes every Sunday and the 2nd and 4th Saturday of each month, plus the listed holidays. Other Saturdays are banking days.
- Why: this is close to the real Indian bank pattern, so deadline logic is exercised on realistic edges. Example: presented Tue 2026-12-01 gives a deadline of Mon 2026-12-07, because Sat 12-05 is the 1st Saturday and so a banking day. The CLAUDE.md example was corrected to match.
- Affects: `rules/holidays.json`, P4b `banking_days.py`, CLAUDE.md example, `sample_data/` answer keys.

**D39. The tipping-off check protects what the system writes, not what documents say.**
- Decision: raw document text is exempt from the tipping-off term check in `validate.py`. That covers the page lines (`ocr_pages[].lines`) and as-read field values (`fields[*].value`) of presented documents, in the input and in the copy Intake keeps in state, plus the lines `get_document_page` returns. The check stays on everything agents and the Coordinator write: examiner and verifier outputs (including `draft_discrepancies`), handoffs, case output, `review_queue.json` and traces. Traces refer to document text by reference (`doc_id`, page, line range) and never copy it.
- Extension (P4b): `correspondence[].text` (applicant messages, court orders, D13) is incoming text, not system-written, so it is exempt in the same way, in the input and in Intake's copy in state. Only the text is exempt; `corr_id`, `type`, `received` and `prior_refusals` stay checked. Legal-trigger scanning (`rules/legal_triggers.json`) still applies to it: a court order that mentions sanctions is valid input and still triggers LEGAL_HOLD wording detection.
- Why: real documents carry wording such as a "sanctions clause" on a B/L. Blocking it would make the page unreadable to the examiner, and the case would fail as INTERNAL. Reading a document is not tipping off; writing a red flag into trade output is. Field values are included because they are the same text, read from the page, not something the system wrote. A court order or applicant message can name sanctions too; rejecting it as input would lose exactly the case that must go to LEGAL_HOLD.
- Affects: `schemas/validate.py` (`is_raw_document_text`), `get_document_page`, `correspondence[]`, P5 trace writer and guardrails, tests.

## Deterministic calculators (December 2026, step P4b)

**D40. Calculator conventions and the extended calc_* tool inputs.**
- Decision:
  1. `calc_tolerance` takes an optional `drawing` {credit_amount, drawing_amount, partial_shipments_allowed, full_quantity_shipped, unit_price_reduced}. `calc_insurance` takes a nullable `cif_value` plus optional `amount_demanded` and `invoice_gross`. If a rule needs one of these and it is missing (AMOUNT with no 'about' or 39A; QUANTITY under Art 30b; `cif_value` null), the tool returns INVALID_ARGUMENT. It never guesses.
  2. Money bounds are rounded inwards to the currency's minor unit (lower bound up, upper bound down), and the minimum insurance cover is rounded up. `within` and `cover_ok` compare against the exact value. Unit prices and quantities are not rounded.
  3. 'About' together with an explicit tolerance is ambiguous and raises. The examiner reads the credit.
  4. AMOUNT with no tolerance: max = credit amount. Min = 0 when partial drawings are allowed (Art 31a), else the full amount, unless Art 30c applies.
  5. Art 30b is applied only when the drawing does not exceed the credit amount. Otherwise the quantity gets 0% and is flagged `art30b_blocked_by_amount`.
  6. `holidays_skipped` lists every closed day strictly between presentation and deadline: weekly closures and listed holidays.
  7. `banking_days_left` is 0 once `as_of` is on or after the deadline.
  8. The calculators do no currency conversion. `tools/fx.py` stays the only FX code. Cover in another currency fails `currency_ok` and `cover_ok` and is never converted.
- Why: these are the inputs a model would otherwise compare or compute itself (the 28f-ii fallback base, the 30b and 30c conditions), which CLAUDE.md forbids. Every sample credit has 43P NOT ALLOWED, so Art 30c is live in every case. Rounding inwards never admits an amount the exact rule would reject. An error instead of a default keeps silent passes out (quality bar: unreadable never COMPLIANT, deadline 100% correct).
- Affects: `tools/banking_days.py`, `tools/presentation_period.py`, `tools/tolerance.py`, `tools/insurance.py`, `tools/money.py`, `schemas/tools/trade/calc_tolerance.schema.json`, `schemas/tools/trade/calc_insurance.schema.json`, `mcp-server/lc_mcp_server.py`, tests.
