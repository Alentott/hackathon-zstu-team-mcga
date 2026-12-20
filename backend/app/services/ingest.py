import hashlib
import logging
import os
import re
import sqlite3
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

from app.errors import ApiError
from app.repositories.files import store_pdf
from app.services.page_labels import infer_page_labels
from app.services.pdf_extract import extract_pdf
from app.services.office import preview
from app.services.retrieval.types import RetrievalIndexError
from app.services.search import normalize_for_search

_log = logging.getLogger(__name__)
_INDEX_SAVEPOINT = "retrieval_index"

_EXERCISE = re.compile(r"练习[一二三四五六七八九十百零〇\d]+[：:]")
_SENTENCE = re.compile(r"[。！？!?；;]+[”’」』]*|(?<!\d)\.(?=\s|$)|\n+")


def ranges(text: str, role: str):
    """Only trim boundaries; never normalize or reassemble the original string."""
    exercises = list(_EXERCISE.finditer(text)) if role == "exercise" else []
    if exercises:
        boundaries = [m.start() for m in exercises]
    else:
        boundaries = [m.end() for m in _SENTENCE.finditer(text)]
    start = 0
    for stop in [*boundaries, len(text)]:
        while start < stop and text[start].isspace():
            start += 1
        end = stop
        while end > start and text[end - 1].isspace():
            end -= 1
        while start < end:
            cut = end
            if not exercises and end - start > 350:
                cut = max(text.rfind(ch, start + 180, start + 350) for ch in "，、, ")
                cut = cut + 1 if cut != -1 else start + 350
            if text[start:cut].strip():
                yield start, cut
            start = cut
        start = stop


def revision(db: sqlite3.Connection, cid: str, expected: int | None = None) -> int:
    row = db.execute("SELECT revision FROM courses WHERE id=? AND status='active'", (cid,)).fetchone()
    if not row:
        raise ApiError(404, "COURSE_NOT_FOUND", "课程不存在")
    if expected is not None and row["revision"] != expected:
        raise ApiError(409, "STALE_REVISION", "课程已有更新，请刷新")
    return row["revision"]


def bump(db: sqlite3.Connection, cid: str) -> int:
    db.execute(
        "UPDATE courses SET revision=revision+1, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
        (cid,),
    )
    return revision(db, cid)


def sources(db: sqlite3.Connection, cid: str) -> list[dict]:
    rows = db.execute(
        """SELECT s.id, s.name, s.role, s.kind, s.version, s.page_count, p.ordinal
           FROM sources s LEFT JOIN pages p ON p.source_id=s.id AND p.parse_state='empty'
           WHERE s.course_id=? AND s.superseded_at IS NULL ORDER BY s.rowid, p.ordinal""",
        (cid,),
    )
    result = {}
    for row in rows:
        item = dict(row)
        ordinal = item.pop("ordinal")
        source = result.setdefault(item["id"], {**item, "empty_ordinals": []})
        if ordinal is not None:
            source["empty_ordinals"].append(ordinal)
    return list(result.values())


def _retire(db, cid, sid):
    # The parent concept is the validity boundary for ALL its questions. Keep
    # historical rows/attempts, including questions that cite unlinked spans.
    db.execute(
        """WITH retired AS (
               SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id WHERE p.source_id=?
           )
           UPDATE concepts SET state='proposed' WHERE course_id=? AND id IN (
               SELECT concept_id FROM links WHERE span_id IN retired
               UNION
               SELECT q.concept_id FROM questions q, json_each(q.evidence_ids_json) e
               WHERE e.value IN retired
           )""",
        (sid, cid),
    )
    db.execute(
        """UPDATE links SET confirmed=0 WHERE concept_id IN
           (SELECT id FROM concepts WHERE course_id=? AND state='proposed')""", (cid,),
    )
    db.execute(
        "UPDATE sources SET superseded_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND course_id=?",
        (sid, cid),
    )


def _configured_engine(engine):
    """Resolve the retrieval engine when the caller did not pass one."""
    if engine is None:
        return os.getenv("RETRIEVAL_ENGINE", "legacy").strip() or "legacy"
    return engine


def _index_source(db, cid, sid, warnings=None, engine=None):
    """Build the derived retrieval index after pages/spans are written.

    The index is derived data: a recoverable indexing failure rolls back only
    the derived snapshot and leaves the uploaded material intact with an
    observable warning. Database integrity errors are not swallowed; they
    propagate so the surrounding transaction fails as a whole.

    ``engine`` is the configured retrieval engine (``legacy`` or ``v2``).
    Only ``v2`` builds automatically; ``legacy`` must not create V2 index
    rows. Manual backfill (scripts/reindex_retrieval.py) is independent of
    this switch.
    """
    if _configured_engine(engine) != "v2":
        return False
    from app.services.retrieval import indexer

    db.execute(f"SAVEPOINT {_INDEX_SAVEPOINT}")
    try:
        indexer.build(db, cid, sid, persist=True)
        db.execute(f"RELEASE {_INDEX_SAVEPOINT}")
        return True
    except RetrievalIndexError as exc:
        db.execute(f"ROLLBACK TO {_INDEX_SAVEPOINT}")
        db.execute(f"RELEASE {_INDEX_SAVEPOINT}")
        _log.warning("retrieval index build failed for source %s: %s", sid, exc)
        if warnings is not None:
            warnings.append({"ordinal": 0, "code": "RETRIEVAL_INDEX_FAILED"})
        return False
    except BaseException:
        # Never leave a dangling savepoint; database/integrity errors keep failing.
        db.execute(f"ROLLBACK TO {_INDEX_SAVEPOINT}")
        db.execute(f"RELEASE {_INDEX_SAVEPOINT}")
        raise


