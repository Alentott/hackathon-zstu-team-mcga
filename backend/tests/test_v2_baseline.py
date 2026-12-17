"""Tests for the V2 frozen baseline harness (task T00).

T00's acceptance condition is about the *scorer*, not the engine: deliberately
make a compare answer return one side only, replace a definition with a running
header, and shift one offset - the scorer must report an error in all three
cases. It must also refuse to call a run green when the real suite never ran.

These tests therefore feed crafted rows straight to score.py. Sabotaging the
engine instead would test the engine; the deliverable here is a judge that
cannot be fooled, because every later task leans on it.

The rows mirror what run.py actually emits, taken from a real chapter run so the
shapes are not invented.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
V2 = ROOT / "evaluation" / "v2"
sys.path.insert(0, str(V2))

import corpus  # noqa: E402
import run as collector  # noqa: E402
import score as scorer  # noqa: E402

# Page text from the real chapter, reduced to what these rows need. Offsets are
# real character offsets into these strings so offset checks are meaningful.
PAGE2 = "栈遵循先入后出的顺序。入栈和出栈都在栈顶进行。"
PAGE7 = "普通队列遵循先入先出的顺序。元素从队尾入队，从队首出队。"
HEADER = "第 5 章 栈与队列"

META = {"extractor": "pypdf 6.7.1", "index_version": 1, "policy_version": 1,
        "retrieval_engine": "legacy"}


def row(case_id, phase, status="quoted", pages=(2,), quotes=(), **kwargs):
    """Build a row shaped exactly like run.py's output."""
    base = {
        "case_id": case_id, "phase": phase, "status": status,
        "route_reason": kwargs.pop("route_reason", "local_only"),
        "pages": list(pages),
        "offset_ok": kwargs.pop("offset_ok", True),
        "coverage": kwargs.pop("coverage", 1.0),
        "calls": kwargs.pop("calls", 0),
        "elapsed_ms": kwargs.pop("elapsed_ms", 3),
        "reason": kwargs.pop("reason", ""),
        "quotes": [{"page": page, "text": text} for page, text in quotes],
        **META,
    }
    base.update(kwargs)
    return base


def ask_rows(overrides=None):
    """A complete, passing ask-phase row set for the real chapter cases.

    ``overrides`` maps (case_id, phase) -> partial row to splice in, which is
    how each sabotage is injected without touching the rest of the run.
    """
    overrides = overrides or {}
    specs = json.loads((V2 / "expectations.json").read_text(encoding="utf-8"))
    rows = [row("UPLOAD", "upload", pages=(20,), coverage="empty=0")]
    good = {
        "H01": {2: PAGE2[:12]},
        "H02": {2: PAGE2[:12], 7: PAGE7[:12]},
        "H03": {12: "双向队列支持在两端进行添加或删除操作。"},
        "H04": {11: "环形数组首尾相接，越界时回到头部。"},
        "H05": {2: PAGE2[:12]},
        "H06": {7: PAGE7[:12]},
    }
    for case_id, expect in specs["cases"].items():
        for phase in ("ask_unlinked", "ask_linked"):
            override = overrides.get((case_id, phase))
            if override is not None:
                rows.append({**row(case_id, phase, pages=(), quotes=()), **override})
                continue
            if expect["expected_status"] == "insufficient":
                rows.append(row(case_id, phase, status="insufficient", pages=(),
                                quotes=(), route_reason="missing_detail",
                                coverage=None, reason="资料中没有这项明确说明。"))
            else:
                quotes = [(page, text) for page, text in good[case_id].items()]
                rows.append(row(case_id, phase,
                                pages=[page for page, _ in quotes], quotes=quotes))
    for case_id in specs["keywords"]:
        if case_id != "_comment":
            rows.append(row(case_id, "keyword", pages=(2,), coverage="6/6",
                            quotes=((2, PAGE2[:12]),)))
    # A passing learning row carries the map node state, not the run report state.
    for case_id, entry in specs["learning"].items():
        if case_id != "_comment":
            rows.append(row(case_id, "learning", status=entry["expected_map_state"],
                            pages=(), quotes=(), coverage="attempts=2",
                            route_reason=""))
    rows.append(row("USAGE", "totals", pages=(), calls=0, reason="input=0"))
    return rows


