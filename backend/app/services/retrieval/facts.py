"""Query-time facts from current textbook spans. No generated text or persisted state."""
from dataclasses import dataclass, replace
import re

from app.services.claims import safe_text
from app.services.search import evidence
from .normalize import match_key
from .relations import _TABLE, _NUM, _UNIT
from .types import Hit, Subject, Support

_NAME = r"[一-龥a-z]{1,24}?"
_FIELDS = {"定义": "definition", "含义": "definition", "意思": "definition",
           "英文": "english", "英文名称": "english", "英文名": "english",
           "单位": "unit", "计量单位": "unit", "方向": "direction",
           "类型": "class", "类别": "class", "性质": "class"}
_LIST = re.compile(r"以及|和|与|及|、")
_INVALID = re.compile(r"[?？#]|未(?:给|知|定义|确定|说明|提供)|不(?:详|确定|作定义|一定)|是否|请问|小结|概述|目录|尚无|没有给出")
_KIND = r"矢量|标量|向量|基本量|导出量"
_GLOSS = r"(?:\(([a-z][a-z-]{0,62})\))?"
_END = r"(?=$|[,;.])"
_NEXT = re.compile(r"^(?:其|它|该量|该物理量|该概念|该指标|这一物理量|与|跟|和)")
_REL = re.compile(r"(?:与|和|跟)([一-龥]{1,24}?)(成正比|成反比|正相关|负相关|相等|无关)" + _END)


@dataclass(frozen=True)
class Fact:
    subject: str
    predicate: str
    value: str
    span_ids: tuple[str, ...]
    condition: str = ""


def key(text):
    return "".join(match_key(text).split())


def refine(query):
    """Only consume complete questions. Never discard an unrecognised field."""
    if query.ambiguous or query.intent not in ("compare", "explain") or len(query.raw) > 128:
        return query
    raw = re.sub(r"^(?:请问,?|请说明|请解释|请简述)", "", key(query.raw).rstrip("?."))
    raw = re.sub(r"^(?:教材中|课本中|书中)(?:的)?", "", raw)
    raw = raw.translate(str.maketrans("", "", "“”「」"))
    # Bind complete quantities to the two fields before generic question parsing.
    lookup = re.sub(r"^(?:根据表格|查表|根据表中数据|表中|表格中),?", "", raw)
    row = _TABLE.fullmatch(lookup)
    if row and row[1] != row[4]:
        return replace(query, subjects=(Subject(row[1]),), aspect="row_fact",
                       constraints=(row[2] + row[3], row[4], row[5] or ""))
    subjects = ()
    fields = ()
    join = re.fullmatch(rf"(?:什么是|什么叫做?)({_NAME})[?,](?:它|其|该量)的?({_NAME})(?:是什么|为多少)", raw)
    pair = re.fullmatch(rf"({_NAME})(?:与|和|、|跟)({_NAME})(?:的)?(?:分别)?(单位|计量单位|英文|方向|定义|含义)?(?:分别)?(?:是什么|指什么|是什么意思)", raw)
    single = re.fullmatch(rf"({_NAME})的([一-龥、]{{1,30}}?)(?:分别)?(?:是什么|有哪些|是什么呢)", raw)
    if join and join[2] in _FIELDS:
        subjects, fields = (join[1],), ("definition", _FIELDS[join[2]])
    elif single and _LIST.search(single[2]):
        parts = _LIST.split(single[2])
        if not 2 <= len(parts) <= 3 or not all(x in _FIELDS for x in parts):
            # Don't let an incomplete parse of a list become a definition lookup.
            if any(x in _FIELDS for x in parts):
                return replace(query, ambiguous=True)
            return query
        subjects, fields = (single[1],), tuple(_FIELDS[x] for x in parts)
    elif pair and (pair[3] or "分别" in raw):
        subjects = (pair[1], pair[2])
        fields = (_FIELDS.get(pair[3], "definition"),)
    elif single and single[2] in ("单位", "计量单位", "方向"):
        subjects, fields = (single[1],), (_FIELDS[single[2]],)
    if not subjects or len(set(subjects)) != len(subjects):
        return query
    return replace(query, subjects=tuple(Subject(s) for s in subjects),
                   aspect="facts", constraints=tuple(dict.fromkeys(fields)))


