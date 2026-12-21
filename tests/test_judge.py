"""P7 quality judge (D75): blinding, pass rule, planted controls, the product owner's sheet. No model is called."""
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "evals"), str(REPO), str(REPO / "schemas")]
import headless  # noqa: E402
import judge as J  # noqa: E402
import validate as V  # noqa: E402


def make_state(root: Path, run: str, n: int, drafts: int):
    st = root / run / f"case-{n:02d}" / "trade" / "state"
    st.mkdir(parents=True)
    (st / f"CASE-{n:04d}.json").write_text(json.dumps({
        "checklist": {"terms": [{"term_id": "T-05", "swift_tag": "44E", "category": "PORT_OF_LOADING", "text": "CHENNAI"}]},
        "documents": [{"doc_id": "D3", "type": "BILL_OF_LADING", "ocr_pages": [{"page": 1, "lines": ["A", "B", "PORT OF LOADING: NHAVA SHEVA", "C"]}]}],
        "checks": [{"check_id": "C-5", "term_id": "T-05", "doc_id": "D3", "evidence": {"page": 1, "line_start": 2, "line_end": 3}}],
        "draft_discrepancies": [{"text": f"DRAFT {i}", "check_ids": ["C-5"]} for i in range(drafts)]}), encoding="utf-8")
    (st / f"CASE-{n:04d}.output.json").write_text("{}", encoding="utf-8")  # never a source


@pytest.fixture
def desk(tmp_path, monkeypatch):
    make_state(tmp_path, "sonnet-1", 1, 2)
    make_state(tmp_path, "opus-1", 8, 1)
    out = tmp_path / "judge"
    monkeypatch.setattr(J, "OUT", out)
    monkeypatch.setattr(J, "ITEMS", out / "items.json")
    monkeypatch.setattr(J, "SCORES", out / "judge.jsonl")
    monkeypatch.setattr(J, "SHEET", tmp_path / "human_scores.csv")
    monkeypatch.setattr(J.R, "RUNS", tmp_path)
    return tmp_path


def reply(w, e, reason="ok"):
    return json.dumps({"wording": w, "evidence": e, "reason": reason}), {"tokens_out": 5}


def test_collect_cites_the_lines_and_skips_output_files(desk):
    items = J.collect(desk)
    assert len(items) == 3
    c = items[0]["cited"][0]
    assert "2: B" in c["lines"] and "3: PORT OF LOADING: NHAVA SHEVA" in c["lines"] and "  1: A" not in c["lines"] and "  4: C" not in c["lines"]
    assert c["term"] == "44E PORT_OF_LOADING: CHENNAI"


def test_judge_sees_only_draft_term_and_lines(desk):
    for it in J.all_items():
        p = J.prompt_for(it)
        body = p.split("<item", 1)[1]
        for word in ("sonnet", "opus", "CASE-", "case-", "answer", "expected", "C-5", "T-05", "D3"):
            assert word not in body, word
        assert it["item_id"] in body


def test_every_item_id_is_unique_and_hides_its_source(desk):
    ids = [i["item_id"] for i in J.all_items()]
    assert len(ids) == len(set(ids)) == 6 and all(re.fullmatch(r"J-[0-9a-f]{8}", i) for i in ids)


@pytest.mark.parametrize("w,e,ok", [(3, 3, True), (4, 4, True), (4, 2, False), (2, 4, False), (1, 1, False)])
def test_pass_needs_both_axes_at_3(w, e, ok):
    assert J.passes(w, e) is ok


@pytest.mark.parametrize("text", ["", "no json", '{"wording": 5, "evidence": 3}', '{"wording": 3.5, "evidence": 3}',
                                  '{"wording": true, "evidence": 3}', '{"wording": 3}'])
def test_bad_replies_are_not_scores(text):
    assert J.read_reply(text)[0] is None


def test_reply_with_text_around_the_json_is_read():
    got, _ = J.read_reply('Here: {"wording": 4, "evidence": 3, "reason": "fine"} done')
    assert got == {"wording": 4, "evidence": 3, "reason": "fine"}


def test_a_blocked_term_in_the_reason_is_withheld():
    term = V.tipping_off()[0][0]
    got, _ = J.read_reply(json.dumps({"wording": 3, "evidence": 3, "reason": f"this shows {term}"}))
    assert term not in got["reason"] and got["reason"].startswith("[withheld")


