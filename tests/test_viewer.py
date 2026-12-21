"""The read-only viewer (viewer/lc_viewer.py, viewer/index.html): what it shows, and what it can never touch. No agent, no model."""
import ast
import http.client
import json
import os
import shutil
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "viewer"), str(REPO / "evals"), str(REPO), str(REPO / "schemas")]
import lc_viewer as V  # noqa: E402
import run as R  # noqa: E402
from coordinator import desk, stub  # noqa: E402
from coordinator.routing import DONE, WAITING  # noqa: E402
from coordinator.state import Workspace, write_json  # noqa: E402

CANARY = "CANARY-RESTRICTED-7731"
SAID = "CANARY-AGENT-WORDS-5512"
CASE = "CASE-0001"


def finish(ws, cid):
    R.skip_risk(ws, cid)
    while (w := desk.next_step(ws, cid)) != DONE:
        if w == WAITING:
            desk.signoff(ws, cid, "Test Person")
        else:
            stub.submit(ws, cid)
            desk.accept(ws, cid)


def make_desk(root: Path, golden=False) -> Path:
    """A finished eval desk in the real layout: RUN/case-01/trade, inputs elsewhere, canaries where nothing may read."""
    inputs = root / "inputs" / "case-01"
    inputs.mkdir(parents=True)
    for n in ("credit.json", "presentation.json"):
        shutil.copyfile(REPO / "sample_data" / "case-01" / n, inputs / n)
    (inputs / "answer_key.json").write_text(CANARY, encoding="utf-8")
    base = root / "run" / "case-01" / "trade"
    write_json(base / "desk.json", {"model": "stub", "golden_checklist": golden, "inputs": str(root / "inputs")})
    ws = Workspace(base)
    desk.start(ws, CASE)
    finish(ws, CASE)
    for p in base.iterdir():
        if p.is_dir() and p.name not in ("state", "traces"):
            (p / "canary.txt").write_text(CANARY, encoding="utf-8")
    (base / "state" / "inbox").mkdir(exist_ok=True)
    (base / "state" / "inbox" / "canary.json").write_text(CANARY, encoding="utf-8")
    rows = [{"desk": "trade", "model": "stub", "agent": a, "case_id": CASE, "ok": True, "seconds": 12.5, "turns": 7, "tokens_in": 1, "tokens_cached": 2,
             "tokens_out": 3, "cost_usd": 0.1, "said": SAID} for a in ("document-examiner", "discrepancy-verifier", "trade-risk-reviewer")]
    (root / "run" / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return base


@pytest.fixture(scope="module")
def tmp_root(tmp_path_factory):
    return tmp_path_factory.mktemp("viewer")


@pytest.fixture(scope="module")
def base(tmp_root):
    return make_desk(tmp_root)


@pytest.fixture(scope="module")
def server(base):
    srv = V.make_server(base, 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def call(srv, method, path, host=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request(method, path, headers={"Host": host or f"127.0.0.1:{srv.server_address[1]}"})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body, r


# ---------------------------------------------------------------- what it shows

def test_the_desk_lists_its_case_with_plain_fields(base):
    d = V.Desk(base).listing()
    assert d["layout"] == "desk" and [c["case_id"] for c in d["cases"]] == [CASE] and d["cases"][0]["aml_hold"] is False


def test_six_cards_in_order_and_each_shows_what_the_agent_produced(base):
    b = V.Desk(base).bundle(CASE)
    assert [s["key"] for s in b["steps"]] == ["intake", "interpreter", "signoff", "examiner", "verifier", "coordinator"]
    assert all(s["rows"] for s in b["steps"])
    ex = next(s for s in b["steps"] if s["key"] == "examiner")
    assert len(ex["rows"]) >= len(b["output"]["checks"]) and ex["makes"]["check_ids"]
    assert any("D" in r and ":" in r for r in ex["rows"])
    sign = next(s for s in b["steps"] if s["key"] == "signoff")
    assert any("Test Person" in r for r in sign["rows"])


def test_a_stub_checklist_is_labelled_and_a_golden_one_says_the_interpreter_did_not_write_it(base, tmp_path):
    b = V.Desk(base).bundle(CASE)
    assert "Stand-in (stub) checklist" in next(s for s in b["steps"] if s["key"] == "interpreter")["banner"]
    g = V.Desk(make_desk(tmp_path, golden=True)).bundle(CASE)
    assert g["golden"] is True
    assert next(s for s in g["steps"] if s["key"] == "interpreter")["banner"] == \
        "Golden checklist: handed in by the evaluation harness. The Terms Interpreter did not write it."


def test_document_lines_are_numbered_from_one_and_evidence_points_at_the_right_line(base):
    b = V.Desk(base).bundle(CASE)
    docs = {d["doc_id"]: d for d in b["input"]["documents"]}
    pres = json.loads((REPO / "sample_data" / "case-01" / "presentation.json").read_text(encoding="utf-8"))
    assert docs["D1"]["pages"][0]["lines"] == pres["documents"][0]["ocr_pages"][0]["lines"]
    assert "125,000.00" in docs["D1"]["pages"][0]["lines"][4 - 1]
    ex = next(s for s in b["steps"] if s["key"] == "examiner")
    for span in ex["uses"]["lines"]:
        assert 1 <= span["start"] <= span["end"] <= len(docs[span["doc_id"]]["pages"][span["page"] - 1]["lines"])
    assert b["input"]["credit"]["fields"]["32B"] and set(ex["uses"]["credit_tags"])


def test_the_trace_rows_say_the_tool_is_inferred_and_no_clock_time_is_claimed(base):
    b = V.Desk(base).bundle(CASE)
    handoffs = [t for t in b["trace"] if t["event"] == "HANDOFF" and t["component"] in V.TOOL]
    assert handoffs and all(t["tool"].endswith("(inferred, not recorded)") for t in handoffs)
    assert all(t["tool"].startswith("none (code") for t in b["trace"] if t["component"] not in V.TOOL)
    assert all(set(t) == {"step", "event", "component", "accepted", "detail", "fields_written", "elapsed_ms", "tool"} for t in b["trace"])
    html = (REPO / "viewer" / "index.html").read_text(encoding="utf-8")
    assert "Tool (inferred, not recorded)" in html and "no clock time is recorded" in html


def test_run_rows_hold_seconds_and_turns_only_and_never_the_risk_track_or_the_agents_words(base):
    runs = V.Desk(base).bundle(CASE)["runs"]
    assert {r["agent"] for r in runs} == {"document-examiner", "discrepancy-verifier"}
    assert all(set(r) == set(V.RUN_FIELDS) for r in runs) and runs[0]["seconds"] == 12.5


def test_only_the_hold_flag_is_shown_and_no_risk_field_comes_through(base):
    b = V.Desk(base).bundle(CASE)
    text = json.dumps(b)
    assert b["output"]["aml_hold"] is False and isinstance(b["output"]["aml_hold"], bool)
    assert "risk_" not in text and "red_flag" not in text and "refer" not in text.lower().replace("referen", "")


def test_right_column_data_sorts_the_checks_to_see_first_in_the_desks_order(base):
    o = V.Desk(base).bundle(CASE)["output"]
    assert o["checks_to_see_first"] == [c for c in o["checks_to_see_first"] if any(x["check_id"] == c for x in o["checks"])]


# ---------------------------------------------------------------- replays and the real desk

def test_the_replay_folder_is_served_from_output_and_trace_only():
    d = V.Desk(REPO / "demo_data" / "replays")
    assert d.layout == "replay" and [c["case_id"] for c in d.listing()["cases"]] == ["CASE-0001", "CASE-0009", "CASE-0014", "CASE-9001"]
    b = d.bundle("CASE-9001")
    assert [e["type"] for e in b["output"]["guardrail_events"]] == ["BLOCKED_TERM_IN_OUTPUT"] * 2
    assert "not in this folder" in " ".join(next(s for s in b["steps"] if s["key"] == "interpreter")["rows"])
    assert b["golden"] is False and b["input"]["credit"] is None or b["input"]["credit"]["credit_ref"]


def test_the_real_desks_trade_side_can_be_viewed_through_the_allowlist_only():
    if not (REPO / "state").is_dir() or not list((REPO / "state").glob("CASE-????.json")):
        pytest.skip("no real desk state here")
    d = V.Desk(REPO)
    first = d.case_ids()[0]
    b = d.bundle(first)
    assert isinstance(b["output"]["aml_hold"], bool) if b["output"] else True
    assert "risk_" not in json.dumps(b)


def test_a_folder_with_no_cases_is_refused(tmp_path, capsys):
    (tmp_path / "x").mkdir()
    with pytest.raises(V.Refused):
        V.Desk(tmp_path / "x")
    assert V.main([str(tmp_path / "x")]) == 2 and "REFUSED" in capsys.readouterr().out


# ---------------------------------------------------------------- over HTTP

def test_it_binds_to_loopback_and_serves_the_page_and_the_data(server):
    assert server.server_address[0] == "127.0.0.1"
    code, body, r = call(server, "GET", "/")
    assert code == 200 and b"LC Examination Desk" in body and "default-src 'none'" in r.getheader("Content-Security-Policy")
    code, body, _ = call(server, "GET", "/api/desk")
    assert code == 200 and json.loads(body)["cases"][0]["case_id"] == CASE
    code, body, _ = call(server, "GET", f"/api/case/{CASE}")
    assert code == 200 and json.loads(body)["steps"]


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def test_nothing_but_get_is_answered(server, method):
    code, _, r = call(server, method, f"/api/case/{CASE}")
    assert code == 405 and r.getheader("Allow") == "GET"


@pytest.mark.parametrize("path", ["/state/CASE-0001.json", "/../desk.json", "/%2e%2e/%2e%2e/secret", "/api/case/../../x", f"/api/case/{CASE}/x",
                                  "/api/case/CASE-9999", "/api/case/case-0001", "/api/case/CASE-1", "/desk.json", "/api/file?name=desk.json",
                                  "/inputs/case-01/answer_key.json", "/index.html", "/viewer/lc_viewer.py"])
def test_it_serves_nothing_else_and_a_file_name_never_comes_from_the_request(server, path):
    code, body, _ = call(server, "GET", path)
    assert code == 404 and CANARY.encode() not in body


def test_a_request_for_another_host_name_is_refused(server):
    assert call(server, "GET", "/api/desk", host="evil.example")[0] == 403


def test_no_canary_ever_appears_in_any_response(server):
    seen = b""
    for p in ("/", "/api/desk", f"/api/case/{CASE}"):
        seen += call(server, "GET", p)[1]
    assert CANARY.encode() not in seen and SAID.encode() not in seen


# ---------------------------------------------------------------- what it can never read

def test_the_gate_refuses_anything_not_built_from_a_fixed_name(base):
    d = V.Desk(base)
    for p in (base / "state" / "inbox" / "canary.json", base / ".." / "x.json", base / "desk.txt", base.parent / "secret.json", base / "state" / "CASE-0001.json.bak",
              REPO / "rules" / "tipping_off_terms.json", base / "inputs" / "answer_key.json", Path(d._inputs(1)) / "answer_key.json"):
        with pytest.raises(V.Refused):
            d._read(p, CASE)
    for p in base.iterdir():
        if p.is_dir() and p.name not in ("state", "traces"):
            with pytest.raises(V.Refused):
                d._read(p / "canary.txt", CASE)


def test_a_link_that_points_elsewhere_is_not_followed(tmp_path):
    base = make_desk(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"case_id": "CASE-0002", "case_status": CANARY}), encoding="utf-8")
    link = base / "state" / "CASE-0002.json"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("this account cannot make links")
    d = V.Desk(base)
    with pytest.raises(V.Refused):
        d.bundle("CASE-0002")


def test_it_opens_only_allowed_files_and_never_lists_the_inputs_or_the_restricted_folder(base, server, monkeypatch):
    opened, listed = [], []
    real_read, real_bytes, real_scandir, real_listdir = Path.read_text, Path.read_bytes, os.scandir, os.listdir
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (opened.append(Path(self)), real_read(self, *a, **k))[1])
    monkeypatch.setattr(Path, "read_bytes", lambda self, *a, **k: (opened.append(Path(self)), real_bytes(self, *a, **k))[1])
    monkeypatch.setattr(os, "scandir", lambda p=".", *a, **k: (listed.append(Path(p)), real_scandir(p, *a, **k))[1])
    monkeypatch.setattr(os, "listdir", lambda p=".", *a, **k: (listed.append(Path(p)), real_listdir(p, *a, **k))[1])
    d = V.Desk(base)
    d.listing()
    d.bundle(CASE)
    for p in ("/", "/api/desk", f"/api/case/{CASE}", "/api/case/CASE-0002", "/state/CASE-0001.json"):
        call(server, "GET", p)
    names = {p.name for p in opened}
    assert names <= {"desk.json", "CASE-0001.json", "CASE-0001.output.json", "CASE-0001.jsonl", "round1.json", "credit.json", "presentation.json",
                     "runs.jsonl", "index.html", "review_queue.json"}, names
    restricted = [p for p in base.iterdir() if p.is_dir() and p.name not in ("state", "traces")]
    assert restricted and not any(r in q.parents or r == q for q in opened + listed for r in restricted)
    assert not any("answer_key" in p.name or p.name == "canary.txt" or p.name == "canary.json" for p in opened)
    inputs = Path(d._inputs(1)).parent
    assert not any(q == inputs or q == Path(d._inputs(1)) for q in listed)
    assert not any(inputs in q.parents or q == inputs for q in listed)
    assert all(q == base / "state" or q == base / "traces" or base in q.parents or q == base for q in listed if q != Path("."))


