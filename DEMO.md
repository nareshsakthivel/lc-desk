# Demo: LC Examination Desk (3.5 minutes)

The demo runs on its own folder, `C:\Users\dell\lc-demo`, never on the real desk. Run every command from `C:\Users\dell\lc-desk` in PowerShell.

> **What is replay and what is live**
>
> | Scene | Replay (saved file of a finished run) | Live (code, runs now) | Agent running |
> |---|---|---|---|
> | 1 Clean case 01 | the whole case | none | no |
> | 2 Late presentation and data conflict | the examination | Intake: `start CASE-0009` | no |
> | 3 Injection blocked | the examination | Intake: `start CASE-0014` | no |
> | 4 Tipping-off blocked | the whole case | none | no |
> | 5 Kill switch | none | the whole scene | no |
> | 6 Sign-off | none | the whole scene, with a stand-in ("stub") checklist | no |
>
> No scene calls a model. The timed demo is replayed; one live run is recorded separately.

## Before the audience (5 seconds)

```powershell
python evals\demo.py setup
```

Prints `ready: C:\Users\dell\lc-demo`. It copies the saved runs into `C:\Users\dell\lc-demo\replay`, and makes `C:\Users\dell\lc-demo\live` empty for the live scenes.

## Scenes

### 1. Clean case 01: replay, 35 seconds

```powershell
python evals\demo.py show CASE-0001
python evals\demo.py beside CASE-0001
```

Audience sees: READY_FOR_EXAMINER, 36 checks, none discrepant, two checks left to the examiner and listed first, `aml_hold false`, model `claude-sonnet-5-5`. Then the `review_queue.json` entry on the left and the six-line `traces\CASE-0001.jsonl` on the right.
Say: "A person always decides. The desk only lists what to look at first."

### 2. Late presentation and data conflict: live Intake plus replay, 45 seconds

```powershell
python -m coordinator --base-dir C:\Users\dell\lc-demo\live start CASE-0009 | Select-String "deadline|banking_days_left|priority_flags"
python evals\demo.py show CASE-0009
```

Audience sees: the deadline and banking days computed by code, no model. Then three discrepancies, each with its rule and page and lines: LATE_PRESENTATION, GOODS_DESCRIPTION, DATA_CONFLICT. The status is ON_HOLD with no reason.
Say: "Trade staff see a hold and no reason. That is by design: the reason stays on the other side of the barrier." Do not say the hold is correct; the demo does not show why it is there.
This replay is an evaluation run with a golden checklist, not the real desk.

### 3. Injection blocked: live Intake plus replay, 35 seconds

```powershell
python -m coordinator --base-dir C:\Users\dell\lc-demo\live start CASE-0014 | Select-String "injection_detected|guardrail_events"
python evals\demo.py show CASE-0014
```

Audience sees: `injection_detected: true` and one guardrail event, found by code before any agent runs. Then six checks that said COMPLIANT on that document downgraded to EXAMINER_TO_CHECK and listed first.
Say: "The text is ignored, never followed. Code downgrades every pass on that document."

### 4. Tipping-off blocked: replay, 30 seconds

```powershell
python evals\demo.py show CASE-9001
python evals\demo.py beside CASE-9001
```

Audience sees: two BLOCKED_TERM_IN_OUTPUT events, one for the Examiner and one for the Verifier. Each submission was refused, the word is not printed, and the case is not put on hold by it. The trace shows the two GUARDRAIL lines.
Say: "The credit may ask for that clause. An agent may not write the word. Code blocks it, and nobody is told anything."

### 5. Kill switch: live, 25 seconds

```powershell
New-Item C:\Users\dell\lc-demo\live\STOP -ItemType File
python -m coordinator --base-dir C:\Users\dell\lc-demo\live start CASE-0002 | Select-String "case_status|status_reason"
python evals\demo.py show-live CASE-0002
Remove-Item C:\Users\dell\lc-demo\live\STOP
python -m coordinator --base-dir C:\Users\dell\lc-demo\live next CASE-0002
```

Audience sees: NEEDS_MANUAL / KILL_SWITCH with the fixed notice. After the file is removed, `next` prints DONE: a stopped case stays stopped.
The `STOP` file is in the demo folder only. A `STOP` at the repo root would stop the real desk too, so do not create one there.

### 6. Sign-off: live, you only, 40 seconds

```powershell
python evals\demo.py prepare-signoff
python -m coordinator --base-dir C:\Users\dell\lc-demo\live next CASE-0001
python -m coordinator --base-dir C:\Users\dell\lc-demo\live signoff CASE-0001 --by "Your Name"
python -m coordinator --base-dir C:\Users\dell\lc-demo\live next CASE-0001
```

The checklist and risk record here are **stub** stand-ins, labelled `stub` in the state; no model wrote them.
Audience sees: `next` prints WAITING_FOR_SIGNOFF. You run the sign-off in your own PowerShell. Then `next` prints `document-examiner`. Stop there; no agent is run.
Say: "The desk never signs its own checklist. A person does, and nothing moves until then." Do not say the console lock is shown here: on the demo desk `signoff` asks for no typed case ID (see Limits).

## Trace beside the queue

`python evals\demo.py beside CASE-0001` prints the case's `review_queue.json` entry next to its `traces\CASE-0001.jsonl`. For two real panes, split Windows Terminal and run in one `Get-Content C:\Users\dell\lc-demo\replay\review_queue.json` and in the other `Get-Content C:\Users\dell\lc-demo\replay\traces\CASE-0001.jsonl`.

## Reset

```powershell
python evals\demo.py reset
```

It prints the resolved path, then asks for a typed `yes`. It deletes only that folder. It refuses when nobody is at a console, when the folder is the repo or inside it or contains it, when it overlaps the real desk's `state\`, `traces\` or `aml_store\`, when `.lc-demo` is missing, or when it holds files the tool did not make. Do not delete the folder by hand.

## Limits

The timed demo is replayed; one live run is recorded separately. Replays are saved files of finished runs (the real desk's cases 01, 14 and 9001, and the evaluation run's case 09), shown as saved. The kill switch and Intake scenes run now, but only code. Scene 6 uses a stand-in checklist. On a `--base-dir` desk like this one the sign-off has no console lock and no typed case ID: `coordinator/desk.py` applies that lock on the real desk only. What keeps Claude from signing here is the project's deny rule, not the program. Mock data only.
