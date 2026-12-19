"""Check what each current, complete textbook group can actually support."""
import re
from dataclasses import replace

from app.services.claims import safe_text
from app.services.search import evidence
from .normalize import match_key
from . import relations
from .types import Subject, Support

_ORDER = re.compile(r"先[入进]后出|后[入进]先出|先[入进]先出|\b(?:lifo|fifo)\b")
_PREDICATE = re.compile(r"是|指|称为|遵循|采用|等于|允许|提供|定义为|表示|代表|称作|可用于|具有")
_DISCLAIMER = re.compile(r"不(?:作|做|予|涉及|包含|提供|讨论)|未(?:定义|给出|说明)|本章小结|^目录")
_NUMBER = re.compile(r"(?<![\d.,+\-])[+\-]?\d+(?:,\d{3})*(?:\.\d+)?")

# Preserve the operation-specific checks from the simulator's textbook
# vocabulary. Match the whole request to avoid dropping extra conditions.
_OPERATIONS = {
    "peek": (r"(?:读取|看一眼|查看|观察)(栈顶|队首)(?:会|是否)?(?:移除|少一个|删除)?(?:元素)?吗?",
             r"(?:读取|查看|观察).*(?:移除|删除|改变)"),
    "empty_pop": (r"(?:本例)?(空栈)(?:弹出|出栈)(?:会)?(?:返回.*)?", r"空栈.*(?:弹出|出栈).*返回"),
    "queue_ends": (r"(?:普通)?队列从哪(?:一)?端加入[、,，]?哪(?:一)?端移出", r"队尾.*入队.*队首.*出队"),
    "stack_end": (r"栈从哪(?:一)?端(?:加入|入栈|出栈|移出)", r"入栈.*出栈.*栈顶"),
}


def refine(query):
    """Resolve action and order questions before recall, never after a miss."""
    raw = re.sub(r"\s+", "", query.raw).rstrip("?？。")
    if not query.ambiguous and query.intent == "explain":
        reverse = re.fullmatch(r"(?:请问)?([一-龥]{4,48}?)(?:叫做|叫|称为|称作)什么(?:名字|名称)?", raw)
        if reverse:
            return replace(query, subjects=(Subject(reverse[1]),), aspect="reverse_definition")
    if not query.ambiguous:
        english = re.fullmatch(r"[“「]?([^”」,，。]+?)[”」]?(?:用英文怎么说|的英文(?:是什么)?)", raw)
        if english:
            return replace(query, subjects=(Subject(english[1]),), aspect="english")
        change = re.fullmatch(r"([^,，。]+?)在([^,，。]+)时([^,，。]+?)(?:如何|怎么)变化", raw)
        if change:
            topic, condition, field = change.groups()
            return replace(query, subjects=(Subject(topic),), aspect="change",
                           constraints=(condition, field))
    fact = relations.parse_fact(query, raw)
    if fact is not None:
        return fact
    for aspect, (pattern, _) in _OPERATIONS.items():
        match = re.fullmatch(pattern, raw)
        if match:
            term = match[1] if match.groups() else ("入队" if aspect == "queue_ends" else "栈顶")
            if aspect == "empty_pop":
                return replace(query, subjects=(Subject("出栈", ("弹出",)),), aspect=aspect)
            return replace(query, subjects=(Subject(term),), aspect=aspect)
    comparison = re.fullmatch(
        r"(?:请)?(?:比较|对比)?([^,，、和与]+)[与和]([^,，、和与]+?)"
        r"(?:之间)?(?:有什么|有啥|有何|的)?(?:不同|区别|差异|异同)(?:是什么|在哪(?:里)?)?", raw)
    if not comparison:
        comparison = re.fullmatch(
            r"(?:请)?(?:如何|怎么|怎样)(?:区分|区别|辨别)([^,，、和与]+)[与和]([^,，、和与]+)", raw)
    if comparison and not query.ambiguous and not query.constraints:
        names = tuple(Subject(n) for n in comparison.groups())
        if len(query.subjects) != 2 or any(s.surface != n.surface for s, n in zip(query.subjects, names)):
            return replace(query, subjects=names, aspect="difference")
    subjects = []
    for subject in query.subjects:
        surface = re.sub(r"^(?:请)?(?:讲解|解释|介绍)(?:一下)?", "", subject.surface).removesuffix("的概念")
        if raw.startswith("什么叫做") and surface.startswith("做"):
            surface = surface[1:]
        surface = re.sub(r"^(?:理解|简述|试述|说明一下|说说|谈谈)", "", surface)
        surface = re.sub(r"(?:的含义|的意思|的定义|的内容|说了什么|的内容是什么)$", "", surface)
        if query.intent == "compare" or query.aspect == "difference":
            surface = re.sub(r"(?:是一回事|一样|相同)吗?$", "", surface)
            quoted = re.fullmatch(r"(?:(.{1,12}学)(?:里|中)的)?[“「]([^”」]+)[”」]", surface)
            if quoted:
                surface = quoted[2]
        if surface and surface != subject.surface:
            subject = replace(subject, surface=surface)
        name = re.sub(r"(?:的|遵循什么|采用什么)?(?:出入|进出)?(?:顺序|次序|规则|规律)(?:原文在哪)?$",
                      "", subject.surface)
        if name and name != subject.surface:
            subjects.append(Subject(name, (name[2:],) if name.startswith("普通") else ()))
        else:
            subjects.append(subject)
    if tuple(subjects) != query.subjects:
        aspect = "order" if re.search(r"顺序|次序|规则|规律", raw) else query.aspect
        return replace(query, subjects=tuple(subjects), aspect=aspect)
    return query