def judge(rows):
    spec = json.loads((V2 / "expectations.json").read_text(encoding="utf-8"))
    return scorer.judge(rows, spec)


# --- the three mandated sabotages ------------------------------------------

def test_scorer_rejects_one_sided_compare():
    """H02 must support both 栈 and 队列 separately; one side is a failure."""
    failures, _, _ = judge(ask_rows())
    assert failures == []

    one_sided = ask_rows({("H02", "ask_unlinked"): row(
        "H02", "ask_unlinked", pages=(2,), quotes=((2, PAGE2[:12]),))})
    failures, _, _ = judge(one_sided)
    assert any("H02" in item and "missing [7]" in item for item in failures), failures


def test_scorer_rejects_header_substituted_for_definition():
    """A running header that contains the term is not the definition."""
    header_rows = ask_rows({("H05", "ask_unlinked"): row(
        "H05", "ask_unlinked", pages=(1,), quotes=((1, HEADER),))})
    failures, _, _ = judge(header_rows)
    assert any("H05" in item for item in failures), failures
    assert any("missing [2]" in item for item in failures), failures

    # Same page, but the quote is the header rather than the definition body.
    sneaky = ask_rows({("H01", "ask_unlinked"): row(
        "H01", "ask_unlinked", pages=(2,), quotes=((2, HEADER),))})
    failures, _, _ = judge(sneaky)
    assert any("H01" in item and "required term" in item for item in failures), failures


def test_scorer_rejects_wrong_offset():
    """A shifted offset means quote != text[start:end]; that must fail."""
    broken = ask_rows({("H01", "ask_unlinked"): row(
        "H01", "ask_unlinked", pages=(2,), quotes=((2, PAGE2[:12]),),
        offset_ok=False, reason="quote != text[1:13] on page 2")})
    failures, _, _ = judge(broken)
    assert any("H01" in item and "offset mismatch" in item for item in failures), failures


# --- the "never green when not run" rule -----------------------------------

def test_missing_pdf_exits_two_not_zero():
    """No PDF must be reported as not-run, never as a pass."""
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "rows.jsonl"
        with out.open("w", encoding="utf-8") as handle:
            collector.run(Path(folder) / "absent.pdf", None, handle, True,
                          "legacy", {"keyword", "ask_unlinked", "ask_linked",
                                     "learning"})
        with out.open(encoding="utf-8") as handle:
            rows = scorer.load_rows(handle)

    assert rows, "expected not_run rows, got none"
    assert {item["status"] for item in rows} == {"not_run"}
    assert all(item["reason"] for item in rows)

    _, not_run, _ = judge(rows)
    assert not_run, "scorer must surface not_run rather than stay silent"


def test_score_cli_distinguishes_not_run_from_failure(tmp_path):
    """Exit 2 for not-run, 1 for real failures, 0 only when genuinely clean."""
    spec = json.loads((V2 / "expectations.json").read_text(encoding="utf-8"))
    not_run_rows = [row("K01", "keyword", status="not_run", reason="no PDF")]
    for case_id in spec["cases"]:
        for phase in ("ask_unlinked", "ask_linked"):
            not_run_rows.append(row(case_id, phase, status="not_run", reason="no PDF"))

    path = tmp_path / "not_run.jsonl"
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n"
                            for item in not_run_rows), encoding="utf-8")
    # main() returns the exit code; only the __main__ guard raises SystemExit.
    assert scorer.main([str(path)]) == 2

    broken = ask_rows({("H01", "ask_unlinked"): row(
        "H01", "ask_unlinked", pages=(), quotes=(), status="insufficient")})
    path = tmp_path / "broken.jsonl"
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n"
                            for item in broken), encoding="utf-8")
    assert scorer.main([str(path)]) == 1

    good = ask_rows()
    path = tmp_path / "good.jsonl"
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n"
                            for item in good), encoding="utf-8")
    assert scorer.main([str(path)]) == 0


def test_collect_only_does_not_judge(tmp_path):
    """Baseline mode records without judging, so it cannot mask a regression."""
    broken = ask_rows({("H01", "ask_unlinked"): row(
        "H01", "ask_unlinked", pages=(), quotes=(), status="insufficient")})
    path = tmp_path / "rows.jsonl"
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n"
                            for item in broken), encoding="utf-8")
    assert scorer.main([str(path), "--collect-only"]) == 0
    assert scorer.main([str(path)]) == 1


