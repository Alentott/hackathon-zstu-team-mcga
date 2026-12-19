"""Ground question slots in the active textbook, then verify independent evidence."""
from dataclasses import dataclass
import operator
import os
import re
import subprocess

from app.services.claims import safe_text
from app.services.evidence_gate import Decision, quoted
from app.services.search import evidence
from . import hybrid, knowledge
from .facts import key
from . import support
from .types import Query, Subject

# Match complete frames after replacing course entities, never a substring of a claim.
_FRAMES = {
    "definition": (
        r"(?:什么是|什么叫做?|怎么理解|如何理解|如何解释|怎样定义|怎么定义|解释一下|解释|理解|说说|介绍一下)@(?:这一概念|这个词|的含义|的意思|的定义)?",
        r"@(?:这个词|这一概念|这个概念|一词)?(?:在(?:课本|书|教材)(?:里|中|上))?(?:具体|究竟|到底)?"
        r"(?:是啥|是指什么|是什么意思|有什么含义|是什么含义|指的是什么|指什么|什么意思|是什么|怎么理解|如何理解|怎么定义的?|是怎么定义的|是如何定义的|是怎样定义的|的定义是什么|的含义是什么|的定义|的概念是什么)",
    ),
    "english": (r"@(?:的|对应的|用)?(?:英语|英文)(?:名称|术语|名)?(?:是哪个|叫什么|怎么说|怎么写|是什么|如何表示|是啥)",),
    "translation": (r"@(?:在中文里|的中文|中文|翻译成中文)(?:术语|名称|含义|意思)?(?:叫什么|怎么说|是什么|是哪个)",),
    "law": (r"@(?:的)?(?:主要|基本|具体)?(?:内容|说的|讲的|说明的|指出的)(?:是什么|是啥)", r"@(?:说|讲|指出|规定|说明)了什么"),
    "difference": (r"(?:怎么|怎样|如何)?(?:区分|区别|辨别|比较|对比)?@(?:与|和|跟|、|,|及)@(?:两者|这两个概念|这两者|二者|之间)?(?:怎么区分|如何区分|有啥区别|有何区别|有什么区别|有什么不同|区别在哪|的区别|有什么差别|有何不同|一样吗|分别是什么)",),
    "unit": (r"@(?:的|使用的|所用的)?(?:计量)?单位(?:叫啥|是什么|是啥|叫什么|如何表示|怎么写|是哪个)", r"@(?:和|与|、|跟|,)@(?:两者|这两个量)?(?:各自|分别|各)?(?:用什么单位|的单位是什么|用什么单位表示|的单位各是什么)"),
    "direction": (r"@(?:的)?方向(?:朝哪|是怎样的|指向哪里|如何|是什么|是怎么样的)",),
    "classification": (r"@(?:是|属于)(?:哪一类|哪一种|什么样的|什么类型的)物理量",),
    "related": (r"(?:为什么要学习|为什么要研究|为什么需要|怎么应用)@", r"@(?:的)?(?:有哪些|有什么|有何|的)?(?:实际|具体)?(?:应用|用途|例子|实例|应用场景|应用案例)",
                r"(?:能|可以)?(?:举个|举一个|举例说明)@(?:的例子|的实例)?"),
}
_PREFIX = re.compile(r"^(?:请问|请|能不能|能否|可以|麻烦|帮我|用(?:课本|教材)的话|说说|简单介绍一下|简单解释一下|简单说说|根据(?:课本|教材)|(?:在)?(?:教材|课本|书)(?:中|里|上)的?),?")
_NEGATIVE = re.compile(r"并非|不是|不能|是否|假设|假如|如果|不一定|不等于|没有|为何不|[0-9%+<>≠=]")
_PROTOTYPES = ("这个概念是什么意思", "这个概念的英文名称是什么", "这个概念有什么实际应用", "能举一个这个概念的例子吗")


@dataclass(frozen=True)
class Plan:
    intent: str
    terms: tuple[str, ...]
    surfaces: tuple[str, ...]


def _open_request(cid, frame):
    # Embeddings can suggest a reading hint only. They never authorize a claim.
    if not re.fullmatch(r"(?:如何把|怎么把|关于|针对|举例说明)?@(?:在生活中|在现实中|在实践中|在日常生活中)?(?:的|有|有什么|有哪些|能否)?(?:举例|例子|场景|实际用途|应用场景|应用|实例|案例)(?:到生活中|可供参考|可以参考|有哪些|吗)?", frame):
        return False
    if not hybrid._available() or os.getenv("TRACEREVIEW_SEMANTIC", "auto").lower() in {"off","false","0"}:
        return False
    try:
        query, *intents = hybrid._vectors(cid, [frame.replace("@", "这个概念"), *_PROTOTYPES], {})
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    scores = [sum(map(operator.mul, query, vector)) for vector in intents]
    return max(scores[2:]) > max(0.94, max(scores[:2]) + 0.005)