def _key(text):
    return "".join(match_key(text).split())


def _order(text):
    match = _ORDER.search(text)
    if not match:
        return None
    return "fifo" if match[0] in ("fifo", "先入先出", "先进先出") else "lifo"


def _measurement(query, text):
    # A number alone is not a table lookup. Require the measured quantity,
    # its complete signed value/unit, then the requested field and a value.
    raw = _key(query.raw)
    fact = re.fullmatch(r"(.+?)(?:是多少|多少|几|是多少呢)[?？]?", raw)
    if not fact or not query.constraints:
        return False
    prefix = re.sub(r"^物体(?=[一-龥])", "", fact[1].rstrip("为是"))
    prefix = re.sub(r"(?<=[一-龥a-z]),(?=[一-龥])", "", prefix)
    return bool(_NUMBER.search(prefix) and
                re.search(r"(?:^|[,;:])(?:物体)?" + re.escape(prefix) + r"(?:为|是|:)?[+\-]?\d", text))


def _supports(query, subject, hit, text):
    if any(reason.startswith("penalty:qualifier_mismatch") for reason in hit.reasons):
        return False
    names = [_key(n) for n in (subject.surface, *subject.alternatives)]
    names = [n for n in names if n and n in text]
    if hit.block.kind not in ("definition", "body") or _DISCLAIMER.search(text):
        return False
    if any(reason.startswith(("penalty:overview", "penalty:disclaimer")) for reason in hit.reasons):
        return False
    if text.endswith("?") or re.search("是否|是什么|是怎样|是如何|是哪个|未说明|未涉及", text):
        return False
    if query.aspect == "reverse_definition":
        # Match the entire definition, including both operands in their original order.
        definition = re.fullmatch(r"([一-龥]{1,16}?)(?:\([a-z-]{1,64}\))?(?:是指|是|指|定义为|等于)([一-龥]{4,60})[。.]?", text)
        if not definition or definition[1].endswith(("不", "并非", "未")):
            return False
        def canonical(value):
            value = re.sub(r"^每单位", "单位", value)
            ratio = re.fullmatch(r"([^与和]{1,12})(?:与|和)([^与和]{1,12})(?:的比值|之比)", value)
            return ratio[1] + "除以" + ratio[2] if ratio else value
        return canonical(subject.surface) == canonical(definition[2])
    if hit.reasons == ("local:semantic",) and _key(subject.surface) not in text:
        return False
    if query.intent == "source" and not query.aspect:
        return bool(names) and all(_key(c) in text for c in query.constraints)
    specific = relations.supported(query.aspect, _key(subject.surface),
                                   tuple(map(_key, query.constraints)), text)
    if specific is not None:
        return specific
    if _measurement(query, text):
        return True
    if not names or any(_key(value) not in text for value in query.constraints):
        return False
    if query.aspect == "english":
        return bool(re.search(r"(?:^|[,;:])" + re.escape(_key(subject.surface)) +
                              r"\([a-z][a-z'-]{1,63}\)", text))
    if query.intent == "compare" or query.aspect == "difference":
        domain = re.search(r"(?:^|和|与|跟|、)([一-龥]{1,12}学)(?:里|中)的[“「]" + re.escape(subject.surface), query.raw)
        if domain and _key(domain[1]) not in text:
            return False
        left, right = (re.escape(_key(s.surface)) for s in query.subjects)
        # An explicit contrast can support both terms in a single quotation.
        if re.search(r'(?:^|说的|[,;:])“?' + left + r'”?(?:不等于|不同于|有别于)'
                     r'(?:[一-龥]{1,12}学(?:中|里)的)?“?' + right + r'”?(?:[:,;.]|$)', text):
            return True
    if query.aspect in _OPERATIONS:
        return bool(re.search(_OPERATIONS[query.aspect][1], text))
    if query.aspect == "order":
        return bool(_order(text) and _PREDICATE.search(text) and
                    any(_order(name) or re.search(r"(?:^|[,:。.]|普通)" + re.escape(name) +
                        r"(?:\([^()]{1,64}\))?(?:遵循|采用|是|的)", text) for name in names))
    if query.aspect == "complexity":
        return bool(re.search(r"复杂度.{0,12}(?:o\(|常数|线性|对数)", text))
    if query.aspect == "attribute":
        return any(term in query.raw and term in text for term in ("属性", "作用", "特点", "性质", "特征"))
    # A generic parse can discard everything after 是. Keep any requested
    # complement bound to this subject, never to a neighbouring clause.
    normalized = _key(query.raw).rstrip("?.")
    if query.intent == "explain" and len(query.subjects) == 1:
        tail = re.fullmatch(re.escape(_key(subject.surface)) + r"(?:是不是|是否是|是否|是)(.+)", normalized)
        if tail and not re.fullmatch(r"(?:什么|什么东西|什么概念|什么含义|什么意义|什么意思|什么呢|什么样的)", tail[1]):
            value = tail[1].removesuffix("吗").removesuffix("呢")
            return bool(value and not re.search("如何|怎样|怎么|哪里|什么|多少|为什么|是否", value)
                        and re.search(r"(?:^|[,;:.])" + re.escape(_key(subject.surface)) +
                                      r"(?:\([^()]{1,64}\))?是" + re.escape(value) + r"(?=[,;.]|$)", text))
    # A polar question can contain a claim that the generic parser discarded.
    claim = re.fullmatch(r"(.+?)(?:是不是|是否是|是否|是)(.+?)(?:吗|呢|[?])[?]?", _key(query.raw))
    if (claim and query.intent != "compare" and query.aspect != "difference"
            and not claim[2].startswith(("什么", "怎么", "如何", "怎样", "哪"))
            and claim[2] not in text):
        return False
    for name in names:
        if re.fullmatch(r"[a-z][a-z'-]+", name) and re.search(
                r"(?:^|[,;:])[\u3400-\u9fff]{1,32}\(" + re.escape(name) +
                r"\)(?:是|指|等于|表示|衡量|反映|遵循)", text):
            return True
        # A short name embedded in a different term is not a definition.
        tail = re.escape(name) + r"(?:\([^()]{1,64}\))?"
        if re.search(r"(?:^|[,;:。.“「]|所谓|其中|^普通)" + tail +
                     r"(?:是|指|遵循|采用|等于|提供|允许|表示|具有|定义为|称为|可以|可用于|反映|衡量|描述|对应|模拟|代表)", text):
            return True
        if re.search(r"(?:视为|称为|称作|叫做|定义为)[^。；]{0,30}[“「]?" + tail + r"(?:[”」。.,]|$)", text):
            return True
    return False


