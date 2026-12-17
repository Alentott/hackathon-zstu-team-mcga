"""V2 frozen-baseline collector (task T00).

Collect-only by design: this script never decides pass or fail. It drives the
real app through an isolated TestClient and writes one JSONL row per probe.
``score.py`` judges the rows. Keeping the two apart is what stops the same
production logic from grading itself.

Probes
------
keyword      K01-K06   first hit contains the term, every checked quote's
                       offsets reproduce byte-for-byte from the extracted page
ask          H01-H09   run twice: before any concept is linked, and again after
                       two definitions are confirmed, so linking is measurable
learning     L01-L02   wrong -> read original page -> variant -> correct -> retested

Corpus
------
Either the real chapter PDF (--pdf) or a self-authored synthetic subject
(--corpus physics|economics), both through the same probe set. Synthetic
corpora only prove the mechanism migrates; they never justify an accuracy claim.

Offline is structural, not a promise: app_mode="test" forces an empty API key
and generation_enabled=False in Settings.__post_init__, and --block-network
replaces the transport with one that raises. Every row still records the
measured call count so a regression is visible rather than assumed away.

Missing PDF is reported honestly. Real probes come out as status "not_run" and
score.py refuses to call that green.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import tempfile
import uuid
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402
from app.services.retrieval.types import INDEX_VERSION, POLICY_VERSION  # noqa: E402
from app.settings import Settings  # noqa: E402

import pypdf  # noqa: E402

DEFAULT_CHAPTER_PDF = Path.home() / "Downloads" / "Hello算法-第5章-栈与队列-v1.3.0.pdf"

# Page ordinal -> printed label for the real chapter: chapter page 1 is printed 84.
PRINTED_OFFSET = 83


class NetworkBlocked(RuntimeError):
    """Raised instead of performing any outbound request.

    Deliberately not an httpx.HTTPError: platform.py swallows those and would
    turn a real outbound attempt into a quiet "model unavailable". Raising a
    RuntimeError makes an unexpected egress attempt loud.
    """


def _blocking_transport():
    """A tripwire transport. app_mode=test already forbids generation, so this
    should never fire; if it does, that is a bug worth crashing on."""
    import httpx

    def handler(request):
        raise NetworkBlocked(f"blocked outbound request to {request.url}")

    return httpx.MockTransport(handler)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_expectations() -> dict:
    """Read the machine-checkable criteria that mirror cases.csv's prose columns."""
    return json.loads((HERE / "expectations.json").read_text(encoding="utf-8"))


def load_cases() -> list[dict]:
    """Read cases.csv verbatim. T13 consumes the same file, so do not rewrite it."""
    import csv

    with (HERE / "cases.csv").open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_corpus(name: str) -> tuple[dict, list[dict]]:
    """Build a self-authored subject and derive (spec, cases) from it.

    The corpus spec carries the question text inline, so it produces both the
    cases.csv equivalent and the expectations equivalent from one source. That
    keeps run.py and score.py on a single code path for either corpus.
    """
    raw = _corpus_module().spec(name)
    cases = []
    expectations = {}
    for case_id, entry in raw["cases"].items():
        cases.append({
            "case_id": case_id,
            "question": entry["question"],
            "intent": entry["intent"],
            "expected_status": entry["expected_status"],
        })
        expectations[case_id] = {
            key: value for key, value in entry.items()
            if key not in {"question", "intent"}
        }
    spec = {
        "cases": expectations,
        "keywords": raw["keywords"],
        "learning": raw["learning"],
    }
    return spec, cases


def provenance(pdf: Path | None, engine: str) -> dict:
    """Fingerprint everything needed to tell two runs apart."""
    info = {
        "extractor": f"pypdf {pypdf.__version__}",
        "index_version": INDEX_VERSION,
        "policy_version": POLICY_VERSION,
        "retrieval_engine": engine,
        "python": platform.python_version(),
        "pdf": None,
        "pdf_sha256": None,
        "pdf_pages": None,
    }
    if pdf is not None:
        info["pdf"] = str(pdf)
        # Hash only what exists: a missing PDF must produce not_run rows,
        # never a crash that hides the reason.
        if pdf.is_file():
            info["pdf_sha256"] = _sha256(pdf)
        else:
            info["pdf_missing"] = True
    return info


