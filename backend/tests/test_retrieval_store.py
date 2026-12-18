"""T01 acceptance: derived retrieval index storage and the engine switch."""

import json
from contextlib import closing

import pytest

from app.db import connect, init_db
from app.services.retrieval import store
from app.services.retrieval.types import (
    INDEX_VERSION, Block, RetrievalIndexError, SpanRef,
)


@pytest.fixture
def db(settings):
    init_db(settings)
    with closing(connect(settings)) as handle:
        yield handle


def _seed(db, cid="c1", sid="s1", version=1, pages=2, superseded=False):
    db.execute("INSERT OR IGNORE INTO sessions(id,token_hash,csrf_hash,expires_at) "
               "VALUES ('sess','t','c','2999-01-01T00:00:00.000Z')")
    db.execute("INSERT OR IGNORE INTO courses(id,session_id,title,mode) VALUES (?,?,?,?)",
               (cid, "sess", f"课程{cid}", "custom"))
    db.execute(
        """INSERT OR IGNORE INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,
               page_count,superseded_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (sid, cid, "textbook", f"资料{sid}", "text", f"sha-{sid}", version, None, pages,
         "2026-01-01T00:00:00.000Z" if superseded else None))
    for ordinal in range(1, pages + 1):
        page_id = f"{sid}p{ordinal}"
        db.execute("INSERT OR IGNORE INTO pages(id,source_id,ordinal,text,parse_state) "
                   "VALUES (?,?,?,?,?)", (page_id, sid, ordinal, "文本", "ok"))
        db.execute("INSERT OR IGNORE INTO spans(id,page_id,start,end,norm_for_search) "
                   "VALUES (?,?,?,?,?)", (f"{page_id}s1", page_id, 0, 2, "文本"))
    db.commit()


def _blocks(sid="s1"):
    return store.sample_blocks() if sid == "src-sample" else (
        Block(sid, ("s1p1s1",), ("第 1 节",), "definition", ("术语甲",), (), 0.9),
        Block(sid, ("s1p2s1",), ("第 2 节",), "body", ("术语乙",), (), 0.6),
    )


def test_empty_database_upgrade_and_idempotent_startup(db, settings):
    _seed(db)
    assert store.load(db, "c1", "s1") is None
    store.replace(db, "c1", "s1", 1, _blocks())
    assert store.load(db, "c1", "s1") == _blocks()
    # A pre-005 database upgrades in place; re-running migrations changes nothing.
    db.execute("DELETE FROM schema_version WHERE version=5")
    db.execute("DROP TABLE retrieval_blocks")
    db.execute("DROP TABLE retrieval_sources")
    db.commit()
    init_db(settings)
    assert store.load(db, "c1", "s1") is None
    store.replace(db, "c1", "s1", 1, _blocks())
    init_db(settings)
    assert store.load(db, "c1", "s1") == _blocks()


def test_same_name_different_courses(db):
    _seed(db, cid="c1", sid="s1")
    _seed(db, cid="c2", sid="s2")
    db.execute("UPDATE sources SET name='同一名称' WHERE id IN ('s1','s2')")
    db.commit()
    store.replace(db, "c1", "s1", 1, _blocks("s1"))
    assert store.load(db, "c2", "s2") is None
    assert store.load(db, "c2", "s1") is None  # course isolation
    with pytest.raises(RetrievalIndexError):
        store.replace(db, "c2", "s1", 1, _blocks("s1"))


def test_rebuild_failure_keeps_previous_snapshot(db):
    _seed(db)
    store.replace(db, "c1", "s1", 1, _blocks())
    broken = _blocks() + (Block("s1", ("s1p1s1",), (), "body"),)  # duplicate anchor
    with pytest.raises(RetrievalIndexError):
        store.replace(db, "c1", "s1", 1, broken)
    assert store.load(db, "c1", "s1") == _blocks()
    foreign = (Block("other", ("s1p1s1",), (), "body"),)
    with pytest.raises(RetrievalIndexError):
        store.replace(db, "c1", "s1", 1, foreign)
    assert store.load(db, "c1", "s1") == _blocks()
    outside = (Block("s1", ("nope",), (), "body"),)
    with pytest.raises(RetrievalIndexError):
        store.replace(db, "c1", "s1", 1, outside)
    assert store.load(db, "c1", "s1") == _blocks()


def test_stale_version_and_superseded_source_are_invisible(db):
    _seed(db)
    store.replace(db, "c1", "s1", 1, _blocks())
    with pytest.raises(RetrievalIndexError):
        store.replace(db, "c1", "s1", 2, _blocks())  # source still at version 1
    db.execute("UPDATE sources SET version=2 WHERE id='s1'")
    db.commit()
    assert store.load(db, "c1", "s1") is None  # snapshot older than the source
    store.replace(db, "c1", "s1", 2, _blocks())
    assert store.load(db, "c1", "s1") == _blocks()
    db.execute("UPDATE sources SET superseded_at='2026-01-01T00:00:00.000Z' WHERE id='s1'")
    db.commit()
    assert store.load(db, "c1", "s1") is None  # replaced material is never read
    with pytest.raises(RetrievalIndexError):
        store.replace(db, "c1", "s1", 2, _blocks())


def test_count_mismatch_and_unknown_index_version_fall_back(db):
    _seed(db)
    store.replace(db, "c1", "s1", 1, _blocks())
    db.execute("UPDATE retrieval_sources SET block_count=9 WHERE source_id='s1'")
    db.commit()
    assert store.load(db, "c1", "s1") is None
    db.execute("UPDATE retrieval_sources SET block_count=2, index_version=? WHERE source_id='s1'",
               (INDEX_VERSION + 1,))
    db.commit()
    assert store.load(db, "c1", "s1") is None


def test_empty_source_is_distinguishable_from_missing_index(db):
    _seed(db, pages=1)
    store.replace(db, "c1", "s1", 1, ())
    assert store.load(db, "c1", "s1") == ()
    db.execute("DELETE FROM retrieval_sources WHERE source_id='s1'")
    db.commit()
    assert store.load(db, "c1", "s1") is None


def test_deleting_source_leaves_no_orphans(db):
    _seed(db)
    store.replace(db, "c1", "s1", 1, _blocks())
    db.execute("DELETE FROM sources WHERE id='s1'")
    db.commit()
    assert not db.execute("SELECT 1 FROM retrieval_sources").fetchone()
    assert not db.execute("SELECT 1 FROM retrieval_blocks").fetchone()


def test_span_ref_and_block_validation():
    with pytest.raises(ValueError):
        SpanRef("s", 5, 5)
    with pytest.raises(ValueError):
        Block("s", ("a",), kind="not-a-kind")
    with pytest.raises(ValueError):
        Block("s", ("a",), confidence=1.5)
    with pytest.raises(ValueError):
        Block("s", ("a", "a"))


def test_engine_switch_is_validated_and_isolated(tmp_path):
    from app.settings import Settings

    assert Settings(app_mode="test", data_dir=tmp_path).retrieval_engine == "legacy"
    assert Settings(app_mode="test", data_dir=tmp_path,
                    retrieval_engine="v2").retrieval_engine == "v2"
    with pytest.raises(ValueError):
        Settings(app_mode="test", data_dir=tmp_path, retrieval_engine="hybrid")


# --------------------------------------------------------------------------
# T04 round 2: load re-validates member integrity and tolerates corruption
# --------------------------------------------------------------------------


def _seed_rich(db):
    """A source with three ordered spans on page 1 and one span on page 2."""
    _seed(db, cid="c1", sid="s1", pages=2)
    db.execute("UPDATE pages SET text='甲乙丙' WHERE id='s1p1'")
    db.execute("DELETE FROM spans WHERE page_id='s1p1'")
    for index, (start, end) in enumerate(((0, 1), (1, 2), (2, 3)), 1):
        db.execute(
            "INSERT INTO spans(id,page_id,start,end,norm_for_search) VALUES (?,?,?,?,?)",
            (f"s1p1s{index}", "s1p1", start, end, "甲乙丙"[start:end]))
    db.commit()


def test_load_rejects_snapshot_with_unknown_span_member(db):
    _seed(db)
    store.replace(db, "c1", "s1", 1, _blocks())
    db.execute(
        "UPDATE retrieval_blocks SET span_ids_json=? "
        "WHERE source_id='s1' AND position=0",
        (json.dumps(["s1p1s1", "ghost-span"]),))
    db.commit()
    assert store.load(db, "c1", "s1") is None


def test_load_rejects_member_from_another_source_or_course(db):
    _seed(db, cid="c1", sid="s1")
    _seed(db, cid="c1", sid="s3")
    _seed(db, cid="c2", sid="s2")
    store.replace(db, "c1", "s1", 1, _blocks())
    for foreign in ("s3p1s1", "s2p1s1"):
        db.execute(
            "UPDATE retrieval_blocks SET span_ids_json=? "
            "WHERE source_id='s1' AND position=0",
            (json.dumps(["s1p1s1", foreign]),))
        db.commit()
        assert store.load(db, "c1", "s1") is None, foreign
    db.execute(
        "UPDATE retrieval_blocks SET span_ids_json=? "
        "WHERE source_id='s1' AND position=0",
        (json.dumps(["s1p1s1"]),))
    db.commit()
    assert store.load(db, "c1", "s1") == _blocks()


@pytest.mark.parametrize("column", ["span_ids_json", "section_path_json", "terms_json", "flags_json"])
def test_load_returns_none_on_malformed_json_members(db, column):
    _seed(db)
    store.replace(db, "c1", "s1", 1, _blocks())
    db.execute(
        f"UPDATE retrieval_blocks SET {column}=? "
        "WHERE source_id='s1' AND position=0", ('["broken",',))
    db.commit()
    # Corrupt JSON is a damaged snapshot, never an exception escaping load().
    assert store.load(db, "c1", "s1") is None


@pytest.mark.parametrize("payload", ['"s1p1s1"', '{"id":"s1p1s1"}', "[1]", '["s1p1s1", null]', "null"])
def test_load_rejects_wrong_json_shapes_for_members(db, payload):
    _seed(db)
    store.replace(db, "c1", "s1", 1, _blocks())
    db.execute(
        "UPDATE retrieval_blocks SET span_ids_json=? "
        "WHERE source_id='s1' AND position=0", (payload,))
    db.commit()
    assert store.load(db, "c1", "s1") is None


def test_load_validates_group_adjacency_and_offsets(db):
    _seed_rich(db)
    valid = (
        Block("s1", ("s1p1s1", "s1p1s2"), ("第 1 节",), "definition", ("甲",), (), 0.9),
        Block("s1", ("s1p1s3",), ("第 1 节",), "body", ("丙",), (), 0.6),
        Block("s1", ("s1p2s1",), ("第 2 节",), "body", ("丁",), (), 0.6),
    )
    store.replace(db, "c1", "s1", 1, valid)
    assert store.load(db, "c1", "s1") == valid
    original = db.execute(
        "SELECT anchor_span_id, span_ids_json FROM retrieval_blocks "
        "WHERE source_id='s1' AND position=0").fetchone()
    for bad in (["s1p1s2", "s1p1s1"], ["s1p1s1", "s1p1s3"], ["s1p1s1", "s1p2s1"]):
        db.execute(
            "UPDATE retrieval_blocks SET span_ids_json=? "
            "WHERE source_id='s1' AND anchor_span_id=?",
            (json.dumps(bad), original["anchor_span_id"]))
        db.commit()
        assert store.load(db, "c1", "s1") is None, bad
        db.execute(
            "UPDATE retrieval_blocks SET span_ids_json=? "
            "WHERE source_id='s1' AND anchor_span_id=?",
            (original["span_ids_json"], original["anchor_span_id"]))
        db.commit()
    # A span whose stored offsets no longer fit the page text is not usable.
    db.execute("UPDATE spans SET end=99 WHERE id='s1p2s1'")
    db.commit()
    assert store.load(db, "c1", "s1") is None


def test_load_rejects_anchor_mismatch_and_non_contiguous_positions(db):
    _seed(db)
    store.replace(db, "c1", "s1", 1, _blocks())
    db.execute(
        "UPDATE retrieval_blocks SET span_ids_json=? "
        "WHERE source_id='s1' AND position=0", (json.dumps(["s1p2s1"]),))
    db.commit()
    assert store.load(db, "c1", "s1") is None
    db.execute(
        "UPDATE retrieval_blocks SET span_ids_json=? "
        "WHERE source_id='s1' AND position=0", (json.dumps(["s1p1s1"]),))
    db.execute("UPDATE retrieval_blocks SET position=9 WHERE source_id='s1' AND position=1")
    db.commit()
    assert store.load(db, "c1", "s1") is None