def assess(db, cid, query, hits):
    if not query.subjects or query.ambiguous:
        return Support(False, reason="ambiguous_subject")
    if query.aspect in ("facts", "row_fact"):
        from .facts import verify
        return verify(db, cid, query, hits)
    if query.aspect == "relation" and any(h.reasons == ("local:fact",) for h in hits):
        from .facts import verify
        proof = verify(db, cid, query, hits)
        if proof.ok or proof.reason == "conflict":
            return proof
        hits = tuple(h for h in hits if h.reasons != ("local:fact",))
    comparing = (query.intent == "compare" or query.aspect == "difference"
                 or (len(query.subjects) == 2 and query.aspect in
                     {"classification", "class_choice", "unit", "direction", "calculation", "english"}))
    if len(query.subjects) > 2 or (comparing and len(query.subjects) != 2):
        return Support(False, reason="missing_evidence")
    groups = []
    selected_classes = 0
    for index, subject in enumerate(query.subjects):
        chosen = None
        direction = None
        chosen_text = ""
        for hit in hits:
            if hit.subject_index != index:
                continue
            items = [evidence(db, cid, sid) for sid in hit.block.span_ids]
            if not all(item["role"] == "textbook" and item["source_id"] == hit.block.source_id
                       and safe_text(item["quote"]) for item in items):
                continue
            text = _key("".join(item["quote"] for item in items))
            if not _supports(query, subject, hit, text):
                continue
            if chosen is None:
                chosen, direction, chosen_text = hit, _order(text), text
                if query.intent == "source" or not direction:
                    break
            elif direction and _order(text) and direction != _order(text):
                return Support(False, (chosen, hit), "conflict")
        if chosen is None:
            return Support(False, reason="missing_evidence")
        if query.aspect == "class_choice":
            selected_classes += relations.supported("classification", _key(subject.surface),
                                                     query.constraints, chosen_text)
        if groups and chosen.block.span_ids == groups[0].block.span_ids:
            # Both subject-specific hits passed independently. Never reuse a
            # single alias definition as proof of two distinct subjects.
            first, second = (_key(s.surface) for s in query.subjects)
            if (comparing and first != second and first in chosen_text and second in chosen_text
                    and all(_supports(query, Subject(side.surface), chosen, chosen_text)
                            for side in query.subjects)):
                continue
            return Support(False, reason="missing_evidence")
        if any(set(chosen.block.span_ids) & set(other.block.span_ids) for other in groups):
            return Support(False, reason="missing_evidence")
        groups.append(chosen)
    if query.aspect == "class_choice" and selected_classes != 1:
        return Support(False, reason="missing_evidence")
    return Support(True, tuple(groups), "textbook")
