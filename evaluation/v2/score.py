"""V2 strict scorer (task T00).

Reads the JSONL that run.py wrote and judges it. Collect and judge are separate
on purpose: the production ranking logic must never grade itself.

Exit code
---------
0   every expected probe ran and every check passed
1   at least one probe failed, errored, or was missing
2   the real suite never ran (no PDF), so there is nothing to certify

Exit 2 is deliberately distinct from 1. "No PDF" is not a pass and not a normal
failure; it must not be reported as green, and it must not look like a code
regression either.

Checks are driven by expectations.json, not by prose. In particular:

* a compare case must have every required page independently supported, so a
  one-sided answer cannot pass;
* a definition case must quote the page's own terms, so a running header or a
  chapter overview standing in for the definition cannot pass;
* every returned quote must reproduce byte-for-byte from the extracted page text,
  so a shifted or invented offset cannot pass.

--strict is the default. --collect-only reproduces the baseline behaviour of
recording without judging, and always exits 0 unless the file cannot be parsed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent

NOT_RUN = "not_run"


def load_rows(handle) -> list[dict]:
    rows = []
    for line in handle:
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def load_expectations(corpus: str | None = None) -> dict:
    """Load criteria for the real chapter, or for a self-authored subject.

    Both shapes are identical, so judge() never branches on which one it got.
    """
    if corpus is None:
        return json.loads((HERE / "expectations.json").read_text(encoding="utf-8"))

    import importlib.util

    found = importlib.util.spec_from_file_location("v2_corpus", HERE / "corpus.py")
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)

    raw = module.spec(corpus)
    return {
        "cases": {
            case_id: {key: value for key, value in entry.items()
                      if key not in {"question", "intent"}}
            for case_id, entry in raw["cases"].items()
        },
        "keywords": raw["keywords"],
        "learning": raw["learning"],
    }


def _pages_covered(row: dict, required: list[int]) -> set[int]:
    return set(row.get("pages") or []) & set(required)


def _quotes_by_page(row: dict) -> dict[int, str]:
    """Join every quote returned for a page so multi-term checks see the group.

    The contract allows adjacent original spans to be judged together, so a
    page's support is the concatenation of its own quotes - never a merge
    across pages, which is exactly what a fabricated cross-page quote would do.
    """
    joined: dict[int, list[str]] = {}
    for item in row.get("quotes") or []:
        page = item.get("page")
        if page is None:
            continue
        joined.setdefault(page, []).append(item.get("text") or "")
    return {page: "\n".join(parts) for page, parts in joined.items()}


def _term_failures(row: dict, expect: dict) -> list[str]:
    """Reject a header/overview/summary standing in for the real definition."""
    problems = []
    by_page = _quotes_by_page(row)
    for page_key, terms in (expect.get("page_terms") or {}).items():
        page = int(page_key)
        text = by_page.get(page)
        if text is None:
            # Page absence is already reported by the required_pages check.
            continue
        absent = [term for term in terms if term not in text]
        if absent:
            problems.append(
                f"page {page} quote lacks required term(s) {absent}: "
                f"{text[:60]!r}")
    forbidden = expect.get("forbidden_terms") or []
    if forbidden:
        # A refusal or an empty answer has nothing to disqualify.
        for page, text in by_page.items():
            hit = [term for term in forbidden if term in text]
            if hit:
                problems.append(
                    f"page {page} support contains disqualified fragment(s) {hit}")
    return problems


def judge(rows: list[dict], spec: dict) -> tuple[list[str], list[str], list[str]]:
    """Return (failures, not_run, missing) as human-readable strings."""
    failures: list[str] = []
    not_run: list[str] = []

    index: dict[tuple[str, str], dict] = {}
    for row in rows:
        index[(row["case_id"], row["phase"])] = row

    # --- completeness: every expected probe must be present ---------------
    missing: list[str] = []
    expected: list[tuple[str, str]] = []
    for case_id in spec["keywords"]:
        if case_id != "_comment":
            expected.append((case_id, "keyword"))
    for case_id, _ in spec["cases"].items():
        expected.append((case_id, "ask_unlinked"))
        expected.append((case_id, "ask_linked"))
    for case_id in spec["learning"]:
        if case_id != "_comment":
            expected.append((case_id, "learning"))
    expected.append(("UPLOAD", "upload"))
    expected.append(("USAGE", "totals"))

    for key in expected:
        if key not in index:
            missing.append(f"{key[0]}/{key[1]}")

    # --- per-row checks ---------------------------------------------------
    for case_id, expect in spec["cases"].items():
        required = expect.get("required_pages") or []
        for phase in ("ask_unlinked", "ask_linked"):
            row = index.get((case_id, phase))
            if row is None:
                continue
            if row["status"] == NOT_RUN:
                not_run.append(f"{case_id}/{phase}")
                continue
            label = f"{case_id}/{phase}"
            if row["status"] == "error":
                failures.append(f"{label}: errored - {row.get('reason')}")
                continue
            if row["status"] != expect["expected_status"]:
                failures.append(
                    f"{label}: status {row['status']} != {expect['expected_status']}"
                    f" ({row.get('route_reason')})")
                continue
            if row.get("offset_ok") is False:
                failures.append(f"{label}: offset mismatch - {row.get('reason')}")
            if expect.get("require_zero_calls", True) and row.get("calls"):
                failures.append(f"{label}: made {row['calls']} external call(s)")
            if expect.get("require_no_evidence") and row.get("pages"):
                failures.append(
                    f"{label}: refusal returned evidence pages {row['pages']}")
            if required:
                got = _pages_covered(row, required)
                if got != set(required):
                    absent = sorted(set(required) - got)
                    failures.append(
                        f"{label}: required pages {required} but supported "
                        f"{sorted(got)}; missing {absent}")
                else:
                    # Only judge wording once the right pages are present, so a
                    # missing page is not double-reported as a term failure.
                    for problem in _term_failures(row, expect):
                        failures.append(f"{label}: {problem}")
            else:
                for problem in _term_failures(row, expect):
                    failures.append(f"{label}: {problem}")

    for case_id, entry in spec["keywords"].items():
        if case_id == "_comment":
            continue
        row = index.get((case_id, "keyword"))
        if row is None:
            continue
        if row["status"] == NOT_RUN:
            not_run.append(f"{case_id}/keyword")
            continue
        term = entry["term"]
        if row["status"] == "error":
            failures.append(f"{case_id}/keyword: errored - {row.get('reason')}")
            continue
        if row.get("offset_ok") is False:
            failures.append(f"{case_id}/keyword: offset mismatch - {row.get('reason')}")
        if row["status"] != "quoted":
            failures.append(f"{case_id}/keyword: first hit lacks {term}")
        if row.get("calls"):
            failures.append(f"{case_id}/keyword: {row['calls']} external call(s)")

    for case_id, entry in spec["learning"].items():
        if case_id == "_comment":
            continue
        row = index.get((case_id, "learning"))
        if row is None:
            continue
        if row["status"] == NOT_RUN:
            not_run.append(f"{case_id}/learning")
            continue
        if row["status"] == "error":
            failures.append(f"{case_id}/learning: errored - {row.get('reason')}")
            continue
        if row["status"] != entry["expected_map_state"]:
            failures.append(f"{case_id}/learning: {row.get('reason')}")
        if row.get("calls"):
            failures.append(f"{case_id}/learning: {row['calls']} external call(s)")

    upload = index.get(("UPLOAD", "upload"))
    if upload is not None and upload["status"] == NOT_RUN:
        not_run.append("UPLOAD/upload")

    usage = index.get(("USAGE", "totals"))
    if usage is not None and usage["status"] != NOT_RUN and usage.get("calls"):
        failures.append(f"USAGE/totals: {usage['calls']} external call(s) in an "
                        "offline run")

    return failures, not_run, missing


def report(rows, failures, not_run, missing, strict: bool) -> int:
    phases = Counter(row["phase"] for row in rows)
    statuses = Counter(row["status"] for row in rows)
    print(f"rows: {len(rows)}   phases: {dict(phases)}")
    print(f"statuses: {dict(statuses)}")

    if not_run:
        print(f"\nNOT RUN ({len(not_run)}): {not_run}")
        print("The real suite did not execute. This is not a pass.")
        if strict:
            return 2

    if missing:
        print(f"\nMISSING PROBES ({len(missing)}): {missing}")

    if failures:
        print(f"\nFAILURES ({len(failures)}):")
        for item in failures:
            print(f"  - {item}")
    else:
        print("\nNo check failures.")

    if strict:
        return 1 if (failures or missing) else 0
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("jsonl", nargs="?", type=Path, default=None,
                        help="run.py output; default stdin")
    parser.add_argument("--collect-only", action="store_true",
                        help="record without judging (baseline mode); exits 0 "
                             "unless the file is unparseable")
    parser.add_argument("--corpus", choices=["physics", "economics"], default=None,
                        help="judge a self-authored subject instead of the real "
                             "chapter expectations")
    args = parser.parse_args(argv)

    handle = args.jsonl.open(encoding="utf-8") if args.jsonl else sys.stdin
    try:
        rows = load_rows(handle)
    finally:
        if args.jsonl:
            handle.close()

    if not rows:
        print("no rows to score", file=sys.stderr)
        return 2

    spec = load_expectations(args.corpus)
    if args.collect_only:
        print(f"collected {len(rows)} rows; not judged (--collect-only)")
        return 0

    failures, not_run, missing = judge(rows, spec)
    return report(rows, failures, not_run, missing, strict=True)


if __name__ == "__main__":
    sys.exit(main())
