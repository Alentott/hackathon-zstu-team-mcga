"""Lexical retrieval only. Matching a phrase is not a claim verification."""

import json
import os
import re
import sqlite3
import unicodedata

from app.errors import ApiError

_PART = re.compile(r"[\u3400-\u9fff]+|[a-z0-9_]+|<=|>=|!=|==|[-+*/=<>≤≥≠]")
_GENERIC = {"掌握", "了解", "要求", "什么", "如何", "是否", "本次", "以下", "请问"}
_EXERCISE = re.compile(r"练习[一二三四五六七八九十百零〇\d]+")
_COMPARE_SUFFIX = re.compile(r"(?:有何|有什么|有哪些|的|有啥)?(?:区别|差异|不同|异同|对比)[?。!]*$")


def normalize_for_search(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).lower().split()).replace("压入", "入栈")


def _terms(phrase):
    terms = set()
    for part in _PART.findall(phrase):
        if len(part) > 1 and "\u3400" <= part[0] <= "\u9fff":
            terms.update(part[i:i+2] for i in range(len(part) - 1))
        else:
            terms.add(part)
    return terms - _GENERIC


def evidence(db: sqlite3.Connection, cid: str, eid: str) -> dict:
    row = db.execute(
        """SELECT sp.id,p.source_id,s.name,s.role,s.version,p.ordinal,p.pdf_page,
                  p.printed_label,sp.start,sp.end,p.text
           FROM spans sp JOIN pages p ON p.id=sp.page_id JOIN sources s ON s.id=p.source_id
           WHERE sp.id=? AND s.course_id=? AND s.superseded_at IS NULL""",
        (eid, cid),
    ).fetchone()
    if not row:
        raise ApiError(404, "EVIDENCE_NOT_FOUND", "证据不存在或已失效")
    item = dict(row)
    text = item.pop("text")
    a, b = item["start"], item["end"]
    if not 0 <= a < b <= len(text) or not text[a:b].strip():
        raise ApiError(422, "INVALID_EVIDENCE", "引文范围无效")
    item["quote"] = text[a:b]
    return item


def _approved_links(db, cid, phrase):
    ids = set()
    for row in db.execute(
        """SELECT c.title,c.aliases_json,l.span_id FROM concepts c JOIN links l ON l.concept_id=c.id
           WHERE c.course_id=? AND c.state='confirmed' AND l.confirmed=1""", (cid,),
    ):
        if any(normalize_for_search(s) == phrase for s in (row["title"], *json.loads(row["aliases_json"]))):
            ids.add(row["span_id"])
    return ids


def _rank(db, cid, phrase, role, limit):
    terms = _terms(phrase)
    if not terms:
        return []
    linked = _approved_links(db, cid, phrase)
    ranked = []
    rows = db.execute(
        """SELECT sp.id,sp.norm_for_search,sp.section
           FROM sources s JOIN pages p ON p.source_id=s.id JOIN spans sp ON sp.page_id=p.id
           WHERE s.course_id=? AND s.superseded_at IS NULL AND (? IS NULL OR s.role=?)
           ORDER BY s.rowid,p.ordinal,sp.start""",
        (cid, role, role),
    )
    for row in rows:
        text = row["norm_for_search"]
        exact = phrase in text
        title = row["id"] in linked or phrase == normalize_for_search(row["section"] or "")
        coverage = sum(t in text for t in terms) / len(terms)
        if not (exact or title) and coverage < 0.5:
            continue
        score = 5 * exact + 3 * title + 2 * coverage
        ranked.append((score, row["id"]))
    ranked.sort(key=lambda item: -item[0])
    return [eid for _, eid in ranked[:limit]]


