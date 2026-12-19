"""Select current, course-local evidence before answering or considering generation."""

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class Decision:
    status: str
    route_reason: str
    notice: str
    evidence: list[dict] = field(default_factory=list)
    claims: list[dict] = field(default_factory=list)


def insufficient(reason="missing_evidence", notice="当前资料没有足够依据，请补充相关原文。"):
    return Decision("insufficient", reason, notice)


def quoted(items, reason="source"):
    if not items:
        return insufficient()
    return Decision("quoted", reason, "以下为资料原文，请结合上下文核对。", items, [
        {"text": item["quote"], "kind": "quote", "evidence_ids": [item["id"]], "conditions": []}
        for item in items
    ])


# Match whole predicates, with negatives before their positive suffixes.
_PREDICATES = {
    ("depth", "not_required"): r"不(?:要求|需要|必|用|需)掌握|无需掌握",
    ("exam", "excluded"): r"不(?:纳入|列入|计入|属于|在|包含在)(?:本次)?(?:期末|期中)?(?:考试|考查)?范围(?:内)?|不(?:考查|考察|考试|考)|免考",
    ("task", "optional"): r"不必做|不用做|无需做|可不做|(?:为|是)?选做",
    ("depth", "understand"): r"(?:只需|仅需|只要|只|仅)?了解",
    ("depth", "required"): r"(?:要求|需要|必须|务必|应当|需|要)?掌握",
    ("task", "required"): r"(?:为|是)?必做|必须做|一定要做",
    ("exam", "included"): r"(?:纳入|列入|计入|属于|在|包含在)(?:本次)?(?:期末|期中)?(?:考试|考查)?范围(?:内)?|必考|会考|要考|考查",
}
_PREDICATE = re.compile("|".join(f"(?P<p{i}>{p})" for i, p in enumerate(_PREDICATES.values())))
_EXAM = re.compile(r"(?:上次|本次|下次|上学期|本学期|下学期)?(?:期中|期末|月考|小测)")
_DIMENSIONS = {
    "task": r"必做|选做|必须做|不必做",
    "depth": r"掌握|了解",
    "exam": r"考不考|会考|必考|范围|考试|要考|不考|跳过|考吗|是否考|考查",
}


def scope_facts(text: str) -> list[tuple[str, str, str]]:
    facts = []
    for clause in re.split(r"[。！；;，,\n]", re.sub(r"[ \t]", "", text)):
        if re.search(r"若|如果|除非|可能|未定|待定|是否|[?？]", clause):
            continue
        clause = re.split(r"[:：]", clause)[-1]
        clause = _EXAM.sub("", clause)
        clause = re.sub(r"^(?:本节|本章|本次|本课|本次考试|考试范围|要求：)+", "", clause)
        matches = list(_PREDICATE.finditer(clause))
        if len(matches) != 1:
            continue
        predicate = matches[0]
        left, right = clause[:predicate.start()], clause[predicate.end():]
        if left and right and right not in ("即可", "内容", "部分"):
            continue
        subject = re.sub(r"的(?:出入|操作)顺序$", "", left or right)
        if re.search(r"不|未|非|无需|禁止|取消", subject):
            continue
        dimension, tag = list(_PREDICATES)[int(predicate.lastgroup[1:])]
        for label in re.split(r"和|与|、|及", subject):
            if 0 < len(label) <= 40:
                facts.append((label, dimension, tag))
    return facts


def group_scopes(slides: list[dict]) -> dict[tuple[str, str, str], list[str]]:
    """One representative per compatible group, opposing IDs for conflicts."""
    buckets = defaultdict(dict)
    exams = {}
    for slide in slides:
        source = slide["source_id"]
        for sentence in re.split(r"[。；;\n]", slide["quote"]):
            contexts = _EXAM.findall(sentence)
            if contexts:
                exams[source] = contexts[0].removeprefix("本次") if len(set(contexts)) == 1 else None
            exam = exams.get(source, "")
            if exam is None:
                continue
            for label, dimension, tag in scope_facts(sentence):
                buckets[label, dimension, exam].setdefault(tag, slide["id"])
    groups = {}
    for key, tags in buckets.items():
        if key[1] == "depth" and "required" not in tags:
            groups[key] = [next(iter(tags.values()))]
        else:
            groups[key] = list(dict.fromkeys(tags.values()))
    return groups


def _spans(db, cid, role):
    rows = db.execute(
        """SELECT sp.id, s.id source_id, substr(p.text, sp.start+1, sp.end-sp.start) quote
           FROM spans sp JOIN pages p ON p.id=sp.page_id JOIN sources s ON s.id=p.source_id
           WHERE s.course_id=? AND s.role=? AND s.superseded_at IS NULL
             AND sp.start>=0 AND sp.end>sp.start AND sp.end<=length(p.text)
           ORDER BY s.id, p.ordinal, sp.start""", (cid, role))
    return [dict(row) for row in rows]


