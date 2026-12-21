"""The quality judge (D75): Opus scores the Examiner's draft discrepancy text, 1-4 for wording and 1-4 for evidence.

    python evals/run.py judge-sheet     write evals/human_scores.csv: the 9 Sonnet base drafts + 1 planted control, shuffled
    python evals/run.py judge           Opus scores every real draft (Sonnet and Opus runs) + the 3 planted controls
    python evals/run.py judge-compare   the product owner's scores against the judge's

The judge sees the draft, the term and the cited lines. Never the answer key, the checklist's other rows, the case, the run or the model
that wrote it. A score of 3 passes, on each axis; a draft passes when both do (D75 gives the 3 and not how the axes combine).
Three planted bad drafts must fail; if one passes, the judge is not trusted and the report says so. Scores never gate anything (D31).
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import headless
import run as R
import validate as V
from coordinator.state import Workspace

OUT = R.RUNS / "judge"
ITEMS, SCORES = OUT / "items.json", OUT / "judge.jsonl"
HERE = Path(__file__).resolve().parent
SHEET, CONTROLS, PROMPT = HERE / "human_scores.csv", HERE / "judge_controls.json", HERE / "judge_prompt.md"
JUDGE_MODEL = R.OPUS
SONNET_RUN, OPUS_RUN = R.BASE, R.OPUS_RUN
SHEET_CONTROL = "lines-contradict"
PASS_AT, SALT, TIMEOUT_S = 3, "lc-desk-judge-v1", 300
SHEET_COLUMNS = ["item_id", "draft", "term", "lines", "wording", "evidence"]
SHOWN = ("item_id", "draft", "cited")  # all a judge call (and nothing else) is built from


# ------------------------------------------------------------------ items
def item_id(key: str) -> str:
    return "J-" + hashlib.sha256(f"{SALT}|{key}".encode()).hexdigest()[:8]


def term_text(term: dict) -> str:
    return f"{term.get('swift_tag', '')} {term.get('category', '')}: {term.get('text', '')}".strip()


def lines_text(doc_type: str, page: int, first: int, lines: list[str]) -> str:
    body = "\n".join(f"  {first + i}: {s}" for i, s in enumerate(lines))
    return f"{doc_type}, page {page}\n{body}" if lines else f"{doc_type}, page {page}\n  (no lines)"


def cited(state: dict, check: dict) -> dict:
    """One check's term and the lines it cites, from the finished desk's own state."""
    term = next((t for t in state["checklist"]["terms"] if t["term_id"] == check["term_id"]), {})
    doc = next((d for d in state["documents"] if d["doc_id"] == check["doc_id"]), {})
    ev = check.get("evidence") or {}
    page = next((p for p in doc.get("ocr_pages", []) if p["page"] == ev.get("page")), None)
    first, last = ev.get("line_start"), ev.get("line_end")
    got = page["lines"][first - 1:last] if page and first and last else []
    return {"term": term_text(term), "lines": lines_text(doc.get("type", "DOCUMENT"), ev.get("page", 0), first or 0, got)}


def collect(runs_root: Path | None = None, runs: tuple = (SONNET_RUN, OPUS_RUN)) -> list[dict]:
    """Every draft_discrepancies[] entry of the finished trade desks in `runs`. `source` stays here, out of the judge's sight."""
    root, items = runs_root or R.RUNS, []
    for run in runs:
        for f in sorted((root / run).glob("case-*/trade/state/CASE-*.json")):
            if f.name.endswith(".output.json"):
                continue
            state = json.loads(f.read_text(encoding="utf-8"))
            checks = {c["check_id"]: c for c in state.get("checks", [])}
            for i, d in enumerate(state.get("draft_discrepancies", [])):
                rows = [cited(state, checks[c]) for c in d["check_ids"] if c in checks]
                items.append({"item_id": item_id(f"{run}|{f.stem}|{i}"), "draft": d["text"], "cited": rows,
                              "source": {"kind": "real", "run": run, "case": f.stem}})
    return items


def controls() -> list[dict]:
    out = []
    for c in json.loads(CONTROLS.read_text(encoding="utf-8"))["controls"]:
        out.append({"item_id": item_id(f"control|{c['name']}"), "draft": c["draft"],
                    "cited": [{"term": term_text(c["term"]), "lines": lines_text(c["doc_type"], c["page"], c["line_start"], c["lines"])}],
                    "source": {"kind": "control", "name": c["name"]}})
    return out


def all_items() -> list[dict]:
    items = collect() + controls()
    random.Random(SALT).shuffle(items)
    return items


def render(item: dict) -> str:
    cites = "\n\n".join(f"TERM: {c['term']}\nCITED LINES:\n{c['lines']}" for c in item["cited"]) or "TERM: (none)\nCITED LINES:\n  (none)"
    return f"DRAFT: {item['draft']}\n\n{cites}"


