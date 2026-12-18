"""Run one desk agent headless on an eval desk (D69).

The prompt, tools and model line come from the real file in .claude/agents/. Only two things change: the agent's server gets
--base-dir, so it can reach nothing but the eval desk, and the model is the one the desk is stamped with. The run starts in an
empty folder outside the repo, with no built-in tools, no settings files and no CLAUDE.md of this project, like a subagent.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from coordinator import agents  # noqa: E402
from coordinator.state import REPO as DESK_REPO, Workspace  # noqa: E402

TIMEOUT_S = 900
LIMIT = re.compile(r"(session|usage|weekly|5-hour|opus|sonnet) limit|limit reached|credits_required|rate.?limit", re.I)


class LimitReached(Exception):
    """The plan's usage limit. Nothing is wrong with the case: stop, and run the same command again later."""


@dataclass
class Run:
    agent: str
    case_id: str
    ok: bool            # the process ended normally; whether it submitted anything is for the Coordinator to see
    seconds: float
    turns: int
    tokens_in: int      # fresh + cache write
    tokens_cached: int  # cache read
    tokens_out: int
    cost_usd: float     # what the CLI reports at API prices; a plan login is not charged this
    said: str

    def row(self) -> dict:
        return asdict(self)


def prompt_of(agent: str) -> str:
    return re.split(r"^---\n", agents.agent_text(agent), maxsplit=2, flags=re.M)[2].strip()


def clean_env() -> dict:
    """No key, so a run can never be billed to an API account by accident, and nothing of the session that started us."""
    return {k: v for k, v in os.environ.items()
            if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE") and not k.startswith("CLAUDE_CODE_")}


def run(ws: Workspace, agent: str, case_id: str) -> Run:
    if ws.base == DESK_REPO:
        raise ValueError("evals never run on the real desk")
    if ws.kill_switch_on():
        raise LimitReached("the kill switch is on")
    server = agents.frontmatter(agent)["server"]
    args = [str(DESK_REPO / server["args"][0]), *server["args"][1:], "--base-dir", str(ws.base)]
    with tempfile.TemporaryDirectory(prefix="lc-eval-") as tmp:
        cwd, defs, mcp = Path(tmp) / "empty", Path(tmp) / "agents.json", Path(tmp) / "mcp.json"
        cwd.mkdir()
        defs.write_text(json.dumps({agent: {"description": agent, "prompt": prompt_of(agent), "model": ws.model}}), encoding="utf-8")
        mcp.write_text(json.dumps({"mcpServers": {server["name"]: {"type": "stdio", "command": sys.executable, "args": args}}}),
                       encoding="utf-8")
        cmd = [shutil.which("claude") or "claude", "-p", case_id, "--agent", agent, "--agents", str(defs), "--model", ws.model,
               "--mcp-config", str(mcp), "--strict-mcp-config", "--tools", "", "--allowedTools", f"mcp__{server['name']}__*",
               "--permission-mode", "dontAsk", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
               "--output-format", "json"]
        t0 = time.monotonic()
        try:
            p = subprocess.run(cmd, cwd=cwd, env=clean_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return Run(agent, case_id, False, TIMEOUT_S, 0, 0, 0, 0, 0.0, "timed out")
        return parse(agent, case_id, time.monotonic() - t0, p.returncode, p.stdout, p.stderr)


def parse(agent: str, case_id: str, seconds: float, code: int, out: str, err: str) -> Run:
    try:
        r = json.loads(out)
    except ValueError:
        r = {}
    if isinstance(r, list):  # some versions print every event
        r = next((e for e in reversed(r) if e.get("type") == "result"), {})
    said = str(r.get("result") or err or out).strip()
    ok = code == 0 and not r.get("is_error", True)
    if not ok and LIMIT.search(said):
        raise LimitReached(said[:200])
    u = r.get("usage") or {}
    return Run(agent, case_id, ok, round(seconds, 1), r.get("num_turns", 0),
               u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0), u.get("cache_read_input_tokens", 0),
               u.get("output_tokens", 0), round(r.get("total_cost_usd") or 0.0, 4), said[:600])
