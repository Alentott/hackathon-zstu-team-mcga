"""T05 integration acceptance after merging T02 final query fixes and T04 indexer.

Covers the four integration defects from the T05 review:

* P0-1  status-aware index statistics (damaged snapshot vs damaged block);
* P0-2  one retrieval-engine configuration source (app Settings, per app);
* P0-3  no silent downgrade to legacy when V2 was explicitly selected;
* P1    /search limit counts single Evidence rows while evidence groups stay
        whole (a group is emitted complete or skipped, never truncated).

The real-chapter tests use the actual upload API with the production T04
indexer on an isolated temporary database in test mode (no model calls).
"""

from __future__ import annotations

import json
import os
import statistics
import time
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas as pdf_canvas

from app.db import connect, init_db
from app.main import create_app
from app.services import search as search_service
from app.services.retrieval import engine, indexer, store
from app.services.retrieval.types import Block
from app.settings import Settings

REAL_PDF = Path(os.environ.get("TRACE_T05_PDF", "")) if os.environ.get("TRACE_T05_PDF") else Path(
    Path.home() / "Downloads" / "Hello算法-第5章-栈与队列-v1.3.0.pdf")
needs_pdf = pytest.mark.skipif(not REAL_PDF.is_file(), reason="real chapter PDF not present")

_FONT_READY = False


def _register_font():
    global _FONT_READY
    if not _FONT_READY:
        try:
            pdfmetrics.getFont("STSong-Light")
        except KeyError:
            pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        _FONT_READY = True


def cn_pdf(*pages: str):
    """Real text PDF, one page per argument, CJK CID font (no external font)."""
    _register_font()
    output = BytesIO()
    pdf = pdf_canvas.Canvas(output)
    for text in pages:
        if text:
            pdf.setFont("STSong-Light", 11)
            y = 790
            for line in text.split("\n"):
                if line:
                    pdf.drawString(40, y, line)
                y -= 18
        pdf.showPage()
    pdf.save()
    return {"file": ("chapter.pdf", output.getvalue(), "application/pdf")}


@contextmanager
def app_client(data_dir, engine_mode="legacy"):
    """An isolated app instance configured like a real deployment."""
    settings = Settings(app_mode="test", data_dir=data_dir, retrieval_engine=engine_mode)
    application = create_app(settings=settings)
    with TestClient(application, headers={"Origin": "http://testserver"}) as client:
        session = client.post("/api/v1/session")
        assert session.status_code in (200, 201), session.text
        client.headers["X-CSRF-Token"] = session.json()["csrf_token"]

        def add_key(request):
            if request.method == "POST" and "Idempotency-Key" not in request.headers:
                request.headers["Idempotency-Key"] = str(uuid4())

        client.event_hooks["request"].append(add_key)
        yield client, application, settings