def run_judge(desk, fn):
    assert J.judge(call=fn)
    return J.summary(json.loads(J.ITEMS.read_text()), J.load_scores())


def test_controls_that_fail_make_the_judge_trusted(desk):
    def fn(prompt):
        return reply(1, 1) if any(c["draft"] in prompt for c in json.load(open(J.CONTROLS))["controls"]) else reply(4, 4)
    s = run_judge(desk, fn)
    assert s["valid"] and s["passed"] == s["scored"] == 3


def test_one_control_that_passes_makes_the_judge_not_trusted(desk):
    s = run_judge(desk, lambda p: reply(4, 4))
    assert not s["valid"]
    assert "NOT TRUSTED" in "\n".join(J.report_part())


def test_judge_not_run_means_not_trusted_and_no_report():
    assert J.summary(J.controls(), {})["valid"] is False


def test_finished_items_are_not_scored_twice(desk):
    calls = []
    J.judge(call=lambda p: (calls.append(1), reply(3, 3))[1])
    n = len(calls)
    J.judge(call=lambda p: (calls.append(1), reply(3, 3))[1])
    assert n == 6 and len(calls) == n


def test_a_failed_reply_is_retried_next_time(desk):
    J.judge(call=lambda p: ("garbage", {}))
    assert J.load_scores() == {}
    J.judge(call=lambda p: reply(3, 3))
    assert len(J.load_scores()) == 6


def test_limit_stops_and_keeps_what_was_scored(desk):
    n = []

    def fn(p):
        n.append(1)
        if len(n) == 3:
            raise headless.LimitReached("limit")
        return reply(3, 3)
    assert J.judge(call=fn) is False and len(J.load_scores()) == 2


def test_sheet_holds_sonnet_drafts_plus_one_control_and_no_scores_or_source(desk):
    assert J.write_sheet() == 3  # 2 Sonnet drafts + 1 control in this fixture
    rows = J.read_sheet()
    assert [list(r) for r in rows][0] == J.SHEET_COLUMNS and all(not r["wording"] and not r["evidence"] for r in rows)
    text = J.SHEET.read_text(encoding="utf-8-sig")
    assert "DRAFT 0" in text and "DRAFT 1" in text and "CASE-" not in text and "opus" not in text.lower()
    assert any(c["draft"] in text for c in json.load(open(J.CONTROLS))["controls"] if c["name"] == J.SHEET_CONTROL)


def test_sheet_is_not_overwritten_once_scored(desk):
    J.write_sheet()
    rows = J.read_sheet()
    J.SHEET.write_text("item_id,draft,term,lines,wording,evidence\n" + f"{rows[0]['item_id']},d,t,l,3,3\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        J.write_sheet()
    assert J.write_sheet(force=True) == 3


def test_compare_counts_agreement_and_lists_disagreements(desk):
    sheet = [{"item_id": "a", "draft": "x", "wording": "3", "evidence": "3"}, {"item_id": "b", "draft": "y", "wording": "4", "evidence": "1"},
             {"item_id": "c", "draft": "z", "wording": "", "evidence": ""}]
    scores = {"a": {"wording": 3, "evidence": 4}, "b": {"wording": 4, "evidence": 4}, "c": {"wording": 1, "evidence": 1}}
    c = J.compare(sheet, scores)
    assert (c["n"], c["skipped"], c["wording_exact"], c["evidence_exact"], c["evidence_within1"], c["pass_agree"]) == (2, 1, 2, 0, 1, 1)
    assert [d["item_id"] for d in c["disagree"]] == ["b"]


def test_report_part_is_empty_before_a_run(desk):
    assert J.report_part() == []


def test_judge_never_reads_the_answer_key_or_the_golden_checklist():
    src = (REPO / "evals" / "judge.py").read_text(encoding="utf-8") + (REPO / "evals" / "judge_prompt.md").read_text(encoding="utf-8")
    assert "answer_key" not in src.replace("Never the answer key", "") and "expected_checklist" not in src and "GOLDEN" not in src


def test_three_controls_with_unique_names():
    names = [c["name"] for c in json.load(open(J.CONTROLS))["controls"]]
    assert len(names) == len(set(names)) == 3 and J.SHEET_CONTROL in names
