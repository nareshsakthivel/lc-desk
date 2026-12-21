"""`evals/run.py smoke --run NAME` and `status --run NAME`: the name check and the refusals. No agent, no model."""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO), str(REPO / "schemas")]
import run as R  # noqa: E402
from coordinator.state import DeskError  # noqa: E402


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RUNS", tmp_path)
    return tmp_path


@pytest.mark.parametrize("name", ["demo-video", "Demo1", "a", "2026-12-21-take-2"])
def test_good_names_pass(runs, name):
    assert R.check_run_name(name) == name


@pytest.mark.parametrize("name", ["", "a b", "a_b", "a.b", "../x", "a/b", "a\\b", "x;y", "naïve", "-"[:0]])
def test_bad_characters_are_refused(runs, name):
    with pytest.raises(DeskError, match="letters, digits and hyphens"):
        R.check_run_name(name)


@pytest.mark.parametrize("name", ["sonnet-1", "opus-1", "sonnet-2", "sonnet-3"])
def test_the_base_run_folders_are_refused_even_when_absent(runs, name):
    with pytest.raises(DeskError, match="evidence folder"):
        R.check_run_name(name)


def test_an_existing_run_folder_is_refused_in_any_letter_case(runs):
    (runs / "take-1").mkdir()
    for name in ("take-1", "TAKE-1"):
        with pytest.raises(DeskError, match="already exists"):
            R.check_run_name(name)


def test_the_constants_match_the_names_the_task_lists():
    assert {R.BASE, *R.REPEATS, R.OPUS_RUN} == {"sonnet-1", "sonnet-2", "sonnet-3", "opus-1"}


def test_smoke_with_a_refused_name_starts_nothing(runs, monkeypatch, capsys):
    monkeypatch.setattr(R, "play", lambda jobs: pytest.fail("no agent job may start"))
    for name in ("sonnet-1", "bad name"):
        assert R.main(["smoke", "--run", name]) == 2
    assert "REFUSED" in capsys.readouterr().out and list(runs.iterdir()) == []


def test_smoke_with_a_new_name_uses_that_folder_and_not_the_base_run(runs, monkeypatch):
    seen = []
    monkeypatch.setattr(R, "play", lambda jobs: seen.extend(jobs) or True)
    assert R.main(["smoke", "--run", "take-1"]) == 0
    assert (runs / "take-1").is_dir() and not (runs / "sonnet-1").exists()
    assert sorted(j[0].__name__ for j in seen) == ["interpreter_job", "trade_job"] and {j[1] for j in seen} == {"take-1"}


def test_smoke_without_the_flag_is_unchanged(runs, monkeypatch):
    seen = []
    monkeypatch.setattr(R, "play", lambda jobs: seen.extend(jobs) or True)
    assert R.main(["smoke"]) == 0
    assert (runs / "sonnet-1").is_dir() and {j[1] for j in seen} == {"sonnet-1"} and {j[2] for j in seen} == {1}
    assert (R.trade_job, "sonnet-1", 1, R.SONNET, True) in seen


def test_the_flag_is_refused_on_other_stages(runs):
    with pytest.raises(SystemExit):
        R.main(["base", "--run", "x"])
    with pytest.raises(SystemExit):
        R.main(["status"])


def test_status_prints_the_three_facts_and_writes_nothing(runs, capsys):
    ws = R.Workspace(R.folder("take-1", 1, "trade"))
    ws.output_path("CASE-0001").parent.mkdir(parents=True)
    ws.output_path("CASE-0001").write_text(json.dumps({
        "case_status": "READY_FOR_EXAMINER", "versions": {"model": "claude-sonnet-5-5"},
        "checks": [{"effective_status": "COMPLIANT"}, {"effective_status": "COMPLIANT"}, {"effective_status": "EXAMINER_TO_CHECK"}]}), encoding="utf-8")
    before = sorted(p.relative_to(runs) for p in runs.rglob("*"))
    assert R.main(["status", "--run", "take-1"]) == 0
    out = capsys.readouterr().out
    assert "case_status: READY_FOR_EXAMINER" in out and "status_reason: none" in out and "checks: 3 (COMPLIANT 2, EXAMINER_TO_CHECK 1)" in out
    assert sorted(p.relative_to(runs) for p in runs.rglob("*")) == before


def test_status_on_an_unfinished_or_bad_name(runs, capsys):
    assert R.main(["status", "--run", "nothing-here"]) == 0 and "no finished output yet" in capsys.readouterr().out
    assert R.main(["status", "--run", "../x"]) == 2 and not list(runs.iterdir())
