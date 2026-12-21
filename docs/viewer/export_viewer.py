"""Static export of the read-only case viewer: python docs/viewer/export_viewer.py

Imports viewer/lc_viewer.py (not edited), loads six cases through its Desk class (trade side only, same whitelist the live
viewer uses), bakes them into one index.html as JSON, and scans every written file. Writes only under docs/viewer. Reads no
aml_store. Fails (exit 1, file removed) on a tipping-off term, an absolute local path or an e-mail address. Mock data.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "viewer"))
sys.path.insert(0, str(REPO))
import lc_viewer as V  # noqa: E402
from schemas import validate as S  # noqa: E402

# (case, desk folder relative to repo)
SOURCES = [
    ("CASE-0001", "demo_data/replays"), ("CASE-0009", "demo_data/replays"), ("CASE-0014", "demo_data/replays"),
    ("CASE-9001", "demo_data/replays"), ("CASE-0008", "evals/runs/sonnet-1/case-08/trade"),
    ("CASE-0102", "evals/runs/demo-b/case-102/trade"),
]
# mock input folders for the replay cases (credit.json and presentation.json only; nothing else in them is read)
INPUTS = {1: "sample_data/case-01", 9: "sample_data/case-09", 14: "sample_data/case-14", 9001: "demo_data/case-9001"}


class ReplayDesk(V.Desk):
    """The viewer's Desk, told where a replay's mock inputs are; every read still goes through the viewer's fixed-name gate."""

    def _inputs(self, n):
        return (REPO / INPUTS[n]).resolve() if self.layout == "replay" and n in INPUTS else super()._inputs(n)


GET = 'async function get(u){const r=await fetch(u);const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j}'
STATIC_GET = ('async function get(u){const D=window.__EXPORT__;if(u==="/api/desk")return D.desk;'
              'const m=/^\\/api\\/case\\/(CASE-\\d{4})$/.exec(u);if(m&&D.cases[m[1]])return D.cases[m[1]];throw new Error("not in this export")}')
PATHS = re.compile(r"(?i)[A-Z]:[\\/]+Users|[A-Z]:\\\\|/home/|/Users/")
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")


def build() -> dict:
    cases, rows = {}, []
    for case, folder in SOURCES:
        desk = ReplayDesk(REPO / folder)
        b = desk.bundle(case)
        cases[case] = b
        row = next(r for r in desk.listing()["cases"] if r["case_id"] == case)
        rows.append(row)
    desk = {"desk": "static export", "layout": "replay", "model": None, "golden_checklist": False, "cases": sorted(rows, key=lambda r: r["case_id"])}
    return {"desk": desk, "cases": cases}


def _strings(node, path=()):
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, path + (i,))


def exempt(path: tuple) -> str | None:
    """D64: raw LC credit fields and raw document text lines are exempt from the tipping-off terms only."""
    # ("cases", case, "input", "credit", "fields", tag)  or  ("cases", case, "input", "documents", i, "pages", j, "lines", k)
    if path[2:5] == ("input", "credit", "fields"):
        return f"LC field {path[5]}" if len(path) > 5 else None
    if path[2:4] == ("input", "documents") and len(path) >= 9 and path[5] == "pages" and path[7] == "lines":
        return f"document text, doc index {path[4]} page index {path[6]} line {path[8] + 1}"
    return None


def scan_text(name: str, text: str) -> list[str]:
    """Paths, e-mail addresses and network references, on any text."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for rx, what in ((PATHS, "absolute path"), (MAIL, "email address")):
            if rx.search(line):
                out.append(f"{name}:{n}: {what}")
    return out


def scan_data(data: dict):
    terms, allow = S.tipping_off()
    problems, exempted = [], []
    for path, text in _strings(data):
        where = "/".join(str(x) for x in path)
        hits = S.matched_terms(text, terms, allow)
        if hits:
            why = exempt(path)
            (exempted if why else problems).append(f"{path[1] if len(path) > 1 else '-'}: {why or where}: {hits}")
        for rx, what in ((PATHS, "absolute path"), (MAIL, "email address")):
            if rx.search(text):
                problems.append(f"data {where}: {what}")
    return problems, exempted


def main() -> int:
    data = build()
    html = (REPO / "viewer" / "index.html").read_text(encoding="utf-8")
    if GET not in html:
        print("FAILED: viewer/index.html no longer has the expected fetch helper")
        return 1
    blob = json.dumps(data, ensure_ascii=True).replace("</", "<\\/")
    html = html.replace(GET, STATIC_GET)
    shell = html                                   # the page itself, before the data is added
    html = html.replace("<script>", f"<script>window.__EXPORT__={blob};", 1)
    out = HERE / "index.html"
    out.write_text(html, encoding="utf-8")
    problems, exempted = scan_data(data)
    terms, allow = S.tipping_off()
    for n, line in enumerate(shell.splitlines(), 1):          # the page: every term, no exemption
        for t in S.matched_terms(line, terms, allow):
            problems.append(f"page:{n}: tipping-off term {t!r}")
    problems += scan_text("page", shell)
    if re.search(r"(?:src|href)=[\"']?(?:https?:)?//", html) or re.search(r"fetch\(\s*[\"'`]https?:", html) or "fetch(" in html:
        problems.append("index.html: network reference")
    print("scan of index.html: data (every string, with the D64 exemption for raw LC fields and raw document text lines) and the page itself")
    print("checks: tipping-off terms, absolute paths, e-mail addresses, network references")
    print(f"EXEMPTED (D64): {len(exempted)}")
    for e in exempted:
        print("  exempt", e)
    if problems:
        out.unlink()
        print(f"SCAN FAILED, index.html removed: {len(problems)} finding(s)")
        print("\n".join(problems))
        return 1
    print("SCAN CLEAN: 0 findings outside the exemption")
    print("cases:", ", ".join(sorted(data["cases"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
