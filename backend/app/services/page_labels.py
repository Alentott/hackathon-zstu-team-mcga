"""Infer printed page labels from extracted PDF page text.

Pure, deterministic and fully local: the input is the list of raw page texts
in original PDF page order; the output is an equal-length list of printed
labels (strings) or ``None``. Stored page text is never rewritten — each page
is only viewed line by line, on a working copy, to inspect header/footer
candidates.

Rules (task card T08):

* Candidates come only from the first/last non-blank lines of a page:
  standalone numbers (optionally decorated, e.g. ``- 84 -``) and running
  heads/footers that end (or start) with a number token next to title text.
* Section numbers, decimals, formulas, dates, table rows, code, TOC leaders,
  captions ("练习 5", "图 3") and body-only numbers are rejected structurally.
* Repeated edge-line patterns are grouped into families; a page that shows two
  different numbers in one pattern is conflicted, and a family needs at least
  three single-valued pages before any of its numbers are trusted.
* Within a qualifying family, anchors are grouped by ``label - pdf_index``.
  A group of at least three anchors is an accepted stable run: its anchor pages
  keep their read labels and blank interior pages are inferred. Interior pages
  whose own reading disagrees (jump, duplicate, restart, conflicting anchor)
  stay ``None`` — the physical page order is never stamped blindly and one
  offset is never applied to the whole document. Roman numerals are not
  supported and remain ``None``.
* A standalone bare number outside every accepted run is kept only when its
  offset agrees with a run adjacent to it (front-matter/first-page style).
"""

from __future__ import annotations

import re

# Non-blank lines inspected at each edge of a page.
_EDGE_LINES = 2
# Pages a running pattern must recur on (single-valued) before being trusted.
_MIN_FAMILY = 3
# Consistent-offset anchors required before a run may infer gap pages.
_MIN_RUN = 3
# Physical-page distance within which a bare number may join an adjacent run.
_ADJACENCY = 3

# Characters that mark the head part as code/inline math rather than title text.
_CODE_CHARS = set("{}<>|;=+*/\\^&$@`")
# Head endings that indicate a TOC leader, section ref, date or table value.
_LEADER_TAIL = ".,:：…"
# Caption-like words right before the number ("练习 5", "图 12") are not labels.
_PREWORD = re.compile(r"(练习|习题|例题|例|图|表|章|节|题|第|页|段|式|行|列)\s*$")
# A number followed by these is a count, not a label ("3 页", "12 个").
_POSTWORD = re.compile(r"^[ \t]*(页|章|节|条|款|项|行|列|个|字|元|人|次|年|月|日)")
_DATEISH = re.compile(r"\b[0-9]{4}[ \t]*[-/年]|\b[0-9]{1,2}[ \t]*[月日]")
_DIGITS = re.compile(r"[0-9]+")

_DECOR = r"−–—~*_·•()\[\]（）【】-"
_DECORATED = re.compile(rf"^[ \t]*[{_DECOR}]+[ \t]*([0-9]{{1,4}})[ \t]*[{_DECOR}]+[ \t]*$")
_BARE = re.compile(r"^[ \t]*([0-9]{1,4})[ \t]*$")
_TRAIL = re.compile(r"^(?P<rest>.+?)[ \t]+(?P<num>[0-9]{1,4})[ \t]*$")
_LEAD = re.compile(r"^[ \t]*([0-9]{1,4})[ \t]+(?P<rest>.+?)[ \t]*$")
_LEADER_TAIL_RE = re.compile(r"(?:\.{2,}|…+|[" + _DECOR + r"]{2,})[ \t]*$")


def _value(token: str) -> int | None:
    n = int(token)
    return n if 1 <= n <= 9999 else None


def _year_like(token: str) -> bool:
    return len(token) == 4 and 1900 <= int(token) <= 2099


def _head_ok(head: str) -> bool:
    """Reject head parts that are not running-head title text."""
    tail = head.rstrip()
    if not tail or tail[-1] in _LEADER_TAIL or tail[-1].isdigit():
        return False  # fused ref / TOC leader / table row like "12 34 56"
    if _LEADER_TAIL_RE.search(head) or _DATEISH.search(head):
        return False
    if _PREWORD.search(tail):
        return False  # caption: "… 练习", "… 图", "… 第"
    return not (_CODE_CHARS & set(head))


