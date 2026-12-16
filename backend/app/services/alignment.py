import json
import re
import sqlite3
from uuid import uuid4

from app.errors import ApiError
from app.services.search import evidence, normalize_for_search

KIND = {"textbook": "definition", "slides": "scope", "exercise": "practice"}


def _candidate_links(db, cid, names):
    from app.services.evidence_gate import scope_facts

    rows = db.execute(
        """SELECT sp.id,sp.norm_for_search,s.role FROM sources s
           JOIN pages p ON p.source_id=s.id JOIN spans sp ON sp.page_id=p.id
           WHERE s.course_id=? AND s.superseded_at IS NULL ORDER BY s.rowid,p.ordinal,sp.start""",
        (cid,),
    )
    for row in rows:
        if not any(name in row["norm_for_search"] for name in names):
            continue
        item = evidence(db, cid, row["id"])
        tag = None
        if row["role"] == "slides":
            facts = scope_facts(item["quote"])
            tags = {value for subject, _, value in facts if normalize_for_search(subject) in names}
            if facts and not tags:
                continue
            # "Not required" does not imply "understand" or "excluded".
            tag = next(iter(tags)) if len(tags) == 1 and "not_required" not in tags else "unknown"
        yield {"span_id": row["id"], "kind": KIND[row["role"]], "scope_tag": tag}


def align(db: sqlite3.Connection, cid: str, section: str) -> list[dict]:
    approved = {}
    for row in db.execute(
        "SELECT title,aliases_json FROM concepts WHERE course_id=? AND state='confirmed'", (cid,),
    ):
        names = {normalize_for_search(s) for s in [row["title"], *json.loads(row["aliases_json"])]}
        for name in names:
            approved[name] = (row["title"], names)
    candidates = {}
    for part in re.split(r"[,，、；;\n]", section):
        key = normalize_for_search(part)
        if not key:
            continue
        title, names = approved.get(key, (part.strip(), {key}))
        links = list(_candidate_links(db, cid, names))
        if links:
            candidates[title] = {"title": title, "origin": "rule", "links": links}
    return list(candidates.values())


def confirm(db: sqlite3.Connection, cid: str, title: str, aliases: list[str], links: list[dict]) -> str:
    seen = set()
    for link in links:
        sid = link["span_id"]
        item = evidence(db, cid, sid)
        if KIND[item["role"]] != link["kind"] or (link["kind"] != "scope" and link["scope_tag"]):
            raise ApiError(422, "INVALID_LINK", "资料角色与关联类型或范围标签不符")
        if sid in seen:
            raise ApiError(422, "DUPLICATE_LINK", "不能重复关联同一片段")
        seen.add(sid)
    old = db.execute(
        "SELECT id,state FROM concepts WHERE course_id=? AND title=?", (cid, title),
    ).fetchone()
    if old:
        if old["state"] == "confirmed":
            raise ApiError(409, "DUPLICATE_CONCEPT", "已确认同名概念")
        # Free the unique title without reactivating the old question bank,
        # attempt history or mastery. A re-confirmation always has a fresh ID.
        db.execute("UPDATE concepts SET title=title || '（历史·' || id || '）' WHERE id=?", (old["id"],))
    concept_id = uuid4().hex
    db.execute(
        """INSERT INTO concepts(id,course_id,title,aliases_json,chapter_order,state)
           SELECT ?,?,?,?,coalesce(max(chapter_order),0)+1,'confirmed'
           FROM concepts WHERE course_id=?""",
        (concept_id, cid, title, json.dumps(aliases, ensure_ascii=False), cid),
    )
    db.executemany(
        """INSERT INTO links(id,concept_id,span_id,kind,origin,confirmed,scope_tag)
           VALUES(?,?,?,?,'manual',1,?)""",
        ((uuid4().hex, concept_id, link["span_id"], link["kind"], link["scope_tag"]) for link in links),
    )
    return concept_id
