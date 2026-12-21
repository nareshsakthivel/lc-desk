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
GET = 'async function get(u){const r=await fetch(u);const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j}'
STATIC_GET = ('async function get(u){const D=window.__EXPORT__;if(u==="/api/desk")return D.desk;'
              'const m=/^\\/api\\/case\\/(CASE-\\d{4})$/.exec(u);if(m&&D.cases[m[1]])return D.cases[m[1]];throw new Error("not in this export")}')
PATHS = re.compile(r"(?i)[A-Z]:[\\/]+Users|[A-Z]:\\\\|/home/|/Users/")
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")


def build() -> dict:
    cases, rows = {}, []
    for case, folder in SOURCES:
        desk = V.Desk(REPO / folder)
        b = desk.bundle(case)
        cases[case] = b
        row = next(r for r in desk.listing()["cases"] if r["case_id"] == case)
        rows.append(row)
    desk = {"desk": "static export", "layout": "replay", "model": None, "golden_checklist": False, "cases": sorted(rows, key=lambda r: r["case_id"])}
    return {"desk": desk, "cases": cases}


def scan(name: str, text: str) -> list[str]:
    terms, allow = S.tipping_off()
    found = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for t in S.matched_terms(line, terms, allow):
            found.append(f"{name}:{lineno}: tipping-off term {t!r}")
        for rx, what in ((PATHS, "absolute path"), (MAIL, "email address")):
            if rx.search(line):
                found.append(f"{name}:{lineno}: {what}")
    return found


def main() -> int:
    data = build()
    html = (REPO / "viewer" / "index.html").read_text(encoding="utf-8")
    if GET not in html:
        print("FAILED: viewer/index.html no longer has the expected fetch helper")
        return 1
    blob = json.dumps(data, ensure_ascii=True).replace("</", "<\\/")
    html = html.replace(GET, STATIC_GET)
    html = html.replace("<script>", f"<script>window.__EXPORT__={blob};", 1)
    out = HERE / "index.html"
    out.write_text(html, encoding="utf-8")
    problems = []
    files = [out]                         # the exported files; this script is not one
    for f in files:
        text = f.read_text(encoding="utf-8")
        if f == out:                      # the data as indented JSON (readable line numbers), then the page itself
            problems += scan("data", json.dumps(data, indent=1, ensure_ascii=False))
        problems += scan(f.name, text)
    ext = [m for m in re.findall(r"(?:src|href)=[\"']?(https?:)?//", html)]
    if ext or re.search(r"fetch\(\s*[\"'`]https?:", html):
        problems.append("index.html: network reference")
    print(f"scanned {len(files)} files: tipping-off terms, absolute paths, e-mail addresses, network references")
    if problems:
        out.unlink()
        print("SCAN FAILED, index.html removed:")
        print("\n".join(problems))
        return 1
    print("SCAN CLEAN: 0 findings")
    print("cases:", ", ".join(sorted(data["cases"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