def test_the_desk_is_unchanged_after_all_of_it(tmp_path):
    base = make_desk(tmp_path)

    def fingerprint():
        return sorted((str(p.relative_to(tmp_path)), p.stat().st_size, p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file())
    before = fingerprint()
    srv = V.make_server(base, 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        for p in ("/", "/api/desk", f"/api/case/{CASE}"):
            call(srv, "GET", p)
        call(srv, "POST", "/api/desk")
    finally:
        srv.shutdown()
        srv.server_close()
    assert fingerprint() == before


# ---------------------------------------------------------------- the code itself

def test_the_viewer_is_standard_library_only_and_has_no_way_to_write_or_start_anything():
    src = (REPO / "viewer" / "lc_viewer.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        if isinstance(n, ast.ImportFrom):
            mods.add(n.module)
    assert mods <= {"__future__", "argparse", "json", "re", "sys", "http.server", "pathlib", "urllib.parse"}, mods
    called = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not called & {"write_text", "write_bytes", "mkdir", "unlink", "rename", "replace", "touch", "rmdir", "write_json", "system", "Popen", "run"}, called
    assert "open(" not in src.replace("do_OPTIONS", "") or "'w'" not in src
    assert '("127.0.0.1", port)' in src and "0.0.0.0" not in src


def test_the_page_builds_everything_from_text_and_loads_nothing_from_outside():
    html = (REPO / "viewer" / "index.html").read_text(encoding="utf-8")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "XMLHttpRequest", "http://", "https://", "<script src", "<link", "<iframe"):
        assert bad not in html, bad
    assert html.count("fetch(") == 1 and 'fetch(u)' in html


def test_a_script_tag_in_a_document_line_is_data_not_markup(base, tmp_path):
    root = tmp_path
    b2 = make_desk(root)
    p = root / "inputs" / "case-01" / "presentation.json"
    pres = json.loads(p.read_text(encoding="utf-8"))
    pres["documents"][0]["ocr_pages"][0]["lines"][0] = "<script>alert(1)</script>"
    p.write_text(json.dumps(pres), encoding="utf-8")
    state = json.loads((b2 / "state" / f"{CASE}.json").read_text(encoding="utf-8"))
    state["documents"][0]["ocr_pages"][0]["lines"][0] = "<script>alert(1)</script>"
    (b2 / "state" / f"{CASE}.json").write_text(json.dumps(state), encoding="utf-8")
    out = V.Desk(b2).bundle(CASE)
    assert out["input"]["documents"][0]["pages"][0]["lines"][0] == "<script>alert(1)</script>"      # served as text; the page only uses textContent
