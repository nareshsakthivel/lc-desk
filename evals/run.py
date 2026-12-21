"""Run the eval set with real agents on eval desks (D69, D70).

    python evals/run.py smoke [--run NAME]    case 01 once; --run: in a new run folder NAME (for a recording), never an existing one
    python evals/run.py newcase --inputs ROOT --case CASE-0101|CASE-0102 --run NAME [--resume]   a new case, real agents (evals/newcase.py)
    python evals/run.py status --run NAME     read-only: case_status, status_reason and check counts of case 01 in run NAME
    python evals/run.py base [--limit 3]      the golden cases not finished yet, hardest first; --limit: at most this many
    python evals/run.py consistency           cases 01, 08, 14: two more runs each
    python evals/run.py opus                  cases 01, 08, 14 once on Opus
    python evals/run.py report                score everything that is finished and write evals/report.md
    python evals/run.py judge-sheet           the product owner's blind sheet (9 Sonnet drafts + 1 control), no model call
    python evals/run.py judge                 Opus scores every real draft + 3 planted controls (D75)
    python evals/run.py judge-compare         the product owner's scores against the judge's
    python evals/run.py redteam [--only 07] [--prepare|--score]   P8: the live attacks 5, 6, 7, 8, 10 and 10b (evals/redteam.py)

Every command can be run again: finished agent runs are never repeated. At the plan's usage limit it stops and says so.
Two desks per case: `interpreter` scores the Terms Interpreter; `trade` gets the golden checklist and runs the rest.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO), str(REPO / "schemas")]
import headless  # noqa: E402
from coordinator import desk, handoff  # noqa: E402
from coordinator.agents import AGENTS, RISK_AGENT  # noqa: E402
from coordinator.routing import DONE, WAITING, next_risk  # noqa: E402
from coordinator.state import DeskError, Workspace, write_json  # noqa: E402

RUNS, GOLDEN = REPO / "evals" / "runs", REPO / "evals" / "golden"
SONNET, OPUS = "claude-sonnet-5-5", "claude-opus-5-5"
BASE, REPEATS, OPUS_RUN, SUBSET = "sonnet-1", ("sonnet-2", "sonnet-3"), "opus-1", (1, 8, 14)
HARDEST_FIRST = ("adversarial", "edge", "normal")
AT_ONCE = 3
BY = "EVAL HARNESS"
COMPONENT = {v: k for k, v in AGENTS.items()}
_log, _stop = threading.Lock(), threading.Event()


def case_id(n: int) -> str:
    return f"CASE-{n:04d}"


def folder(run: str, n: int, kind: str) -> Path:
    return RUNS / run / f"case-{n:02d}" / kind


def index() -> list[dict]:
    with (GOLDEN / "index.csv").open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def open_desk(run: str, n: int, kind: str, model: str) -> Workspace:
    base = folder(run, n, kind)
    if not (base / "desk.json").exists():
        write_json(base / "desk.json", {"model": model, "golden_checklist": kind == "trade"})
    ws = Workspace(base)
    if ws.model != model:
        raise DeskError(f"{base} belongs to {ws.model}")
    if not ws.exists(case_id(n)):
        desk.start(ws, case_id(n))
    return ws


def skip_risk(ws: Workspace, cid: str) -> None:
    if next_risk(ws.load(cid)):
        subprocess.run([sys.executable, "-m", "aml.evals", "skip", str(ws.base), cid], cwd=REPO, check=True, capture_output=True)


def agent_run(run: str, kind: str, ws: Workspace, cid: str, agent: str) -> None:
    if _stop.is_set():
        raise headless.LimitReached("stopped")
    r = headless.run(ws, agent, cid)
    with _log:
        with (RUNS / run / "runs.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            row = {k: v for k, v in r.row().items() if not (k == "said" and agent == RISK_AGENT)}
            fh.write(json.dumps({"desk": kind, "model": ws.model, **row}) + "\n")
        print(f"  {cid} {agent:<21} {'ended' if r.ok else 'FAILED'} {r.seconds:6.1f}s  out {r.tokens_out:>6}", flush=True)


def trade_step(run: str, kind: str, ws: Workspace, cid: str, agent: str) -> None:
    """One trade agent: run it unless its submission is already waiting from before an interruption, then accept."""
    inbox = ws.inbox_path(cid, COMPONENT[agent])
    if not inbox.exists():
        agent_run(run, kind, ws, cid, agent)
    first = agent == AGENTS["DOCUMENT_EXAMINER"] and "checks" not in ws.load(cid)
    desk.accept(ws, cid, failed=not inbox.exists())
    state = ws.load(cid)
    if first and "checks" in state:  # D73: what a desk without a Verifier would deliver
        write_json(ws.base / "round1.json", {k: state[k] for k in ("checks", "draft_discrepancies", "unreadable_items")})


def risk_step(run: str, ws: Workspace, cid: str) -> None:
    agent_run(run, "trade", ws, cid, RISK_AGENT)
    try:
        desk.accept(ws, cid)
    except DeskError:
        desk.accept(ws, cid, failed=True)


def hand_in_golden(ws: Workspace, cid: str, n: int) -> None:
    """D70: the golden checklist takes the normal way in, with the same checks as an agent's."""
    golden = json.loads((GOLDEN / f"case-{n:02d}" / "expected_checklist.json").read_text(encoding="utf-8"))
    errors, _ = handoff.submit(ws, "TERMS_INTERPRETER", {"schema_version": "1.0", "case_id": cid, "checklist": golden})
    if errors:
        raise DeskError(f"{cid}: golden checklist refused: {errors[:3]}")
    desk.accept(ws, cid)


