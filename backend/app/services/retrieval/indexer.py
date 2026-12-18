"""Build the derived retrieval index from the authoritative source chain (T04).

Contract 01 §2:

    indexer.build(db, cid, source_id, *, persist: bool) -> tuple[Block, ...]

The index is derived data. ``build`` reads the valid source's pages and spans
from the database, feeds page-ordered ``PageInput`` snapshots into T03's
``structure.analyze``, supplements normalized terms through T02's
``normalize.match_key`` and, only when ``persist=True``, replaces the source's
snapshot atomically through T01's ``store.replace``.

Safety rules enforced here (beyond T01's own checks):

* the source must be active, belong to this course and not be superseded;
* stored span offsets must satisfy ``0 <= start < end <= len(text)`` and slice
  non-empty original text;
* every block belongs to this source and every span id resolves inside it;
* a multi-span group lives on one page and references consecutive spans in
  original page order (never reversed, never skipping a non-empty span);
* anchors are unique and every non-empty span is covered by some group;
* original page text and offsets are never modified and no external model or
  network call is ever made.
"""

from __future__ import annotations

from dataclasses import replace

from app.services.retrieval import normalize, store, structure
from app.services.retrieval.types import (
    Block, PageInput, RetrievalIndexError, SpanRef,
)


def _load_pages(db, source_id):
    pages = db.execute(
        "SELECT id, ordinal, text FROM pages WHERE source_id=? ORDER BY ordinal, id",
        (source_id,),
    ).fetchall()
    if not pages:
        raise RetrievalIndexError("source has no pages")
    rows = db.execute(
        """SELECT sp.id, sp.page_id, sp.start, sp.end
           FROM spans sp JOIN pages p ON p.id=sp.page_id
           WHERE p.source_id=?
           ORDER BY p.ordinal, sp.start, sp.end, sp.id""",
        (source_id,),
    ).fetchall()
    by_page = {}
    for row in rows:
        by_page.setdefault(row["page_id"], []).append(row)

    page_inputs = []
    span_order = {}
    texts = {}
    for page in pages:
        text = page["text"]
        spans = []
        for index, row in enumerate(by_page.get(page["id"], ())):
            start, end = row["start"], row["end"]
            if not isinstance(start, int) or not isinstance(end, int):
                raise RetrievalIndexError("invalid span offsets")
            if not 0 <= start < end <= len(text):
                raise RetrievalIndexError("span offsets outside page text")
            if not text[start:end].strip():
                raise RetrievalIndexError("empty span quote")
            try:
                ref = SpanRef(row["id"], start, end)
            except ValueError as exc:
                raise RetrievalIndexError(str(exc)) from None
            spans.append(ref)
            span_order[ref.id] = (page["ordinal"], index)
            texts[ref.id] = text[start:end]
        try:
            page_inputs.append(
                PageInput(source_id, page["ordinal"], text, tuple(spans)))
        except ValueError as exc:
            raise RetrievalIndexError(str(exc)) from None
    return tuple(page_inputs), span_order, texts


def _validate_blocks(source_id, blocks, span_order):
    anchors = []
    covered = set()
    for block in blocks:
        if block.source_id != source_id:
            raise RetrievalIndexError("block source mismatch")
        unknown = [sid for sid in block.span_ids if sid not in span_order]
        if unknown:
            raise RetrievalIndexError("block spans outside source")
        if len(block.span_ids) > 1:
            places = [span_order[sid] for sid in block.span_ids]
            ordinals = {ordinal for ordinal, _ in places}
            if len(ordinals) != 1:
                raise RetrievalIndexError("block spans across pages")
            indices = [index for _, index in places]
            if indices != list(range(indices[0], indices[0] + len(indices))):
                raise RetrievalIndexError("block spans not consecutive, ordered")
        anchors.append(block.span_ids[0])
        covered.update(block.span_ids)
    if len(set(anchors)) != len(anchors):
        raise RetrievalIndexError("duplicate anchor span in blocks")
    if set(span_order) - covered:
        raise RetrievalIndexError("non-empty span omitted from index")


def _with_terms(block, texts):
    """Supplement normalized terms; original text is never rewritten."""
    pieces = ["".join(texts[sid] for sid in block.span_ids)]
    pieces.extend(texts[sid] for sid in block.span_ids)
    terms = []
    seen = set()
    for piece in pieces:
        key = normalize.match_key(piece)
        if key and key not in seen:
            seen.add(key)
            terms.append(key)
    return replace(block, terms=tuple(terms))


def build(db, cid, source_id, *, persist: bool) -> tuple[Block, ...]:
    """Build the retrieval index for one active source of one course."""
    row = db.execute(
        """SELECT version FROM sources
           WHERE id=? AND course_id=? AND superseded_at IS NULL""",
        (source_id, cid),
    ).fetchone()
    if row is None:
        raise RetrievalIndexError("unknown or superseded source")

    pages, span_order, texts = _load_pages(db, source_id)
    try:
        raw_blocks = tuple(structure.analyze(pages))
    except ValueError as exc:
        raise RetrievalIndexError(f"structure analysis failed: {exc}") from None
    _validate_blocks(source_id, raw_blocks, span_order)
    blocks = tuple(_with_terms(block, texts) for block in raw_blocks)
    if persist:
        store.replace(db, cid, source_id, row["version"], blocks)
    return blocks


# Resource ceiling for query-time in-memory builds of unindexed old sources.
# Above it the caller gets None and should show a "please backfill" hint
# instead of building; it must never fall back to another course or network.
MAX_INLINE_SPANS = 20_000


def build_inline(db, cid, source_id, *, max_spans=MAX_INLINE_SPANS):
    """Build one unindexed source in memory, or None when over the cap."""
    row = db.execute(
        """SELECT 1 FROM sources
           WHERE id=? AND course_id=? AND superseded_at IS NULL""",
        (source_id, cid),
    ).fetchone()
    if row is None:
        raise RetrievalIndexError("unknown or superseded source")
    count = db.execute(
        """SELECT count(*) FROM spans sp JOIN pages p ON p.id=sp.page_id
           WHERE p.source_id=?""", (source_id,),
    ).fetchone()[0]
    if count > max_spans:
        return None
    return build(db, cid, source_id, persist=False)


__all__ = ["build", "build_inline", "MAX_INLINE_SPANS"]