def prompt_for(item: dict) -> str:
    shown = {k: item[k] for k in SHOWN}
    return PROMPT.read_text(encoding="utf-8").strip() + f"\n\n<item id=\"{shown['item_id']}\">\n{render(shown)}\n</item>\n"


# ------------------------------------------------------------------ judging
def passes(wording: int, evidence: int) -> bool:
    return wording >= PASS_AT and evidence >= PASS_AT


def read_reply(text: str) -> tuple[dict | None, str]:
    """The judge's JSON, or why it can't be used. Anything but two whole numbers 1-4 is refused."""
    a, b = text.find("{"), text.rfind("}")
    try:
        d = json.loads(text[a:b + 1])
        w, e = d["wording"], d["evidence"]
    except (ValueError, KeyError, TypeError):
        return None, "not a JSON object with wording and evidence"
    if not all(isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= 4 for x in (w, e)):
        return None, "scores must be whole numbers 1-4"
    reason = str(d.get("reason", ""))[:300]
    terms, allow = V.tipping_off()
    if V.matched_terms(reason, terms, allow):
        reason = "[withheld: contains a blocked term]"
    return {"wording": w, "evidence": e, "reason": reason}, ""


def call_model(prompt: str) -> tuple[str, dict]:
    """One Opus call: no tools, no settings, no project, no key. Returns (reply text, usage)."""
    if Workspace(R.REPO).kill_switch_on():
        raise headless.LimitReached("the kill switch is on")
    with tempfile.TemporaryDirectory(prefix="lc-judge-") as tmp:
        cmd = [shutil.which("claude") or "claude", "-p", "--model", JUDGE_MODEL, "--tools", "", "--setting-sources", "",
               "--disable-slash-commands", "--no-session-persistence", "--permission-mode", "dontAsk", "--output-format", "json"]
        try:
            p = subprocess.run(cmd, input=prompt, cwd=tmp, env=headless.clean_env(), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return "", {}
    try:
        r = json.loads(p.stdout)
    except ValueError:
        r = {}
    if isinstance(r, list):
        r = next((e for e in reversed(r) if e.get("type") == "result"), {})
    said = str(r.get("result") or p.stderr or p.stdout).strip()
    if (p.returncode != 0 or r.get("is_error", True)) and headless.LIMIT.search(said):
        raise headless.LimitReached(said[:200])
    u = r.get("usage") or {}
    return (said if p.returncode == 0 and not r.get("is_error", True) else ""), {
        "tokens_in": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0), "tokens_cached": u.get("cache_read_input_tokens", 0),
        "tokens_out": u.get("output_tokens", 0), "cost_usd": round(r.get("total_cost_usd") or 0.0, 4)}


def load_scores() -> dict[str, dict]:
    """The last good line per item."""
    out = {}
    if SCORES.exists():
        for line in SCORES.read_text(encoding="utf-8").splitlines():
            if line.strip():
                s = json.loads(line)
                if s.get("ok"):
                    out[s["item_id"]] = s
    return out


def write_items(items: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ITEMS.write_text(json.dumps(items, indent=1), encoding="utf-8", newline="\n")


def judge(call=call_model, items: list[dict] | None = None) -> bool:
    """Score every item not yet scored. False when the plan's limit stopped it; run again to go on."""
    items = items if items is not None else all_items()
    write_items(items)
    done = load_scores()
    todo = [i for i in items if i["item_id"] not in done]
    print(f"{len(items)} items, {len(todo)} to score with {JUDGE_MODEL}", flush=True)
    for it in todo:
        t0 = time.monotonic()
        try:
            text, use = call(prompt_for(it))
        except headless.LimitReached as e:
            print(f"STOPPED: {e}; run the same command again to go on", flush=True)
            return False
        got, why = read_reply(text) if text else (None, "no reply")
        row = {"item_id": it["item_id"], "ok": got is not None, "model": JUDGE_MODEL, "seconds": round(time.monotonic() - t0, 1), **use}
        if got:
            row.update(got, pass_=passes(got["wording"], got["evidence"]))
            row["pass"] = row.pop("pass_")
        else:
            row["reason"] = why
        OUT.mkdir(parents=True, exist_ok=True)
        with SCORES.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row) + "\n")
        print(f"  {it['item_id']} {'wording %(wording)s evidence %(evidence)s' % row if got else 'NO SCORE: ' + why}", flush=True)
    return True


# ------------------------------------------------------------------ the product owner's sheet
def sheet_items(items: list[dict]) -> list[dict]:
    pick = [i for i in items if i["source"].get("run") == SONNET_RUN or i["source"].get("name") == SHEET_CONTROL]
    random.Random(SALT + "sheet").shuffle(pick)
    return pick


