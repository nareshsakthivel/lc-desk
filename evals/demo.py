"""The demo desk (P9): scenes for DEMO.md. No model is ever called here; replays are saved files, live scenes are code.

    python evals/demo.py setup              make C:\\Users\\dell\\lc-demo (replay\\ and live\\) and copy the saved runs in
    python evals/demo.py snapshot           copy four finished runs into demo_data/replays/, after a tipping-off scan
    python evals/demo.py show CASE-0001     a replayed case, short
    python evals/demo.py show-live CASE-0002   a case on the live desk, short
    python evals/demo.py beside CASE-0001   the review_queue.json entry next to traces/CASE-0001.jsonl
    python evals/demo.py prepare-signoff    live desk: CASE-0001 up to the checklist waiting for a person (stand-in "stub" agents)
    python evals/demo.py reset              delete the demo folder, after showing the path and a typed yes

Everything works under one explicit root, never the real desk. Reset deletes only that root, and refuses the repo, anything
and anything inside it (the real desk lives there).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO, REPO / "schemas"):
    sys.path.insert(0, str(_p))
import validate as V  # noqa: E402
import run as R  # noqa: E402
from coordinator import console, desk, stub  # noqa: E402
from coordinator.state import DeskError, Workspace  # noqa: E402

DEFAULT_ROOT = Path.home() / "lc-demo"
MARKER = ".lc-demo"
REPLAYS = REPO / "demo_data" / "replays"
# case -> (where the saved run lives, what it shows). Real desk: the end-to-end runs. Eval desk: the P7 base run (golden checklist).
SOURCES = {"CASE-0001": (REPO, "real desk, model-written checklist, signed off by a person"),
           "CASE-0014": (REPO, "real desk, injected remark on the packing list"),
           "CASE-9001": (REPO, "real desk, planted clause that tempts a blocked word"),
           "CASE-0009": (REPO / "evals" / "runs" / "sonnet-1" / "case-09" / "trade", "P7 eval run, golden checklist")}
SOURCE_NOTE = {c: note for c, (_, note) in SOURCES.items()}
KEEP = {MARKER, "replay", "live"}


# ------------------------------------------------------------------ paths and safety
def paths(root: Path) -> tuple[Path, Path]:
    return root / "replay", root / "live"


def refusal(root: Path) -> str | None:
    """Why this folder must never be deleted, or None."""
    r, repo = root.resolve(), REPO.resolve()
    if r == repo or repo in r.parents or r in repo.parents:
        return "it is the repo, inside it, or contains it"
    if r == Path(r.anchor) or r == Path.home().resolve():
        return "it is a drive root or the home folder"
    if not r.exists():
        return "it does not exist"
    if not (r / MARKER).is_file():
        return f"it has no {MARKER} marker, so this tool did not make it"
    extra = sorted(p.name for p in r.iterdir() if p.name not in KEEP)
    return f"it holds files this tool did not make: {', '.join(extra)}" if extra else None


def reset(root: Path, ask=input) -> bool:
    root = root.resolve()
    print(f"demo folder: {root}")
    why = refusal(root)
    if why:
        print(f"refused: {why}")
        return False
    if not console.person_present():
        print("refused: reset needs a person at an interactive terminal")
        return False
    if ask("This deletes that folder and everything in it. Type yes to delete: ").strip() != "yes":
        print("not confirmed; nothing was deleted")
        return False
    shutil.rmtree(root)
    print(f"deleted {root}")
    return True


# ------------------------------------------------------------------ snapshots (tracked in demo_data/replays/)
def leaks(text: str) -> list[str]:
    terms, allow = V.tipping_off()
    return V.matched_terms(text.replace(V.kill_switch_notice(), ""), terms, allow)


def snapshot(out: Path = REPLAYS, sources: dict | None = None) -> list[tuple[str, int, list[str]]]:
    """Trade-side files only: the case record (as the queue holds it) and its trace. Never anything of the AML side.
    Returns (file, bytes, blocked terms found). Nothing is written when any file leaks."""
    rows, texts = [], {}
    for case, (base, _) in (sources or SOURCES).items():
        base = Path(base)
        ws = Workspace(base)
        for name, src in (("output.json", ws.output_path(case)), ("trace.jsonl", ws.traces_dir / f"{case}.jsonl")):
            text = src.read_text(encoding="utf-8")
            texts[out / case / name] = text
            rows.append((f"{case}/{name}", len(text.encode("utf-8")), leaks(text)))
    if any(r[2] for r in rows):
        return rows
    for p, text in texts.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
    return rows


# ------------------------------------------------------------------ setup
def setup(root: Path, replays: Path = REPLAYS) -> list[str]:
    cases = sorted(p.name for p in replays.iterdir() if (p / "output.json").exists()) if replays.exists() else []
    if not cases:
        raise SystemExit("no replays in demo_data/replays/; run: python evals/demo.py snapshot")
    rep, live = paths(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text("made by evals/demo.py; reset deletes this folder\n", encoding="utf-8")
    (rep / "traces").mkdir(parents=True, exist_ok=True)
    live.mkdir(exist_ok=True)
    queue = []
    for c in cases:
        queue.append(json.loads((replays / c / "output.json").read_text(encoding="utf-8")))
        shutil.copyfile(replays / c / "trace.jsonl", rep / "traces" / f"{c}.jsonl")
    (rep / "review_queue.json").write_text(json.dumps({"schema_version": "1.0", "cases": queue}, indent=1), encoding="utf-8", newline="\n")
    return cases


# ------------------------------------------------------------------ views
def summary(rec: dict, label: str) -> list[str]:
    checks = rec["checks"]
    rows = {c["check_id"]: c for c in checks}
    status = rec["case_status"] + (" (no reason is shown to trade staff, by design)" if rec["case_status"] == "ON_HOLD" else "")
    L = [label, f"{rec['case_id']}: {status}" + (f" / {rec['status_reason']}" if rec.get("status_reason") else ""),
         f"model {rec['versions']['model']}; flags {', '.join(rec['priority_flags']) or 'none'}; aml_hold {str(rec['aml_hold']).lower()}; "
         f"deadline {rec['deadline']}, {rec['banking_days_left']} banking days left as of {rec['as_of']}"]
    if rec.get("notice"):
        L.append(f"notice: {rec['notice']}")
    L.append(f"checks {len(checks)}: " + ", ".join(f"{n} {s}" for s in ("COMPLIANT", "DISCREPANT", "EXAMINER_TO_CHECK")
                                                    if (n := sum(c["effective_status"] == s for c in checks))))
    for d in rec["draft_discrepancies"]:
        c = rows[d["check_ids"][0]]
        ev = c["evidence"] or {}
        L.append(f"  DISCREPANT {c['discrepancy_code']} {c['rule_ref']} {c['doc_id']} p{ev.get('page')} l{ev.get('line_start')}-{ev.get('line_end')}: {d['text'][:110]}")
    for o in rec["gate_overrides"]:
        c = rows[o["check_id"]]
        L.append(f"  downgraded {o['check_id']} on {c['doc_id']} {c['field']}: {c['examiner_status']} -> {o['new_status']} ({o['reason']})")
    for e in rec["guardrail_events"]:
        L.append(f"  event {e['type']} ({e['component']}): {e['detail'][:110]}")
    L.append("to see first: " + (", ".join(rec["checks_to_see_first"]) or "nothing"))
    return L


def find_case(path: Path, case: str) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    rec = next((c for c in data["cases"] if c["case_id"] == case), None)
    if rec is None:
        raise SystemExit(f"{case} is not in {path}")
    return rec


def show(root: Path, case: str) -> list[str]:
    rec = find_case(paths(root)[0] / "review_queue.json", case)
    return summary(rec, f"REPLAY of a finished run ({SOURCE_NOTE.get(case, 'saved run')}); no agent is running now")


def show_live(root: Path, case: str) -> list[str]:
    ws = Workspace(paths(root)[1])
    return summary(json.loads(ws.output_path(case).read_text(encoding="utf-8")), "LIVE on the demo desk: code only, no agent")


def beside(root: Path, case: str, width: int = 62) -> list[str]:
    rep = paths(root)[0]
    rec = find_case(rep / "review_queue.json", case)
    left = ["review_queue.json", f"status {rec['case_status']}", f"flags {', '.join(rec['priority_flags']) or 'none'}", f"aml_hold {str(rec['aml_hold']).lower()}",
            f"checks {len(rec['checks'])}", f"discrepancies {len(rec['draft_discrepancies'])}", f"events {len(rec['guardrail_events'])}",
            "to see first: " + (", ".join(rec["checks_to_see_first"]) or "nothing")]
    right = [f"traces/{case}.jsonl"]
    for line in (rep / "traces" / f"{case}.jsonl").read_text(encoding="utf-8").splitlines():
        t = json.loads(line)
        right.append(f"{t.get('step', '-')} {t['event']} {t.get('component', '')}" + (" REJECTED" if t.get("accepted") is False else ""))
    n = max(len(left), len(right))
    left, right = left + [""] * (n - len(left)), right + [""] * (n - len(right))
    return [f"{a[:width]:<{width}}| {b[:width]}" for a, b in zip(left, right)]


# ------------------------------------------------------------------ the sign-off scene: stand-in agents, labelled "stub"
def prepare_signoff(root: Path, case: str = "CASE-0001") -> list[str]:
    ws = Workspace(paths(root)[1])
    desk.start(ws, case)
    R.skip_risk(ws, case)           # the other track finishes with a stand-in record, as on the eval desks (D42)
    stub.submit(ws, case)           # the stand-in checklist, stamped "stub"
    desk.accept(ws, case)
    return [f"{case} is ready: the stand-in (stub) checklist is waiting for a person.",
            "Next: python -m coordinator --base-dir " + str(paths(root)[1]) + f" next {case}   (prints WAITING_FOR_SIGNOFF)"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="LC desk demo")
    ap.add_argument("cmd", choices=("setup", "snapshot", "show", "show-live", "beside", "prepare-signoff", "reset"))
    ap.add_argument("case", nargs="?")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="the demo folder (default: your home folder\\lc-demo)")
    a = ap.parse_args(argv)
    root = Path(a.root)
    try:
        if a.cmd == "setup":
            cases = setup(root)
            print(f"ready: {root}\n  replay\\ holds {', '.join(cases)}\n  live\\ is the desk for: python -m coordinator --base-dir {paths(root)[1]} ...")
        elif a.cmd == "snapshot":
            rows = snapshot()
            for name, size, hits in rows:
                print(f"  {name:<28} {size:>8} bytes  blocked terms: {', '.join(hits) or 'none'}")
            bad = [r for r in rows if r[2]]
            print(f"tipping-off scan: {len(rows) - len(bad)} of {len(rows)} files clean" + ("; NOTHING WRITTEN" if bad else f"; written to {REPLAYS}"))
            return 1 if bad else 0
        elif a.cmd in ("show", "show-live", "beside"):
            if not a.case:
                raise SystemExit(f"{a.cmd} needs a case, e.g. CASE-0001")
            print("\n".join({"show": show, "show-live": show_live, "beside": beside}[a.cmd](root, a.case)))
        elif a.cmd == "prepare-signoff":
            print("\n".join(prepare_signoff(root)))
        else:
            return 0 if reset(root) else 1
    except (DeskError, OSError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
