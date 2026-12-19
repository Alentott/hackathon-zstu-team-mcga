"""Derived retrieval index storage (contract 01, sections 1–2).

The index is derived data: it never stores new copies of the text and is never
authoritative. ``load`` returns ``None`` whenever no usable snapshot exists:
missing, stale source version, unknown index version, block-count/position
mismatch, malformed JSON, or a group whose member spans no longer resolve to
valid original text on one page in consecutive order. Callers must then fall
back to the legacy path and may rebuild from the authoritative source text.
``load_with_status`` exposes the reason as a diagnostic string; corrupt data is
reported as a status, never raised as an exception.

``replace`` swaps the whole snapshot for one source atomically. A failure
mid-rebuild rolls back to the previous snapshot. Reads filter superseded
sources; deleting a source cascades and leaves no orphans.
"""

import json

from app.services.retrieval.types import (
    INDEX_VERSION, KINDS, Block, PageInput, RetrievalIndexError, SpanRef,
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
        return {}
    marks = ",".join("?" * len(wanted))
    found = {row["id"]: row["part"] for row in db.execute(
        f"""SELECT sp.id,substr(p.text,sp.start+1,sp.end-sp.start) AS part FROM spans sp JOIN pages p ON p.id=sp.page_id
            WHERE p.source_id=? AND sp.id IN ({marks})""", (source_id, *wanted))}
    if wanted - found.keys():
        raise RetrievalIndexError("block spans outside the source")
    return found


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


def _json_strings(raw):
    """Parse a stored JSON string list; malformed data yields None."""
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return None
    return tuple(value)


def _row_block(source_id, row):
    """Decode one stored block; any corrupt field makes the snapshot unusable."""
    span_ids = _json_strings(row["span_ids_json"])
    section_path = _json_strings(row["section_path_json"])
    terms = _json_strings(row["terms_json"])
    flags = _json_strings(row["flags_json"])
    if None in (span_ids, section_path, terms, flags):
        return None
    if (not span_ids or any(not sid for sid in span_ids)
            or len(set(span_ids)) != len(span_ids)):
        return None
    if row["anchor_span_id"] != span_ids[0]:
        return None
    kind = row["kind"]
    if not isinstance(kind, str) or kind not in KINDS:
        return None
    confidence = row["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return None
    try:
        return Block(
            source_id=source_id,
            span_ids=span_ids,
            section_path=section_path,
            kind=kind,
            terms=terms,
            flags=flags,
            confidence=confidence,
        )
    except (TypeError, ValueError):
        return None


def _members_valid(db, source_id, blocks):
    """Re-validate every member span against the authoritative source text.

    One query fetches the source's spans in page order with only the offset
    metadata and sliced quote (never a copy of the whole page text). A block is
    valid only when all members exist in this source, slice non-empty original
    text with valid offsets, live on one page and follow consecutive page order
    (never reversed, never skipping a non-empty span).
    """
    rows = db.execute(
        """SELECT sp.id, sp.page_id, sp.start, sp.end, length(p.text) AS text_len,
                  CASE WHEN sp.start >= 0 AND sp.end > sp.start
                            AND sp.end <= length(p.text)
                       THEN substr(p.text, sp.start + 1, sp.end - sp.start)
                  END AS quote
           FROM spans sp JOIN pages p ON p.id=sp.page_id
           WHERE p.source_id=?
           ORDER BY p.ordinal, sp.start, sp.end, sp.id""",
        (source_id,),
    ).fetchall()
    meta = {}
    order = {}
    for item in rows:
        span_id = item["id"]
        start, end = item["start"], item["end"]
        valid = (
            isinstance(start, int) and isinstance(end, int)
            and 0 <= start < end <= item["text_len"]
            and item["quote"] is not None and bool(item["quote"].strip())
        )
        meta[span_id] = (item["page_id"], start) if valid else None
        positions = order.setdefault(item["page_id"], {})
        positions[span_id] = len(positions)
    for block in blocks:
        pages = set()
        for span_id in block.span_ids:
            info = meta.get(span_id)
            if info is None:
                return False
            pages.add(info[0])
        if len(pages) != 1:
            return False
        page_id = next(iter(pages))
        page_order = order.get(page_id, {})
        indices = [page_order.get(span_id) for span_id in block.span_ids]
        if any(index is None for index in indices):
            return False
        if indices != list(range(indices[0], indices[0] + len(indices))):
            return False
    return True


def replace(db, cid, source_id, source_version, blocks):
    """Atomically replace the derived index of one valid source."""
    blocks = tuple(blocks)
    _anchors(blocks)
    for block in blocks:
        if block.source_id != source_id:
            raise RetrievalIndexError("block source mismatch")
    row = db.execute(
        """SELECT version,role FROM sources
           WHERE id=? AND course_id=? AND superseded_at IS NULL""",
        (source_id, cid)).fetchone()
    if row is None:
        raise RetrievalIndexError("unknown or superseded source")
    if source_version != row["version"]:
        raise RetrievalIndexError("stale source version")
    texts = _validate_spans(db, source_id, blocks)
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
        if row["role"] == "textbook":
            from .knowledge import write
            write(db, source_id, blocks, texts)
        db.execute(f"RELEASE {_SAVEPOINT}")
    except BaseException:
        db.execute(f"ROLLBACK TO {_SAVEPOINT}")
        db.execute(f"RELEASE {_SAVEPOINT}")
        raise


def load_with_status(db, cid, source_id):
    """Return ``(blocks, status)`` for one source's snapshot.

    Status is one of ``ok``, ``missing``, ``stale`` (source superseded, wrong
    course or newer version), ``unsupported`` (unknown index version) or
    ``damaged`` (count/position mismatch, malformed JSON or invalid members).
    Only ``ok`` returns blocks; an empty tuple is a valid empty index.
    """
    row = db.execute(
        """SELECT rs.source_version, rs.index_version, rs.block_count,
                  s.id AS source_id, s.course_id, s.superseded_at,
                  s.version AS live_version
           FROM retrieval_sources rs LEFT JOIN sources s ON s.id=rs.source_id
           WHERE rs.source_id=?""",
        (source_id,)).fetchone()
    if row is None:
        return None, "missing"
    if (row["source_id"] is None or row["course_id"] != cid
            or row["superseded_at"] is not None
            or row["source_version"] != row["live_version"]):
        return None, "stale"
    if row["index_version"] != INDEX_VERSION:
        return None, "unsupported"
    rows = db.execute(
        """SELECT anchor_span_id, position, span_ids_json, section_path_json,
                  kind, terms_json, flags_json, confidence
           FROM retrieval_blocks WHERE source_id=?
           ORDER BY position, anchor_span_id""", (source_id,)).fetchall()
    if len(rows) != row["block_count"]:
        return None, "damaged"
    if any(item["position"] != index for index, item in enumerate(rows)):
        return None, "damaged"
    blocks = []
    for item in rows:
        block = _row_block(source_id, item)
        if block is None:
            return None, "damaged"
        blocks.append(block)
    if blocks and not _members_valid(db, source_id, blocks):
        return None, "damaged"
    return tuple(blocks), "ok"


def load(db, cid, source_id):
    """Return the source's blocks, or None when no valid snapshot exists."""
    blocks, _status = load_with_status(db, cid, source_id)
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
