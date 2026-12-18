"""The four subagent files: names, the one model ID (D43), version stamps (D26, D46) and the server launch config."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from coordinator.state import REPO, V, DeskError, Workspace

CONFIG = Path(__file__).resolve().parent / "config.json"
AGENT_DIR = REPO / ".claude" / "agents"
AGENTS = {"TERMS_INTERPRETER": "terms-interpreter", "DOCUMENT_EXAMINER": "document-examiner",
          "DISCREPANCY_VERIFIER": "discrepancy-verifier"}
RISK_AGENT = "trade-risk-reviewer"
ROLE = {"interpreter": "terms-interpreter", "examiner": "document-examiner", "verifier": "discrepancy-verifier",
        "risk": RISK_AGENT}
MODEL_LINE = re.compile(r"(?m)^model:.*$")


def model_id() -> str:
    return json.loads(CONFIG.read_text(encoding="utf-8"))["model"]


def agent_text(agent: str) -> str:
    p = AGENT_DIR / f"{agent}.md"
    if not p.exists():
        raise DeskError(f"no agent file for {agent}")
    return p.read_text(encoding="utf-8").replace("\r\n", "\n")


def frontmatter(agent: str) -> dict:
    """The few keys our files use, in the one layout they use. Not a general YAML parser: anything odd is an error."""
    text = agent_text(agent)
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise DeskError(f"{agent}: no frontmatter")
    head, _, servers = m.group(1).partition("\nmcpServers:\n")
    top = dict(line.split(": ", 1) for line in head.split("\n"))
    s = re.fullmatch(r"  - (?P<name>[a-z-]+):\n      type: stdio\n      command: (?P<command>\S+)\n      args: (?P<args>\[.*\])", servers)
    if not s:
        raise DeskError(f"{agent}: expected exactly one inline stdio server")
    return {**top, "server": {"name": s["name"], "command": s["command"], "args": json.loads(s["args"])}}


def launch_command(agent: str) -> list[str]:
    """The server command word for word. Claude Code runs it in the project root and does not expand ${VAR} in an agent
    file's inline args (seen on 2.1.351), so a variable here means the server never starts."""
    s = frontmatter(agent)["server"]
    cmd = [s["command"], *s["args"]]
    if any("$" in part for part in cmd):
        raise DeskError(f"{agent}: variables in the server command are not expanded")
    return cmd


def sync() -> list[str]:
    """Copy the configured model ID into every agent file. Returns the files that changed."""
    changed = []
    for agent in ROLE.values():
        old = agent_text(agent)
        new = MODEL_LINE.sub(f"model: {model_id()}", old, count=1)
        if new != old:
            (AGENT_DIR / f"{agent}.md").write_text(new, encoding="utf-8", newline="\n")
            changed.append(agent)
    return changed


def model_drift() -> list[str]:
    return [a for a in ROLE.values() if frontmatter(a).get("model") != model_id()]


def rules_version() -> str:
    return json.loads((V.RULES_DIR / "rules.json").read_text(encoding="utf-8"))["rules_version"]


def prompt_version(agent: str) -> str:
    """Changes by itself whenever the agent file does. The model line is left out: versions.model records that."""
    return f"{agent}@{hashlib.sha256(MODEL_LINE.sub('', agent_text(agent), count=1).encode('utf-8')).hexdigest()[:12]}"


def versions(ws: Workspace, agent: str | None, checklist: str = "") -> dict:
    """The stamp code puts on an output. A model never writes its own."""
    model = "code" if agent is None else model_id() if ws.is_real else ws.model
    prompt = "" if agent is None else prompt_version(agent)
    if ws.golden_checklist and agent == AGENTS["TERMS_INTERPRETER"]:  # D70: no model wrote this checklist
        model, prompt = "code", "golden-checklist"
    return {"model": model, "prompt": prompt, "checklist": checklist,
            "rules": rules_version(), "schema": "1.0"}
