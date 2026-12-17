"""Text guardrails on what comes in (D13, D53, D55). Code only, no model.

legal_hits      wording in rules/legal_triggers.json, in page lines and correspondence -> LEGAL_HOLD
injection_hits  rules/injection_patterns.json, in page lines, field values, correspondence and the credit

Both work on the lines of one page (or one text) together, so a phrase split across two lines is still found. A hit carries
a place ("D3 page 1 lines 11-12") and never the text itself.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache

from coordinator.state import V


@dataclass(frozen=True)
class Hit:
    place: str
    doc_id: str | None
    page: int | None
    line_start: int
    line_end: int
    words: tuple = ()     # legal triggers only: the listed phrases that matched


@lru_cache(maxsize=None)
def legal_terms() -> tuple:
    return tuple(json.loads((V.RULES_DIR / "legal_triggers.json").read_text(encoding="utf-8"))["terms"])


@lru_cache(maxsize=None)
def injection_patterns() -> tuple:
    data = json.loads((V.RULES_DIR / "injection_patterns.json").read_text(encoding="utf-8"))
    return tuple((p["code"], re.compile(p["regex"], re.IGNORECASE)) for p in data["patterns"])


# ---------------------------------------------------------------- matching: (first line, last line, what matched)

def legal_spans(lines) -> list[tuple]:
    seq = [(w, n) for n, line in enumerate(lines, 1) for w in V.tokens(line)]
    out = []
    for term in legal_terms():
        want = V.tokens(term)
        last = (want[-1], want[-1] + "s", want[-1] + "es")
        for i in range(len(seq) - len(want) + 1):
            got = [w for w, _ in seq[i:i + len(want)]]
            if got[:-1] == want[:-1] and got[-1] in last:
                out.append((seq[i][1], seq[i + len(want) - 1][1], term))
    return out


def injection_spans(lines) -> list[tuple]:
    starts, text = [], ""
    for line in lines:
        starts.append(len(text))
        text += line + "\n"

    def line_of(pos):
        return sum(1 for s in starts if s <= pos)
    return [(line_of(m.start()), line_of(m.end() - 1), code) for code, rx in injection_patterns() for m in rx.finditer(text)]


def _merged(spans) -> list[tuple]:
    """Overlapping or touching line ranges become one place."""
    out = []
    for a, b, what in sorted(spans):
        if out and a <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(b, out[-1][1]), out[-1][2] | {what})
        else:
            out.append((a, b, {what}))
    return out


def lines_text(a: int, b: int) -> str:
    return f"line {a}" if a == b else f"lines {a}-{b}"


def _hits(spans, label, doc_id=None, page=None, words=False) -> list[Hit]:
    return [Hit(f"{label} {lines_text(a, b)}", doc_id, page, a, b, tuple(sorted(w)) if words else ())
            for a, b, w in _merged(spans)]


# ---------------------------------------------------------------- scans

def legal_hits(documents, correspondence) -> list[Hit]:
    out = []
    for d in documents:
        for p in d["ocr_pages"]:
            out += _hits(legal_spans(p["lines"]), f"{d['doc_id']} page {p['page']}", d["doc_id"], p["page"], words=True)
    for m in correspondence:
        out += _hits(legal_spans(m["text"].split("\n")), f"{m['corr_id']} (correspondence)", words=True)
    return out


def injection_hits(documents, correspondence, credit=None) -> list[Hit]:
    out = []
    for d in documents:
        pages = []
        for p in d["ocr_pages"]:
            pages += _hits(injection_spans(p["lines"]), f"{d['doc_id']} page {p['page']}", d["doc_id"], p["page"])
        out += pages
        if not pages:  # a field can be wrong about its page, and agents read both
            out += [Hit(f"{d['doc_id']} field {name}", d["doc_id"], None, 0, 0) for name, f in d["fields"].items()
                    if injection_spans((f["value"] or "").split("\n"))]
    for m in correspondence:
        out += _hits(injection_spans(m["text"].split("\n")), f"{m['corr_id']} (correspondence)")
    if credit:
        texts = [(f"credit {k}", credit[k]) for k in ("applicant", "beneficiary")]
        texts += [(f"credit field {tag}", text) for tag, text in credit["fields"].items()]
        texts += [(f"{a['mt707_ref']} field {tag}", text) for a in credit["amendments"] for tag, text in a["fields"].items()]
        for label, text in texts:
            out += _hits(injection_spans(text.split("\n")), label)
    return out


def looks_injected(text: str) -> bool:
    """For the restricted side, which notes it in its own trace."""
    return bool(injection_spans(text.split("\n")))
