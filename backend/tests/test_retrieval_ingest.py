"""T04 acceptance: ingestion wiring, index safety and legacy backfill.

Contract 01 §1–2:

    indexer.build(db, cid, source_id, *, persist: bool) -> tuple[Block, ...]

The retrieval index is derived data. It must never change the authoritative
course → sources → pages → spans chain, must never bump the course revision
and must never call an external model. ``persist=False`` stays in memory.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from app.db import connect, init_db
from app.services.ingest import ingest, insert_source, ranges
from app.services.retrieval import indexer, normalize, store
from app.services.retrieval.types import (
    INDEX_VERSION, Block, RetrievalIndexError,
)
from app.services.search import normalize_for_search

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "reindex_retrieval.py"
REAL_PDF = Path.home() / "Downloads" / "Hello算法-第5章-栈与队列-v1.3.0.pdf"

_FONT_READY = False


def cn_pdf(*pages: str):
    """A real text PDF whose pages are written with an embeddable CJK font."""
    global _FONT_READY
    if not _FONT_READY:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        _FONT_READY = True
    output = BytesIO()
    canvas = Canvas(output)
    for text in pages:
        if text:
            canvas.setFont("STSong-Light", 11)
            y = 790
            for line in text.split("\n"):
                if line:
                    canvas.drawString(40, y, line)
                y -= 18
        canvas.showPage()
    canvas.save()
    return {"file": ("chapter.pdf", output.getvalue(), "application/pdf")}


# --------------------------------------------------------------------------
# database helpers
# --------------------------------------------------------------------------


def _seed_course(db, cid="c1", revision=1):
    db.execute("INSERT OR IGNORE INTO sessions(id,token_hash,csrf_hash,expires_at) "
               "VALUES ('sess','t','c','2999-01-01T00:00:00.000Z')")
    db.execute(
        "INSERT OR IGNORE INTO courses(id,session_id,title,mode,revision) VALUES (?,?,?,?,?)",
        (cid, "sess", f"课程{cid}", "custom", revision),
    )


def _seed_source(db, cid, sid, pages, *, version=1, superseded=False, role="textbook"):
    """Insert an old-style source directly, bypassing the automatic indexer."""
    _seed_course(db, cid)
    db.execute(
        """INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,
               page_count,superseded_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (sid, cid, role, f"资料{sid}", "text", f"sha-{sid}", version, None, len(pages),
         "2026-01-01T00:00:00.000Z" if superseded else None),
    )
    for ordinal, text in enumerate(pages, 1):
        page_id = f"{sid}p{ordinal}"
        db.execute(
            "INSERT INTO pages(id,source_id,ordinal,text,parse_state) VALUES (?,?,?,?,?)",
            (page_id, sid, ordinal, text, "ok" if text.strip() else "empty"),
        )
        for index, (start, end) in enumerate(ranges(text, role), 1):
            db.execute(
                "INSERT INTO spans(id,page_id,start,end,norm_for_search) VALUES (?,?,?,?,?)",
                (f"{page_id}s{index}", page_id, start, end,
                 normalize_for_search(text[start:end])),
            )