def _new_course(client, title="集成"):
    response = client.post("/api/v1/courses", json={"title": title, "mode": "custom"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _upload(client, cid, payload, role="textbook", **extra):
    response = client.post(
        f"/api/v1/courses/{cid}/sources",
        files=payload,
        data={"role": role, **extra},
        headers={"Idempotency-Key": uuid4().hex},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _question(settings, cid, question, intent="explain", role="textbook"):
    """Direct engine call (the interface T06 consumes), with diagnostics."""
    with closing(connect(settings)) as db:
        query = engine.prepare(db, cid, question, intent)
        trace, stats = [], {}
        hits = engine.retrieve(db, cid, query, role=role, per_subject=8,
                               trace=trace, stats=stats)
    return query, hits, trace, stats


def _page_of(settings, span_id):
    with closing(connect(settings)) as db:
        row = db.execute(
            """SELECT p.pdf_page, p.ordinal, p.text, sp.start, sp.end
               FROM spans sp JOIN pages p ON p.id=sp.page_id WHERE sp.id=?""",
            (span_id,)).fetchone()
    return row["pdf_page"], row["text"][row["start"]:row["end"]]


def _quote(settings, hit):
    return "".join(_page_of(settings, sid)[1] for sid in hit.block.span_ids)


def _pages(settings, hits):
    return [_page_of(settings, hit.block.span_ids[0])[0] for hit in hits]


# --------------------------------------------------------------------------
# P0-1  damaged snapshot vs damaged block statistics
# --------------------------------------------------------------------------

CROSS_LINE = ("5.3 双向队列\n如图 5‑7 所示， 双向队列（double-ended queue）提\n"
              "供了更高的灵活性，允许在头部和尾部执行元素的添加或删除操作。")


def _seed_db(settings):
    init_db(settings)
    db = connect(settings)
    db.execute("INSERT OR IGNORE INTO sessions(id,token_hash,csrf_hash,expires_at) "
               "VALUES ('sess','t','c','2999-01-01T00:00:00.000Z')")
    db.execute("INSERT OR IGNORE INTO courses(id,session_id,title,mode) VALUES (?,?,?,?)",
               ("c1", "sess", "课程", "custom"))
    db.execute("INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,"
               "page_count,superseded_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
               ("s1", "c1", "textbook", "资料", "text", "sha", 1, None, 1, None))
    text = CROSS_LINE
    db.execute("INSERT INTO pages(id,source_id,ordinal,pdf_page,text,parse_state) "
               "VALUES ('p1','s1',1,1,?, 'ok')", (text,))
    spans = []
    index = 0
    for n, line in enumerate(text.split("\n")):
        db.execute("INSERT INTO spans(id,page_id,start,end,norm_for_search) VALUES (?,?,?,?,?)",
                   (f"sp{n}", "p1", index, index + len(line), line.lower()))
        spans.append((f"sp{n}", index, index + len(line)))
        index += len(line) + 1
    db.commit()
    indexer.build(db, "c1", "s1", persist=True)
    db.commit()
    return db


def _reverse_multi_span(db, source_id=None, expected=1):
    sql = "SELECT anchor_span_id, span_ids_json FROM retrieval_blocks"
    params = ()
    if source_id is not None:
        sql += " WHERE source_id=?"
        params = (source_id,)
    rows = db.execute(sql, params).fetchall()
    tampered = 0
    for row in rows:
        ids = json.loads(row["span_ids_json"])
        if len(ids) > 1:
            db.execute("UPDATE retrieval_blocks SET span_ids_json=? WHERE anchor_span_id=?",
                       (json.dumps(list(reversed(ids))), row["anchor_span_id"]))
            tampered += 1
    db.commit()
    assert tampered == expected


def _persisted(db):
    return [tuple(row) for row in db.execute(
        "SELECT anchor_span_id, span_ids_json FROM retrieval_blocks ORDER BY anchor_span_id")]


def test_p0_damaged_snapshot_stats_without_and_with_real_builder(tmp_path):
    settings = Settings(app_mode="test", data_dir=tmp_path, retrieval_engine="v2")
    db = _seed_db(settings)
    try:
        _reverse_multi_span(db)
        assert store.load_with_status(db, "c1", "s1") == (None, "damaged")
        before = _persisted(db)

        # No builder available: damaged snapshot counted once, no damaged block
        # reaches the retrieval layer, nothing damaged is ever quoted.
        import app.services.retrieval.engine as engine_module
        original_build_inline = indexer.build_inline
        indexer.build_inline = lambda *a, **k: None
        try:
            query = engine.prepare(db, "c1", "什么是双向队列", "explain")
            stats = {}
            hits = engine.retrieve(db, "c1", query, per_subject=8, stats=stats)
        finally:
            indexer.build_inline = original_build_inline
        assert stats["damaged_snapshots"] == 1
        assert stats["damaged_blocks"] == 0
        assert stats["inline_sources"] == []
        assert stats["needs_backfill"] == ["s1"]
        assert stats["indexed_sources"] == 0
        for hit in hits:
            assert "供了更高的灵活性" not in "".join(
                db.execute("SELECT substr(p.text, sp.start+1, sp.end-sp.start) FROM spans sp "
                           "JOIN pages p ON p.id=sp.page_id WHERE sp.id=?",
                           (sid,)).fetchone()[0] for sid in hit.block.span_ids)
        assert all(hit.block.kind != "definition" for hit in hits)

        # Real T04 inline builder recovers the clean two-span group in memory;
        # persisted rows are untouched.
        query = engine.prepare(db, "c1", "什么是双向队列", "explain")
        stats = {}
        rebuilt = engine.retrieve(db, "c1", query, per_subject=8, stats=stats)
        assert rebuilt and rebuilt[0].block.kind == "definition"
        assert len(rebuilt[0].block.span_ids) == 2
        first = db.execute("SELECT substr(p.text, sp.start+1, sp.end-sp.start) FROM spans sp "
                           "JOIN pages p ON p.id=sp.page_id WHERE sp.id=?",
                           (rebuilt[0].block.span_ids[0],)).fetchone()[0]
        second = db.execute("SELECT substr(p.text, sp.start+1, sp.end-sp.start) FROM spans sp "
                            "JOIN pages p ON p.id=sp.page_id WHERE sp.id=?",
                            (rebuilt[0].block.span_ids[1],)).fetchone()[0]
        assert first.endswith("提") and second.startswith("供了")
        assert stats["damaged_snapshots"] == 1
        assert stats["damaged_blocks"] == 0
        assert stats["inline_sources"] == ["s1"]
        assert stats["needs_backfill"] == []
        assert stats["indexed_sources"] == 1
        assert _persisted(db) == before
    finally:
        db.close()


def test_p0_retrieval_layer_detected_damaged_block_is_counted_and_repaired(tmp_path):
    """A block that loads 'ok' but breaks group validity is caught by T05."""
    settings = Settings(app_mode="test", data_dir=tmp_path, retrieval_engine="v2")
    db = _seed_db(settings)
    try:
        clean = store.load(db, "c1", "s1")
        bad = tuple(
            Block(block.source_id, tuple(reversed(block.span_ids)), block.section_path,
                  block.kind, block.terms, block.flags, block.confidence)
            if len(block.span_ids) > 1 else block
            for block in clean)
        before = _persisted(db)
        original = engine.store.load_with_status

        def fake_load(db_, cid_, source_id):
            return bad, "ok"

        engine.store.load_with_status = fake_load
        try:
            query = engine.prepare(db, "c1", "什么是双向队列", "explain")
            stats = {}
            hits = engine.retrieve(db, "c1", query, per_subject=8, stats=stats)
        finally:
            engine.store.load_with_status = original
        # Loaded snapshot was status ok, so damaged_snapshots is 0; the group
        # validity check finds 1 broken group and replaces it in memory.
        assert stats["damaged_snapshots"] == 0
        assert stats["damaged_blocks"] == 1
        assert stats["inline_sources"] == ["s1"]
        assert stats["indexed_sources"] == 1
        assert hits and hits[0].block.kind == "definition"
        assert len(hits[0].block.span_ids) == 2
        assert _persisted(db) == before

        # Without a builder the broken group is dropped, never quoted.
        engine.store.load_with_status = fake_load
        indexer_build = indexer.build_inline
        indexer.build_inline = lambda *a, **k: None
        try:
            query = engine.prepare(db, "c1", "什么是双向队列", "explain")
            stats = {}
            hits = engine.retrieve(db, "c1", query, per_subject=8, stats=stats)
        finally:
            engine.store.load_with_status = original
            indexer.build_inline = indexer_build
        assert stats["damaged_blocks"] == 1
        assert stats["damaged_snapshots"] == 0
        assert stats["needs_backfill"] == ["s1"]
        # Valid single-span groups from the same source are still usable.
        assert stats["indexed_sources"] == 1
        assert all(hit.block.kind != "definition" for hit in hits)

        # When every loaded group is broken and no builder exists, the source
        # is unusable: not counted and no evidence returned.
        broken_only = tuple(block for block in bad if len(block.span_ids) > 1)

        def fake_broken_only(db_, cid_, source_id):
            return broken_only, "ok"

        engine.store.load_with_status = fake_broken_only
        indexer.build_inline = lambda *a, **k: None
        try:
            query = engine.prepare(db, "c1", "什么是双向队列", "explain")
            stats = {}
            hits = engine.retrieve(db, "c1", query, per_subject=8, stats=stats)
        finally:
            engine.store.load_with_status = original
            indexer.build_inline = indexer_build
        assert stats["damaged_blocks"] == 1
        assert stats["damaged_snapshots"] == 0
        assert stats["needs_backfill"] == ["s1"]
        assert stats["indexed_sources"] == 0
        assert hits == ()
    finally:
        db.close()


# --------------------------------------------------------------------------
# P0-2  one configuration source: app Settings, isolated per app
# --------------------------------------------------------------------------

def test_p0_route_reads_app_settings_not_process_env(monkeypatch, tmp_path):
    calls = {"v2": 0, "legacy": 0}
    real_v2 = search_service._v2_search
    real_rank = search_service._rank

    def counted_v2(*args, **kwargs):
        calls["v2"] += 1
        return real_v2(*args, **kwargs)

    def counted_rank(*args, **kwargs):
        calls["legacy"] += 1
        return real_rank(*args, **kwargs)

    # Patching module globals is seen by the already-imported route handler.
    monkeypatch.setattr(search_service, "_v2_search", counted_v2)
    monkeypatch.setattr(search_service, "_rank", counted_rank)

    # Conflict 1: process env says legacy, app Settings says v2 -> V2 runs.
    monkeypatch.setenv("RETRIEVAL_ENGINE", "legacy")
    with app_client(tmp_path / "a", "v2") as (client, app, settings):
        cid = _new_course(client, "冲突一")
        _upload(client, cid, cn_pdf("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"))
        before_v2, before_legacy = calls["v2"], calls["legacy"]
        response = client.get(f"/api/v1/courses/{cid}/search",
                              params={"q": "先入后出", "role": "textbook"})
        assert response.status_code == 200
        assert response.json()["items"]
        assert calls["v2"] == before_v2 + 1
        assert calls["legacy"] == before_legacy

    # Conflict 2: process env says v2, app Settings says legacy -> legacy runs.
    monkeypatch.setenv("RETRIEVAL_ENGINE", "v2")
    with app_client(tmp_path / "b", "legacy") as (client, app, settings):
        cid = _new_course(client, "冲突二")
        _upload(client, cid, cn_pdf("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"))
        # Legacy upload did not persist a V2 snapshot.
        with closing(connect(settings)) as db:
            assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
        before_v2, before_legacy = calls["v2"], calls["legacy"]
        response = client.get(f"/api/v1/courses/{cid}/search",
                              params={"q": "先入后出", "role": "textbook"})
        assert response.status_code == 200 and response.json()["items"]
        assert calls["legacy"] == before_legacy + 1
        assert calls["v2"] == before_v2

    # Unknown query parameter cannot switch engines.
    monkeypatch.setenv("RETRIEVAL_ENGINE", "legacy")
    with app_client(tmp_path / "c", "v2") as (client, app, settings):
        cid = _new_course(client, "参数")
        _upload(client, cid, cn_pdf("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"))
        before_v2, before_legacy = calls["v2"], calls["legacy"]
        client.get(f"/api/v1/courses/{cid}/search",
                   params={"q": "先入后出", "engine": "legacy"})
        assert calls["v2"] == before_v2 + 1
        assert calls["legacy"] == before_legacy


def test_p0_two_apps_in_one_process_do_not_share_engine_mode(monkeypatch, tmp_path):
    calls = {"v2": 0, "legacy": 0}
    real_v2 = search_service._v2_search
    real_rank = search_service._rank

    def counted_v2(*args, **kwargs):
        calls["v2"] += 1
        return real_v2(*args, **kwargs)

    def counted_rank(*args, **kwargs):
        calls["legacy"] += 1
        return real_rank(*args, **kwargs)

    monkeypatch.setattr(search_service, "_v2_search", counted_v2)
    monkeypatch.setattr(search_service, "_rank", counted_rank)
    monkeypatch.setenv("RETRIEVAL_ENGINE", "v2")

    with app_client(tmp_path / "v2app", "v2") as (client_v2, _, settings_v2), \
            app_client(tmp_path / "legacyapp", "legacy") as (client_legacy, _, settings_legacy):
        cid_v2 = _new_course(client_v2, "V2")
        _upload(client_v2, cid_v2, cn_pdf("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"))
        cid_legacy = _new_course(client_legacy, "旧")
        _upload(client_legacy, cid_legacy,
                cn_pdf("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"))

        before_v2, before_legacy = calls["v2"], calls["legacy"]
        for _ in range(3):
            from_v2 = client_v2.get(f"/api/v1/courses/{cid_v2}/search",
                                    params={"q": "先入后出", "role": "textbook"})
            from_legacy = client_legacy.get(f"/api/v1/courses/{cid_legacy}/search",
                                            params={"q": "先入后出", "role": "textbook"})
            assert from_v2.status_code == 200 and from_v2.json()["items"]
            assert from_legacy.status_code == 200 and from_legacy.json()["items"]
        assert calls["v2"] == before_v2 + 3
        assert calls["legacy"] == before_legacy + 3


def test_p0_direct_search_keeps_explicit_engine_precedence(monkeypatch, tmp_path):
    settings = Settings(app_mode="test", data_dir=tmp_path / "direct", retrieval_engine="legacy")
    db = _seed_small(settings, persist=False)
    try:
        # No snapshot: explicit v2 must go through V2 (in-memory build), not legacy.
        monkeypatch.setenv("RETRIEVAL_ENGINE", "legacy")
        items = search_service.search(db, "c1", "先入后出", role="textbook", limit=2,
                                      engine="v2")
        assert items and "先入后出" in items[0]["quote"]
        assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
        # Explicit legacy wins over env=v2.
        monkeypatch.setenv("RETRIEVAL_ENGINE", "v2")
        legacy = search_service.search(db, "c1", "先入后出", role="textbook", limit=2,
                                       engine="legacy")
        assert legacy and "先入后出" in legacy[0]["quote"]
        # No explicit engine: documented direct-call default still reads env.
        v2_env = search_service.search(db, "c1", "先入后出", role="textbook", limit=2)
        assert v2_env
    finally:
        db.close()


# --------------------------------------------------------------------------
# P0-3  no silent downgrade for explicit V2
# --------------------------------------------------------------------------

# A single page with a cross-line definition (2-span group "…数据结" + "构。").
DEFAULT_PAGE = "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结\n构。"


def _seed_small(settings, cid="c1", persist=True, source_ids=("s1",), texts=None,
                version=1, page_lists=None):
    """Seed small sources; ``page_lists`` per source overrides the default pages."""
    init_db(settings)
    db = connect(settings)
    db.execute("INSERT OR IGNORE INTO sessions(id,token_hash,csrf_hash,expires_at) "
               "VALUES ('sess','t','c','2999-01-01T00:00:00.000Z')")
    db.execute("INSERT OR IGNORE INTO courses(id,session_id,title,mode) VALUES (?,?,?,?)",
               (cid, "sess", f"课程{cid}", "custom"))
    for source_id in source_ids:
        if page_lists is not None:
            pages = page_lists[source_id]
        elif texts is not None:
            pages = list(texts)
        else:
            pages = [DEFAULT_PAGE]
        db.execute("INSERT INTO sources(id,course_id,role,name,kind,sha256,version,"
                   "storage_key,page_count,superseded_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (source_id, cid, "textbook", f"资料{source_id}", "text", f"sha-{source_id}",
                    version, None, len(pages), None))
        from app.services.ingest import ranges
        for ordinal, text in enumerate(pages, 1):
            pid = f"{source_id}-p{ordinal}"
            db.execute("INSERT INTO pages(id,source_id,ordinal,pdf_page,text,parse_state) "
                       "VALUES (?,?,?,?,?, 'ok')", (pid, source_id, ordinal, ordinal, text))
            for n, (a, b) in enumerate(ranges(text, "textbook")):
                db.execute("INSERT INTO spans(id,page_id,start,end,norm_for_search) "
                           "VALUES (?,?,?,?,?)", (f"{source_id}-sp{ordinal}-{n}", pid, a, b,
                                                  text[a:b]))
        db.commit()
        if persist:
            indexer.build(db, cid, source_id, persist=True)
            db.commit()
    return db


def _forbid_legacy(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("explicit V2 must never call the legacy ranker")
    monkeypatch.setattr(search_service, "_rank", forbidden)
    monkeypatch.setattr(search_service, "_practice_matches", forbidden)


def test_p0_missing_damaged_stale_unsupported_rebuild_without_persisting(monkeypatch):
    import tempfile
    for scenario in ("missing", "stale", "unsupported", "damaged"):
        settings = Settings(app_mode="test", data_dir=Path(tempfile.mkdtemp(prefix="t05-p03-")),
                            retrieval_engine="v2")
        db = _seed_small(settings, persist=(scenario == "damaged"))
        try:
            if scenario == "missing":
                db.execute("DELETE FROM retrieval_blocks")
                db.execute("DELETE FROM retrieval_sources")
            elif scenario == "stale":
                db.execute("UPDATE sources SET version=2 WHERE id='s1'")
            elif scenario == "unsupported":
                db.execute("UPDATE retrieval_sources SET index_version=99 WHERE source_id='s1'")
            else:
                _reverse_multi_span(db)
            db.commit()
            _forbid_legacy(monkeypatch)
            items = search_service.search(db, "c1", "先入后出", role="textbook", limit=2,
                                          engine="v2")
            assert items, scenario
            assert "先入后出" in items[0]["quote"], scenario
            # Query-time recovery never writes an index.
            assert db.execute("SELECT count(*) FROM retrieval_sources WHERE source_id='s1' "
                              "AND source_version=1").fetchone()[0] == (
                1 if scenario == "damaged" else 0), scenario
            if scenario == "damaged":
                assert store.load_with_status(db, "c1", "s1") == (None, "damaged")
        finally:
            db.close()


def test_p0_over_limit_and_valid_empty_return_empty_never_downgrade(monkeypatch):
    import tempfile
    # Over limit: build_inline returns None -> empty result, backfill hint.
    settings = Settings(app_mode="test", data_dir=Path(tempfile.mkdtemp(prefix="t05-limit-")),
                        retrieval_engine="v2")
    db = _seed_small(settings, persist=False)
    try:
        _forbid_legacy(monkeypatch)
        original = indexer.build_inline
        indexer.build_inline = lambda *a, **k: None
        try:
            stats = {}
            query = engine.prepare(db, "c1", "什么是栈", "explain")
            hits = engine.retrieve(db, "c1", query, stats=stats)
            assert hits == ()
            assert stats["needs_backfill"] == ["s1"]
            assert stats["indexed_sources"] == 0
            assert store.load(db, "c1", "s1") is None
            items = search_service.search(db, "c1", "先入后出", role="textbook", limit=4,
                                          engine="v2")
            assert items == []
        finally:
            indexer.build_inline = original
    finally:
        db.close()

    # Valid empty snapshot: no rebuild, no fabricated evidence, no downgrade.
    settings2 = Settings(app_mode="test", data_dir=Path(tempfile.mkdtemp(prefix="t05-empty-")),
                         retrieval_engine="v2")
    db2 = _seed_small(settings2, persist=False)
    try:
        store.replace(db2, "c1", "s1", 1, ())
        db2.commit()
        calls = []
        original = indexer.build_inline
        indexer.build_inline = lambda *a, **k: (calls.append(a), None)[1]
        try:
            _forbid_legacy(monkeypatch)
            query = engine.prepare(db2, "c1", "什么是栈", "explain")
            stats = {}
            hits = engine.retrieve(db2, "c1", query, stats=stats)
            assert hits == () and stats["indexed_sources"] == 1 and calls == []
            items = search_service.search(db2, "c1", "先入后出", role="textbook", limit=4,
                                          engine="v2")
            assert items == [] and calls == []
        finally:
            indexer.build_inline = original
    finally:
        db2.close()


def test_p0_multi_source_partial_failure_keeps_other_source_results(monkeypatch):
    import tempfile
    settings = Settings(app_mode="test", data_dir=Path(tempfile.mkdtemp(prefix="t05-multi-")),
                        retrieval_engine="v2")
    db = _seed_small(settings, persist=True, source_ids=("s1", "s2"),
                     page_lists={"s1": [DEFAULT_PAGE], "s2": [DEFAULT_PAGE]})
    try:
        # Damage s2 only; s1 keeps its valid snapshot.
        _reverse_multi_span(db, source_id="s2")
        original = indexer.build_inline

        def fail_for_s2(db_, cid_, source_id, **kwargs):
            if source_id == "s2":
                return None
            return original(db_, cid_, source_id, **kwargs)

        indexer.build_inline = fail_for_s2
        try:
            _forbid_legacy(monkeypatch)
            query = engine.prepare(db, "c1", "什么是栈", "explain")
            stats = {}
            hits = engine.retrieve(db, "c1", query, stats=stats)
            assert hits and "先入后出" in _quote(settings, hits[0])
            assert stats["damaged_snapshots"] == 1
            assert stats["needs_backfill"] == ["s2"]
            assert stats["indexed_sources"] == 1
            items = search_service.search(db, "c1", "先入后出", role="textbook", limit=2,
                                          engine="v2")
            assert items and items[0]["source_id"] == "s1"
        finally:
            indexer.build_inline = original
    finally:
        db.close()


def test_p0_database_failure_is_not_swallowed(monkeypatch):
    import sqlite3
    import tempfile
    settings = Settings(app_mode="test", data_dir=Path(tempfile.mkdtemp(prefix="t05-dberr-")),
                        retrieval_engine="v2")
    db = _seed_small(settings, persist=False)
    try:
        def boom(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        original = indexer.build_inline
        indexer.build_inline = boom
        try:
            with pytest.raises(sqlite3.OperationalError):
                search_service.search(db, "c1", "先入后出", role="textbook", limit=2, engine="v2")
        finally:
            indexer.build_inline = original
    finally:
        db.close()


def test_p0_query_never_crosses_course_or_reads_other_index(monkeypatch):
    import tempfile
    data_dir = Path(tempfile.mkdtemp(prefix="t05-cross-"))
    settings = Settings(app_mode="test", data_dir=data_dir, retrieval_engine="v2")
    db = _seed_small(settings, cid="c1", persist=False)
    try:
        # c2 has an indexed copy with a different source id.
        db.execute("INSERT INTO sessions(id,token_hash,csrf_hash,expires_at) "
                   "VALUES ('sess2','t2','c','2999-01-01T00:00:00.000Z')")
        db.execute("INSERT INTO courses(id,session_id,title,mode) VALUES ('c2','sess2','二','custom')")
        db.execute("INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,"
                   "page_count,superseded_at) VALUES ('o1','c2','textbook','别课','text','sha-o',"
                   "1,NULL,1,NULL)")
        other_text = "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"
        db.execute("INSERT INTO pages(id,source_id,ordinal,pdf_page,text,parse_state) "
                   "VALUES ('op1','o1',1,1,?,'ok')", (other_text,))
        pos = 0
        for n, line in enumerate(other_text.split("\n")):
            db.execute("INSERT INTO spans(id,page_id,start,end,norm_for_search) VALUES "
                       "(?,?,?,?,?)", (f"osp{n}", "op1", pos, pos + len(line), line))
            pos += len(line) + 1
        db.commit()
        indexer.build(db, "c2", "o1", persist=True)
        db.commit()
        calls = []
        original = indexer.build_inline

        def record(db_, cid_, source_id, **kwargs):
            calls.append((cid_, source_id))
            return original(db_, cid_, source_id, **kwargs)

        indexer.build_inline = record
        try:
            stats = {}
            query = engine.prepare(db, "c1", "什么是栈", "explain")
            hits = engine.retrieve(db, "c1", query, stats=stats)
            assert hits and all(hit.block.source_id == "s1" for hit in hits)
            assert calls == [("c1", "s1")]
            assert stats["sources"] == 1 and stats["indexed_sources"] == 1
            # c2 still reads its own persisted snapshot and rebuilds nothing.
            calls.clear()
            query2 = engine.prepare(db, "c2", "什么是栈", "explain")
            stats2 = {}
            hits2 = engine.retrieve(db, "c2", query2, stats=stats2)
            assert hits2 and all(hit.block.source_id == "o1" for hit in hits2)
            assert calls == [] and stats2["inline_sources"] == []
            assert store.load(db, "c1", "o1") is None
        finally:
            indexer.build_inline = original
    finally:
        db.close()


# --------------------------------------------------------------------------
# P1  /search limit, dedupe, complete groups
# --------------------------------------------------------------------------

def _seed_limit_corpus(data_dir, *, cross_line=True, compare=False):
    """a single or two-subject corpus with one cross-line definition + bodies."""
    settings = Settings(app_mode="test", data_dir=data_dir, retrieval_engine="v2")
    init_db(settings)
    db = connect(settings)
    db.execute("INSERT OR IGNORE INTO sessions(id,token_hash,csrf_hash,expires_at) "
               "VALUES ('sess','t','c','2999-01-01T00:00:00.000Z')")
    db.execute("INSERT OR IGNORE INTO courses(id,session_id,title,mode) VALUES ('c1','sess','课','custom')")
    from app.services.ingest import ranges

    pages = []
    if compare:
        pages += [
            "5.1 栈\n栈（stack）是一种遵循先入后出逻辑的线性数据结构。",
            "5.1.1 栈的补充\n栈只能从栈顶操作。",
            "5.2 队列\n队列（queue）是一种遵循先入先出规则的线性数据结构。",
            "5.2.1 队列的补充\n队列从队尾进入、从队首离开。",
        ]
    else:
        if cross_line:
            pages.append("5.3 双向队列\n如图 5‑7 所示， 双向队列（double-ended queue）提\n"
                         "供了更高的灵活性，允许在头部和尾部执行元素的添加或删除操作。")
        pages += [
            "5.3.1 双向队列常用操作\n双向队列的常用操作如表所示。",
            "5.3.2 双向队列应用\n双向队列可用于撤销操作。",
        ]
    db.execute("INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,"
               "page_count,superseded_at) VALUES ('s1','c1','textbook','书','text','sha',1,"
               "NULL,?,NULL)", (len(pages),))
    for ordinal, text in enumerate(pages, 1):
        pid = f"p{ordinal}"
        db.execute("INSERT INTO pages(id,source_id,ordinal,pdf_page,text,parse_state) "
                   "VALUES (?,?,?,?,?,'ok')", (pid, "s1", ordinal, ordinal, text))
        for n, (a, b) in enumerate(ranges(text, "textbook")):
            db.execute("INSERT INTO spans(id,page_id,start,end,norm_for_search) "
                       "VALUES (?,?,?,?,?)", (f"sp-{ordinal}-{n}", pid, a, b, text[a:b]))
    db.commit()
    indexer.build(db, "c1", "s1", persist=True)
    db.commit()
    return settings, db


def test_p1_limit_cross_line_group_whole_or_skipped(tmp_path):
    settings, db = _seed_limit_corpus(tmp_path / "limit")
    try:
        q, hits, _, _ = _question(settings, "c1", "什么是双向队列", "explain")
        assert hits and len(hits[0].block.span_ids) == 2
        definition_ids = list(hits[0].block.span_ids)
        seen_for = {}
        for limit in (1, 2, 3, 4, 12):
            items = search_service.search(db, "c1", "双向队列", role="textbook",
                                          limit=limit, engine="v2")
            assert len(items) <= limit
            ids = [item["id"] for item in items]
            assert len(ids) == len(set(ids)), "no duplicate Evidence IDs"
            for item in items:
                assert set(item) == {"id", "source_id", "name", "role", "version", "ordinal",
                                     "pdf_page", "printed_label", "start", "end", "quote"}
            # A cross-line definition never arrives as a single truncated half.
            assert not (set(ids) & set(definition_ids)) or (
                set(definition_ids).issubset(ids))
            if limit >= 2:
                assert ids[:2] == definition_ids
                assert items[0]["quote"].endswith("提")
                assert items[1]["quote"].startswith("供了")
            if limit == 1:
                # The two-span leading group is skipped; a complete single-span
                # group that fits is returned instead.
                assert len(items) == 1
                assert ids[0] not in definition_ids
            seen_for[limit] = ids
        assert seen_for[2][:2] == definition_ids
        assert seen_for[3][:2] == definition_ids
        assert seen_for[12][:2] == definition_ids
    finally:
        db.close()


def test_p1_limit_compare_double_subject_interleaved_and_bounded(tmp_path):
    settings, db = _seed_limit_corpus(tmp_path / "compare", compare=True)
    try:
        q, hits, _, _ = _question(settings, "c1", "比较栈与普通队列", "compare")
        assert {h.subject_index for h in hits} == {0, 1}
        for limit in (1, 2, 3, 4, 12):
            items = search_service.search(db, "c1", "比较栈与普通队列", role="textbook",
                                          limit=limit, engine="v2")
            assert len(items) <= limit
            ids = [item["id"] for item in items]
            assert len(ids) == len(set(ids))
            for item in items:
                assert set(item) == {"id", "source_id", "name", "role", "version", "ordinal",
                                     "pdf_page", "printed_label", "start", "end", "quote"}
            if limit >= 2:
                pages = {item["pdf_page"] for item in items[:2]}
                assert pages == {1, 3}, (limit, pages)
                assert "先入后出" in items[0]["quote"] and "先入先出" in items[1]["quote"]
            else:
                assert len(items) == 1
    finally:
        db.close()


def test_p1_shared_member_group_is_not_emitted_as_partial_answer(tmp_path):
    """Two groups sharing a span: the second is not emitted as a fragment."""
    settings = Settings(app_mode="test", data_dir=tmp_path / "shared", retrieval_engine="v2")
    init_db(settings)
    db = connect(settings)
    try:
        db.execute("INSERT INTO sessions(id,token_hash,csrf_hash,expires_at) "
                   "VALUES ('sess','t','c','2999-01-01T00:00:00.000Z')")
        db.execute("INSERT INTO courses(id,session_id,title,mode) VALUES ('c1','sess','课','custom')")
        text = "5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。\n栈顶是允许操作的一端。"
        db.execute("INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,"
                   "page_count,superseded_at) VALUES ('s1','c1','textbook','书','text','sha',1,"
                   "NULL,1,NULL)")
        db.execute("INSERT INTO pages(id,source_id,ordinal,pdf_page,text,parse_state) "
                   "VALUES ('p1','s1',1,1,?,'ok')", (text,))
        lines = text.split("\n")
        offsets = []
        pos = 0
        for line in lines:
            offsets.append((pos, pos + len(line)))
            pos += len(line) + 1
        for n, (a, b) in enumerate(offsets):
            db.execute("INSERT INTO spans(id,page_id,start,end,norm_for_search) VALUES (?,?,?,?,?)",
                       (f"s{n}", "p1", a, b, text[a:b]))
        db.commit()
        # Two valid groups share the middle span s1: A=(s0,s1), B=(s1,s2)
        # (original spans are s0=heading, s1=definition line 1, s2=line 2).
        blocks = (
            Block("s1", ("s1", "s2"), ("5.1 栈",), "body", (), (), 0.7),
            Block("s1", ("s0", "s1"), ("5.1 栈",), "definition", (), (), 0.9),
        )
        store.replace(db, "c1", "s1", 1, blocks)
        db.commit()
        public = {"id", "source_id", "name", "role", "version", "ordinal",
                  "pdf_page", "printed_label", "start", "end", "quote"}
        for limit in (1, 2, 3, 4, 12):
            items = search_service.search(db, "c1", "栈", role="textbook", limit=limit, engine="v2")
            ids = [item["id"] for item in items]
            assert len(ids) == len(set(ids)), (limit, ids)
            assert len(items) <= limit
            for item in items:
                assert set(item) == public
            # Only whole valid groups are ever emitted, in original span order;
            # the group that claimed the shared span s1 arrives complete, and
            # the overlapping group is never reduced to a fragment.
            assert ids in ([], ["s1", "s2"], ["s0", "s1"]), (limit, ids)
            assert items == sorted(items, key=lambda item: item["start"]), (limit, ids)
    finally:
        db.close()


# --------------------------------------------------------------------------
# real textbook + corpora through the real upload API and T04 indexer
# --------------------------------------------------------------------------

@needs_pdf
def test_real_upload_groups_a_to_d_and_question_acceptance(tmp_path):
    """A legacy upload + V2 query (memory only); B V2 upload + persisted read;
    C V2 upload + damaged snapshot recovery without rewriting; D empty/overlimit."""
    chapter = REAL_PDF.read_bytes()

    # ---- A: legacy upload, then V2 query (in-memory build, no new index rows)
    with app_client(tmp_path / "A", "legacy") as (client, app, settings):
        cid = _new_course(client, "A组")
        result = _upload(client, cid, {"file": ("ch5.pdf", chapter, "application/pdf")})
        sid = result["source"]["id"]
        with closing(connect(settings)) as db:
            assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0
        app.state.settings.retrieval_engine = "v2"
        resp = client.get(f"/api/v1/courses/{cid}/search",
                          params={"q": "先入后出", "role": "textbook"})
        assert resp.status_code == 200 and resp.json()["items"]
        with closing(connect(settings)) as db:
            assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM retrieval_blocks").fetchone()[0] == 0
            stats = {}
            query = engine.prepare(db, cid, "栈的顺序", "explain")
            hits = engine.retrieve(db, cid, query, role="textbook", stats=stats)
            assert stats["inline_sources"] == [sid]
            assert stats["indexed_sources"] == 1
            assert stats["damaged_snapshots"] == 0
            assert hits and _page_of(settings, hits[0].block.span_ids[0])[0] == 2
            assert "先入后出" in _quote(settings, hits[0])

    # ---- B: V2 upload persists the index; query reuses it (no rebuild)
    with app_client(tmp_path / "B", "v2") as (client, app, settings):
        cid = _new_course(client, "B组")
        result = _upload(client, cid, {"file": ("ch5.pdf", chapter, "application/pdf")})
        sid = result["source"]["id"]
        with closing(connect(settings)) as db:
            assert store.load_with_status(db, cid, sid)[1] == "ok"
            before = _persisted(db)
        assert app.state.settings.retrieval_engine == "v2"
        expectations = {
            "栈的顺序": (2, "先入后出"),
            "比较栈与普通队列": None,
            "什么是双向队列": (12, "双向队列"),
            "什么是环形数组": (11, "环形数组"),
            "解释先入后出": (2, "先入后出"),
            "解释先入先出": (7, "先入先出"),
        }
        for question, expected in expectations.items():
            intent = "compare" if question.startswith("比较") else "explain"
            with closing(connect(settings)) as db:
                stats = {}
                query = engine.prepare(db, cid, question, intent)
                hits = engine.retrieve(db, cid, query, role="textbook", stats=stats)
            assert stats["inline_sources"] == [], (question, stats)
            assert stats["needs_backfill"] == []
            assert hits, question
            if expected is None:
                by_subject = {}
                for hit in hits:
                    by_subject.setdefault(hit.subject_index, []).append(hit)
                assert _pages(settings, by_subject[0])[0] == 2
                assert _pages(settings, by_subject[1])[0] == 7
                assert "先入后出" in _quote(settings, by_subject[0][0])
                assert "先入先出" in _quote(settings, by_subject[1][0])
            else:
                page, term = expected
                assert _pages(settings, hits)[0] == page, (question, _pages(settings, hits)[:3])
                assert term in _quote(settings, hits[0])
                if question == "什么是双向队列":
                    whole = _quote(settings, hits[0])
                    assert len(hits[0].block.span_ids) == 2
                    assert "头部和尾部" in whole and "添加或删除" in whole
        with closing(connect(settings)) as db:
            assert _persisted(db) == before
            assert store.load_with_status(db, cid, sid)[1] == "ok"
        # Six keyword probes still work through the V2 search path.
        probes = {
            "先入后出": 2,
            "先入先出": 7,
            "双向队列": 12,
            "环形数组": 11,
            "队首指针": None,
            "浏览器": None,
        }
        with closing(connect(settings)) as db:
            for term, page in probes.items():
                items = search_service.search(db, cid, term, role="textbook", limit=12,
                                              engine="v2")
                assert items and term in items[0]["quote"], term
                if page is not None:
                    assert items[0]["pdf_page"] == page, (term, items[0]["pdf_page"])

    # ---- C: V2 upload, damage injected in isolated DB, query recovers only in memory
    with app_client(tmp_path / "C", "v2") as (client, app, settings):
        cid = _new_course(client, "C组")
        result = _upload(client, cid, {"file": ("ch5.pdf", chapter, "application/pdf")})
        sid = result["source"]["id"]
        with closing(connect(settings)) as db:
            # Reverse a two-span definition group (the 双向队列 definition).
            rows = db.execute(
                "SELECT anchor_span_id, span_ids_json FROM retrieval_blocks "
                "WHERE span_ids_json LIKE '%,%'").fetchall()
            assert rows
            target = rows[0]
            ids = json.loads(target["span_ids_json"])
            damaged_json = json.dumps(list(reversed(ids)))
            db.execute("UPDATE retrieval_blocks SET span_ids_json=? WHERE anchor_span_id=?",
                       (damaged_json, target["anchor_span_id"]))
            db.commit()
            before = _persisted(db)
            assert store.load_with_status(db, cid, sid) == (None, "damaged")
        q, hits, trace, stats = _question(settings, cid, "什么是双向队列", "explain")
        assert stats["damaged_snapshots"] == 1
        assert stats["damaged_blocks"] == 0
        assert stats["inline_sources"] == [sid]
        assert stats["needs_backfill"] == []
        assert hits and hits[0].block.kind == "definition"
        assert len(hits[0].block.span_ids) == 2
        assert _pages(settings, hits)[0] == 12
        whole = _quote(settings, hits[0])
        assert "头部和尾部" in whole and "添加或删除" in whole
        with closing(connect(settings)) as db:
            assert _persisted(db) == before
            assert store.load_with_status(db, cid, sid) == (None, "damaged")
            # no repair was written during retrieval
            assert db.execute("SELECT count(*) FROM retrieval_sources").fetchone()[0] == 1

    # ---- D: valid empty snapshot, over-limit and multi-source partial in real app
    with app_client(tmp_path / "D", "v2") as (client, app, settings):
        cid = _new_course(client, "D组")
        _upload(client, cid, cn_pdf("5.1 栈\n栈是一种遵循先入后出逻辑的线性数据结构。"))
        # second source is uploaded as legacy after switching setting: no index
        app.state.settings.retrieval_engine = "legacy"
        second = _upload(client, cid, cn_pdf("5.2 队列\n队列是一种遵循先入先出规则的线性数据结构。"))
        app.state.settings.retrieval_engine = "v2"
        second_sid = second["source"]["id"]
        with closing(connect(settings)) as db:
            states = {sid: store.load_with_status(db, cid, sid)[1] for sid in
                      [r["id"] for r in db.execute("SELECT id FROM sources WHERE course_id=? "
                                                   "AND superseded_at IS NULL", (cid,))]}
            assert sorted(states.values()) == ["missing", "ok"], states
        with closing(connect(settings)) as db:
            stats = {}
            query = engine.prepare(db, cid, "队列", "keyword")
            hits = engine.retrieve(db, cid, query, role="textbook", stats=stats)
            assert stats["inline_sources"] == [second_sid]
            assert stats["indexed_sources"] == 2
            assert hits and "先入先出" in _quote(settings, hits[0])
        # Over-limit source contributes nothing and never falls back to legacy.
        original = indexer.build_inline
        with closing(connect(settings)) as db:
            app.state.settings.retrieval_engine = "legacy"
            third = _upload(client, cid, cn_pdf("5.3 栈\n栈也可以按链式结构存储。"))
            third_sid = third["source"]["id"]
            app.state.settings.retrieval_engine = "v2"
        indexer.build_inline = lambda db_, cid_, sid, **kw: None if sid == third_sid else original(
            db_, cid_, sid, **kw)
        try:
            with closing(connect(settings)) as db:
                stats = {}
                query = engine.prepare(db, cid, "链式结构", "explain")
                hits = engine.retrieve(db, cid, query, role="textbook", stats=stats)
                assert stats["needs_backfill"] == [third_sid]
                assert hits == ()  # no other source substitutes
                items = search_service.search(db, cid, "链式结构", role="textbook", limit=4,
                                              engine="v2")
                assert items == []
        finally:
            indexer.build_inline = original
        # The real upload API rejects a perfectly empty PDF (no extractable
        # text); the valid empty snapshot is therefore checked directly on an
        # uploaded source: it stays empty, is not rebuilt and never downgrades.
        empty_response = client.post(
            f"/api/v1/courses/{cid}/sources",
            files=cn_pdf(""), data={"role": "textbook"},
            headers={"Idempotency-Key": uuid4().hex})
        assert empty_response.status_code == 422
        assert empty_response.json()["error"]["code"] == "SOURCE_UNREADABLE"
        with closing(connect(settings)) as db:
            store.replace(db, cid, third_sid, 1, ())
            db.commit()
            assert store.load_with_status(db, cid, third_sid) == ((), "ok")
            build_calls = []

            def record_build(db_, cid_, sid, **kw):
                build_calls.append((db_, cid_, sid))
                assert sid != third_sid, "valid empty snapshot must not be rebuilt"
                return original(db_, cid_, sid, **kw)

            indexer.build_inline = record_build
            try:
                stats = {}
                query = engine.prepare(db, cid, "链式结构", "explain")
                hits = engine.retrieve(db, cid, query, role="textbook", stats=stats)
                assert hits == ()
                # The valid empty snapshot was never rebuilt; only the still
                # missing legacy source asks the builder.
                assert all(call[2] != third_sid for call in build_calls)
                assert stats["inline_sources"] == [second_sid]
                assert stats["indexed_sources"] == 3
                items = search_service.search(db, cid, "链式结构", role="textbook",
                                              limit=4, engine="v2")
                assert items == []
            finally:
                indexer.build_inline = original
    assert app.state.gateway is None


def test_real_corpus_p02_p03_e01_through_upload_api(tmp_path):
    """Physics/economics corpora via the actual upload API + T04 indexer."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "t05_corpus", Path(__file__).resolve().parents[2] / "evaluation" / "v2" / "corpus.py")
    corpus = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(corpus)

    with app_client(tmp_path / "phys", "v2") as (client, app, settings):
        cid = _new_course(client, "物理")
        pdf_path = corpus.build("physics", tmp_path / "physics.pdf")
        _upload(client, cid, {"file": ("physics.pdf", pdf_path.read_bytes(), "application/pdf")})
        q, hits, trace, stats = _question(settings, cid, "什么是瞬时速度", "explain")
        assert stats["inline_sources"] == []  # persisted snapshot is reused
        for hit in hits:
            quote = _quote(settings, hit)
            assert "平均速度等于位移与所用时间的比值" not in quote
            assert "penalty:disclaimer" in " ".join(hit.reasons)
            assert hit.block.kind != "definition"
            assert hit.score < 30.0

        q, hits, trace, stats = _question(settings, cid, "位移 200 米用时多少", "explain")
        assert hits, "numeric measurement row must be retrievable"
        assert _pages(settings, hits)[0] == 3
        top = hits[0]
        assert "200" in _quote(settings, top) and "50" in _quote(settings, top)
        assert "numeric:unit" in " ".join(top.reasons)
        assert stats["inline_sources"] == []

    with app_client(tmp_path / "econ", "v2") as (client, app, settings):
        cid = _new_course(client, "经济")
        pdf_path = corpus.build("economics", tmp_path / "economics.pdf")
        _upload(client, cid, {"file": ("economics.pdf", pdf_path.read_bytes(),
                                       "application/pdf")})
        q, hits, trace, stats = _question(settings, cid, "什么是需求", "explain")
        assert hits
        top = hits[0]
        assert _pages(settings, hits)[0] == 2
        assert top.block.kind == "definition"
        quote = _quote(settings, top)
        assert "需求是指消费者" in quote and "各种可能的价格水平" in quote
        assert "本章小结" not in quote
        # formal definition outranks any header mention
        assert all(hit.block.kind != "header" or hit.score < top.score for hit in hits)
        assert all("需求量是指" not in _quote(settings, hit) for hit in hits)
        assert stats["inline_sources"] == []


# --------------------------------------------------------------------------
# performance: warmup 5, rotate 50, p50/p95 + real SQL count cross-check
# --------------------------------------------------------------------------

def _percentile(values, pct):
    ordered = sorted(values)
    if not ordered:
        return 0.0
    k = (len(ordered) - 1) * pct
    low = int(k)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (k - low)


@needs_pdf
def test_performance_latency_and_sql_counts_snapshot_inline_and_recovery(tmp_path):
    chapter = REAL_PDF.read_bytes()
    questions = [
        ("栈的顺序", "explain"),
        ("比较栈与普通队列", "compare"),
        ("什么是双向队列", "explain"),
        ("什么是环形数组", "explain"),
        ("解释先入后出", "explain"),
        ("解释先入先出", "explain"),
    ]

    with app_client(tmp_path / "perf", "v2") as (client, app, settings):
        cid = _new_course(client, "性能")
        _upload(client, cid, {"file": ("ch5.pdf", chapter, "application/pdf")})
        with closing(connect(settings)) as db:
            # Fixed question warmup 5 times.
            warm_q = engine.prepare(db, cid, "栈的顺序", "explain")
            for _ in range(5):
                engine.retrieve(db, cid, warm_q, role="textbook")
            latencies = []
            sql_counts = []
            # Prepare every question once (prepare is not the measured part).
            prepared = [engine.prepare(db, cid, q, intent) for q, intent in questions]
            for i in range(50):
                query = prepared[i % len(prepared)]
                statements = []
                db.set_trace_callback(statements.append)
                try:
                    stats = {}
                    start = time.perf_counter()
                    engine.retrieve(db, cid, query, role="textbook", stats=stats)
                    elapsed = (time.perf_counter() - start) * 1000
                finally:
                    db.set_trace_callback(None)
                latencies.append(elapsed)
                sql_counts.append((len(statements), stats["sql_count"]))
                assert stats["inline_sources"] == []
            assert all(real == reported for real, reported in sql_counts), sql_counts[:5]
            assert max(real for real, _ in sql_counts) <= 12
            assert max(reported for _, reported in sql_counts) <= 12
            print(f"PERF snapshot n=50 p50={statistics.median(latencies):.2f}ms "
                  f"p95={_percentile(latencies, 0.95):.2f}ms "
                  f"sql_max={max(r for r, _ in sql_counts)}")

    # Inline rebuild of a legacy source (no snapshot) vs damaged recovery.
    with app_client(tmp_path / "perf-inline", "legacy") as (client, app, settings):
        cid = _new_course(client, "性能内存")
        _upload(client, cid, {"file": ("ch5.pdf", chapter, "application/pdf")})
        with closing(connect(settings)) as db:
            query = engine.prepare(db, cid, "栈的顺序", "explain")
            engine.retrieve(db, cid, query, role="textbook")
            inline_ms = []
            inline_sql = []
            for _ in range(10):
                statements = []
                db.set_trace_callback(statements.append)
                try:
                    stats = {}
                    start = time.perf_counter()
                    engine.retrieve(db, cid, query, role="textbook", stats=stats)
                    elapsed = (time.perf_counter() - start) * 1000
                finally:
                    db.set_trace_callback(None)
                inline_ms.append(elapsed)
                inline_sql.append(stats["sql_count"])
                assert len(statements) == stats["sql_count"]
                assert stats["inline_sources"]
            print(f"PERF inline n=10 p50={statistics.median(inline_ms):.2f}ms "
                  f"max={max(inline_ms):.2f}ms sql={max(inline_sql)}")

    with app_client(tmp_path / "perf-damaged", "v2") as (client, app, settings):
        cid = _new_course(client, "性能恢复")
        result = _upload(client, cid, {"file": ("ch5.pdf", chapter, "application/pdf")})
        sid = result["source"]["id"]
        with closing(connect(settings)) as db:
            row = db.execute("SELECT anchor_span_id, span_ids_json FROM retrieval_blocks "
                             "WHERE span_ids_json LIKE '%,%'").fetchone()
            ids = json.loads(row["span_ids_json"])
            db.execute("UPDATE retrieval_blocks SET span_ids_json=? WHERE anchor_span_id=?",
                       (json.dumps(list(reversed(ids))), row["anchor_span_id"]))
            db.commit()
            query = engine.prepare(db, cid, "什么是双向队列", "explain")
            recover_ms = []
            recover_sql = []
            for _ in range(10):
                statements = []
                db.set_trace_callback(statements.append)
                try:
                    stats = {}
                    start = time.perf_counter()
                    hits = engine.retrieve(db, cid, query, role="textbook", stats=stats)
                    elapsed = (time.perf_counter() - start) * 1000
                finally:
                    db.set_trace_callback(None)
                assert hits and len(hits[0].block.span_ids) == 2
                assert stats["damaged_snapshots"] == 1
                assert len(statements) == stats["sql_count"]
                recover_ms.append(elapsed)
                recover_sql.append(stats["sql_count"])
            print(f"PERF damaged n=10 p50={statistics.median(recover_ms):.2f}ms "
                  f"max={max(recover_ms):.2f}ms sql={max(recover_sql)}")
