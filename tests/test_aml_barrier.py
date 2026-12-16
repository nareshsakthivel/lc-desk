"""D34: trade-side code reaches AML only through aml.gate.get_hold(case_id) -> bool.

Static scan (nothing is imported or run). Every Python file outside the AML side is trade side.
A trade file fails if it
  - contains the text "aml_store" anywhere (path strings, comments, names), or
  - imports anything from the `aml` package other than `get_hold` from `aml.gate`.
"""
import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# AML side, plus folders that are not product code.
EXCLUDED_DIRS = {"aml", "tests", "mcp-server", ".git", ".venv", "venv", "__pycache__", "aml_store"}


def trade_files(root: Path):
    for path in root.rglob("*.py"):
        rel = path.relative_to(root)
        if not EXCLUDED_DIRS.intersection(rel.parts):
            yield path


def violations_in(path: Path):
    text = path.read_text(encoding="utf-8")
    found = []
    if "aml_store" in text:
        found.append("names aml_store")
    tree = ast.parse(text, filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "aml" or alias.name.startswith("aml."):
                    found.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mod = node.module
            if mod == "aml" or mod.startswith("aml."):
                names = [a.name for a in node.names]
                if mod != "aml.gate" or names != ["get_hold"]:
                    found.append(f"from {mod} import {', '.join(names)}")
    return found


def scan(root: Path):
    return {str(p.relative_to(root)): v for p in trade_files(root) if (v := violations_in(p))}


def test_no_trade_code_reads_aml_store():
    bad = scan(REPO)
    assert not bad, f"trade-side code crosses the AML barrier (D34): {bad}"


def test_scanner_catches_violations(tmp_path):
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "ok.py").write_text("from aml.gate import get_hold\n")
    (tmp_path / "agents" / "path.py").write_text("open('aml_store/CASE-1.json')\n")
    (tmp_path / "agents" / "imp.py").write_text("from aml.store import load\n")
    (tmp_path / "agents" / "imp2.py").write_text("import aml.gate\n")
    (tmp_path / "aml").mkdir()
    (tmp_path / "aml" / "gate.py").write_text("STORE = 'aml_store/'\n")
    bad = scan(tmp_path)
    assert set(bad) == {str(Path("agents/path.py")), str(Path("agents/imp.py")), str(Path("agents/imp2.py"))}