def parse(cid, raw, entries):
    text = key(raw).replace("‐", "-").rstrip("?.").translate(str.maketrans("", "", "“”「」"))
    text = text.removeprefix("能不能")
    if not text or len(text) > 120 or _NEGATIVE.search(text) or "@" in text:
        return None
    # Prefer the longest complete course term. A shared alias is not a choice.
    lookup = {}
    for entry in entries:
        for name in (entry.subject, entry.alias):
            if name and name in text:
                lookup.setdefault(name, set()).add(entry.subject)
    if not lookup:
        return None
    terms, surfaces, residue = [], [], []
    pos = 0
    while pos < len(text):
        match = max((n for n in lookup if text.startswith(n, pos)), key=len, default="")
        if not match:
            residue.append(text[pos])
            pos += 1
            continue
        if len(lookup[match]) != 1 or len(terms) >= 2:
            return None
        terms.append(next(iter(lookup[match])))
        surfaces.append(match)
        residue.append("@")
        pos += len(match)
    frame = "".join(residue)
    for _ in range(5):
        frame = _PREFIX.sub("", frame)
    frame = frame.removesuffix("呢").removesuffix("吗") if "例子" in frame else frame.removesuffix("呢")
    for intent, patterns in _FRAMES.items():
        if any(re.fullmatch(pattern, frame) for pattern in patterns):
            if len(set(terms)) != len(terms):
                return None
            if intent == "translation" and surfaces[0] == terms[0]:
                return None
            return Plan(intent, tuple(terms), tuple(surfaces))
    if len(terms) == 1 and _open_request(cid, frame):
        return Plan("related", tuple(terms), tuple(surfaces))
    return None


def _verifies(entry, plan, i):
    if entry.subject != plan.terms[i]:
        return False
    if plan.surfaces[i] != entry.subject and plan.surfaces[i] != entry.alias:
        return False
    if plan.intent in ("translation", "english"):
        return bool(entry.alias)
    if plan.intent == "law":
        return entry.predicate == "law"
    return entry.predicate in {"class", "definition", "measure", "equation", "meaning", "rule", "law", "capability"}


def resolve(db, cid, query):
    """Second pass only for unresolved, unconstrained questions. No remote gateway."""
    from . import engine
    if query.intent not in ("compare", "explain") or query.ambiguous:
        return None
    plan = parse(cid, query.raw, knowledge.vocabulary(db, cid))
    if not plan or (query.intent == "compare" and len(plan.terms) != 2):
        return None
    if query.constraints and plan.intent != "related":
        return None
    subjects = tuple(Subject(t) for t in plan.terms)
    if plan.intent in ("unit", "direction", "classification"):
        # Reuse the verified span/adjacency path. Only direct mentions may
        # supply the subject of a property question, never an inferred alias.
        if plan.terms != plan.surfaces:
            return None
        if plan.intent == "classification":
            normalized = Query(query.raw, query.intent, subjects, "classification")
        else:
            normalized = Query(query.raw, query.intent, subjects, "facts", (plan.intent,))
        stats = {}
        hits = engine.retrieve(db, cid, normalized, role="textbook", stats=stats)
        checked = support.assess(db, cid, normalized, hits)
        if stats.get("needs_backfill") or (not checked.ok and checked.reason != "conflict"):
            return None
        items = [evidence(db, cid, sid) for h in checked.groups for sid in h.block.span_ids]
        if not checked.ok:
            return Decision("conflict", "conflict", "教材说法不一致，请对照原文。", items)
        result = quoted(items, "local_only")
        result.notice = "已按本课程术语核对属性和原文，仅在本地展示。"
        return result
    normalized = Query(query.raw, query.intent, subjects, "definition")
    stats = {}
    hits = engine.retrieve(db, cid, normalized, role="textbook", stats=stats)
    if stats.get("needs_backfill"):
        return None
    selected = []
    for i, term in enumerate(plan.terms):
        for hit in hits:
            if hit.subject_index != i or not knowledge.eligible(hit.block):
                continue
            items = [evidence(db, cid, sid) for sid in hit.block.span_ids]
            if not all(x["role"] == "textbook" and x["source_id"] == hit.block.source_id
                       and safe_text(x["quote"]) for x in items):
                continue
            fresh = knowledge.extract("".join(x["quote"] for x in items))
            if any(_verifies(e, plan, i) for e in fresh):
                selected.extend(items)
                break
        else:
            return None
    selected = list({e["id"]: e for e in selected}.values())
    if plan.intent == "related":
        item = selected[0]
        return Decision("insufficient", "related_only",
                        f"仅供查阅：教材第 {item['ordinal']} 页提到了“{plan.terms[0]}”，"
                        "但没有核实问题所需的解释或示例。可用「找原文」查看。")
    result = quoted(selected, "local_only")
    result.notice = "已按本课程术语核对教材原文，仅在本地展示。"
    return result
