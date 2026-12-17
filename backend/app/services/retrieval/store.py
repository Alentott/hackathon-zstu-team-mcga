"""Derived retrieval index storage (contract 01, sections 1–2).

The index is derived data: it never stores new copies of the text and is never
authoritative. ``load`` returns ``None`` whenever no usable snapshot exists
(missing, stale source version, unknown index version or a block-count
mismatch); callers must then fall back to the legacy path and may rebuild.

``replace`` swaps the whole snapshot for one source atomically. A failure
mid-rebuild rolls back to the previous snapshot. Reads filter superseded
sources; deleting a source cascades and leaves no orphans.
"""

import json

from app.services.retrieval.types import (
    INDEX_VERSION, Block, PageInput, RetrievalIndexError, SpanRef,
)

_SAVEPOINT = "retrieval_replace"


def _anchors(blocks):
    anchors = tuple(block.span_ids[0] for block in blocks)
    if len(set(anchors)) != len(anchors):
        raise RetrievalIndexError("duplicate anchor span in blocks")
    return anchors


def _validate_spans(db, source_id, blocks):
    wanted = {sid for block in blocks for sid in block.span_ids}
    if not wanted:
        return
    marks = ",".join("?" * len(wanted))
    found = {row["id"] for row in db.execute(
        f"""SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id
            WHERE p.source_id=? AND sp.id IN ({marks})""", (source_id, *wanted))}
    if wanted - found:
        raise RetrievalIndexError("block spans outside the source")


def _insert_block(db, source_id, position, block):
    db.execute(
        """INSERT INTO retrieval_blocks(source_id,anchor_span_id,position,span_ids_json,
               section_path_json,kind,terms_json,flags_json,confidence)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (source_id, block.span_ids[0], position,
         json.dumps(list(block.span_ids), ensure_ascii=False),
         json.dumps(list(block.section_path), ensure_ascii=False),
         block.kind,
         json.dumps(list(block.terms), ensure_ascii=False),
         json.dumps(list(block.flags), ensure_ascii=False),
         block.confidence))


def _row_block(source_id, row):
    return Block(
        source_id=source_id,
        span_ids=tuple(json.loads(row["span_ids_json"])),
        section_path=tuple(json.loads(row["section_path_json"])),
        kind=row["kind"],
        terms=tuple(json.loads(row["terms_json"])),
        flags=tuple(json.loads(row["flags_json"])),
        confidence=row["confidence"],
    )


def replace(db, cid, source_id, source_version, blocks):
    """Atomically replace the derived index of one valid source."""
    blocks = tuple(blocks)
    _anchors(blocks)
    for block in blocks:
        if block.source_id != source_id:
            raise RetrievalIndexError("block source mismatch")
    row = db.execute(
        """SELECT version FROM sources
           WHERE id=? AND course_id=? AND superseded_at IS NULL""",
        (source_id, cid)).fetchone()
    if row is None:
        raise RetrievalIndexError("unknown or superseded source")
    if source_version != row["version"]:
        raise RetrievalIndexError("stale source version")
    _validate_spans(db, source_id, blocks)
    db.execute(f"SAVEPOINT {_SAVEPOINT}")
    try:
        db.execute("DELETE FROM retrieval_blocks WHERE source_id=?", (source_id,))
        db.execute("DELETE FROM retrieval_sources WHERE source_id=?", (source_id,))
        db.execute(
            """INSERT INTO retrieval_sources(source_id,source_version,index_version,block_count)
               VALUES (?,?,?,?)""",
            (source_id, source_version, INDEX_VERSION, len(blocks)))
        for position, block in enumerate(blocks):
            _insert_block(db, source_id, position, block)
        db.execute(f"RELEASE {_SAVEPOINT}")
    except BaseException:
        db.execute(f"ROLLBACK TO {_SAVEPOINT}")
        db.execute(f"RELEASE {_SAVEPOINT}")
        raise


def load(db, cid, source_id):
    """Return the source's blocks, or None when no valid snapshot exists."""
    row = db.execute(
        """SELECT rs.source_version, rs.index_version, rs.block_count
           FROM retrieval_sources rs JOIN sources s ON s.id=rs.source_id
           WHERE rs.source_id=? AND s.course_id=? AND s.superseded_at IS NULL
             AND rs.source_version=s.version""",
        (source_id, cid)).fetchone()
    if row is None or row["index_version"] != INDEX_VERSION:
        return None
    blocks = tuple(
        _row_block(source_id, item) for item in db.execute(
            """SELECT anchor_span_id, position, span_ids_json, section_path_json,
                      kind, terms_json, flags_json, confidence
               FROM retrieval_blocks WHERE source_id=?
               ORDER BY position, anchor_span_id""", (source_id,)))
    if len(blocks) != row["block_count"]:
        return None
    return blocks


def sample_pages(source_id="src-sample"):
    """In-memory sample inputs for tests in other tasks; neutral text only."""
    return (
        PageInput(source_id, 1, "术语甲（term-a）遵循先入后出的顺序。", (
            SpanRef("s1", 0, 21),
        )),
        PageInput(source_id, 2, "术语乙（term-b）是一种受限的术语甲。", (
            SpanRef("s2", 0, 20),
        )),
    )


def sample_blocks(source_id="src-sample"):
    """In-memory sample snapshot matching :func:`sample_pages`."""
    return (
        Block(source_id, ("s1",), ("第 1 节",), "definition", ("术语甲", "term-a"), (), 0.9),
        Block(source_id, ("s2",), ("第 2 节",), "body", ("术语乙", "term-b"), (), 0.6),
    )
