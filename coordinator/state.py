"""Workspace paths, trade state on disk, hashes, field ownership and the kill switch.

State is state/<case_id>.json, one writer per field (x-owner in schemas/state.schema.json), saved by atomic replace after
every change, so a case can resume days later from the file alone.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "schemas") not in sys.path:
    sys.path.insert(0, str(REPO / "schemas"))

import validate as V  # noqa: E402  (the one validator, D37)

CASE_ID = re.compile(r"^CASE-[0-9]{4,}$")
MAX_STEPS = 7       # trade handoffs, accepted or not (D10, D47)
MAX_RISK_RUNS = 3   # D10


DEMO_CASES = 9001    # case numbers from here on are demo inputs in demo_data/, never part of the sample set (D66)


class DeskError(Exception):
    """A request the Coordinator refuses. Nothing was changed."""


class InputInvalid(DeskError):
    """The case exists but its input can't be used. It goes to a person as NEEDS_MANUAL (D61)."""


class Workspace:
    """Where one desk keeps its files. Anything but the repo itself is stamped "stub" (D4, D26), unless it holds a desk.json:
    then it is an eval desk with real agents, and desk.json gives the model, the input folder and where the checklist is from (D69)."""

    def __init__(self, base: Path | str = REPO, sample_data: Path | str | None = None):
        self.base = Path(base).resolve()
        self.is_real = self.base == REPO
        self.state_dir, self.inbox_dir, self.traces_dir = self.base / "state", self.base / "state" / "inbox", self.base / "traces"
        marker = self.base / "desk.json"
        conf = json.loads(marker.read_text(encoding="utf-8")) if not self.is_real and marker.exists() else {}
        self.model, self.golden_checklist = conf.get("model", "stub"), conf.get("golden_checklist", False)
        sample_data = sample_data or conf.get("inputs")
        self.sample_data = Path(sample_data) if sample_data else REPO / "sample_data"
        self.demo_data = Path(sample_data) if sample_data else REPO / "demo_data"
        self.queue_path = self.base / "review_queue.json"

    def kill_switch_on(self) -> bool:
        """D25: a STOP file, or AGENTS_ENABLED=false. The file at the repo root stops eval desks too."""
        return (self.base / "STOP").exists() or (REPO / "STOP").exists() or os.environ.get("AGENTS_ENABLED", "").strip().lower() == "false"

    # -------------------------------------------------------- files
    @staticmethod
    def _case(case_id: str) -> str:
        if not isinstance(case_id, str) or not CASE_ID.match(case_id):
            raise DeskError(f"bad case id {case_id!r}; expected e.g. CASE-0001")
        return case_id

    def state_path(self, case_id: str) -> Path:
        return self.state_dir / f"{self._case(case_id)}.json"

    def output_path(self, case_id: str) -> Path:
        return self.state_dir / f"{self._case(case_id)}.output.json"

    def inbox_path(self, case_id: str, component: str) -> Path:
        return self.inbox_dir / f"{self._case(case_id)}.{component.lower()}.json"

    def events_path(self, case_id: str, component: str) -> Path:
        """What an agent's server noted during its run (D56). Taken into state by `accept`."""
        return self.inbox_dir / f"{self._case(case_id)}.{component.lower()}.events.jsonl"

    def source(self, case_id: str, name: str) -> dict:
        """One input file of the mock world: credit.json or presentation.json. Nothing else is ever an input."""
        if name not in ("credit.json", "presentation.json"):
            raise DeskError(f"{name} is not an input file")
        n = int(self._case(case_id).split("-")[1])
        folder = (self.demo_data if n >= DEMO_CASES else self.sample_data) / f"case-{n:02d}"
        if not folder.is_dir():
            raise DeskError(f"no such case: {case_id}")
        if not (folder / name).exists():
            raise InputInvalid(f"{name} is missing")
        try:
            return json.loads((folder / name).read_text(encoding="utf-8"))
        except ValueError:  # also a file that is not UTF-8
            raise InputInvalid(f"{name} is not readable JSON") from None

    # -------------------------------------------------------- state
    def exists(self, case_id: str) -> bool:
        return self.state_path(case_id).exists()

    def load(self, case_id: str) -> dict:
        p = self.state_path(case_id)
        if not p.exists():
            raise DeskError(f"{case_id} has not been started")
        return json.loads(p.read_text(encoding="utf-8"))

    def save(self, state: dict) -> None:
        bad = [f for f in V.validate("state", state) if f.severity == V.ERROR]
        if bad:
            raise DeskError("state not saved: " + "; ".join(safe_message(f) for f in bad[:3]))
        write_json(self.state_path(state["case_id"]), state)


def write_json(path: Path, payload) -> None:
    """Whole file or nothing: write beside it, then replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def sha256(obj) -> str:
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- ownership (§11b)

@lru_cache(maxsize=None)
def owners() -> dict:
    return {name: sub["x-owner"] for name, sub in V.schemas()["state"]["properties"].items()}


def owned_hash(state: dict, component: str) -> str:
    """D11: hash of the fields this component owns, as they now stand in state."""
    return sha256({f: state.get(f) for f, owner in owners().items() if owner == component})


# ---------------------------------------------------------------- messages that never leak a blocked term

def safe_message(f) -> str:
    """One finding as text, for an agent's reply, the handoff log and the trace.

    Never names a tipping-off term (D23), and never quotes the value that failed: it may be document text (D39)."""
    if f.code == "TIPPING_OFF_TERM":
        return f"blocked term at {f.path}"
    if f.code.startswith("SCHEMA:") and f.code not in ("SCHEMA:required", "SCHEMA:additionalProperties"):
        return f"{f.code} at {f.path}"
    text = f"{f.code} at {f.path}: {f.message}"
    if V.matched_terms(text, *V.tipping_off()):
        return f"{f.code} at {f.path}"
    return text[:300]