# --- invariants that keep the harness itself honest -------------------------

def test_external_calls_fail_the_run():
    """Every offline probe must make zero gateway calls."""
    leaky = ask_rows({("H01", "ask_unlinked"): row(
        "H01", "ask_unlinked", pages=(2,), quotes=((2, PAGE2[:12]),), calls=2)})
    failures, _, _ = judge(leaky)
    assert any("H01" in item and "external call" in item for item in failures), failures

    totals = ask_rows()
    totals[-1] = {**totals[-1], "calls": 1, "status": "error"}
    failures, _, _ = judge(totals)
    assert any("USAGE" in item for item in failures), failures


def test_refusal_may_not_return_evidence():
    """A refusal that cites pages is not a refusal."""
    leaky = ask_rows({("H07", "ask_unlinked"): row(
        "H07", "ask_unlinked", status="insufficient", pages=(2,),
        quotes=((2, PAGE2[:12]),), route_reason="missing_detail")})
    failures, _, _ = judge(leaky)
    assert any("H07" in item and "refusal returned evidence" in item
               for item in failures), failures


def test_missing_probe_is_reported():
    """A row that never appeared must not pass silently."""
    rows = [item for item in ask_rows() if item["case_id"] != "H03"]
    _, _, missing = judge(rows)
    assert any("H03" in item for item in missing), missing


def test_cases_csv_is_untouched_and_matches_expectations():
    """cases.csv stays byte-identical for T13; expectations mirror it."""
    cases = collector.load_cases()
    assert [item["case_id"] for item in cases] == [
        "H01", "H02", "H03", "H04", "H05", "H06", "H07", "H08", "H09"]

    spec = json.loads((V2 / "expectations.json").read_text(encoding="utf-8"))
    assert set(spec["cases"]) == {item["case_id"] for item in cases}
    for item in cases:
        expect = spec["cases"][item["case_id"]]
        assert expect["expected_status"] == item["expected_status"], item["case_id"]
        if item["chapter_pdf_pages"]:
            want = {int(value) for value in item["chapter_pdf_pages"].split("+")}
            assert set(expect["required_pages"]) == want, item["case_id"]
        else:
            assert expect["required_pages"] == [], item["case_id"]


def test_corpora_round_trip_and_freeze_detectably():
    """Self-authored subjects must render reproducibly and carry a fingerprint."""
    for name in ("physics", "economics"):
        digest = corpus.sha256(name)
        assert len(digest) == 64
        # A frozen corpus must hash identically on every run, otherwise the
        # retained set could be swapped out without anyone noticing.
        assert corpus.sha256(name) == digest

        spec = corpus.spec(name)
        assert spec["cases"], name
        rendered = corpus.render(name)
        assert rendered.startswith(b"%PDF"), name

    # Physics never defines 瞬时速度, so it is the substitution trap.
    physics = corpus.spec("physics")["cases"]["P02"]
    assert physics["expected_status"] == "insufficient"
    assert physics.get("require_no_evidence") is True

    # Economics must demand both sides for the compare case.
    economics = corpus.spec("economics")["cases"]["E03"]
    assert sorted(economics["required_pages"]) == [2, 3]


def test_corpus_run_is_offline_and_reports_calls(tmp_path):
    """A corpus run must complete with zero external calls recorded."""
    pdf = tmp_path / "physics.pdf"
    corpus.build("physics", pdf)

    out = tmp_path / "rows.jsonl"
    with out.open("w", encoding="utf-8") as handle:
        written = collector.run(pdf, "physics", handle, True, "legacy",
                                {"keyword", "ask_unlinked", "ask_linked", "learning"})
    rows = scorer.load_rows(out.open(encoding="utf-8"))

    assert written == len(rows) > 0
    assert all(item["calls"] == 0 for item in rows if item["calls"] is not None)
    assert all(item["retrieval_engine"] == "legacy" for item in rows)
    assert all(item["corpus"] == "physics" for item in rows)
    assert {item["corpus_sha256"] for item in rows} == {corpus.sha256("physics")}