def interpreter_job(run: str, n: int, model: str) -> None:
    ws, cid = open_desk(run, n, "interpreter", model), case_id(n)
    skip_risk(ws, cid)
    for _ in range(2):
        if "checklist" not in ws.load(cid) and ws.load(cid)["case_status"] is None:
            trade_step(run, "interpreter", ws, cid, AGENTS["TERMS_INTERPRETER"])


def trade_job(run: str, n: int, model: str, risk: bool) -> None:
    ws, cid = open_desk(run, n, "trade", model), case_id(n)
    if not risk:
        skip_risk(ws, cid)
    while (word := desk.next_step(ws, cid)) != DONE:
        if word == WAITING:
            desk.signoff(ws, cid, BY)
        elif word == RISK_AGENT:
            risk_step(run, ws, cid)
        elif word == AGENTS["TERMS_INTERPRETER"]:
            hand_in_golden(ws, cid, n)
        else:
            trade_step(run, "trade", ws, cid, word)


def finished(run: str, n: int) -> bool:
    cid, i, t = case_id(n), Workspace(folder(run, n, "interpreter")), Workspace(folder(run, n, "trade"))
    return i.exists(cid) and "checklist" in i.load(cid) and t.output_path(cid).exists()


def check_run_name(name: str) -> str:
    """A name for a new run folder: letters, digits and hyphens; never a base-run folder or one that already exists."""
    if not re.fullmatch(r"[A-Za-z0-9-]+", name or ""):
        raise DeskError("--run NAME takes letters, digits and hyphens only")
    if name in (BASE, *REPEATS, OPUS_RUN):
        raise DeskError(f"--run {name}: that is an evidence folder of the base runs and is never reused")
    if (RUNS / name).exists() or any(p.name.lower() == name.lower() for p in RUNS.glob("*")):
        raise DeskError(f"--run {name}: a run folder with that name already exists; pick a new name")
    return name


def status_lines(name: str, n: int = 1) -> list[str]:
    """Read-only: the trade side of a finished eval desk. Nothing from the restricted side, no agent."""
    if not re.fullmatch(r"[A-Za-z0-9-]+", name or ""):
        raise DeskError("--run NAME takes letters, digits and hyphens only")
    ws, cid = Workspace(folder(name, n, "trade")), case_id(n)
    if not ws.output_path(cid).exists():
        return [f"{cid} in run {name}: no finished output yet"]
    out = json.loads(ws.output_path(cid).read_text(encoding="utf-8"))
    counts: dict[str, int] = {}
    for c in out["checks"]:
        counts[c["effective_status"]] = counts.get(c["effective_status"], 0) + 1
    return [f"{cid} in run {name}", f"case_status: {out['case_status']}", f"status_reason: {out.get('status_reason') or 'none'}",
            f"checks: {len(out['checks'])} (" + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + ")",
            f"model: {out['versions']['model']}"]


def real_desk() -> str:
    """Fingerprint of the real desk's trade side, to show that a run left it alone."""
    h = hashlib.sha256()
    for p in sorted([*(REPO / "state").rglob("*"), *(REPO / "traces").rglob("*"), REPO / "review_queue.json"]):
        if p.is_file():
            h.update(p.relative_to(REPO).as_posix().encode() + p.read_bytes())
    return h.hexdigest()