def extract(subject, pieces):
    """Return grounded predicates. A continuation inherits only its direct anchor."""
    result = []
    ids = ()
    relation_anchor = False
    for index, (span_ids, raw) in enumerate(pieces):
        text = key(raw)
        if not text or len(text) > 512 or _INVALID.search(text):
            break
        named = re.match(r"^" + re.escape(subject) + _GLOSS, text)
        gloss = None
        if named:
            gloss = named[1]
            tail = text[named.end():]
        elif index and _NEXT.match(text):
            tail = re.sub(r"^(?:其|它|该量|该物理量|该概念|该指标|这一物理量)", "", text)
        else:
            break
        ids += span_ids
        before = len(result)
        # Nested statements naming a second subject cannot provide an antecedent.
        clauses = re.split(r"[,;.]", tail.rstrip(".;"))
        first = clauses[0]
        definition = re.fullmatch(r"(?:是指|是|指|表示|定义为|等于)(.{1,160})", first)
        if definition and not re.search("^(?:否|不是|什么|指什么|由谁)", definition[1]):
            result.append(Fact(subject, "definition", definition[1], ids))
            if re.fullmatch(r"(?:一种|一个)?(" + _KIND + ")", definition[1]):
                result.append(Fact(subject, "class", re.sub("^(一种|一个)", "", definition[1]), ids))
        if gloss and definition:
            result.append(Fact(subject, "english", gloss, ids))
        for j, clause in enumerate(clauses):
            if j and (j != 1 or not definition):
                break
            field = re.fullmatch(r"(?:其|的)?(?:计量)?(单位|方向)(是|为|:|与)([^,;.]{1,48})", clause)
            if field and not re.search(r"^(?:否|什么|哪|不|未|待|无|尚)", field[3]):
                if field[1] == "单位" and (field[2] == "与" or not re.fullmatch(r"[一-龥a-z0-9°%℃/·^]{1,16}", field[3])):
                    continue
                value = ("与" if field[2] == "与" else "") + field[3]
                result.append(Fact(subject, _FIELDS[field[1]], value, ids))
        relation = _REL.fullmatch(first.removeprefix("的大小"))
        if relation and (named or relation_anchor):
            result.append(Fact(subject, "relation", relation[2], ids, relation[1]))
            relation_anchor = True
        else:
            relation_anchor = False
        if len(result) == before or (len(clauses) > 1 and not (
                len(clauses) == 2 and definition and result[-1].predicate in ("unit", "direction"))):
            break
    return tuple(result)


def _measurement(query, subject, pieces):
    """Only explicit pairs on the same row. Never calculate or interpolate."""
    if len(pieces) != 1:
        return ()
    ids, raw = pieces[0]
    known, requested, unit = query.constraints
    given = re.escape(subject) + r"(?:为|是|等于|=)?" + re.escape(known)
    target = re.escape(requested) + r"(?:为|是|等于|=|:)?" + rf"({_NUM})({_UNIT})"
    sep = r"(?:时|下)?,?(?:对应的)?"
    # Split only before another complete field name with a numeric value.
    # Preserve commas inside thousands and between the two fields of a pair.
    field = re.escape(subject) + r"(?:为|是|等于|=)?"
    next_row = re.compile(r",(?=(?:当|在|物体|商品)?" + field + r"[+-]?\d)")
    complete = re.compile(r"(?:当|在|物体|商品)?" + field + _NUM + _UNIT + sep + target)
    values = set()
    for row in key(raw).rstrip(".").split(";"):
        if _INVALID.search(row):
            continue
        rows = next_row.split(row)
        if len(rows) > 1 and all(complete.fullmatch(part) for part in rows):
            for part in rows:
                pair = re.fullmatch(r"(?:当|在|物体|商品)?" + given + sep + target, part)
                if pair and (not unit or pair[2] == unit):
                    values.add(pair[1] + pair[2])
            continue
        for left, right in ((given, target), (target, given)):
            pair = re.fullmatch(r"(?:当|在|物体|商品)?" + left + sep + right, row)
            if pair and (not unit or pair[2] == unit):
                values.add(pair[1] + pair[2])
    if len(values) != 1:
        return ()
    return (Fact(subject, "measurement", values.pop(), ids, known),)


