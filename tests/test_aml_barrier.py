"""D34, D45, D56: trade-side code reaches AML only through three functions of aml.gate, and each returns only a bool.

Static scan (nothing is imported or run). Every Python file outside `aml/` and `tests/` is scanned,
including `mcp-server/`.

Trade-side files (everything except mcp-server/) fail if they
  - contain the text "aml_store" anywhere, or
  - import anything from `aml` other than get_hold, risk_track and report_block from aml.gate.

mcp-server/ files (P4 rule) fail if they
  - contain the text "aml_store" anywhere, or
  - import from `aml` anywhere except inside a function named `register_risk_tools`, or
  - call `register_risk_tools` anywhere except inside an `if` whose test compares against "risk"
    (i.e. the server only loads risk tools when started with --role risk).
"""
import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

EXCLUDED_DIRS = {"aml", "tests", ".git", ".venv", "venv", "__pycache__", "aml_store"}
MCP_DIR = "mcp-server"
RISK_REGISTRATION = "register_risk_tools"
GATE_FUNCTIONS = {"get_hold", "risk_track", "report_block"}


def scanned_files(root: Path):
    for path in root.rglob("*.py"):
        rel = path.relative_to(root)
        if not EXCLUDED_DIRS.intersection(rel.parts):
            yield path


def _aml_imports(node):
    """Return (module, names) if node imports from the aml package, else None."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name == "aml" or alias.name.startswith("aml."):
                return alias.name, None
    elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
        if node.module == "aml" or node.module.startswith("aml."):
            return node.module, [a.name for a in node.names]
    return None


def _parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _ancestors(node, parents):
    while node in parents:
        node = parents[node]
        yield node


def _inside_risk_registration(node, parents):
    return any(isinstance(a, (ast.FunctionDef, ast.AsyncFunctionDef)) and a.name == RISK_REGISTRATION
               for a in _ancestors(node, parents))


def _guarded_by_risk_role(node, parents):
    for a in _ancestors(node, parents):
        if isinstance(a, ast.If) and any(
                isinstance(c, ast.Constant) and c.value == "risk" for c in ast.walk(a.test)):
            return True
    return False


def violations_in(path: Path, is_mcp: bool):
    text = path.read_text(encoding="utf-8")
    found = []
    if "aml_store" in text:
        found.append("names aml_store")
    tree = ast.parse(text, filename=str(path))
    parents = _parents(tree)
    for node in ast.walk(tree):
        imp = _aml_imports(node)
        if imp:
            mod, names = imp
            label = f"import {mod}" if names is None else f"from {mod} import {', '.join(names)}"
            if is_mcp:
                if not _inside_risk_registration(node, parents):
                    found.append(f"{label} outside {RISK_REGISTRATION}")
            elif mod != "aml.gate" or names is None or not set(names) <= GATE_FUNCTIONS:
                found.append(label)
        if (is_mcp and isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == RISK_REGISTRATION and not _guarded_by_risk_role(node, parents)):
            found.append(f"{RISK_REGISTRATION}() called outside a 'risk' role check")
    return found


def scan(root: Path):
    bad = {}
    for p in scanned_files(root):
        rel = p.relative_to(root)
        v = violations_in(p, is_mcp=rel.parts[0] == MCP_DIR)
        if v:
            bad[str(rel)] = v
    return bad


def test_no_trade_code_reads_aml_store():
    bad = scan(REPO)
    assert not bad, f"code crosses the AML barrier (D34): {bad}"


def test_scanner_catches_trade_violations(tmp_path):
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "ok.py").write_text("from aml.gate import get_hold\n")
    (tmp_path / "agents" / "ok2.py").write_text("from aml.gate import report_block, risk_track\n")
    (tmp_path / "agents" / "imp3.py").write_text("from aml.gate import get_hold, Store\n")
    (tmp_path / "agents" / "path.py").write_text("open('aml_store/CASE-1.json')\n")
    (tmp_path / "agents" / "imp.py").write_text("from aml.store import load\n")
    (tmp_path / "agents" / "imp2.py").write_text("import aml.gate\n")
    (tmp_path / "aml").mkdir()
    (tmp_path / "aml" / "gate.py").write_text("STORE = 'aml_store/'\n")
    assert set(scan(tmp_path)) == {str(Path("agents/path.py")), str(Path("agents/imp.py")),
                                   str(Path("agents/imp2.py")), str(Path("agents/imp3.py"))}


OK_SERVER = '''
def register_risk_tools(server):
    from aml.tools import screen_parties
    server.add(screen_parties)

def main(role, server):
    if role == "risk":
        register_risk_tools(server)
'''


def test_scanner_allows_risk_role_registration(tmp_path):
    (tmp_path / MCP_DIR).mkdir()
    (tmp_path / MCP_DIR / "lc_mcp_server.py").write_text(OK_SERVER)
    assert scan(tmp_path) == {}


def test_scanner_catches_mcp_violations(tmp_path):
    d = tmp_path / MCP_DIR
    d.mkdir()
    (d / "top_import.py").write_text("from aml.tools import screen_parties\n")
    (d / "other_func.py").write_text("def register_trade_tools(s):\n    import aml.tools\n")
    (d / "unguarded.py").write_text(
        "def register_risk_tools(s):\n    from aml.tools import x\n\ndef main(s):\n    register_risk_tools(s)\n")
    (d / "wrong_role.py").write_text(
        "def register_risk_tools(s):\n    pass\n\ndef main(role, s):\n"
        "    if role == 'trade':\n        register_risk_tools(s)\n")
    (d / "store.py").write_text("def register_risk_tools(s):\n    p = 'aml_store/x'\n")
    assert set(scan(tmp_path)) == {str(Path(f"{MCP_DIR}/{n}.py")) for n in
                                   ("top_import", "other_func", "unguarded", "wrong_role", "store")}