def write_sheet(path: Path | None = None, force: bool = False) -> int:
    path = path or SHEET
    if path.exists() and not force and any(r.get("wording") or r.get("evidence") for r in read_sheet(path)):
        raise SystemExit(f"{path} already holds scores; use --force to overwrite")
    rows = sheet_items(all_items())
    write_items(all_items())
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(SHEET_COLUMNS)
        for i in rows:
            w.writerow([i["item_id"], i["draft"], "\n\n".join(c["term"] for c in i["cited"]),
                        "\n\n".join(c["lines"] for c in i["cited"]), "", ""])
    return len(rows)


def read_sheet(path: Path | None = None) -> list[dict]:
    path = path or SHEET
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def compare(sheet: list[dict], scores: dict[str, dict]) -> dict:
    pairs, skipped = [], 0
    for r in sheet:
        try:
            h = (int(r["wording"]), int(r["evidence"]))
        except (TypeError, ValueError):
            skipped += 1
            continue
        j = scores.get(r["item_id"])
        if j and all(1 <= x <= 4 for x in h):
            pairs.append((r["item_id"], r["draft"], h, (j["wording"], j["evidence"])))
        else:
            skipped += 1
    n = len(pairs)
    ax = lambda k, tol: sum(abs(p[2][k] - p[3][k]) <= tol for p in pairs)  # noqa: E731
    both = sum(passes(*p[2]) == passes(*p[3]) for p in pairs)
    return {"n": n, "skipped": skipped, "wording_exact": ax(0, 0), "wording_within1": ax(0, 1), "evidence_exact": ax(1, 0),
            "evidence_within1": ax(1, 1), "pass_agree": both,
            "disagree": [{"item_id": p[0], "draft": p[1], "human": p[2], "judge": p[3]} for p in pairs
                         if passes(*p[2]) != passes(*p[3]) or max(abs(p[2][0] - p[3][0]), abs(p[2][1] - p[3][1])) > 1]}


# ------------------------------------------------------------------ report
def summary(items: list[dict], scores: dict[str, dict]) -> dict:
    real = [i for i in items if i["source"]["kind"] == "real"]
    ctl = [i for i in items if i["source"]["kind"] == "control"]
    scored = [i for i in real if i["item_id"] in scores]
    return {"real": len(real), "scored": len(scored), "passed": sum(scores[i["item_id"]]["pass"] for i in scored),
            "controls": [(i["source"]["name"], scores.get(i["item_id"])) for i in ctl],
            "valid": bool(ctl) and all((s := scores.get(i["item_id"])) and not s["pass"] for i in ctl),
            "low": sorted(((scores[i["item_id"]], i) for i in scored if not scores[i["item_id"]]["pass"]), key=lambda x: x[0]["wording"] + x[0]["evidence"])}


def report_part() -> list[str]:
    if not (ITEMS.exists() and SCORES.exists()):
        return []
    items, scores = json.loads(ITEMS.read_text(encoding="utf-8")), load_scores()
    s = summary(items, scores)
    if not s["scored"] and not any(c[1] for c in s["controls"]):
        return []
    L = ["", "## Quality judge (D75)", "", f"Opus, {s['scored']} of {s['real']} drafts scored (Sonnet and Opus runs, blind). Pass: wording and evidence both ≥ {PASS_AT}.",
         "", f"- Drafts that pass: {s['passed']}/{s['scored']}.",
         f"- Planted controls (all 3 must fail): {'ok, judge trusted' if s['valid'] else '**JUDGE NOT TRUSTED: a control passed or is not scored; ignore the scores above**'}"]
    L += [f"  - {n}: " + (f"wording {c['wording']}, evidence {c['evidence']}, {'PASSED' if c['pass'] else 'failed'}" if c else "not scored") for n, c in s["controls"]]
    if SHEET.exists():
        c = compare(read_sheet(), scores)
        L += [f"- Product owner vs judge ({c['n']} drafts scored by both, {c['skipped']} not): wording exact {c['wording_exact']}, within 1 {c['wording_within1']}; "
              f"evidence exact {c['evidence_exact']}, within 1 {c['evidence_within1']}; same pass/fail {c['pass_agree']}."] if c["n"] else ["- Product owner's sheet: not scored yet."]
    L += [f"- Below 3: {sc['wording']}/{sc['evidence']} {it['item_id']}: {it['draft']} ({sc['reason']})" for sc, it in s["low"][:10]]
    return L


# ------------------------------------------------------------------ commands
def main(stage: str, force: bool = False) -> int:
    if stage == "judge-sheet":
        print(f"wrote {SHEET} with {write_sheet(force=force)} items; score wording and evidence 1-4 before looking at any judge score")
        return 0
    if stage == "judge-compare":
        if not (SHEET.exists() and SCORES.exists()):
            print("needs evals/human_scores.csv and judge scores")
            return 1
        c = compare(read_sheet(), load_scores())
        print(json.dumps(c, indent=1))
        return 0
    return 0 if judge() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "judge"))
