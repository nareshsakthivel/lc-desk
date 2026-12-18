"""P5: the four subagent files (D43, D46) and the settings that go with them."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO, REPO / "schemas"):
    sys.path.insert(0, str(_p))
import validate as V  # noqa: E402
from coordinator import agents, desk  # noqa: E402
from coordinator.state import DeskError, Workspace  # noqa: E402

SERVERS = {"interpreter": "lc-interpreter", "examiner": "lc-examiner", "verifier": "lc-verifier", "risk": "lc-risk"}
SETTINGS = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]


def test_exactly_these_four_agents():
    assert {p.stem for p in agents.AGENT_DIR.glob("*.md")} == set(agents.ROLE.values())


@pytest.mark.parametrize("role", SERVERS)
def test_agent_has_only_its_own_server_and_the_configured_model(role):
    name = agents.ROLE[role]
    f = agents.frontmatter(name)
    assert set(f) == {"name", "description", "model", "tools", "omitClaudeMd", "maxTurns", "server"}
    assert f["name"] == name and f["model"] == agents.model_id() and f["omitClaudeMd"] == "true" and int(f["maxTurns"]) <= 60
    assert f["tools"] == f"mcp__{SERVERS[role]}__*"          # one wildcard, so no Read, Bash, Write, Agent, ...
    assert f["server"] == {"name": SERVERS[role], "command": "python",
                           "args": ["mcp-server/lc_mcp_server.py", "--role", role]}


def test_a_variable_in_the_launch_command_is_refused(monkeypatch):
    """Claude Code passes ${VAR} in inline args through literally, so the server would never start."""
    text = agents.agent_text(agents.RISK_AGENT).replace('"mcp-server/', '"${CLAUDE_PROJECT_DIR:-.}/mcp-server/')
    monkeypatch.setattr(agents, "agent_text", lambda agent: text)
    with pytest.raises(DeskError, match="not expanded"):
        agents.launch_command(agents.RISK_AGENT)


def test_no_server_is_configured_for_the_main_conversation():
    assert not (REPO / ".mcp.json").exists()


def test_trade_prompts_do_not_mention_the_other_track():
    terms, _ = V.tipping_off()
    for name in agents.AGENTS.values():
        assert not V.matched_terms(agents.agent_text(name), terms), name
    for role in SERVERS:                                     # descriptions are shown in the main conversation
        assert not V.matched_terms(agents.frontmatter(agents.ROLE[role])["description"], terms), role


def test_every_rule_and_category_named_in_a_prompt_exists():
    text = {a: agents.agent_text(a) for a in agents.AGENTS.values()}
    refs = {r for t in text.values() for r in re.findall(r"(?:UCP600|ISBP821)-[0-9A-Za-z-]+", t)}
    assert refs and refs <= set(V.rules())
    rows = re.findall(r"(?m)^\| [^|]+ \| ([A-Z_, ]+) \|", text["terms-interpreter"])
    named = {c for row in rows for c in row.split(", ")}
    allowed = V.schemas()["checklist"]["$defs"]["term"]["properties"]["category"]["enum"]
    assert {"QUANTITY", "PRESENTATION_PERIOD", "PLACE_OF_EXPIRY"} <= named <= set(allowed)


def test_model_change_is_one_line_plus_sync(tmp_path, monkeypatch):
    copy = tmp_path / "agents"
    copy.mkdir()
    for p in agents.AGENT_DIR.glob("*.md"):
        (copy / p.name).write_bytes(p.read_bytes())
    monkeypatch.setattr(agents, "AGENT_DIR", copy)
    before = {a: agents.prompt_version(a) for a in agents.ROLE.values()}
    monkeypatch.setattr(agents, "model_id", lambda: "claude-opus-5-5")
    assert set(agents.model_drift()) == set(agents.ROLE.values()) == set(agents.sync())
    assert agents.model_drift() == [] and agents.sync() == []
    assert {a: agents.prompt_version(a) for a in agents.ROLE.values()} == before
    (copy / "document-examiner.md").write_text(agents.agent_text("document-examiner") + "More.\n", encoding="utf-8")
    assert agents.prompt_version("document-examiner") != before["document-examiner"]


def test_next_refuses_when_agent_files_are_on_another_model(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    desk.start(ws, "CASE-0001")
    ws.is_real = True                                        # only the drift check looks at this here
    monkeypatch.setattr(agents, "model_id", lambda: "claude-opus-5-5")
    with pytest.raises(DeskError, match="sync-agents"):
        desk.next_step(ws, "CASE-0001")


def test_settings_hold_what_was_approved():
    assert SETTINGS["defaultMode"] == "default"
    assert SETTINGS["allow"] == [f"mcp__{s}__*" for s in SERVERS.values()]
    assert SETTINGS["deny"] == [
        "Read(/aml_store/**)", "Edit(/aml_store/**)", "Read(/sample_data/*/answer_key.json)",
        "Edit(/sample_data/*/answer_key.json)", "Read(/evals/golden/*/answer_key.json)",
        "Edit(/evals/golden/*/answer_key.json)", "Bash(*coordinator*signoff*)", "PowerShell(*coordinator*signoff*)",
        "Bash(*coordinator*send-back*)", "PowerShell(*coordinator*send-back*)",   # P6, approved with D58
        "Bash(*aml*release*)", "PowerShell(*aml*release*)",
        "Read(~/.claude/projects/**/subagents/**)"]


def test_every_server_starts_from_its_agent_file():
    r = subprocess.run([sys.executable, str(REPO / "mcp-server" / "lc_mcp_server.py"), "--check-agents"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "AGENT CHECK PASSED" in r.stdout, r.stdout + r.stderr
