"""The AML store: the only module that knows where risk records, traces, alerts and releases live (D24, D33).

Layout under the store root:
    <case_id>.json              risk record (risk_output.schema.json)
    traces/<case_id>.jsonl      risk trace, one JSON object per line (D24)
    alerts/<case_id>.json       Risk Reviewer failed 3 times (D33); sets a hold
    blocked/<case_id>.jsonl     a blocked term was stopped on the trade side (D56); never sets a hold
    releases/<case_id>.json     released by an AML analyst (D15; the aml-release step is P6)
    archive/<case_id>/<n>/      files of an earlier run of the same case, moved here when the case is started again

Every write is checked to stay inside the root. `scratch=True` uses a fresh temporary folder, removed at exit (for --check and tests).
"""
from __future__ import annotations

import atexit
import json
import re
import shutil
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPO / "aml_store"
CASE_ID = re.compile(r"^CASE-[0-9]{4,}$")


class StoreError(ValueError):
    pass


class Store:
    def __init__(self, root: Path | str | None = None, scratch: bool = False, base: Path | str | None = None):
        """base: a test desk's folder; its store is the same sub-folder the real desk uses."""
        if base is not None:
            root = Path(base) / DEFAULT_ROOT.name
        if scratch:
            root = tempfile.mkdtemp(prefix="lc-risk-scratch-")
            atexit.register(shutil.rmtree, root, ignore_errors=True)
        self.root = Path(root or DEFAULT_ROOT).resolve()

    # ------------------------------------------------------------ paths
    def _path(self, *parts: str) -> Path:
        p = self.root.joinpath(*parts).resolve()
        if self.root != p and self.root not in p.parents:
            raise StoreError(f"path escapes the store: {'/'.join(parts)}")
        return p

    @staticmethod
    def _case(case_id: str) -> str:
        if not isinstance(case_id, str) or not CASE_ID.match(case_id):
            raise StoreError(f"bad case_id {case_id!r}")
        return case_id

    def _write_json(self, path: Path, payload) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)

    def archive_case(self, case_id: str) -> None:
        """Move anything an earlier run left behind, so it can never be read as this run's result. Nothing is deleted."""
        case_id = self._case(case_id)
        old = [p for p in (self._path(f"{case_id}.json"), self._path("traces", f"{case_id}.jsonl"),
                           self._path("alerts", f"{case_id}.json"), self._path("blocked", f"{case_id}.jsonl"),
                           self._path("releases", f"{case_id}.json")) if p.exists()]
        if not old:
            return
        folder = self._path("archive", case_id)
        n = 1 + (sum(1 for _ in folder.iterdir()) if folder.exists() else 0)
        for p in old:
            dest = folder / str(n) / p.relative_to(self.root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            p.replace(dest)

    # ------------------------------------------------------------ records
    def write_record(self, record: dict) -> str:
        ref = f"{self._case(record['case_id'])}.json"
        self._write_json(self._path(ref), record)
        return ref

    def read_record(self, case_id: str) -> dict | None:
        p = self._path(f"{self._case(case_id)}.json")
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    # ------------------------------------------------------------ traces
    def append_trace(self, entry: dict) -> None:
        p = self._path("traces", f"{self._case(entry['case_id'])}.jsonl")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read_trace(self, case_id: str) -> list[dict]:
        p = self._path("traces", f"{self._case(case_id)}.jsonl")
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    # ------------------------------------------------------------ alerts and releases
    def write_alert(self, alert: dict) -> None:
        self._write_json(self._path("alerts", f"{self._case(alert['case_id'])}.json"), alert)

    def has_alert(self, case_id: str) -> bool:
        return self._path("alerts", f"{self._case(case_id)}.json").exists()

    def read_alert(self, case_id: str) -> dict | None:
        p = self._path("alerts", f"{self._case(case_id)}.json")
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def append_block(self, entry: dict) -> None:
        """D56. A separate folder: has_alert() must not see these, or a blocked word would look like a hold."""
        p = self._path("blocked", f"{self._case(entry['case_id'])}.jsonl")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read_blocks(self, case_id: str) -> list[dict]:
        p = self._path("blocked", f"{self._case(case_id)}.jsonl")
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def write_release(self, case_id: str, released_by: str, as_of: str) -> None:
        self._write_json(self._path("releases", f"{self._case(case_id)}.json"),
                         {"schema_version": "1.0", "case_id": case_id, "released_by": released_by, "as_of": as_of})

    def is_released(self, case_id: str) -> bool:
        return self._path("releases", f"{self._case(case_id)}.json").exists()