class Probe:
    """Drives one isolated course and emits JSONL rows."""

    def __init__(self, client: TestClient, texts: list[str], meta: dict, out):
        self.client = client
        self.api = "/api/v1"
        self.texts = texts
        self.meta = meta
        self.out = out
        self.rows: list[dict] = []
        session = self._post_raw("/session", {})
        client.headers["X-CSRF-Token"] = session["csrf_token"]
        # /courses lives outside the course scope, so it is a raw post too.
        course = self._post_raw("/courses", {"mode": "custom", "title": "V2 冻结基线"})
        self.cid = course["id"]
        self.base = self.api + "/courses/" + self.cid
        self.revision = course["revision"]

    # --- transport helpers -------------------------------------------------
    def _post_raw(self, path, body):
        """POST outside the course scope (session, courses)."""
        response = self.client.post(self.api + path, json=body,
                                    headers={"Idempotency-Key": uuid.uuid4().hex})
        response.raise_for_status()
        return response.json()

    def _post(self, path, body):
        response = self.client.post(self.base + path, json=body,
                                    headers={"Idempotency-Key": uuid.uuid4().hex})
        response.raise_for_status()
        return response.json()

    def _get(self, path, **params):
        response = self.client.get(self.base + path, params=params)
        response.raise_for_status()
        return response.json()

    # --- row emission ------------------------------------------------------
    def emit(self, case_id, phase, status, *, route_reason="", pages=None,
             offset_ok=None, coverage=None, calls=None, elapsed_ms=0, reason="",
             quotes=None):
        row = {
            "case_id": case_id,
            "phase": phase,
            "status": status,
            "route_reason": route_reason,
            "pages": pages or [],
            "offset_ok": offset_ok,
            "coverage": coverage,
            "calls": calls,
            "elapsed_ms": elapsed_ms,
            "reason": reason,
            # Quote text stays in this local JSONL only; it is never uploaded and
            # never enters the handoff report, which carries paths and digests.
            # score.py needs it to tell a definition from a running header.
            "quotes": quotes or [],
            **self.meta,
        }
        self.rows.append(row)
        self.out.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.out.flush()
        return row

    def not_run(self, case_id, phase, reason):
        """Never silently green: an unrunnable probe says so in the row itself."""
        return self.emit(case_id, phase, "not_run", reason=reason)

    # --- offset integrity --------------------------------------------------
    def check_offsets(self, evidence) -> tuple[bool, str]:
        """quote must equal page_text[start:end] by Python character offset."""
        for item in evidence:
            page = item.get("pdf_page")
            if page is None:
                return False, "evidence without pdf_page"
            if not 1 <= page <= len(self.texts):
                return False, f"pdf_page {page} outside 1..{len(self.texts)}"
            text = self.texts[page - 1]
            start, end = item["start"], item["end"]
            if not 0 <= start < end <= len(text):
                return False, f"offsets {start}:{end} outside page length {len(text)}"
            if text[start:end] != item["quote"]:
                return False, f"quote != text[{start}:{end}] on page {page}"
        return True, ""

    # --- phases ------------------------------------------------------------
    def upload(self, pdf: Path) -> dict:
        payload = self.client.post(
            self.base + "/sources",
            data={"role": "textbook"},
            files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        payload.raise_for_status()
        first = payload.json()
        self.revision = first["revision"]
        # Re-upload the same bytes: dedup must not create a second valid source.
        replay = self.client.post(
            self.base + "/sources",
            data={"role": "textbook"},
            files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        replay.raise_for_status()
        self.revision = replay.json()["revision"]
        return {
            "page_count": first["source"]["page_count"],
            "empty_ordinals": first["source"]["empty_ordinals"],
            "deduplicated": replay.json()["deduplicated"],
            "warnings": len(first["warnings"]),
            "source_id": first["source"]["id"],
        }

    def keyword_probes(self, spec: dict):
        for case_id, entry in spec["keywords"].items():
            if case_id == "_comment":
                continue
            term = entry["term"]
            started = perf_counter()
            try:
                rows = self._get("/search", q=term, role="textbook", limit=12)["items"]
            except Exception as exc:  # record, do not crash the whole run
                self.emit(case_id, "keyword", "error", reason=f"{type(exc).__name__}: {exc}",
                          elapsed_ms=round((perf_counter() - started) * 1000))
                continue
            elapsed = round((perf_counter() - started) * 1000)
            checked = rows[:3]
            offset_ok, why = self.check_offsets(checked)
            hits = [row for row in rows if term in row["quote"]]
            first_hit = bool(hits) and term in rows[0]["quote"]
            # Report the honest count even when it is below three; never pad.
            self.emit(
                case_id, "keyword",
                "quoted" if first_hit and offset_ok else "insufficient",
                pages=[row["pdf_page"] for row in checked],
                offset_ok=offset_ok,
                coverage=f"{len(hits)}/{len(rows)}",
                calls=0,
                elapsed_ms=elapsed,
                reason=why or ("" if first_hit else f"first hit does not contain {term}"),
                quotes=[{"page": row["pdf_page"], "text": row["quote"]}
                        for row in checked],
            )

    def ask_probes(self, spec: dict, phase: str, cases: list[dict]):
        by_id = {row["case_id"]: row for row in cases}
        for case_id, expect in spec["cases"].items():
            case = by_id.get(case_id)
            if case is None:
                self.emit(case_id, phase, "error", reason="absent from cases.csv")
                continue
            started = perf_counter()
            try:
                result = self._post("/ask", {
                    "revision": self.revision,
                    "question": case["question"],
                    "intent": case["intent"],
                    "allow_remote": False,
                })
            except Exception as exc:
                self.emit(case_id, phase, "error", reason=f"{type(exc).__name__}: {exc}",
                          elapsed_ms=round((perf_counter() - started) * 1000))
                continue
            elapsed = round((perf_counter() - started) * 1000)
            evidence = result["evidence"]
            offset_ok, why = self.check_offsets(evidence)
            required = expect.get("required_pages") or []
            covered = sorted({item["pdf_page"] for item in evidence
                              if item["pdf_page"] in required})
            coverage = (len(covered) / len(required)) if required else None
            calls = result["usage"]["calls"]
            self.emit(
                case_id, phase, result["status"],
                route_reason=result["route_reason"],
                pages=[item["pdf_page"] for item in evidence],
                offset_ok=offset_ok,
                coverage=coverage,
                calls=calls,
                elapsed_ms=elapsed,
                reason=why or ("" if required else result.get("notice", "")),
                quotes=[{"page": item["pdf_page"], "text": item["quote"]}
                        for item in evidence],
            )

    def learning_probes(self, spec: dict):
        for case_id, entry in spec["learning"].items():
            if case_id == "_comment":
                continue
            title, term = entry["title"], entry["term"]
            page = entry["definition_page"]
            started = perf_counter()
            try:
                rows = self._get("/search", q=term, role="textbook", limit=12)["items"]
                match = next((row for row in rows if row["pdf_page"] == page), None)
                if match is None:
                    self.emit(case_id, "learning", "insufficient",
                              reason=f"no {term} hit on page {page}",
                              elapsed_ms=round((perf_counter() - started) * 1000))
                    continue
                if match["printed_label"] != str(page + PRINTED_OFFSET):
                    patched = self.client.patch(
                        f"{self.base}/sources/{match['source_id']}/pages/{page}",
                        json={"printed_label": str(page + PRINTED_OFFSET),
                              "revision": self.revision},
                        headers={"Idempotency-Key": uuid.uuid4().hex},
                    )
                    patched.raise_for_status()
                    self.revision = patched.json()["revision"]
                concept = self._post("/concepts", {
                    "revision": self.revision, "title": title,
                    "links": [{"span_id": match["id"], "kind": "definition"}],
                })
                self.revision = concept["revision"]
                parent = None
                for sequence in entry["sequences"]:
                    answer = str(sequence[-1] if entry["answer"] == "last" else sequence[0])
                    question = self._post("/questions", {
                        "revision": self.revision, "concept_id": concept["id"],
                        "prompt": f"空{title}依次放入 {'、'.join(map(str, sequence))}，首次取出哪个数？",
                        "choices": [{"id": str(value), "text": str(value)} for value in sequence],
                        "answer_id": answer, "evidence_ids": [match["id"]],
                        "explanation": term, "variant_of": parent,
                    })
                    parent = question["id"]
                    self.revision = question["revision"]
                report = self._exercise(title)
                # The run report says "finished"; the concept map node is what
                # carries the "retested" state. They are different fields.
                node = next((item for item in self._get("/map")["nodes"]
                             if item["label"] == title), None)
                map_state = node["state"] if node else None
            except Exception as exc:
                self.emit(case_id, "learning", "error", reason=f"{type(exc).__name__}: {exc}",
                          elapsed_ms=round((perf_counter() - started) * 1000))
                continue
            elapsed = round((perf_counter() - started) * 1000)
            problems = []
            if report["state"] != entry["expected_report_state"]:
                problems.append(f"report.state={report['state']}")
            if report["retested_count"] != 1:
                problems.append(f"retested_count={report['retested_count']}")
            if report["first_correct"] != 0:
                problems.append(f"first_correct={report['first_correct']}")
            if map_state != entry["expected_map_state"]:
                problems.append(f"map_state={map_state}")
            ok = not problems
            self.emit(
                case_id, "learning",
                entry["expected_map_state"] if ok else "insufficient",
                calls=0, elapsed_ms=elapsed,
                coverage=f"attempts={report['attempt_count']}",
                reason="" if ok else "; ".join(problems),
            )

    def _exercise(self, title: str) -> dict:
        """Answer wrong, read the original page, answer the variant correctly."""
        run = self._post("/runs", {"minutes": 5, "revision": self.revision})
        path = "/runs/" + run["id"]
        for turn in range(2):
            current = self._get(path + "/current")
            qid = current["question"]["id"]
            # Turn 0 deliberately wrong, turn 1 correct for this concept.
            choice = "2" if turn == 0 else ("1" if title == "栈" else "7")
            attempt = self._post(path + "/attempts", {
                "question_id": qid, "choice_id": choice,
                "confidence": "high", "revision": self.revision,
            })
            feedback = attempt["feedback"]
            # The wrong answer must be traceable to an original page.
            for eid in feedback["evidence_ids"]:
                self._get("/evidence/" + eid)
            assert feedback["correct"] == bool(turn), f"{title} turn {turn}"
            self._post(path + "/next", {"expected_cursor": 0, "after_question_id": qid})
        report = self._get(path + "/report")
        assert report["state"] == "finished", report
        return report

    def usage_row(self):
        totals = self._get("/usage")["totals"]
        self.emit("USAGE", "totals", "quoted" if totals["calls"] == 0 else "error",
                  calls=totals["calls"],
                  reason=f"input={totals['input_total']} output={totals['output_total']} "
                         f"cached={totals['cached_input']} unknown={totals['unknown_calls']}")


def run(pdf: Path | None, corpus: str | None, out, block_network: bool,
        engine: str, phases: set[str]) -> int:
    if corpus:
        spec, cases = load_corpus(corpus)
    else:
        spec, cases = load_expectations(), load_cases()
    meta = provenance(pdf, engine)
    if corpus:
        meta["corpus"] = corpus
        meta["corpus_sha256"] = _corpus_sha256(corpus)

    from pypdf import PdfReader

    texts: list[str] = []
    if pdf is not None and pdf.is_file():
        texts = [page.extract_text() or "" for page in PdfReader(pdf).pages]
        meta["pdf_pages"] = len(texts)
        meta["pdf_sha256"] = _sha256(pdf)
    else:
        meta["pdf"] = str(pdf) if pdf else None
        meta["pdf_missing"] = True

    with tempfile.TemporaryDirectory(prefix="trace-v2-baseline-") as folder:
        settings = Settings(app_mode="test", data_dir=Path(folder),
                            generation_enabled=False, retrieval_engine=engine)
        transport = _blocking_transport() if block_network else None
        app = create_app(settings=settings, model_transport=transport)
        with TestClient(app, headers={"Origin": "http://testserver"}) as client:
            probe = Probe(client, texts, meta, out)
            if not texts:
                # Nothing to search. Say so per case rather than emitting a pass.
                reason = "PDF not supplied or not found; real suite not run"
                for case_id in spec["keywords"]:
                    if case_id != "_comment":
                        probe.not_run(case_id, "keyword", reason)
                for case in cases:
                    for phase in ("ask_unlinked", "ask_linked"):
                        probe.not_run(case["case_id"], phase, reason)
                for case_id in spec["learning"]:
                    if case_id != "_comment":
                        probe.not_run(case_id, "learning", reason)
                probe.emit("UPLOAD", "upload", "not_run", reason=reason)
                return len(probe.rows)

            upload = probe.upload(pdf)
            probe.emit("UPLOAD", "upload", "quoted",
                       pages=[upload["page_count"]],
                       coverage=f"empty={len(upload['empty_ordinals'])}",
                       calls=0,
                       reason=f"deduplicated={upload['deduplicated']} "
                              f"warnings={upload['warnings']}")

            if "keyword" in phases:
                probe.keyword_probes(spec)
            if "ask_unlinked" in phases:
                probe.ask_probes(spec, "ask_unlinked", cases)
            if "learning" in phases:
                # Confirms the two definitions, so ask_linked must come after.
                probe.learning_probes(spec)
            if "ask_linked" in phases:
                probe.ask_probes(spec, "ask_linked", cases)
            probe.usage_row()
    return len(probe.rows)


def _corpus_module():
    """Load corpus.py by path so evaluation/v2 needs no package plumbing."""
    import importlib.util

    found = importlib.util.spec_from_file_location("v2_corpus", HERE / "corpus.py")
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    return module


def _corpus_sha256(name: str) -> str:
    """Freeze-detectable fingerprint of a self-authored corpus."""
    return _corpus_module().sha256(name)


def build_corpus_pdf(name: str, dest: Path) -> Path:
    """Materialise one self-authored subject PDF. See corpus.py for the text."""
    return _corpus_module().build(name, dest)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pdf", type=Path, default=None,
                        help="explicit chapter PDF path (never auto-uploaded to anything)")
    parser.add_argument("--corpus", choices=["physics", "economics"], default=None,
                        help="use a self-authored synthetic subject instead of --pdf")
    parser.add_argument("--out", type=Path, default=None,
                        help="JSONL destination; default stdout")
    parser.add_argument("--engine", choices=["legacy", "v2"], default="legacy")
    parser.add_argument("--no-block-network", action="store_true",
                        help="do not replace the model transport (offline is still "
                             "enforced by app_mode=test)")
    parser.add_argument("--phase", action="append", default=None,
                        help="restrict to a phase; repeatable. Default: all")
    args = parser.parse_args(argv)

    pdf = args.pdf
    if args.corpus:
        if pdf is not None:
            parser.error("--corpus and --pdf are mutually exclusive")
        target = Path(tempfile.gettempdir()) / f"trace-v2-corpus-{args.corpus}.pdf"
        pdf = build_corpus_pdf(args.corpus, target)

    if pdf is None:
        pdf = DEFAULT_CHAPTER_PDF

    phases = set(args.phase) if args.phase else {
        "keyword", "ask_unlinked", "ask_linked", "learning"}
    handle = args.out.open("w", encoding="utf-8") if args.out else sys.stdout
    try:
        rows = run(pdf, args.corpus, handle, not args.no_block_network,
                   args.engine, phases)
    finally:
        if args.out:
            handle.close()
    if args.out:
        print(f"wrote {rows} rows to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