def insert_source(db, cid, role, name, kind, digest, version, key, pages, labels=None,
                  warnings=None, engine=None):
    sid = uuid4().hex
    db.execute(
        """INSERT INTO sources(id,course_id,role,name,kind,sha256,version,storage_key,page_count)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (sid, cid, role, name, kind, digest, version, key, len(pages)),
    )
    for ordinal, text in enumerate(pages, 1):
        pid = uuid4().hex
        db.execute(
            """INSERT INTO pages(id,source_id,ordinal,pdf_page,printed_label,text,parse_state)
               VALUES(?,?,?,?,?,?,?)""",
            (pid, sid, ordinal, ordinal if kind == "pdf" else None,
             labels[ordinal - 1] if labels else None, text, "ok" if text.strip() else "empty"),
        )
        db.executemany(
            "INSERT INTO spans(id,page_id,start,end,norm_for_search) VALUES(?,?,?,?,?)",
            ((uuid4().hex, pid, a, b, normalize_for_search(text[a:b])) for a, b in ranges(text, role)),
        )
    _index_source(db, cid, sid, warnings, engine=engine)
    return sid


def _inferred_labels(pages: list[str], warnings: list) -> list[str | None] | None:
    """Printed labels for a first-import PDF only.

    A pure deterministic pass over the extracted texts (no database access);
    a failure leaves the labels empty — manual revision still works — without
    breaking the upload transaction.
    """
    try:
        labels = infer_page_labels(pages)
    except Exception:  # the inference itself must never fail an ingest
        _log.warning("printed label inference failed", exc_info=True)
        warnings.append({"ordinal": 0, "code": "PAGE_LABELS_FAILED"})
        return None
    return labels if any(label is not None for label in labels) else None


def ingest(db: sqlite3.Connection, cid: str, data_dir: Path, role: str, name: str,
           content: bytes | str, replace_id: str | None = None,
           *, engine: str | None = None, filename: str | None = None) -> dict:
    is_pdf = isinstance(content, bytes)
    if not is_pdf:
        if role != "exercise":
            raise ApiError(422, "INVALID_ROLE", "只有练习可以粘贴文本")
        if len(content) > 20_000:
            raise ApiError(413, "SOURCE_TOO_LARGE", "练习不能超过两万字")
        if not content.strip():
            raise ApiError(422, "SOURCE_UNREADABLE", "练习不能为空")
    digest = hashlib.sha256(content if is_pdf else content.encode()).hexdigest()
    current = sources(db, cid)
    version = 1
    if replace_id is not None:
        old = next((s for s in current if s["id"] == replace_id), None)
        if not old:
            raise ApiError(404, "SOURCE_NOT_FOUND", "资料不存在")
        if old["role"] != role:
            raise ApiError(422, "ROLE_MISMATCH", "替换资料的角色必须相同")
        version = old["version"] + 1

    match = db.execute(
        "SELECT id FROM sources WHERE course_id=? AND role=? AND sha256=? AND superseded_at IS NULL",
        (cid, role, digest),
    ).fetchone()
    index_warnings = []
    if match:
        sid = match["id"]
        rev = revision(db, cid)
    else:
        if not replace_id and len(current) >= 10:
            raise ApiError(413, "SOURCE_LIMIT", "每门课程最多保留 10 份当前资料")
        # Deduplicate the original bytes before conversion, which may change PDF metadata.
        if is_pdf:
            content = preview(content, filename or "")
        pages = extract_pdf(content) if is_pdf else [content]
        labels = _inferred_labels(pages, index_warnings) if is_pdf else None
        with store_pdf(data_dir, content) if is_pdf else nullcontext(None) as key:
            if replace_id:
                _retire(db, cid, replace_id)
            sid = insert_source(db, cid, role, name, "pdf" if is_pdf else "text",
                                digest, version, key, pages, labels,
                                warnings=index_warnings, engine=engine)
            rev = bump(db, cid)
            current = sources(db, cid)
    source = next(s for s in current if s["id"] == sid)
    warnings = [{"ordinal": n, "code": "EMPTY_PAGE"} for n in source["empty_ordinals"]]
    warnings.extend(index_warnings)
    return {"source": source, "revision": rev, "deduplicated": bool(match), "warnings": warnings}