@pytest.fixture
def seeded(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        yield db


def _span_rows(db, sid):
    return db.execute(
        """SELECT sp.id, p.ordinal, sp.start, sp.end, p.text
           FROM spans sp JOIN pages p ON p.id=sp.page_id
           WHERE p.source_id=? ORDER BY p.ordinal, sp.start, sp.end, sp.id""",
        (sid,),
    ).fetchall()


# --------------------------------------------------------------------------
# 1. automatic index on upload, offsets and revision untouched
# --------------------------------------------------------------------------


def test_upload_builds_index_without_touching_offsets_or_revision(client, settings, app):
    app.state.settings.retrieval_engine = "v2"
    cid = client.post("/api/v1/courses", json={"title": "索引", "mode": "custom"}).json()["id"]
    url = f"/api/v1/courses/{cid}/sources"
    response = client.post(url, files=cn_pdf(
        "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"), data={"role": "textbook"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["revision"] == 2  # only the upload bumps once; indexing adds nothing
    sid = body["source"]["id"]

    with closing(connect(settings)) as db:
        blocks = store.load(db, cid, sid)
        assert blocks, "upload must build the derived index"
        assert any(block.kind == "definition" for block in blocks)
        assert all(block.source_id == sid for block in blocks)
        spans = {row["id"]: row for row in _span_rows(db, sid)}
        assert spans
        for block in blocks:
            row = db.execute(
                "SELECT anchor_span_id, span_ids_json FROM retrieval_blocks "
                "WHERE source_id=? AND anchor_span_id=?",
                (sid, block.span_ids[0]),
            ).fetchone()
            assert row is not None
            assert json.loads(row["span_ids_json"]) == list(block.span_ids)
            assert row["anchor_span_id"] == block.span_ids[0]
            for span_id in block.span_ids:
                span = spans[span_id]
                text = span["text"]
                assert 0 <= span["start"] < span["end"] <= len(text)
                assert text[span["start"]:span["end"]].strip()
        source_row = db.execute(
            "SELECT source_version, index_version, block_count FROM retrieval_sources "
            "WHERE source_id=?", (sid,)).fetchone()
        assert source_row["source_version"] == 1
        assert source_row["index_version"] == INDEX_VERSION
        assert source_row["block_count"] == len(blocks)
        assert db.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 0

    # The legacy keyword path keeps reading original spans and offsets.
    item = client.get(f"/api/v1/courses/{cid}/search",
                      params={"q": "先入后出", "role": "textbook"}).json()["items"][0]
    with closing(connect(settings)) as db:
        row = _span_rows(db, sid)[0]
    assert item["quote"] == "栈是一种遵循先入后出逻辑的线性数据结构。"
    assert row["text"][row["start"]:row["end"]].strip()


# --------------------------------------------------------------------------
# 2. duplicate upload neither duplicates the source nor rebuilds the index
# --------------------------------------------------------------------------


def test_duplicate_upload_does_not_rebuild_index(client, settings, monkeypatch, app):
    app.state.settings.retrieval_engine = "v2"
    cid = client.post("/api/v1/courses", json={"title": "重复", "mode": "custom"}).json()["id"]
    url = f"/api/v1/courses/{cid}/sources"
    payload = cn_pdf("5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。")
    first = client.post(url, files=payload, data={"role": "textbook"})
    assert first.status_code == 201
    sid = first.json()["source"]["id"]
    with closing(connect(settings)) as db:
        before = store.load(db, cid, sid)
        assert before
        revision_after_first = first.json()["revision"]

    def fail_rebuild(*args, **kwargs):
        raise AssertionError("duplicate upload must not rebuild the index")

    monkeypatch.setattr(indexer, "build", fail_rebuild)
    second = client.post(url, files=payload, data={"role": "textbook"})
    assert second.status_code == 200
    assert second.json()["deduplicated"] is True
    assert second.json()["revision"] == revision_after_first
    with closing(connect(settings)) as db:
        assert db.execute("SELECT count(*) FROM sources WHERE course_id=?", (cid,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 1
        assert store.load(db, cid, sid) == before


# --------------------------------------------------------------------------
# 3. replacing material makes the old index invisible
# --------------------------------------------------------------------------


def test_replacing_source_invalidates_old_index_and_keeps_new_offsets(client, settings, app):
    app.state.settings.retrieval_engine = "v2"
    cid = client.post("/api/v1/courses", json={"title": "替换", "mode": "custom"}).json()["id"]
    url = f"/api/v1/courses/{cid}/sources"
    old = client.post(url, files=cn_pdf(
        "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"),
        data={"role": "textbook"}).json()
    old_sid = old["source"]["id"]
    old_item = client.get(f"/api/v1/courses/{cid}/search",
                          params={"q": "先入后出"}).json()["items"][0]
    with closing(connect(settings)) as db:
        assert store.load(db, cid, old_sid)

    replaced = client.post(url, files=cn_pdf(
        "5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。"),
        data={"role": "textbook", "replace_id": old_sid})
    assert replaced.status_code == 201, replaced.text
    new = replaced.json()
    new_sid = new["source"]["id"]
    assert new_sid != old_sid and new["source"]["version"] == 2
    assert new["revision"] == 3  # retire + insert bump once; index adds nothing

    with closing(connect(settings)) as db:
        assert store.load(db, cid, old_sid) is None
        assert store.load(db, cid, new_sid)
        with pytest.raises(RetrievalIndexError):
            indexer.build(db, cid, old_sid, persist=True)
        spans = {row["id"]: row for row in _span_rows(db, new_sid)}
        assert spans
        for block in store.load(db, cid, new_sid):
            assert all(span_id in spans for span_id in block.span_ids)
            for span_id in block.span_ids:
                span = spans[span_id]
                assert span["text"][span["start"]:span["end"]].strip()

    assert client.get(f"/api/v1/courses/{cid}/evidence/{old_item['id']}").status_code == 404
    item = client.get(f"/api/v1/courses/{cid}/search",
                      params={"q": "先入先出", "role": "textbook"}).json()["items"][0]
    assert item["source_id"] == new_sid
    assert "先入先出" in item["quote"]


# --------------------------------------------------------------------------
# 4. blank pages: no fake content, empty source still a valid empty snapshot
# --------------------------------------------------------------------------


def test_blank_page_is_handled_without_fake_content(client, settings, app):
    app.state.settings.retrieval_engine = "v2"
    cid = client.post("/api/v1/courses", json={"title": "空白页", "mode": "custom"}).json()["id"]
    result = client.post(
        f"/api/v1/courses/{cid}/sources",
        files=cn_pdf(
            "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。",
            "",
            "5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。",
        ),
        data={"role": "textbook"},
    ).json()
    assert result["source"]["page_count"] == 3
    assert result["source"]["empty_ordinals"] == [2]
    assert result["warnings"][0] == {"ordinal": 2, "code": "EMPTY_PAGE"}
    sid = result["source"]["id"]
    with closing(connect(settings)) as db:
        blocks = store.load(db, cid, sid)
        assert blocks
        bad = db.execute("SELECT id FROM pages WHERE source_id=? AND ordinal=2", (sid,)).fetchone()
        assert bad is not None
        assert db.execute("SELECT count(*) FROM spans WHERE page_id=?", (bad["id"],)).fetchone()[0] == 0
        referenced = {span_id for block in blocks for span_id in block.span_ids}
        empty_spans = {row["id"] for row in db.execute(
            "SELECT id FROM spans WHERE page_id=?", (bad["id"],))}
        assert not (referenced & empty_spans)


def test_empty_source_is_indexed_as_valid_empty_snapshot(seeded):
    db = seeded
    _seed_course(db, "c1")
    sid = insert_source(db, "c1", "textbook", "空白", "text", "blank", 1, None, [""],
                        engine="v2")
    db.commit()
    assert store.load(db, "c1", sid) == ()
    row = db.execute("SELECT block_count, index_version FROM retrieval_sources "
                     "WHERE source_id=?", (sid,)).fetchone()
    assert row["block_count"] == 0 and row["index_version"] == INDEX_VERSION


# --------------------------------------------------------------------------
# 5./10. old course backfill: default preview, explicit apply, temp database
# --------------------------------------------------------------------------


def _run_backfill(data_dir, *args):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--data-dir", str(data_dir), *args],
        capture_output=True, text=True, timeout=120,
    )
    payload = json.loads(proc.stdout) if proc.stdout.strip() else None
    return proc, payload


def _snapshot(db):
    tables = ("courses", "sources", "pages", "spans", "concepts", "links",
              "questions", "progress")
    return {table: [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in tables}


def _seed_learning_state(db, cid, source_id):
    """Concepts, links, questions and mastery that backfill must not touch."""
    span_id = db.execute(
        """SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id
           WHERE p.source_id=? ORDER BY p.ordinal, sp.start LIMIT 1""", (source_id,)
    ).fetchone()["id"]
    db.execute("INSERT INTO concepts(id,course_id,title,aliases_json,state) "
               "VALUES (?,?,?,?, 'confirmed')", (f"cpt-{cid}", cid, "栈", '["stack"]'))
    db.execute("INSERT INTO links(id,concept_id,span_id,kind,origin,confirmed) "
               "VALUES (?,?,?,'definition','manual',1)", (f"link-{cid}", f"cpt-{cid}", span_id))
    db.execute(
        """INSERT INTO questions(id,concept_id,prompt,choices_json,answer_id,evidence_ids_json,
               family,difficulty,validator,explanation)
           VALUES (? ,?,'题','[]','a',json_array(?),'key',1,'key','解释')""",
        (f"q-{cid}", f"cpt-{cid}", span_id),
    )
    db.execute("INSERT INTO progress(id,course_id,concept_id,state) "
               "VALUES (?,?,?,'passed')", (f"pr-{cid}", cid, f"cpt-{cid}"))
    return span_id


def test_old_course_backfill_preview_apply_and_repeat(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_course(db, "c1", revision=7)
        _seed_source(db, "c1", "s-text", ["5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"])
        _seed_source(db, "c1", "s-slides", ["5.1 栈\n栈遵循先入后出。"])
        span_id = _seed_learning_state(db, "c1", "s-text")
        db.commit()
        before = _snapshot(db)
        assert not db.execute("SELECT 1 FROM retrieval_sources").fetchone()

    # Default (no flag) is preview only and writes nothing.
    proc, result = _run_backfill(settings.data_dir)
    assert proc.returncode == 0, proc.stderr
    assert result["mode"] == "dry-run"
    assert result["sources"] == 2
    assert result["would_index"] == 2
    assert result["indexed"] == 0 and result["failed"] == 0
    assert result["blocks_preview"] > 0
    with closing(connect(settings)) as db:
        assert not db.execute("SELECT 1 FROM retrieval_sources").fetchone()
        assert _snapshot(db) == before

    proc, result = _run_backfill(settings.data_dir, "--apply")
    assert proc.returncode == 0, proc.stderr
    assert result["mode"] == "apply"
    assert result["indexed"] == 2 and result["failed"] == 0
    assert result["blocks_written"] == result["blocks_preview"] or result["blocks_written"] > 0
    with closing(connect(settings)) as db:
        assert _snapshot(db) == before  # revision, spans, links, questions untouched
        for sid in ("s-text", "s-slides"):
            assert store.load(db, "c1", sid)
        rows = db.execute("SELECT source_id, source_version, index_version FROM retrieval_sources "
                          "ORDER BY source_id").fetchall()
        assert [(r["source_id"], r["source_version"], r["index_version"]) for r in rows] == [
            ("s-slides", 1, INDEX_VERSION), ("s-text", 1, INDEX_VERSION)]
        assert db.execute("SELECT count(*) FROM concepts WHERE id='cpt-c1'").fetchone()[0] == 1
        assert db.execute("SELECT span_id FROM links WHERE id='link-c1'").fetchone()[0] == span_id
        assert db.execute("SELECT count(*) FROM progress WHERE id='pr-c1'").fetchone()[0] == 1

    first_counts = None
    with closing(connect(settings)) as db:
        first_counts = [tuple(row) for row in db.execute(
            "SELECT source_id, anchor_span_id, span_ids_json FROM retrieval_blocks "
            "ORDER BY source_id, position")]
        stamps = [tuple(row) for row in db.execute(
            "SELECT source_id, updated_at FROM retrieval_sources ORDER BY source_id")]

    # Repeating apply is stable and never rebuilds an already valid snapshot.
    proc, result = _run_backfill(settings.data_dir, "--apply")
    assert proc.returncode == 0, proc.stderr
    assert result["already_indexed"] == 2
    assert result["indexed"] == 0 and result["failed"] == 0
    with closing(connect(settings)) as db:
        assert [tuple(row) for row in db.execute(
            "SELECT source_id, anchor_span_id, span_ids_json FROM retrieval_blocks "
            "ORDER BY source_id, position")] == first_counts
        assert [tuple(row) for row in db.execute(
            "SELECT source_id, updated_at FROM retrieval_sources ORDER BY source_id")] == stamps
        assert _snapshot(db) == before


def test_backfill_can_filter_one_course_and_isolates_courses(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_course(db, "c1")
        _seed_course(db, "c2")
        _seed_source(db, "c1", "s1", ["第一门课的正文内容。"])
        _seed_source(db, "c2", "s2", ["第二门课的正文内容。"])
        db.commit()
    proc, result = _run_backfill(settings.data_dir, "--course-id", "c1", "--apply")
    assert proc.returncode == 0, proc.stderr
    assert result["course_id"] == "c1"
    assert result["indexed"] == 1 and result["failed"] == 0
    with closing(connect(settings)) as db:
        assert store.load(db, "c1", "s1")
        assert store.load(db, "c2", "s2") is None
        assert db.execute("SELECT count(*) FROM retrieval_sources WHERE source_id='s2'").fetchone()[0] == 0
    # A non-existent course is refused without touching anything.
    proc, result = _run_backfill(settings.data_dir, "--course-id", "missing", "--apply")
    assert proc.returncode == 2
    assert result is None and proc.stderr.strip()


def test_backfill_can_filter_one_source_and_rejects_bad_usage(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_course(db, "c1")
        _seed_source(db, "c1", "a", ["第一份资料正文。"])
        _seed_source(db, "c1", "b", ["第二份资料正文。"])
        db.commit()
    proc, result = _run_backfill(settings.data_dir, "--source-id", "a", "--apply")
    assert proc.returncode == 0, proc.stderr
    assert result["indexed"] == 1 and result["sources"] == 1
    with closing(connect(settings)) as db:
        assert store.load(db, "c1", "a")
        assert store.load(db, "c1", "b") is None
    proc, _ = _run_backfill(settings.data_dir, "--dry-run", "--apply")
    assert proc.returncode == 2 and proc.stderr.strip()
    proc, _ = _run_backfill(settings.data_dir / "missing")
    assert proc.returncode == 2 and proc.stderr.strip()


def test_backfill_reports_failures_without_partial_index(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_course(db, "c1")
        _seed_source(db, "c1", "good", ["正常的定义正文。"])
        _seed_source(db, "c1", "bad", ["损坏的引用范围。"])
        span = db.execute(
            """SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id
               WHERE p.source_id='bad' LIMIT 1""").fetchone()
        db.execute("UPDATE spans SET end=end+1000 WHERE id=?", (span["id"],))
        db.commit()

    proc, result = _run_backfill(settings.data_dir, "--dry-run")
    assert proc.returncode == 1
    assert result["would_index"] == 1 and result["failed"] == 1
    assert result["errors"].get("RetrievalIndexError") == 1

    proc, result = _run_backfill(settings.data_dir, "--apply")
    assert proc.returncode == 1
    assert result["indexed"] == 1 and result["failed"] == 1
    with closing(connect(settings)) as db:
        assert store.load(db, "c1", "good")
        assert store.load(db, "c1", "bad") is None
        assert db.execute("SELECT count(*) FROM retrieval_sources WHERE source_id='bad'").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM retrieval_blocks WHERE source_id='bad'").fetchone()[0] == 0


def test_building_same_source_twice_is_identical(seeded):
    db = seeded
    _seed_source(db, "c1", "s1", ["5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。",
                                  "5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。"])
    db.commit()
    first = indexer.build(db, "c1", "s1", persist=True)
    db.commit()
    count_first = db.execute("SELECT block_count FROM retrieval_sources WHERE source_id='s1'").fetchone()[0]
    second = indexer.build(db, "c1", "s1", persist=True)
    db.commit()
    count_second = db.execute("SELECT block_count FROM retrieval_sources WHERE source_id='s1'").fetchone()[0]
    assert first == second
    assert count_first == count_second == len(first)
    assert db.execute("SELECT count(*) FROM retrieval_blocks WHERE source_id='s1'").fetchone()[0] == len(first)
    assert db.execute("SELECT count(*) FROM sources WHERE id='s1'").fetchone()[0] == 1


# --------------------------------------------------------------------------
# 6. index failure rollback: source survives recoverable errors, DB errors fail
# --------------------------------------------------------------------------


def test_recoverable_index_failure_keeps_uploaded_source(client, settings, monkeypatch, app):
    app.state.settings.retrieval_engine = "v2"
    cid = client.post("/api/v1/courses", json={"title": "失败", "mode": "custom"}).json()["id"]
    url = f"/api/v1/courses/{cid}/sources"

    def broken(pages):
        raise RetrievalIndexError("derived structure failure")

    monkeypatch.setattr(indexer.structure, "analyze", broken)
    response = client.post(url, files=cn_pdf(
        "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"), data={"role": "textbook"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["revision"] == 2
    assert {"ordinal": 0, "code": "RETRIEVAL_INDEX_FAILED"} in body["warnings"]
    sid = body["source"]["id"]
    with closing(connect(settings)) as db:
        assert db.execute("SELECT count(*) FROM sources WHERE id=?", (sid,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM pages WHERE source_id=?", (sid,)).fetchone()[0] == 1
        assert db.execute(
            """SELECT count(*) FROM spans sp JOIN pages p ON p.id=sp.page_id
               WHERE p.source_id=?""", (sid,)).fetchone()[0] >= 1
        assert store.load(db, cid, sid) is None
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0


def test_rebuild_failure_keeps_previous_snapshot(seeded, monkeypatch):
    db = seeded
    _seed_source(db, "c1", "s1", ["栈是一种遵循先入后出逻辑的线性数据结构。"])
    db.commit()
    previous = indexer.build(db, "c1", "s1", persist=True)
    db.commit()
    assert store.load(db, "c1", "s1") == previous

    def broken(pages):
        raise RetrievalIndexError("derive failed")

    monkeypatch.setattr(indexer.structure, "analyze", broken)
    with pytest.raises(RetrievalIndexError):
        indexer.build(db, "c1", "s1", persist=True)
    db.rollback()
    assert store.load(db, "c1", "s1") == previous


def test_integrity_error_during_index_is_not_swallowed(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_course(db, "c1")
        db.commit()
        db.execute("""CREATE TRIGGER fail_index BEFORE INSERT ON retrieval_blocks
                      BEGIN SELECT RAISE(ABORT, 'index integrity'); END""")
        db.commit()
        with pytest.raises(sqlite3.IntegrityError, match="index integrity"):
            ingest(db, "c1", settings.data_dir, "exercise", "x", "栈是一种结构。",
                   engine="v2")
        db.rollback()
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0


def test_failed_replacement_index_rolls_back_without_losing_previous(seeded):
    db = seeded
    _seed_source(db, "c1", "s1", ["栈是一种遵循先入后出逻辑的线性数据结构。"])
    db.commit()
    previous = indexer.build(db, "c1", "s1", persist=True)
    db.commit()
    db.execute("""CREATE TRIGGER fail_blocks BEFORE INSERT ON retrieval_blocks
                  BEGIN SELECT RAISE(ABORT, 'block failure'); END""")
    db.commit()
    with pytest.raises(sqlite3.IntegrityError, match="block failure"):
        indexer.build(db, "c1", "s1", persist=True)
    db.rollback()
    assert store.load(db, "c1", "s1") == previous
    assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == len(previous)


# --------------------------------------------------------------------------
# 7. cross-course, superseded and version checks
# --------------------------------------------------------------------------


def test_cross_course_access_is_rejected(seeded):
    db = seeded
    _seed_source(db, "c1", "s1", ["栈是一种遵循先入后出逻辑的线性数据结构。"])
    _seed_course(db, "c2")
    db.commit()
    with pytest.raises(RetrievalIndexError):
        indexer.build(db, "c2", "s1", persist=False)
    with pytest.raises(RetrievalIndexError):
        indexer.build(db, "c2", "s1", persist=True)
    assert store.load(db, "c1", "s1") is None
    assert store.load(db, "c2", "s1") is None
    # In-memory build works for the owner but still never writes.
    blocks = indexer.build(db, "c1", "s1", persist=False)
    assert blocks and store.load(db, "c1", "s1") is None
    assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0
    # The bounded query-time helper returns the same blocks under the cap and
    # signals a backfill hint (None) above it, still without writing.
    assert indexer.build_inline(db, "c1", "s1", max_spans=100) == blocks
    assert indexer.build_inline(db, "c1", "s1", max_spans=0) is None
    assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
    with pytest.raises(RetrievalIndexError):
        indexer.build_inline(db, "c2", "s1")
    persisted = indexer.build(db, "c1", "s1", persist=True)
    assert persisted == blocks and store.load(db, "c1", "s1") == blocks
    assert store.load(db, "c2", "s1") is None


def test_superseded_and_unknown_sources_are_never_indexed(seeded):
    db = seeded
    _seed_source(db, "c1", "old", ["旧资料正文内容。"], superseded=True)
    _seed_source(db, "c1", "cur", ["当前资料正文内容。"])
    db.commit()
    with pytest.raises(RetrievalIndexError):
        indexer.build(db, "c1", "old", persist=True)
    with pytest.raises(RetrievalIndexError):
        indexer.build(db, "c1", "missing", persist=True)
    assert store.load(db, "c1", "old") is None
    assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
    assert store.load(db, "c1", "cur") is None
    assert indexer.build(db, "c1", "cur", persist=True)
    assert store.load(db, "c1", "cur")
    assert store.load(db, "c1", "old") is None


def test_index_version_mismatch_is_invisible_and_rebuilt(seeded):
    db = seeded
    _seed_source(db, "c1", "s1", ["栈是一种遵循先入后出逻辑的线性数据结构。"])
    db.commit()
    blocks = indexer.build(db, "c1", "s1", persist=True)
    db.commit()
    assert store.load(db, "c1", "s1") == blocks
    db.execute("UPDATE retrieval_sources SET index_version=? WHERE source_id='s1'",
               (INDEX_VERSION + 1,))
    db.commit()
    assert store.load(db, "c1", "s1") is None
    rebuilt = indexer.build(db, "c1", "s1", persist=True)
    db.commit()
    assert store.load(db, "c1", "s1") == rebuilt
    row = db.execute("SELECT index_version FROM retrieval_sources WHERE source_id='s1'").fetchone()
    assert row["index_version"] == INDEX_VERSION


def test_backfill_skips_superseded_sources_and_never_revives_them(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_course(db, "c1")
        _seed_source(db, "c1", "old", ["旧的已被替换的内容。"], version=1)
        db.commit()
        old_blocks = indexer.build(db, "c1", "old", persist=True)
        db.commit()
        assert store.load(db, "c1", "old") == old_blocks
        db.execute("UPDATE sources SET superseded_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                   "WHERE id='old'")
        _seed_source(db, "c1", "new", ["新的当前内容。"])
        db.commit()
        old_index_stamp = tuple(db.execute(
            "SELECT source_id, source_version, index_version, block_count, updated_at "
            "FROM retrieval_sources WHERE source_id='old'").fetchone())
        assert store.load(db, "c1", "old") is None

    proc, result = _run_backfill(settings.data_dir, "--apply")
    assert proc.returncode == 0, proc.stderr
    assert result["indexed"] == 1 and result["failed"] == 0
    with closing(connect(settings)) as db:
        assert store.load(db, "c1", "old") is None
        assert store.load(db, "c1", "new")
        assert tuple(db.execute(
            "SELECT source_id, source_version, index_version, block_count, updated_at "
            "FROM retrieval_sources WHERE source_id='old'").fetchone()) == old_index_stamp
        with pytest.raises(RetrievalIndexError):
            indexer.build(db, "c1", "old", persist=True)


def test_backfill_rebuilds_unknown_index_version(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_source(db, "c1", "s1", ["栈是一种遵循先入后出逻辑的线性数据结构。"])
        db.commit()
        indexer.build(db, "c1", "s1", persist=True)
        db.commit()
        db.execute("UPDATE retrieval_sources SET index_version=? WHERE source_id='s1'",
                   (INDEX_VERSION + 1,))
        db.commit()
        assert store.load(db, "c1", "s1") is None
    proc, result = _run_backfill(settings.data_dir, "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert result["would_index"] == 1 and result["failed"] == 0
    proc, result = _run_backfill(settings.data_dir, "--apply")
    assert proc.returncode == 0, proc.stderr
    assert result["indexed"] == 1
    with closing(connect(settings)) as db:
        assert store.load(db, "c1", "s1")
        row = db.execute("SELECT index_version FROM retrieval_sources WHERE source_id='s1'").fetchone()
        assert row["index_version"] == INDEX_VERSION


# --------------------------------------------------------------------------
# 8. terms come from normalize.match_key; original text is never rewritten
# --------------------------------------------------------------------------


def test_terms_are_normalized_and_original_text_stays_authoritative(seeded, settings):
    db = seeded
    _seed_course(db, "c1")
    first = "栈（ＳＴＡＣＫ）是一种遵循先入后出逻辑的结构。"
    second = ("如图 5‑1 所示， 双向队列（deque）提\n"
              "供了更高的灵活性，允许在头部和尾部添加或删除元素。")
    sid = insert_source(db, "c1", "textbook", "术语", "text", "terms", 1, None,
                        [first, second], engine="v2")
    db.commit()
    blocks = store.load(db, "c1", sid)
    assert blocks
    span_text = {row["id"]: row["text"][row["start"]:row["end"]]
                 for row in _span_rows(db, sid)}
    for block in blocks:
        assert block.terms
        for span_id in block.span_ids:
            assert normalize.match_key(span_text[span_id]) in block.terms
        combined = "".join(span_text[span_id] for span_id in block.span_ids)
        assert normalize.match_key(combined) in block.terms
    definition = next(block for block in blocks if len(block.span_ids) == 2
                      and block.kind == "definition")
    joined = normalize.match_key("".join(span_text[s] for s in definition.span_ids))
    assert "提供" in joined
    assert definition.terms[0] == joined  # cross-line 提/供 becomes one normalized term
    assert "提供" in definition.terms[0]
    assert any("栈" in term for term in blocks[0].terms)
    # No NFKC write-back: stored page texts and span slices are byte-identical.
    with closing(connect(settings)) as check:
        pages = [row["text"] for row in check.execute(
            "SELECT text FROM pages WHERE source_id=? ORDER BY ordinal", (sid,))]
    assert pages == [first, second]
    assert any(span_text[s].startswith("栈（ＳＴＡＣＫ）") for s in span_text)


# --------------------------------------------------------------------------
# 9. index groups: same page, consecutive, ordered, complete
# --------------------------------------------------------------------------


@pytest.fixture
def grouped_source(seeded):
    db = seeded
    _seed_source(db, "c1", "s1", ["甲。乙。丙。", "丁。戊。"])
    db.commit()
    rows = db.execute(
        """SELECT sp.id, p.ordinal FROM spans sp JOIN pages p ON p.id=sp.page_id
           WHERE p.source_id='s1' ORDER BY p.ordinal, sp.start""").fetchall()
    assert [(r["ordinal"], r["id"]) for r in rows] == [
        (1, "s1p1s1"), (1, "s1p1s2"), (1, "s1p1s3"), (2, "s1p2s1"), (2, "s1p2s2")]
    return db


def _assert_rejected(db, monkeypatch, blocks, match):
    monkeypatch.setattr(indexer.structure, "analyze", lambda pages: tuple(blocks))
    with pytest.raises(RetrievalIndexError, match=match):
        indexer.build(db, "c1", "s1", persist=False)


def _blocks(sid, *groups):
    return tuple(Block(sid, tuple(group), (), "definition", (), ("rule:test",), 0.8)
                 for group in groups)


def test_same_page_consecutive_ordered_groups_are_accepted(grouped_source, monkeypatch):
    db = grouped_source
    valid = _blocks("s1",
                    ("s1p1s1", "s1p1s2"),
                    ("s1p1s3",),
                    ("s1p2s1",),
                    ("s1p2s2",))
    monkeypatch.setattr(indexer.structure, "analyze", lambda pages: valid)
    blocks = indexer.build(db, "c1", "s1", persist=False)
    assert [b.span_ids for b in blocks] == [b.span_ids for b in valid]


def test_group_validation_rejects_unsafe_evidence_groups(grouped_source, monkeypatch):
    db = grouped_source
    cases = [
        # different pages cannot be one continuous definition
        ((("s1p1s3", "s1p2s1"), ("s1p1s1",), ("s1p1s2",), ("s1p2s2",)),
         "cross pages"),
        # reversed order cannot become a valid group
        ((("s1p1s2", "s1p1s1"), ("s1p1s3",), ("s1p2s1",), ("s1p2s2",)),
         "consecutive, ordered"),
        # skipping a non-empty span is not allowed
        ((("s1p1s1", "s1p1s3"), ("s1p1s2",), ("s1p2s1",), ("s1p2s2",)),
         "consecutive, ordered"),
        # a span from another source cannot be spliced in
        ((("s1p1s1", "foreign"), ("s1p1s2",), ("s1p1s3",), ("s1p2s1",), ("s1p2s2",)),
         "outside source"),
        # two groups sharing the same anchor
        ((("s1p1s1",), ("s1p1s1", "s1p1s2"), ("s1p1s3",), ("s1p2s1",), ("s1p2s2",)),
         "duplicate anchor"),
        # a non-empty span was omitted from the index
        ((("s1p1s1",), ("s1p1s2",), ("s1p1s3",), ("s1p2s1",)),
         "omitted"),
    ]
    for groups, message in cases:
        _assert_rejected(db, monkeypatch, _blocks("s1", *groups), message)


def test_group_validation_rejects_block_from_another_source(grouped_source, monkeypatch):
    db = grouped_source
    monkeypatch.setattr(indexer.structure, "analyze",
                        lambda pages: _blocks("s2", ("s1p1s1",)))
    with pytest.raises(RetrievalIndexError, match="source"):
        indexer.build(db, "c1", "s1", persist=False)


def test_index_rejects_invalid_stored_span_offsets(seeded):
    db = seeded
    _seed_source(db, "c1", "s1", ["有效正文内容。"])
    db.commit()
    span_id = db.execute("SELECT id FROM spans").fetchone()["id"]
    db.execute("UPDATE spans SET end=end+500 WHERE id=?", (span_id,))
    db.commit()
    with pytest.raises(RetrievalIndexError):
        indexer.build(db, "c1", "s1", persist=False)
    assert store.load(db, "c1", "s1") is None


# --------------------------------------------------------------------------
# 11. index construction never calls an external model
# --------------------------------------------------------------------------


def test_index_build_never_uses_network_or_model_calls(settings, monkeypatch):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_source(db, "c1", "s1", ["栈是一种遵循先入后出逻辑的线性数据结构。"])
        db.commit()

        import socket

        def blocked(*args, **kwargs):
            raise AssertionError("index build must not open a socket")

        monkeypatch.setattr(socket, "socket", blocked)
        blocks = indexer.build(db, "c1", "s1", persist=True)
        db.commit()
        assert blocks and store.load(db, "c1", "s1") == blocks
        assert db.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 0


def test_upload_with_legacy_engine_keeps_legacy_behavior_and_no_model_calls(client, settings, app):
    assert app.state.settings.retrieval_engine == "legacy"
    cid = client.post("/api/v1/courses", json={"title": "旧引擎", "mode": "custom"}).json()["id"]
    response = client.post(
        f"/api/v1/courses/{cid}/sources",
        files=cn_pdf("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"),
        data={"role": "textbook"},
    )
    assert response.status_code == 201
    assert set(response.json()) == {"source", "revision", "deduplicated", "warnings"}
    searched = client.get(f"/api/v1/courses/{cid}/search",
                          params={"q": "栈", "role": "textbook"}).json()
    assert searched["items"]
    assert all("score" not in item for item in searched["items"])
    assert app.state.gateway is None
    with closing(connect(settings)) as db:
        assert db.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 0
        # Legacy mode must not auto-build the V2 index.
        assert store.load(db, cid, response.json()["source"]["id"]) is None
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0


def _upload_cn_pdf(client, cid, text, **extra):
    response = client.post(
        f"/api/v1/courses/{cid}/sources",
        files=cn_pdf(text),
        data={"role": "textbook", **extra},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _new_course(client, title, mode="custom"):
    response = client.post("/api/v1/courses", json={"title": title, "mode": mode})
    assert response.status_code == 201, response.text
    return response.json()["id"]


# --------------------------------------------------------------------------
# 13. T04 round 2: legacy/v2 switch isolation, manual backfill independent
# --------------------------------------------------------------------------


def test_v2_upload_builds_index_and_legacy_upload_does_not(client, settings, app):
    assert app.state.settings.retrieval_engine == "legacy"
    cid = _new_course(client, "开关隔离")
    legacy = _upload_cn_pdf(client, cid, "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。")
    legacy_sid = legacy["source"]["id"]
    with closing(connect(settings)) as db:
        assert store.load(db, cid, legacy_sid) is None
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0

    app.state.settings.retrieval_engine = "v2"
    v2 = _upload_cn_pdf(client, cid, "5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。")
    v2_sid = v2["source"]["id"]
    with closing(connect(settings)) as db:
        blocks = store.load(db, cid, v2_sid)
        assert blocks and any(block.kind == "definition" for block in blocks)
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 1
        # The earlier legacy upload stays unindexed: the switch only affects new work.
        assert store.load(db, cid, legacy_sid) is None
        assert db.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 0


def test_legacy_demo_course_does_not_build_index_but_v2_demo_does(
        client, settings, app, monkeypatch):
    assert app.state.settings.retrieval_engine == "legacy"
    cid = _new_course(client, "旧样课", mode="demo")
    with closing(connect(settings)) as db:
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0
    # Demo seeding does not receive the request settings; it follows the same
    # configured engine (environment) as a real deployment.
    monkeypatch.setenv("RETRIEVAL_ENGINE", "v2")
    app.state.settings.retrieval_engine = "v2"
    cid2 = _new_course(client, "新样课", mode="demo")
    with closing(connect(settings)) as db:
        sources = db.execute(
            "SELECT id FROM sources WHERE course_id=? AND superseded_at IS NULL", (cid2,)
        ).fetchall()
        assert len(sources) == 3
        assert db.execute("SELECT count(*) FROM retrieval_sources WHERE source_id IN "
                          "(SELECT id FROM sources WHERE course_id=?)", (cid2,)).fetchone()[0] == 3
        for row in sources:
            assert store.load(db, cid2, row["id"]) is not None
        assert db.execute("SELECT count(*) FROM retrieval_sources WHERE source_id IN "
                          "(SELECT id FROM sources WHERE course_id=?)", (cid,)).fetchone()[0] == 0


def test_direct_insert_source_defaults_to_legacy_and_v2_builds(seeded):
    db = seeded
    _seed_course(db, "c1")
    legacy_sid = insert_source(db, "c1", "textbook", "旧", "text", "d1", 1, None,
                               ["栈是一种遵循先入后出逻辑的线性数据结构。"])
    db.commit()
    assert store.load(db, "c1", legacy_sid) is None
    v2_sid = insert_source(db, "c1", "textbook", "新", "text", "d2", 1, None,
                           ["队列是一种遵循先入先出规则的线性数据结构。"], engine="v2")
    db.commit()
    assert store.load(db, "c1", v2_sid)
    assert store.load(db, "c1", legacy_sid) is None
    assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 1


def test_manual_backfill_is_independent_of_engine_switch(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_course(db, "c1")
        _seed_source(db, "c1", "s-legacy", ["5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"])
        db.commit()
    # No RETRIEVAL_ENGINE is set for the subprocess: default legacy, yet the
    # explicit manual backfill must still index.
    proc, result = _run_backfill(settings.data_dir, "--apply")
    assert proc.returncode == 0, proc.stderr
    assert result["indexed"] == 1 and result["failed"] == 0
    with closing(connect(settings)) as db:
        assert store.load(db, "c1", "s-legacy")


# --------------------------------------------------------------------------
# 12. real textbook: isolated database upload matches T03's published counts
# --------------------------------------------------------------------------


@pytest.mark.skipif(not REAL_PDF.is_file(), reason="real chapter PDF not present locally")
def test_real_textbook_upload_index_counts(settings):
    from fastapi.testclient import TestClient
    from app.main import create_app

    settings.retrieval_engine = "v2"
    app = create_app(settings=settings)
    with TestClient(app, headers={"Origin": "http://testserver"}) as client:
        session = client.post("/api/v1/session")
        client.headers["X-CSRF-Token"] = session.json()["csrf_token"]
        from uuid import uuid4
        client.headers["Idempotency-Key"] = uuid4().hex
        cid = client.post("/api/v1/courses",
                          json={"title": "真实章节", "mode": "custom"}).json()["id"]
        content = REAL_PDF.read_bytes()
        result = client.post(
            f"/api/v1/courses/{cid}/sources",
            files={"file": ("chapter5.pdf", content, "application/pdf")},
            data={"role": "textbook"},
            headers={"Idempotency-Key": uuid4().hex},
        )
        assert result.status_code == 201, result.text
        sid = result.json()["source"]["id"]
        assert result.json()["source"]["page_count"] == 20

    with closing(connect(settings)) as db:
        pages = db.execute("SELECT count(*) FROM pages WHERE source_id=?", (sid,)).fetchone()[0]
        spans = db.execute(
            """SELECT count(*) FROM spans sp JOIN pages p ON p.id=sp.page_id
               WHERE p.source_id=?""", (sid,)).fetchone()[0]
        blocks = store.load(db, cid, sid)
        assert pages == 20
        assert spans == 626
        assert blocks is not None and len(blocks) == 591
        covered = {span_id for block in blocks for span_id in block.span_ids}
        assert len(covered) == 626
        positions = {}
        for row in db.execute(
            """SELECT sp.id, p.ordinal, sp.start
               FROM spans sp JOIN pages p ON p.id=sp.page_id
               WHERE p.source_id=? ORDER BY p.ordinal, sp.start""", (sid,)
        ):
            positions.setdefault(row["ordinal"], []).append(row["id"])
        page_index = {sid_: (ordinal, index)
                      for ordinal, ids in positions.items()
                      for index, sid_ in enumerate(ids)}
        for block in blocks:
            places = [page_index[s] for s in block.span_ids]
            assert len({ordinal for ordinal, _ in places}) == 1
            indices = [index for _, index in places]
            assert indices == list(range(indices[0], indices[0] + len(indices)))
        assert any(len(block.span_ids) == 2 and block.kind == "definition"
                   for block in blocks)
        stored = db.execute("SELECT count(*) FROM retrieval_sources WHERE source_id=?",
                            (sid,)).fetchone()[0]
        assert stored == 1


# --------------------------------------------------------------------------
# 14. T04 round 2: damaged index fault injection, cross-course members,
#     malformed JSON recovery (store + backfill)
# --------------------------------------------------------------------------


def _all_blocks_snapshot(db, sid):
    return [tuple(row) for row in db.execute(
        "SELECT anchor_span_id, position, span_ids_json, section_path_json, kind, "
        "terms_json, flags_json, confidence FROM retrieval_blocks WHERE source_id=? "
        "ORDER BY position", (sid,))]


def _backfill_source(settings, sid):
    proc, result = _run_backfill(settings.data_dir, "--source-id", sid, "--apply")
    return proc, result


def test_backfill_rebuilds_snapshot_with_unknown_span_member(settings):
    """P0-1: a member span that does not exist must not count as indexed."""
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_source(db, "c1", "s1", ["5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"])
        db.commit()
        indexer.build(db, "c1", "s1", persist=True)
        db.commit()
        clean = _all_blocks_snapshot(db, "s1")
        row = db.execute(
            "SELECT anchor_span_id, span_ids_json FROM retrieval_blocks "
            "WHERE source_id='s1' ORDER BY position LIMIT 1").fetchone()
        ids = json.loads(row["span_ids_json"])
        db.execute(
            "UPDATE retrieval_blocks SET span_ids_json=? "
            "WHERE source_id='s1' AND anchor_span_id=?",
            (json.dumps([*ids, "ghost-span-id"]), row["anchor_span_id"]))
        db.commit()
        assert store.load(db, "c1", "s1") is None

    proc, result = _backfill_source(settings, "s1")
    assert proc.returncode == 0, proc.stderr
    assert result["already_indexed"] == 0, result
    assert result["damaged_snapshots"] == 1
    assert result["indexed"] == 1 and result["failed"] == 0
    with closing(connect(settings)) as db:
        rebuilt = store.load(db, "c1", "s1")
        assert rebuilt and any(block.kind == "definition" for block in rebuilt)
        assert "ghost-span-id" not in {s for b in rebuilt for s in b.span_ids}
        assert _all_blocks_snapshot(db, "s1") == clean


def test_backfill_rebuilds_snapshot_with_cross_course_or_cross_source_member(settings):
    """P0-1: a member from another course/source is never accepted."""
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_source(db, "c1", "s1", ["5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"])
        _seed_source(db, "c1", "sib", ["同课另一份资料的正文。"])
        _seed_source(db, "c2", "foreign", ["另一门课程的正文。"])
        db.commit()
        indexer.build(db, "c1", "s1", persist=True)
        indexer.build(db, "c1", "sib", persist=True)
        indexer.build(db, "c2", "foreign", persist=True)
        db.commit()
        clean = _all_blocks_snapshot(db, "s1")
        foreign_span = db.execute(
            """SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id
               WHERE p.source_id='foreign' LIMIT 1""").fetchone()["id"]
        sibling_span = db.execute(
            """SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id
               WHERE p.source_id='sib' LIMIT 1""").fetchone()["id"]
        anchor = db.execute(
            "SELECT anchor_span_id FROM retrieval_blocks WHERE source_id='s1' "
            "ORDER BY position LIMIT 1").fetchone()["anchor_span_id"]
    for bad in (foreign_span, sibling_span):
        with closing(connect(settings)) as db:
            db.execute(
                "UPDATE retrieval_blocks SET span_ids_json=? "
                "WHERE source_id='s1' AND anchor_span_id=?",
                (json.dumps([anchor, bad]), anchor))
            db.commit()
            assert store.load(db, "c1", "s1") is None, bad
        proc, result = _backfill_source(settings, "s1")
        assert proc.returncode == 0, proc.stderr
        assert result["already_indexed"] == 0 and result["damaged_snapshots"] == 1
        assert result["indexed"] == 1
        with closing(connect(settings)) as db:
            assert _all_blocks_snapshot(db, "s1") == clean
    # Other courses' snapshots were never touched or mixed.
    with closing(connect(settings)) as db:
        assert store.load(db, "c2", "foreign")
        assert store.load(db, "c1", "sib")


def test_backfill_recovers_malformed_json_snapshot_without_raising(settings):
    """P0-2: corrupt member JSON is detected and rebuilt, not a JSONDecodeError."""
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_source(db, "c1", "s1", [
            "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。",
            "5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。",
        ])
        db.commit()
        indexer.build(db, "c1", "s1", persist=True)
        db.commit()
        clean = _all_blocks_snapshot(db, "s1")
        db.execute("UPDATE retrieval_blocks SET span_ids_json='[\"broken\"' "
                   "WHERE source_id='s1' AND position=0")
        db.commit()
        assert store.load(db, "c1", "s1") is None

    # Dry-run previews the rebuild and does not crash.
    proc, result = _run_backfill(settings.data_dir, "--source-id", "s1")
    assert proc.returncode == 0, proc.stderr
    assert result["would_index"] == 1 and result["damaged_snapshots"] == 1
    assert result["errors"] == {}
    proc, result = _backfill_source(settings, "s1")
    assert proc.returncode == 0, proc.stderr
    assert result["already_indexed"] == 0 and result["damaged_snapshots"] == 1
    assert result["indexed"] == 1 and result["failed"] == 0
    assert result["errors"] == {}
    with closing(connect(settings)) as db:
        rebuilt = store.load(db, "c1", "s1")
        assert rebuilt and any(block.kind == "definition" for block in rebuilt)
        assert _all_blocks_snapshot(db, "s1") == clean
        # Snapshot is clean again: a repeated run reports already indexed.
    proc, result = _backfill_source(settings, "s1")
    assert proc.returncode == 0, proc.stderr
    assert result["already_indexed"] == 1 and result["damaged_snapshots"] == 0


@pytest.mark.parametrize("column,payload", [
    ("span_ids_json", "{not json"),
    ("span_ids_json", "\"s1p1s1\""),
    ("span_ids_json", "[\"s1p1s1\", null]"),
    ("section_path_json", "{\"a\":1}"),
    ("terms_json", "[1,2]"),
    ("flags_json", "null"),
])
def test_backfill_recovers_each_malformed_json_column(settings, column, payload):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_source(db, "c1", "s1", ["5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"])
        db.commit()
        indexer.build(db, "c1", "s1", persist=True)
        db.commit()
        clean = _all_blocks_snapshot(db, "s1")
        db.execute(
            f"UPDATE retrieval_blocks SET {column}=? "
            "WHERE source_id='s1' AND position=0", (payload,))
        db.commit()
    proc, result = _backfill_source(settings, "s1")
    assert proc.returncode == 0, proc.stderr
    assert result["failed"] == 0 and result["errors"] == {}
    assert result["damaged_snapshots"] == 1 and result["indexed"] == 1
    with closing(connect(settings)) as db:
        assert store.load(db, "c1", "s1")
        assert _all_blocks_snapshot(db, "s1") == clean


def test_backfill_rebuilds_reversed_and_cross_page_member_groups(settings):
    init_db(settings)
    with closing(connect(settings)) as db:
        _seed_source(db, "c1", "s1", [
            "如图 5‑1 所示， 双向队列（deque）提\n"
            "供了更高的灵活性，允许在头部和尾部添加或删除元素。",
            "5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。",
        ])
        db.commit()
        indexer.build(db, "c1", "s1", persist=True)
        db.commit()
        clean = _all_blocks_snapshot(db, "s1")
        row = db.execute(
            "SELECT anchor_span_id, span_ids_json FROM retrieval_blocks "
            "WHERE source_id='s1' AND length(span_ids_json) > 12 ORDER BY position"
        ).fetchall()
        multi = [r for r in row if len(json.loads(r["span_ids_json"])) > 1]
        assert len(multi) == 1
        ids = json.loads(multi[0]["span_ids_json"])
        # Reversed order
        db.execute("UPDATE retrieval_blocks SET span_ids_json=? WHERE source_id='s1' "
                   "AND anchor_span_id=?",
                   (json.dumps(list(reversed(ids))), multi[0]["anchor_span_id"]))
        db.commit()
        assert store.load(db, "c1", "s1") is None
        proc, result = _backfill_source(settings, "s1")
        assert proc.returncode == 0 and result["indexed"] == 1
        with closing(connect(settings)) as db:
            assert _all_blocks_snapshot(db, "s1") == clean
            # Cross-page group (first span page 1, second span page 2)
            p1 = db.execute(
                """SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id
                   WHERE p.source_id='s1' AND p.ordinal=1 ORDER BY sp.start LIMIT 1"""
            ).fetchone()["id"]
            p2 = db.execute(
                """SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id
                   WHERE p.source_id='s1' AND p.ordinal=2 ORDER BY sp.start LIMIT 1"""
            ).fetchone()["id"]
            db.execute("UPDATE retrieval_blocks SET span_ids_json=? WHERE source_id='s1' "
                       "AND anchor_span_id=?",
                       (json.dumps([p1, p2]), multi[0]["anchor_span_id"]))
            db.commit()
            assert store.load(db, "c1", "s1") is None
        proc, result = _backfill_source(settings, "s1")
        assert proc.returncode == 0 and result["indexed"] == 1
        with closing(connect(settings)) as db:
            assert _all_blocks_snapshot(db, "s1") == clean


def test_damaged_snapshot_never_breaks_upload_or_legacy_search(client, settings, app):
    """Fault injection: corrupt snapshot rows do not break upload dedup or search."""
    app.state.settings.retrieval_engine = "v2"
    cid = _new_course(client, "损坏容错")
    payload = cn_pdf("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。")
    first = client.post(f"/api/v1/courses/{cid}/sources", files=payload,
                        data={"role": "textbook"})
    assert first.status_code == 201
    sid = first.json()["source"]["id"]
    with closing(connect(settings)) as db:
        db.execute("UPDATE retrieval_blocks SET span_ids_json='[\"broken\"' "
                   "WHERE source_id=?", (sid,))
        db.commit()
        assert store.load(db, cid, sid) is None
        blocks, status = store.load_with_status(db, cid, sid)
        assert blocks is None and status == "damaged"
    # Legacy search still answers from original spans.
    items = client.get(f"/api/v1/courses/{cid}/search",
                       params={"q": "先入后出", "role": "textbook"}).json()["items"]
    assert items and "先入后出" in items[0]["quote"]
    # Duplicate upload is still deduplicated and does not rebuild or crash.
    second = client.post(f"/api/v1/courses/{cid}/sources", files=payload,
                         data={"role": "textbook"})
    assert second.status_code == 200 and second.json()["deduplicated"] is True
    # Manual backfill repairs the damaged snapshot from original text.
    proc, result = _backfill_source(settings, sid)
    assert proc.returncode == 0, proc.stderr
    assert result["indexed"] == 1 and result["damaged_snapshots"] == 1
    with closing(connect(settings)) as db:
        assert store.load(db, cid, sid)


def test_legacy_upload_with_network_blocked_still_never_indexes(client, settings, app, monkeypatch):
    """Legacy path must not touch the indexer at all."""
    assert app.state.settings.retrieval_engine == "legacy"

    def forbidden(*args, **kwargs):
        raise AssertionError("legacy upload must not call the V2 indexer")

    monkeypatch.setattr(indexer, "build", forbidden)
    cid = _new_course(client, "旧引擎不建库")
    body = _upload_cn_pdf(client, cid, "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。")
    assert body["warnings"] == []
    with closing(connect(settings)) as db:
        assert store.load(db, cid, body["source"]["id"]) is None
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
