"""Load authorized source ranges. Titles and page numbers come from the database."""
import hashlib
import json
import sqlite3

from app.errors import ApiError
from app.services.ingest import revision as check_revision


def scope_hash(scope: dict) -> str:
    packed = json.dumps(scope, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(packed.encode()).hexdigest()


def load_scope(db: sqlite3.Connection, cid: str, revision: int, sources: list[dict]) -> dict:
    check_revision(db, cid, revision)
    if not sources:
        raise ApiError(400, "INVALID_INPUT", "请至少选择一份资料")
    seen = set()
    loaded = []
    versions = []
    selected = filtered = 0
    for item in sources:
        key = (item["source_id"], item["from_ordinal"], item["to_ordinal"])
        if key in seen:
            raise ApiError(400, "INVALID_INPUT", "选区重复")
        seen.add(key)
        if item["from_ordinal"] > item["to_ordinal"]:
            raise ApiError(400, "INVALID_INPUT", "页序范围无效")
        row = db.execute(
            """SELECT id, role, name, version, page_count FROM sources
               WHERE id=? AND course_id=? AND superseded_at IS NULL""",
            (item["source_id"], cid),
        ).fetchone()
        if not row:
            raise ApiError(404, "SOURCE_NOT_FOUND", "资料不存在或已失效")
        if row["version"] != item["version"]:
            raise ApiError(409, "STALE_SOURCE", "资料已换版，请重新选择范围")
        if item["to_ordinal"] > row["page_count"]:
            raise ApiError(400, "INVALID_INPUT", "页序超出资料范围")
        pages = []
        for page in db.execute(
            """SELECT id, ordinal, pdf_page, printed_label, text, parse_state
               FROM pages WHERE source_id=? AND ordinal BETWEEN ? AND ? ORDER BY ordinal""",
            (row["id"], item["from_ordinal"], item["to_ordinal"]),
        ):
            selected += 1
            spans = []
            if page["parse_state"] != "ok" or not page["text"].strip():
                filtered += 1
            else:
                for span in db.execute(
                    "SELECT id, start, end FROM spans WHERE page_id=? ORDER BY start, id",
                    (page["id"],),
                ):
                    quote = page["text"][span["start"]:span["end"]]
                    if quote.strip():
                        spans.append({
                            "sid": span["id"], "start": span["start"], "end": span["end"],
                            "text": quote, "ordinal": page["ordinal"],
                            "source_id": row["id"], "version": row["version"],
                        })
            pages.append({
                "page_id": page["id"], "ordinal": page["ordinal"], "pdf_page": page["pdf_page"],
                "printed_label": page["printed_label"], "text": page["text"],
                "parse_state": page["parse_state"], "spans": spans,
            })
        versions.append({"source_id": row["id"], "version": row["version"], "role": row["role"], "name": row["name"]})
        loaded.append({
            "source_id": row["id"], "version": row["version"], "role": row["role"], "name": row["name"],
            "from_ordinal": item["from_ordinal"], "to_ordinal": item["to_ordinal"], "pages": pages,
        })
    spans = [span for source in loaded for page in source["pages"] for span in page["spans"]]
    if not spans:
        raise ApiError(422, "EMPTY_SOURCE", "选中范围内没有可读取的原文")
    return {
        "revision": revision, "sources": loaded, "spans": spans, "versions": versions,
        "coverage": {"selected": selected, "processed": 0, "filtered": filtered, "pending": selected - filtered},
    }


def source_versions_match(db: sqlite3.Connection, cid: str, versions: list[dict]) -> bool:
    for item in versions:
        row = db.execute(
            "SELECT version FROM sources WHERE id=? AND course_id=? AND superseded_at IS NULL",
            (item["source_id"], cid),
        ).fetchone()
        if not row or row["version"] != item["version"]:
            return False
    return True
