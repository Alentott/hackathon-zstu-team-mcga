"""Local textbook vocabulary. Store lookup keys, never a copy of the answer."""
from dataclasses import dataclass
import re

from .normalize import match_key
from .types import INDEX_VERSION

_HEAD = re.compile(
    r"^(?:所谓)?[“「]?([一-龥]{1,24}?)[”」]?(?:\(([a-z][a-z-]{0,60})\))?"
    r"(的单位是|的单位为|的方向与|的方向是|定义为|是指|是|指出|指|提供了|等于|表示|衡量|反映|描述|遵循|属于|规定|说明)"
    r"(.{1,300})$"
)
_VETO = re.compile(r"[?#]|是否|尚未|未知|未定义|不作定义|未给出|不确定|未说明|不详|本章小结|什么|怎么|如何")
_BAD_END = re.compile(r"(?:不|不是|并非|未|的|没|无|非|不能|没有|不等)$")
_TYPES = {"指出": "law", "规定": "law", "说明": "law", "衡量": "measure",
          "反映": "measure", "表示": "meaning", "描述": "meaning", "等于": "equation",
          "提供了": "capability", "遵循": "rule", "的单位是": "unit", "的单位为": "unit",
          "的方向与": "direction", "的方向是": "direction"}


@dataclass(frozen=True)
class Entry:
    subject: str
    predicate: str
    alias: str = ""


def extract(text):
    """Parse independent clauses. Never inherit the previous subject here."""
    if not text or len(text) > 768:
        return ()
    compact = "".join(match_key(text).split()).replace("‐", "-")
    if _VETO.search(compact):
        return ()
    entries = {}
    # Figure references carry no subject, but the clause after them can.
    compact = re.sub(r"^(?:如|参见)?图[0-9]+(?:[-.][0-9]+)*(?:所示)?,", "", compact)
    for clause in re.split(r"[.;]", compact):
        # A naming construction can bind several parallel objects. Only
        # quoted names with an explicit positive predicate are eligible.
        for part in clause.split(","):
            named = re.fullmatch(r"([^,]{2,90}?)(?:被称为|称为|叫作|叫做|称作|定义为)[“「]([一-龥]{1,24})[”」]", part)
            if named and not re.search("不|未|没|非|禁止|错误|不能|若|假如", named[1]):
                term = named[2]
                entries[term, "definition"] = Entry(term, "definition")
        m = _HEAD.fullmatch(clause)
        if not m:
            continue
        subject, alias, verb, value = m.groups()
        if (_BAD_END.search(subject) or subject in {"以下", "以上", "但", "这", "那", "这里", "下列", "其实", "也就"}
                or subject.endswith(("实际上", "通常", "一般", "往往", "因此", "就", "还", "也"))
                or subject.startswith(("它", "其", "注", "例如", "如果", "当"))
                or value.startswith((",", "否", "不", "未", "错误", "哪", "由谁", "不是"))):
            continue
        predicate = _TYPES.get(verb, "definition")
        if re.match(r"(?:一种|一个)?(?:矢量|标量|向量)(?:,|$)", value):
            predicate = "class"
        entries[subject, predicate] = Entry(subject, predicate, alias or "")
    return tuple(entries.values())


def eligible(block):
    return (block.kind in ("definition", "body") and
            not any(re.search("摘要|概述|小结|overview|summary", v, re.I)
                    for v in (*block.flags, *block.section_path)))


def write(db, source_id, blocks, texts):
    def rows():
        for block in blocks:
            if eligible(block):
                text = "".join(texts[sid] for sid in block.span_ids)
                for entry in extract(text):
                    yield (source_id, block.span_ids[0], entry.subject, entry.predicate, entry.alias)
    db.executemany("""INSERT INTO retrieval_knowledge
                   (source_id,anchor_span_id,subject,predicate,alias) VALUES (?,?,?,?,?)""", rows())


def vocabulary(db, cid):
    rows = db.execute(
        """SELECT DISTINCT k.subject,k.predicate,k.alias FROM retrieval_knowledge k
           JOIN retrieval_sources rs ON rs.source_id=k.source_id
           JOIN sources s ON s.id=rs.source_id
           WHERE s.course_id=? AND s.role='textbook' AND s.superseded_at IS NULL
             AND rs.source_version=s.version AND rs.index_version=?
           ORDER BY k.subject,k.predicate,k.alias""", (cid, INDEX_VERSION))
    return tuple(Entry(*row) for row in rows)


def upgrade(db):
    """Backfill pre-006 active snapshots inside the startup migration transaction."""
    from .store import load
    for row in db.execute("""SELECT s.id,s.course_id FROM sources s
                             JOIN retrieval_sources rs ON rs.source_id=s.id
                             WHERE s.role='textbook' AND s.superseded_at IS NULL"""):
        blocks = load(db, row["course_id"], row["id"])
        if not blocks:
            continue
        texts = {r["id"]: r["part"] for r in db.execute(
            """SELECT sp.id,substr(p.text,sp.start+1,sp.end-sp.start) AS part
               FROM spans sp JOIN pages p ON sp.page_id=p.id WHERE p.source_id=?""", (row["id"],))}
        write(db, row["id"], blocks, texts)
