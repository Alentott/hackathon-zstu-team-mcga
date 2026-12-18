"""Backfill the derived V2 retrieval index for existing courses (T04).

Usage (explicit data directory only; the default is preview, never a write):

    python3.11 scripts/reindex_retrieval.py --data-dir /path/to/data
    python3.11 scripts/reindex_retrieval.py --data-dir /path/to/data --apply
    python3.11 scripts/reindex_retrieval.py --data-dir /path/to/data --course-id CID --apply

Only derived rows (retrieval_sources / retrieval_blocks) are written. Course
revisions, pages, spans, concepts, links, questions, progress and evidence IDs
are never touched. Each source is processed in its own transaction and its
version/validity is re-checked before the index is replaced. Sources that
already have a valid snapshot for the current version are skipped, so repeated
runs are stable. A source whose snapshot is damaged (malformed JSON, unknown or
cross-course member spans, broken ordering) is detected through
``store.load_with_status`` and rebuilt safely from the authoritative pages and
spans. A source that was superseded is never revived.

Output is one JSON object on stdout with counts only. Fatal usage or database
errors go to stderr with exit code 2; per-source failures yield exit code 1 and
are counted (never silently ignored).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.retrieval import indexer, store  # noqa: E402
from app.services.retrieval.types import RetrievalIndexError  # noqa: E402


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def _connect(db_path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(str(db_path), timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def _has_retrieval_schema(db: sqlite3.Connection) -> bool:
    tables = {row["name"] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    return {"retrieval_sources", "retrieval_blocks"} <= tables


def _select_sources(db: sqlite3.Connection, course_id: str | None,
                    source_id: str | None):
    clauses = ["s.superseded_at IS NULL", "c.status='active'"]
    params: list = []
    if course_id is not None:
        clauses.append("s.course_id=?")
        params.append(course_id)
    if source_id is not None:
        clauses.append("s.id=?")
        params.append(source_id)
    return db.execute(
        f"""SELECT s.id, s.course_id, s.version
            FROM sources s JOIN courses c ON c.id=s.course_id
            WHERE {' AND '.join(clauses)}
            ORDER BY c.rowid, s.rowid""",
        params,
    ).fetchall()


def _result(mode: str, data_dir: Path, course_id: str | None) -> dict:
    return {
        "mode": mode,
        "data_dir": str(data_dir),
        "course_id": course_id,
        "sources": 0,
        "already_indexed": 0,
        "damaged_snapshots": 0,
        "would_index": 0,
        "indexed": 0,
        "failed": 0,
        "skipped": 0,
        "blocks_preview": 0,
        "blocks_written": 0,
        "errors": {},
    }


def _record_error(result: dict, exc: Exception) -> None:
    name = type(exc).__name__
    result["errors"][name] = result["errors"].get(name, 0) + 1
    result["failed"] += 1


def run(data_dir: Path, *, apply: bool, course_id: str | None,
        source_id: str | None) -> tuple[int, dict]:
    result = _result("apply" if apply else "dry-run", data_dir, course_id)
    db_path = data_dir / "tracereview.sqlite3"
    if not data_dir.is_dir() or not db_path.is_file():
        return 2, _result("error", data_dir, course_id)
    db = _connect(db_path)
    try:
        if not _has_retrieval_schema(db):
            return 2, _result("error", data_dir, course_id)
        if course_id is not None:
            exists = db.execute(
                "SELECT 1 FROM courses WHERE id=? AND status='active'", (course_id,)
            ).fetchone()
            if exists is None:
                return 2, _result("error", data_dir, course_id)

        sources = _select_sources(db, course_id, source_id)
        result["sources"] = len(sources)
        for source in sources:
            sid, cid, version = source["id"], source["course_id"], source["version"]
            existing, status = store.load_with_status(db, cid, sid)
            if existing is not None:
                result["already_indexed"] += 1
                continue
            if status == "damaged":
                result["damaged_snapshots"] += 1
            if not apply:
                try:
                    blocks = indexer.build(db, cid, sid, persist=False)
                except RetrievalIndexError as exc:
                    _record_error(result, exc)
                    continue
                result["would_index"] += 1
                result["blocks_preview"] += len(blocks)
                continue

            # One transaction per source, re-checking version and validity.
            try:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute(
                    """SELECT s.version, s.course_id, s.superseded_at
                       FROM sources s JOIN courses c ON c.id=s.course_id
                       WHERE s.id=? AND c.status='active'""",
                    (sid,),
                ).fetchone()
                if (current is None or current["version"] != version
                        or current["superseded_at"] is not None
                        or current["course_id"] != cid):
                    db.rollback()
                    result["skipped"] += 1
                    continue
                if store.load(db, cid, sid) is not None:
                    db.rollback()
                    result["already_indexed"] += 1
                    continue
                blocks = indexer.build(db, cid, sid, persist=True)
                db.commit()
            except RetrievalIndexError as exc:
                db.rollback()
                _record_error(result, exc)
                continue
            except sqlite3.Error:
                db.rollback()
                raise
            result["indexed"] += 1
            result["blocks_written"] += len(blocks)
    finally:
        db.close()
    return (1 if result["failed"] else 0), result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Backfill derived retrieval indexes")
    parser.add_argument("--data-dir", required=True, help="TraceReview data directory")
    parser.add_argument("--course-id", default=None, help="Only process one course")
    parser.add_argument("--source-id", default=None, help="Only process one source")
    parser.add_argument("--dry-run", action="store_true", help="Preview only (default)")
    parser.add_argument("--apply", action="store_true", help="Write derived index rows")
    args = parser.parse_args(argv)
    if args.dry_run and args.apply:
        return _fail("--dry-run and --apply are mutually exclusive")
    data_dir = Path(args.data_dir).expanduser().resolve()
    try:
        code, result = run(data_dir, apply=bool(args.apply), course_id=args.course_id,
                           source_id=args.source_id)
    except sqlite3.Error as exc:
        return _fail(f"database error: {type(exc).__name__}: {exc}")
    if result["mode"] == "error":
        return _fail(f"cannot backfill: {data_dir} is not an initialized data directory "
                     "or the requested course does not exist")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