def _candidate(line: str):
    """Return (token, standalone) when the line is a page-number candidate."""
    match = _DECORATED.match(line) or _BARE.match(line)
    if match:
        token = match.group(1)
        return (token, True) if _value(token) else None
    trailing = _TRAIL.match(line)
    if trailing and _head_ok(trailing.group("rest")):
        token = trailing.group("num")
        if _value(token) is not None and not _year_like(token):
            return (token, False)
    leading = _LEAD.match(line)
    if leading and not _year_like(leading.group(1)) and _value(leading.group(1)) is not None:
        rest = leading.group("rest")
        if not _POSTWORD.match(rest) and _head_ok(rest):
            return (leading.group(1), False)
    return None


def _edge_lines(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) <= 2 * _EDGE_LINES:
        return lines
    return lines[:_EDGE_LINES] + lines[-_EDGE_LINES:]


def _family_key(line: str) -> str:
    return _DIGITS.sub("#", re.sub(r"\s+", " ", line).casefold())


def _merge(accepted: dict[int, str], conflicted: set[int], page: int, value: str) -> None:
    old = accepted.get(page)
    if old is not None and old != value:
        del accepted[page]
        conflicted.add(page)
    else:
        accepted[page] = value


def infer_page_labels(page_texts: list[str]) -> list[str | None]:
    """Predict one printed label (or None) per page, in original PDF order."""
    total = len(page_texts)
    if total == 0:
        return []

    # families: pattern key -> {page_index: set(tokens)}; readings keeps every
    # numeric value observed on a page for gap-conflict checks.
    families: dict[str, dict[int, set[str]]] = {}
    readings: dict[int, set[int]] = {}
    standalone: dict[int, list[str]] = {}
    for page, text in enumerate(page_texts):
        for line in _edge_lines(text):
            hit = _candidate(line)
            if hit is None:
                continue
            token, bare = hit
            key = _family_key(line)
            families.setdefault(key, {}).setdefault(page, set()).add(token)
            n = _value(token)
            if n is not None:
                readings.setdefault(page, set()).add(n)
            if bare:
                standalone.setdefault(page, []).append(token)

    accepted: dict[int, str] = {}
    conflicted: set[int] = set()
    blank = {p for p, text in enumerate(page_texts) if not text.strip()}

    for members in families.values():
        clean = {p: next(iter(tokens)) for p, tokens in members.items() if len(tokens) == 1}
        conflicted.update(p for p, tokens in members.items() if len(tokens) > 1)
        if len(clean) < _MIN_FAMILY:
            continue
        # Anchors sharing one stable offset form a run; a run of at least
        # _MIN_RUN anchors keeps its read pages. Interior pages that were read
        # with a different number (jump, duplicate, restart) are conflicted.
        # Interior pages with body text but no trusted reading are inferred
        # from the run (a section split across pages). Cover pages before the
        # first anchor, blank pages and scanned pages keep no label — 宁可留空,
        # and the physical order is never stamped over the book.
        offset_groups: dict[int, list[tuple[int, int]]] = {}
        for p, token in clean.items():
            n = _value(token)
            if n is not None:
                offset_groups.setdefault(n - p, []).append((p, n))
        for offset, anchors in offset_groups.items():
            if len(anchors) < _MIN_RUN:
                continue
            for p, n in anchors:
                _merge(accepted, conflicted, p, str(n))
            lo = min(p for p, _ in anchors)
            hi = max(p for p, _ in anchors)
            for gap in range(lo + 1, hi):
                if gap in readings:
                    if offset + gap not in readings[gap]:
                        conflicted.add(gap)
                    continue
                if gap not in blank and gap + offset >= 1:
                    _merge(accepted, conflicted, gap, str(gap + offset))

    # Standalone bare numbers (e.g. the first label above the title page):
    # accepted only when an adjacent accepted run agrees on the offset.
    for page, tokens in standalone.items():
        if page in accepted or page in conflicted or len(set(tokens)) != 1:
            continue
        n = _value(tokens[0])
        if n is None or _year_like(tokens[0]):
            continue
        if any(int(v) - q == n - page and abs(q - page) <= _ADJACENCY
               for q, v in accepted.items()):
            _merge(accepted, conflicted, page, tokens[0])

    return [accepted.get(page) if page not in conflicted else None
            for page in range(total)]