def _required(query):
    return ("relation",) if query.aspect == "relation" else query.constraints


def _proof(query, subject, pieces):
    if query.aspect == "row_fact":
        return _measurement(query, subject, pieces)
    facts = extract(subject, pieces)
    selected = []
    for field in _required(query):
        fact = next((f for f in facts if f.predicate == field and
                     (field != "relation" or f.condition == key(query.constraints[0]))), None)
        if not fact:
            return ()
        selected.append(fact)
    return tuple(selected)


def candidates(ctx, query, hits, limit, stats):
    """Build ephemeral contiguous groups. Keep the IDs of every source span."""
    blocks = ctx.blocks
    extra = []
    if not query.subjects or len(query.subjects) > 2 or query.ambiguous:
        return ()
    for i, subj in enumerate(query.subjects):
        start = len(extra)
        subject = key(subj.surface)
        for pos, anchor in enumerate(blocks):
            anchor_text = key(ctx.quote(anchor))
            if query.aspect == "row_fact":
                if subject not in anchor_text or query.constraints[1] not in anchor_text:
                    continue
            elif not anchor_text.startswith(subject):
                continue
            pieces = []
            ids = ()
            width = 1 if query.aspect == "row_fact" else 3
            for block in blocks[pos:pos + width]:
                if (block.source_id != anchor.source_id or block.section_path != anchor.section_path
                        or block.kind not in ("body", "definition")
                        or any(re.search("摘要|概述|小结|overview|summary", part, re.I)
                               for part in (*block.flags, *block.section_path))
                        or len(ids) + len(block.span_ids) > 4):
                    break
                if ids:
                    prev, cur = ctx._meta[ids[-1]], ctx._meta[block.span_ids[0]]
                    if (prev["page_id"] != cur["page_id"] or prev["end"] > cur["start"]
                            or prev["text"][prev["end"]:cur["start"]].strip()):
                        break
                ids += block.span_ids
                pieces.extend(((sid,), ctx.span_text[sid]) for sid in block.span_ids)
                proof = _proof(query, subject, pieces)
                if not proof:
                    continue
                if query.aspect == "relation" and len(pieces) == 1:
                    break
                group = replace(anchor, span_ids=ids)
                extra.append(Hit(i, group, 1.0, ("local:fact",)))
                break
            if len(extra) - start > limit:
                return hits if query.aspect == "relation" else ()
    stats["fact_groups"] = len(extra)
    if query.aspect != "relation":
        return tuple(extra)
    return tuple(hits) + tuple(extra)


def verify(db, cid, query, hits):
    """Read fresh quotes; no values, offsets or guesses from the question are evidence."""
    groups = []
    for i, subj in enumerate(query.subjects):
        chosen = None
        values = {}
        for hit in hits:
            if hit.subject_index != i or hit.reasons != ("local:fact",):
                continue
            items = [evidence(db, cid, sid) for sid in hit.block.span_ids]
            if any(a["end"] > b["start"] for a, b in zip(items, items[1:])):
                continue
            if not all(item["role"] == "textbook" and item["source_id"] == hit.block.source_id
                       and item["ordinal"] == items[0]["ordinal"] and safe_text(item["quote"])
                       for item in items):
                continue
            pieces = [((item["id"],), item["quote"]) for item in items]
            proof = _proof(query, key(subj.surface), pieces)
            if not proof:
                continue
            for fact in proof:
                if fact.predicate not in ("unit", "class", "relation", "measurement"):
                    continue
                if fact.predicate in values and values[fact.predicate] != fact.value:
                    return Support(False, (chosen, hit), "conflict")
                values[fact.predicate] = fact.value
            if chosen is None:
                chosen = hit
        if chosen is None or any(set(g.block.span_ids) & set(chosen.block.span_ids) for g in groups):
            return Support(False, reason="missing_evidence")
        groups.append(chosen)
    return Support(True, tuple(groups), "local_only")