def conflicts(db: sqlite3.Connection, cid: str) -> list[dict]:
    groups = group_scopes(_spans(db, cid, "slides"))
    return [{"label": key[0], "evidence_ids": ids}
            for key, ids in sorted(groups.items()) if len(ids) > 1]


def _resolve(db, cid, ids):
    from app.services.search import evidence

    return [evidence(db, cid, eid) for eid in ids]


def _scope(db, cid, q):
    groups = group_scopes(_spans(db, cid, "slides"))
    subjects = [label for label, _, _ in groups if label in q]
    if not subjects:
        return insufficient("missing_scope", "课件中没有找到该对象的明确要求。")
    label = max(subjects, key=len)
    dim = next((name for name, pattern in _DIMENSIONS.items() if re.search(pattern, q)), None)
    context = _EXAM.search(q)
    hits = []
    for (subject, dimension, exam), ids in groups.items():
        if subject != label or (dim and dim != dimension):
            continue
        if context and exam and context[0].removeprefix("本次") != exam:
            continue
        if len(ids) > 1:
            return Decision("conflict", "scope_conflict", "课件中有相互矛盾的要求，请向老师确认。",
                            _resolve(db, cid, ids))
        hits.extend(ids)
    if not hits:
        return insufficient("missing_scope", "课件没有明确说明这一点，不能把学习要求当作考试范围。")
    return quoted(_resolve(db, cid, list(dict.fromkeys(hits))[:4]), "scope")


_EXERCISE = re.compile(r"(?:练习|习题|作业|第(?=[一二三四五六七八九十百\d]+题))([一二三四五六七八九十百\d]+)题?")


def practice(db, cid, q):
    """A reference selects a statement, never an answer or a hard-coded position."""
    ref = _EXERCISE.search(q)
    if not ref:
        return None
    matches = []
    for item in _spans(db, cid, "exercise"):
        text = re.sub(r"\s+", "", item["quote"])
        labels = list(_EXERCISE.finditer(text))
        for i, label in enumerate(labels):
            if label[1] == ref[1]:
                end = labels[i+1].start() if i+1 < len(labels) else len(text)
                matches.append((item["id"], text[label.end():end].lstrip("：:")))
    if len(matches) != 1:
        return insufficient("ambiguous_exercise", "无法唯一定位该练习，请核对题号与材料。")
    eid, statement = matches[0]
    return _resolve(db, cid, [eid])[0], statement


def _explicit_fact(db, cid, q, topic, predicate, role="slides"):
    # Match a complete subject immediately adjacent to its predicate. A score
    # for 链栈, or for 栈的应用, is not a score for 栈.
    topic = re.sub(r"^(?:请问|教材|给出|本次|期末|期中|考试|本课|老师|的)+", "", topic)
    topic = topic.replace("的", "")
    if not topic:
        return insufficient("missing_detail")
    match = re.compile(r"(?:^|[：:，,])(?:本次|期末|期中|考试|本课|老师|教材|给出)*" + re.escape(topic) + predicate)
    # Exact scope and formula checks must not depend on the process-wide
    # ranking mode or lose a matching statement beyond the first 12 hits.
    for item in _spans(db, cid, role):
        for sentence in re.split(r"[。；\n]", item["quote"]):
            if "期中" in q and "期末" in sentence or "期末" in q and "期中" in sentence:
                continue
            if match.search(re.sub(r"\s+|的", "", sentence)):
                return quoted(_resolve(db, cid, [item["id"]]))
    return insufficient("missing_detail", "资料中没有这项明确说明，不能从其他要求推断。")


def check_specifics(db, cid, q, intent):
    """Special requests must have positive support before generic retrieval."""
    if score := re.search(r"占|几分|多少分|分值|分数|权重", q):
        return _explicit_fact(db, cid, q, q[:score.start()], r"(?:占|分值|分数|共|权重|为|是|[:：])*\d+(?:\.\d+)?(?:分|%)")
    if formula := re.search(r"公式|表达式", q):
        return _explicit_fact(db, cid, q, q[:formula.start()], r"(?:公式|表达式).*?[=≠≥≤<>]", "textbook")
    if re.search(r"编程语言|程序设计语言", q):
        return _explicit_fact(db, cid, q, "指定", r"(?:使用|用)?(?:编程语言|语言)?(?:是|为)?(?:Python|Java|C\+*|Rust|Go)")
    if re.search(r"原题|必考|一定.*考", q) or (_EXERCISE.search(q) and "考" in q):
        ref = _EXERCISE.search(q)
        if ref:
            return _explicit_fact(db, cid, q, ref[0], r"原题(?:必考|一定会考|必出)")
        if "必考" in q:
            return _explicit_fact(db, cid, q, q.split("必考")[0].removesuffix("是否"), r"必考")
        return insufficient("missing_detail")
    if intent == "scope" or re.search(r"课件|老师|讲义|跳过|必做|选做|掌握|了解|考不考|是否考|范围|不考|会考|考吗|考试", q):
        return _scope(db, cid, q)
    return None