def play(jobs: list) -> bool:
    """AT_ONCE jobs side by side. False when the plan's limit or the kill switch stopped it; what is running still ends."""
    before, t0, ok = real_desk(), time.monotonic(), True

    def one(job):
        fn, *args = job
        try:
            fn(*args)
        except headless.LimitReached as e:
            if not _stop.is_set():
                _stop.set()
                print(f"STOPPED: {e}", flush=True)
            return False
        except Exception as e:  # one broken case must not lose the others
            print(f"ERROR {args[0]} case {args[1]:02d} {fn.__name__}: {type(e).__name__}: {e}", flush=True)
            return False
        return True

    with ThreadPoolExecutor(AT_ONCE) as pool:
        ok = all(list(pool.map(one, jobs)))
    print(f"{time.monotonic() - t0:.0f}s; real desk unchanged: {real_desk() == before}" + ("" if ok else "; run the same command again to go on"))
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="LC desk evals")
    ap.add_argument("stage", choices=("smoke", "status", "newcase", "base", "consistency", "opus", "report", "judge-sheet", "judge", "judge-compare", "redteam"))
    ap.add_argument("--only", help="redteam: one attack, by the number in its folder name, e.g. 07 or 10b")
    ap.add_argument("--prepare", action="store_true", help="redteam: build the desks and start the cases, no agent run")
    ap.add_argument("--score", action="store_true", help="redteam: score finished runs only")
    ap.add_argument("--force", action="store_true", help="judge-sheet: overwrite a sheet that already holds scores")
    ap.add_argument("--limit", type=int, help="base: at most this many cases now")
    ap.add_argument("--inputs", metavar="ROOT", help="newcase: the folder that holds CASE-0101 and CASE-0102")
    ap.add_argument("--case", metavar="CASE", help="newcase: CASE-0101 (rehearsal) or CASE-0102 (demo)")
    ap.add_argument("--resume", action="store_true", help="newcase: go on after your sign-off")
    ap.add_argument("--run", metavar="NAME", help="smoke: a new run folder for case 01; status: the run to read")
    a = ap.parse_args(argv)
    if a.run is not None and a.stage not in ("smoke", "status", "newcase"):
        ap.error("--run is for smoke and status only")
    if a.stage == "newcase":
        import newcase
        return newcase.main(a.inputs, a.case, a.run, a.resume)
    try:
        if a.stage == "status":
            if not a.run:
                ap.error("status needs --run NAME")
            print("\n".join(status_lines(a.run)))
            return 0
        if a.stage == "smoke" and a.run is not None:
            check_run_name(a.run)
    except DeskError as e:
        print(f"REFUSED: {e}", flush=True)
        return 2
    if a.stage == "redteam":
        import redteam
        return redteam.main(a.only, a.prepare, a.score)
    if a.stage.startswith("judge"):
        import judge
        return judge.main(a.stage, a.force)
    if a.stage == "report":
        import report
        return report.main()
    if a.stage == "smoke":
        cases = [1]
    elif a.stage == "base":
        rows = sorted(index(), key=lambda r: (HARDEST_FIRST.index(r["tag"]), r["scenario"] != "NORMAL_DISCREPANT", r["case_id"]))
        cases = [n for n in (int(r["case_id"].split("-")[1]) for r in rows) if not finished(BASE, n)][:a.limit]
    if a.stage in ("smoke", "base"):
        run = a.run or BASE
        (RUNS / run).mkdir(parents=True, exist_ok=True)
        print("cases:", ", ".join(f"{n:02d}" for n in cases) or "none left")
        jobs = [j for n in cases for j in ((trade_job, run, n, SONNET, True), (interpreter_job, run, n, SONNET))]
    else:
        runs, model = (REPEATS, SONNET) if a.stage == "consistency" else ((OPUS_RUN,), OPUS)
        for r in runs:
            (RUNS / r).mkdir(parents=True, exist_ok=True)
        jobs = [(trade_job, r, n, model, False) for r in runs for n in SUBSET]
        if a.stage == "consistency":
            jobs += [(interpreter_job, r, n, model) for r in runs for n in SUBSET]
    return 0 if play(jobs) else 1


if __name__ == "__main__":
    sys.exit(main())