def _practice_matches(db, cid, label, role):
    hits = _rank(db, cid, label, "exercise", 1)
    if not hits:
        return []
    prompt = normalize_for_search(evidence(db, cid, hits[0])["quote"])
    if label not in prompt:
        return []
    if role == "exercise":
        return hits
    definitions = db.execute(
        """SELECT d.span_id,sp.norm_for_search FROM links w JOIN concepts c ON c.id=w.concept_id
           JOIN links d ON d.concept_id=c.id JOIN spans sp ON sp.id=d.span_id
           JOIN pages p ON p.id=sp.page_id JOIN sources s ON s.id=p.source_id
           WHERE w.span_id=? AND c.course_id=? AND c.state='confirmed' AND w.confirmed=1
             AND d.kind='definition' AND d.confirmed=1 AND s.course_id=? AND s.superseded_at IS NULL
           ORDER BY s.rowid,p.ordinal,sp.start""",
        (hits[0], cid, cid),
    )
    # A single concept may cover several objects. Prefer definitions sharing
    # the specific prompt's terms rather than arbitrarily taking its first page.
    terms = _terms(prompt)
    ordered = sorted(definitions, key=lambda row: -len(terms & _terms(row["norm_for_search"])))
    return hits + [r["span_id"] for r in ordered]


def search(db: sqlite3.Connection, cid: str, q: str, role=None, limit=4,
           engine: str | None = None) -> list[dict]:
    phrase = normalize_for_search(q)
    exercise = _EXERCISE.search(phrase)
    if exercise and role in (None, "exercise"):
        ids = _practice_matches(db, cid, exercise.group(), role)
    else:
        mode = engine if engine is not None else os.getenv("RETRIEVAL_ENGINE", "legacy")
        if mode.strip() == "v2":
            items = _v2_search(db, cid, q, role, limit)
            if items is not None:
                return items
        comparison = _COMPARE_SUFFIX.sub("", re.sub(r"^(?:请)?(?:比较|对比)(?:一下)?", "", phrase))
        parts = [part.strip() for part in re.split(r"与|和|对比|\bvs\.?\s+", comparison) if part.strip()]
        if len(parts) == 2 and limit > 1:
            # Interleave both sides before truncation, even when one entity is frequent.
            groups = [_rank(db, cid, part, role, limit) for part in parts]
            ids = [group[i] for i in range(limit) for group in groups if i < len(group)]
        else:
            ids = _rank(db, cid, phrase, role, limit)
    return [evidence(db, cid, eid) for eid in list(dict.fromkeys(ids))[:limit]]


def _v2_search(db, cid, q, role, limit):
    """Unified recall/ranking path (T05).

    The engine was explicitly selected, so this path never degrades to the
    legacy ranker: a missing, damaged or over-limit index is rebuilt in memory
    or yields fewer/zero items (with a diagnostic ``stats`` record), never a
    silent engine switch. ``limit`` counts single Evidence rows; a complete
    evidence group (one or more spans) is emitted whole or not at all.
    """
    from app.services.retrieval import engine as retrieval_engine, rank

    query = retrieval_engine.prepare(db, cid, q, "keyword")
    stats = {}
    hits = retrieval_engine.retrieve(
        db, cid, query, role=role, per_subject=max(limit, 8), stats=stats)
    if len(query.subjects) > 1:
        hits = rank.interleave(hits)
    # /search counts single Evidence rows; a multi-span evidence group is
    # always emitted whole so a cross-line definition never arrives as half.
    # A group that does not fit the remaining capacity is skipped (the next
    # group that does fit may still be emitted); the result never exceeds
    # ``limit`` and is never padded with a truncated fragment.
    items = []
    seen = set()
    for hit in hits:
        if len(items) >= limit:
            break
        key = hit.block.span_ids
        # Dedupe by Evidence ID. A group that overlaps an already emitted
        # group would arrive incomplete if only its unseen members were
        # emitted, so it is skipped rather than treated as a separate answer.
        if any(sid in seen for sid in key):
            continue
        new_ids = [sid for sid in key if sid not in seen]
        if not new_ids or len(items) + len(new_ids) > limit:
            continue
        for sid in new_ids:
            seen.add(sid)
            items.append(evidence(db, cid, sid))
    return items
