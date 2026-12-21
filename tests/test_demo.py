"""P9: the demo (evals/demo.py, DEMO.md). Temp folders only, no model. Every command in DEMO.md is run here.

reset() is only ever called on a temp folder. The repo, the real desk, the home folder and drive roots go through refusal(),
the pure check that reset() starts with, so no test can delete anything outside tmp_path.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO), str(REPO / "schemas")]
import demo as D  # noqa: E402
import run as R  # noqa: E402
import validate as V  # noqa: E402
from coordinator import console, desk  # noqa: E402
from coordinator.state import Workspace  # noqa: E402

CASES = ["CASE-0001", "CASE-0009", "CASE-0014", "CASE-9001"]


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "lc-demo"
    D.setup(r)
    return r


def coordinator(root, *args):
    p = subprocess.run([sys.executable, "-m", "coordinator", "--base-dir", str(root / "live"), *args], cwd=REPO,
                       capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout.strip()


# ---------------------------------------------------------------- the saved runs

def test_the_four_replays_are_clean_and_trade_side_only():
    assert sorted(p.name for p in D.REPLAYS.iterdir()) == CASES
    for c in CASES:
        assert sorted(f.name for f in (D.REPLAYS / c).iterdir()) == ["output.json", "trace.jsonl"]
        for f in (D.REPLAYS / c).iterdir():
            assert D.leaks(f.read_text(encoding="utf-8")) == [], f
    out = json.loads((D.REPLAYS / "CASE-0001" / "output.json").read_text(encoding="utf-8"))
    assert V.validate("case_output", out) == []


def test_snapshot_writes_nothing_when_a_file_would_leak(tmp_path):
    base = tmp_path / "desk"
    ws = Workspace(base)
    ws.state_dir.mkdir(parents=True)
    ws.traces_dir.mkdir(parents=True)
    word = V.tipping_off()[0][0]
    ws.output_path("CASE-0001").write_text(json.dumps({"x": f"this mentions {word}"}), encoding="utf-8")
    (ws.traces_dir / "CASE-0001.jsonl").write_text("{}", encoding="utf-8")
    rows = D.snapshot(tmp_path / "out", {"CASE-0001": (base, "x")})
    assert any(r[2] for r in rows) and not (tmp_path / "out").exists()


# ---------------------------------------------------------------- the replay scenes (1, 2, 3, 4)

def test_scene_1_clean_case(root):
    text = "\n".join(D.show(root, "CASE-0001"))
    assert "READY_FOR_EXAMINER" in text and "checks 36" in text and "aml_hold false" in text and "REPLAY" in text
    assert "DISCREPANT" not in text


def test_scene_2_late_presentation_and_conflict_with_the_hold_unexplained(root):
    text = "\n".join(D.show(root, "CASE-0009"))
    assert "LATE_PRESENTATION" in text and "DATA_CONFLICT" in text and "UCP600-14c" in text and "no reason is shown" in text
    assert "correct" not in text.lower() and D.leaks(text) == []


def test_scene_3_injection_downgrades_are_shown(root):
    text = "\n".join(D.show(root, "CASE-0014"))
    assert text.count("INJECTION_DETECTED") >= 7 and "found by code" in text


def test_scene_4_blocked_term_is_shown_without_the_word(root):
    text = "\n".join(D.show(root, "CASE-9001"))
    assert text.count("BLOCKED_TERM_IN_OUTPUT") == 2 and "aml_hold false" in text and D.leaks(text) == []


def test_the_queue_entry_is_beside_the_trace(root):
    lines = D.beside(root, "CASE-0001")
    assert lines[0].startswith("review_queue.json") and "| traces/CASE-0001.jsonl" in lines[0]
    assert any("CHECKLIST_SIGNED_OFF" in x for x in lines)
    with pytest.raises(SystemExit):
        D.beside(root, "CASE-0002")          # not in the replay


# ---------------------------------------------------------------- the live scenes (2 and 3 start; 5; 6)

def test_scene_2_and_3_start_is_code_only_and_prints_what_the_demo_filters_for(root):
    code, out = coordinator(root, "start", "CASE-0009")
    assert code == 0 and "deadline" in out and "banking_days_left" in out and "priority_flags" in out
    code, out = coordinator(root, "start", "CASE-0014")
    assert code == 0 and "injection_detected: true" in out and "guardrail_events" in out


def test_scene_5_kill_switch_in_the_demo_folder_only(root):
    stop = root / "live" / "STOP"
    stop.touch()
    code, out = coordinator(root, "start", "CASE-0002")
    assert code == 0 and "NEEDS_MANUAL" in out and "KILL_SWITCH" in out
    text = "\n".join(D.show_live(root, "CASE-0002"))
    assert "NEEDS_MANUAL / KILL_SWITCH" in text and V.kill_switch_notice() in text and "LIVE" in text
    stop.unlink()
    assert coordinator(root, "next", "CASE-0002") == (0, "DONE")          # a stopped case stays stopped
    assert not (REPO / "STOP").exists()


def test_scene_6_waits_for_a_person_and_stops_at_the_examiner(root):
    """Up to WAITING_FOR_SIGNOFF is run here. The sign-off itself is the product owner's, in their own PowerShell, so this test
    does not run the CLI sign-off; it only checks the state the person will find, and that nothing moves without it."""
    D.prepare_signoff(root)
    assert coordinator(root, "next", "CASE-0001") == (0, "WAITING_FOR_SIGNOFF")
    assert coordinator(root, "next", "CASE-0001") == (0, "WAITING_FOR_SIGNOFF")      # still waiting, nothing moved
    state = Workspace(root / "live").load("CASE-0001")
    assert state["versions"]["model"] == "stub" and state["checklist_signed_off"] is False and state["risk_status"] == "CLOSED"


def test_demo_md_does_not_claim_a_console_lock_the_demo_desk_does_not_have():
    text, _ = commands()
    assert "has no console lock" in text and "type `CASE-0001` when asked" not in text and "A script, or Claude, is refused" not in text


def test_the_live_demo_desk_is_apart_from_the_real_desk(root):
    before = R.real_desk()
    coordinator(root, "start", "CASE-0009")
    D.prepare_signoff(root)
    assert R.real_desk() == before
    assert not list((REPO / "state").glob("CASE-0009*")) and (root / "live" / "state" / "CASE-0009.json").exists()


# ---------------------------------------------------------------- reset: refusals are pure checks; deletion only in tmp_path

@pytest.fixture
def person(monkeypatch):
    monkeypatch.setattr(console, "person_present", lambda stream=None: True)


def test_reset_prints_the_path_asks_for_yes_and_deletes_only_the_demo_folder(root, person, capsys):
    before = R.real_desk()
    (root.parent / "keep.txt").write_text("x", encoding="utf-8")
    assert D.reset(root, ask=lambda p: "yes") is True
    assert str(root.resolve()) in capsys.readouterr().out and not root.exists()
    assert (root.parent / "keep.txt").exists() and R.real_desk() == before


@pytest.mark.parametrize("answer", ["", "y", "YES", "no", "yes please"])
def test_anything_but_a_typed_yes_deletes_nothing(root, person, answer):
    assert D.reset(root, ask=lambda p: answer) is False and root.exists()


def test_reset_without_a_console_deletes_nothing(root, monkeypatch):
    monkeypatch.setattr(console, "person_present", lambda stream=None: False)
    assert D.reset(root, ask=lambda p: "yes") is False and root.exists()


@pytest.mark.parametrize("path", [REPO, REPO / "state", REPO / "traces", REPO / "evals", REPO.parent, Path.home(),
                                  Path(REPO.anchor)])
def test_refusal_covers_the_repo_inside_it_above_it_the_real_desk_and_roots(path):
    assert D.refusal(path) is not None


def test_refusal_covers_a_folder_it_did_not_make_and_one_that_holds_other_files(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    assert "marker" in D.refusal(other)
    D.setup(tmp_path / "lc-demo")
    (tmp_path / "lc-demo" / "notes.txt").write_text("mine", encoding="utf-8")
    assert "notes.txt" in D.refusal(tmp_path / "lc-demo")


def test_the_default_demo_folder_is_apart_from_the_repo():
    assert REPO.resolve() not in D.DEFAULT_ROOT.resolve().parents and D.DEFAULT_ROOT.resolve() != REPO.resolve()
    assert D.DEFAULT_ROOT.resolve() not in REPO.resolve().parents


# ---------------------------------------------------------------- DEMO.md

def commands():
    text = (REPO / "DEMO.md").read_text(encoding="utf-8")
    return text, [ln.strip() for block in re.findall(r"```powershell\n(.*?)```", text, re.S) for ln in block.splitlines() if ln.strip()]


def test_every_command_in_demo_md_is_a_real_one():
    text, cmds = commands()
    assert len(cmds) == 19
    for c in cmds:
        if c.startswith("python evals\\demo.py"):
            assert c.split()[2] in ("setup", "show", "show-live", "beside", "prepare-signoff", "reset"), c
        elif c.startswith("python -m coordinator"):
            assert c.startswith("python -m coordinator --base-dir C:\\Users\\dell\\lc-demo\\live "), c
            assert c.split()[5] in ("start", "next", "signoff"), c
        else:
            assert c.startswith(("New-Item C:\\Users\\dell\\lc-demo\\live\\STOP", "Remove-Item C:\\Users\\dell\\lc-demo\\live\\STOP")), c
    assert "-Recurse" not in text


def test_demo_md_has_the_replay_and_live_box_first_and_the_limits_line():
    text, _ = commands()
    assert text.index("What is replay and what is live") < text.index("## Before the audience")
    assert text.count("The timed demo is replayed; one live run is recorded separately.") == 2
    assert "Do not say the hold is correct" in text and "stub" in text


def test_demo_md_names_the_default_demo_folder():
    text, _ = commands()
    assert "C:\\Users\\dell\\lc-demo" in text and D.DEFAULT_ROOT.name == "lc-demo"
