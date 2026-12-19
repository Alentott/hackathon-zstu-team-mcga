"""Conservative, local checks for specific facts in a single evidence group."""
from dataclasses import replace
import re

from .types import Subject

_TERM = r"[\u3400-\u9fffA-Za-z]{1,32}?"
_NUM = r"[+-]?\d+(?:,\d{3})*(?:\.\d+)?"
_UNIT = r"[\u3400-\u9fffA-Za-z%°℃/²³]{1,10}?"
_AT = r"(?:^|[,;:.])"
_TREND = r"(?:增加|减少|上升|下降|升高|降低|增大|减小|变大|变小|不变)"
_TABLE = re.compile(
    rf"(?:当|在|若)?(?:物体|商品)?({_TERM})(?:为|是|等于|=)?({_NUM})({_UNIT})"
    rf"(?:的时候|时|下)?,?(?:对应的|的)?({_TERM})(?:为|是|有)?(?:多少|几)({_UNIT})?(?:呢)?"
)
_CONDITION = re.compile(
    rf"(?:如果|假如|若|当|在)?({_TERM})(?:的时候|时|的情况下|,)(?:,)?(?:则)?"
    rf"({_TERM})(?:会|将)?(?:如何|怎么|怎样)(?:变化|变动|变)"
)
_RELATION = re.compile(
    rf"({_TERM})(?:和|与|跟)({_TERM})(?:之间)?(?:的关系是什么|成什么关系|有什么关系|有何关系|成什么比例|的关系如何|(?:是|成)正比还是反比)"
)
_PROPERTY = re.compile(
    rf"({_TERM})(?:的)?(计量单位|单位|方向|计算公式|公式|英文名称|英语名称|英文名|英文|英语|计算方法)"
    r"(?:是什么|叫什么|是啥|怎么说|怎么写|如何表示|怎样|是什么呢)?"
)


_PAIR = re.compile(
    rf"({_TERM})(?:和|与|跟|、)({_TERM})(?:的)?(?:分别)?"
    r"(?:(单位|计量单位|方向|英文|计算公式)(?:分别)?(?:是)?什么|是(矢量|标量)还是(矢量|标量))"
)
_FIELDS = {"单位": "unit", "计量单位": "unit", "方向": "direction",
           "计算方法": "calculation", "公式": "calculation", "计算公式": "calculation"}
_DIRECTIONS = ("上升|升高|上涨|增加|提高|增大|变大", "下降|降低|下跌|减少|减小|变小")
_END = r"(?=[,;.]|$)"


def _condition_pattern(value):
    for terms in _DIRECTIONS:
        change = re.fullmatch(r"(.+?)(?:" + terms + ")", value)
        if change:
            return re.escape(change[1]) + "(?:" + terms + ")"
    return re.escape(value)


def _trend_question(query, raw):
    # A stated premise must also occur in the evidence.
    premise, remainder = "", raw
    if raw.count(",") > 1:
        premise, remainder = raw.split(",", 1)
    match = _CONDITION.fullmatch(remainder)
    if not match:
        return None
    condition, target = match.groups()
    if "的" in target and not premise:
        owner, field = target.rsplit("的", 1)
        if owner and field:
            return replace(query, subjects=(Subject(owner),), aspect="change",
                           constraints=(condition, field))
    return replace(query, subjects=(Subject(target),), aspect="trend",
                   constraints=(condition, premise) if premise else (condition,))


def parse_fact(query, raw):
    """Capture complete grammatical forms only; keep these out of definition fallback."""
    if query.ambiguous or len(raw) > 128:
        return None
    raw = re.sub(r"^请问[,，]?", "", raw).replace("，", ",").replace("−", "-")
    which = re.fullmatch(rf"({_TERM})(?:和|与|跟)({_TERM})(?:中|里)?(?:哪一个|哪个)是(标量|矢量)", raw)
    if which:
        return replace(query, subjects=(Subject(which[1]), Subject(which[2])),
                       aspect="class_choice", constraints=(which[3],))
    pair = _PAIR.fullmatch(raw)
    if pair:
        left, right, field, a, b = pair.groups()
        return replace(query, subjects=(Subject(left), Subject(right)),
                       aspect=_FIELDS.get(field, "english") if field else "classification",
                       constraints=() if field else (a, b))
    if query.intent == "compare":
        return None
    table = _TABLE.fullmatch(raw)
    if table:
        subject, value, unit, field, result_unit = table.groups()
        return replace(query, subjects=(Subject(subject),), aspect="table",
                       constraints=(value + unit, field, result_unit or ""))
    dependency = re.fullmatch(rf"({_TERM})(?:的大小)?(?:跟|与|和)(?:什么|哪些因素|哪些量)有关", raw)
    if dependency:
        return replace(query, subjects=(Subject(dependency[1]),), aspect="dependency")
    factors = re.fullmatch(rf"({_TERM})(?:的大小)?(?:取决于|由)(?:什么|哪些因素|哪些量)(?:决定)?", raw)
    if factors:
        return replace(query, subjects=(Subject(factors[1]),), aspect="dependency")
    binary = re.fullmatch(rf"({_TERM})(?:是|属于)(矢量|标量|向量|数量)还是(矢量|标量|向量|数量)", raw)
    if binary:
        return replace(query, subjects=(Subject(binary[1]),), aspect="classification",
                       constraints=binary.groups()[1:])
    classification = re.fullmatch(rf"({_TERM})(?:是|属于)(?:什么|哪种|哪类)(?:类型的)?(?:物理量|量)", raw)
    if classification:
        return replace(query, subjects=(Subject(classification[1]),), aspect="classification")
    trend = _trend_question(query, raw)
    if trend:
        return trend
    relation = _RELATION.fullmatch(raw)
    if relation:
        aspect = "proportion" if raw.endswith(("正比还是反比", "什么比例")) else "relation"
        return replace(query, subjects=(Subject(relation[1]),), aspect=aspect,
                       constraints=(relation[2],))
    prop = _PROPERTY.fullmatch(raw.strip("“”"))
    if prop:
        return replace(query, subjects=(Subject(prop[1]),), aspect=_FIELDS.get(prop[2], "english"))
    unit = re.fullmatch(rf"({_TERM})(?:是)?用什么单位(?:表示|计量|衡量)?", raw)
    if unit:
        return replace(query, subjects=(Subject(unit[1]),), aspect="unit")
    meaning = re.fullmatch(rf"({_TERM})(?:用来|用于)?(衡量|反映|描述|表示)(?:的)?(?:是)?什么(?:内容)?", raw)
    if meaning:
        return replace(query, subjects=(Subject(meaning[1]),), aspect="meaning",
                       constraints=(meaning[2],))
    method = re.fullmatch(rf"({_TERM})(?:是)?(?:怎么|如何|怎样)(测量|测定|变化|变动)(?:的)?", raw)
    if method:
        return replace(query, subjects=(Subject(method[1]),), aspect="method", constraints=(method[2],))
    measure = re.fullmatch(rf"({_TERM})(?:是)?用什么(?:来)?衡量的?", raw)
    if measure:
        return replace(query, subjects=(Subject(measure[1]),), aspect="calculation")
    calc = re.fullmatch(rf"({_TERM})(?:是)?(?:怎么|如何|怎样)(?:计算|算出|算|求出|求)(?:的)?", raw)
    if calc:
        return replace(query, subjects=(Subject(calc[1]),), aspect="calculation")
    return None


def supported(aspect, name, constraints, text):
    """None delegates to the existing gate. False is a definitive refusal."""
    topic = re.escape(name)
    head = _AT + topic + r"(?:\([^()]{1,64}\))?"
    if aspect == "meaning":
        verb = r"(?:衡量|反映)" if constraints[0] == "反映" else re.escape(constraints[0])
        return bool(re.search(head + verb + r"(?:的是)?(?!未知|什么)[^,;.]{2,}", text))
    if aspect == "method":
        if constraints[0] in ("测量", "测定"):
            return bool(re.search(head + r"(?:可|可以)?(?:用|通过)[^,;.]{1,32}(?:测量|测定)", text))
        return bool(re.search(head + r"(?:随[^,;.]{1,25})?" + _TREND + _END, text))
    if aspect == "table":
        value, field, result_unit = map(re.escape, constraints)
        pattern = (_AT + r"(?:当|在|物体|商品)?" + topic + r"(?:为|是|等于|=)?" +
                   value + r"(?:时|下)?,?(?:对应的)?" + field + r"(?:为|是|:|=)?" + _NUM + result_unit + r"(?![a-z0-9/])")
        return bool(re.search(pattern, text))
    if aspect == "dependency":
        # Never carry the subject past a newly named quantity.
        relation_head = _AT + r"(?:物体的?)?" + topic + r"(?:\([^()]{1,64}\))?(?:的大小)?"
        return bool(re.search(relation_head + r"(?:只)?(?:由[^,;。]{1,32}决定|取决于(?!未知|什么|何|哪些)[^,;。]{1,32}|"
                              r"(?:与|跟|和)[^,;。]{1,32}(?:有关|成正比|成反比))", text))
    if aspect == "class_choice":
        return bool(re.search(head + r"(?:属于|是)(?:一种|一个)?(?:矢量|标量)" + _END, text))
    if aspect == "classification":
        if constraints:
            return any(re.search(head + r"(?:属于|是)(?:一种|一个)?" + re.escape(kind) +
                                 r"(?=[,;。.]|$)", text) for kind in constraints)
        return bool(re.search(head + r"(?:属于|是)(?:一种|一个)?(?:矢量|向量|标量|数量|基本量|导出量)" + _END, text))
    if aspect == "change":
        condition, field = constraints
        return bool(re.search(head + r"(?:是指|是|指|在)" + _condition_pattern(condition) +
                              r"时,?" + re.escape(field) + r"(?:会|将)?" + _TREND +
                              r"(?=的|[,;.]|$)", text))
    if aspect == "trend":
        premise = re.escape(constraints[1]) + "," if len(constraints) == 2 else ""
        return bool(re.search(_AT + premise + r"(?:当|在)?" + _condition_pattern(constraints[0]) +
                              r"(?:时|的情况下)?,?" + topic + r"(?:会|将)?" + _TREND + _END, text))
    if aspect in ("relation", "proportion"):
        predicate = r"成(?:正|反)比" if aspect == "proportion" else r"(?:成正比|成反比|正相关|负相关|无关|相等)"
        # Only symmetric predicates may be verified in either direction.
        for left, right in ((name, constraints[0]), (constraints[0], name)):
            first = _AT + r"(?:物体的?)?" + re.escape(left) + r"(?:\([^()]{1,64}\))?(?:的大小)?"
            parallel = r"(?:(?:和|与|跟)[一-龥]{1,20}成(?:正|反)比,)?"
            if re.search(first + parallel + r"(?:和|与|跟)(?:所受的?)?" + re.escape(right) +
                         predicate + _END, text):
                return True
        return False
    if aspect in ("unit", "direction"):
        field = "单位" if aspect == "unit" else "方向"
        return bool(re.search(head + r"(?:的|(?:\([^)]{1,64}\))?(?:是|指|表示|等于)[^,;.]{1,80},(?:其)?)?" + field +
                              r"(?:是|为|:|与)(?!未知|未给出|不详|否)[^,;.?]+", text))
    if aspect == "calculation":
        equation = re.search(head + r"(?:的)?(?:计算方法|计算公式|公式)?(?:可用|=|等于|为|是)"
                             r"([^,;.]{1,80})" + _END, text)
        if not equation or re.search("未知|未给出|不详|不确定|未确定|未定义|无法|不能|不是|不等于", equation[1]):
            return False
        return bool(re.fullmatch(
            r"(?:[一-龥a-z]{1,28}(?:与|和|跟)[一-龥a-z]{1,28}(?:的比值|之比|的乘积|之和|之差)"
            r"|[一-龥a-z]{1,28}(?:除以|乘以)[一-龥a-z]{1,28}"
            r"|[a-z0-9()]+(?:[=/×+*^-][a-z0-9()]+)+)", equation[1]))
    return None


def located_definition(core):
    """Subject of a complete "X 在(课本|教材|书)(上|里|中)是怎么定义的" frame.

    The question word and the final 的 are mandatory, so negations
    ("并不是…定义的") and incomplete frames ("…怎么定义") never match.
    Qualifiers (循环/双向…) stay part of the subject.
    """
    match = re.fullmatch(
        r"(?:请问[,，]?|请)?[“「]?([一-龥]{1,32}?)[”」]?"
        r"在(?:课本|教材|书)(?:上|里|中)(?:是)?(?:怎么|怎样|如何)定义的",
        core.strip().rstrip("？?。"))
    return match[1] if match else None


def unwrap(question):
    """Normalize the request frame before alias resolution, preserving the subject."""
    core = question.strip().rstrip("？?。").strip()
    core = re.sub(r"^(?:请问[,，]?|请)?(?:在)?(?:课本|教材|书)(?:上|里|中)(?:所说的|提到的|的)?", "", core)
    core = re.sub(r"^(?:请)?(?:用一句话|简要|简单)(?:概括|说明|介绍|解释)(?:一下)?", "", core)
    explanation = re.fullmatch(r"(?:请)?(?:解释|说明)(?:一下)?(?:什么是|什么叫做?)([一-龥]{1,32})", core)
    if explanation:
        return "什么是" + explanation[1]
    summary = re.fullmatch(r"(?:请)?(?:简述|概述|说明|解释)?([一-龥]{1,32}?)(?:的)?(?:主要内容|基本内容)(?:是什么)?", core)
    if summary:
        return "什么是" + summary[1]
    concept = re.fullmatch(r"(?:如何|怎样|怎么)理解([一-龥]{1,32}?)(?:这一概念|这个概念)?", core)
    if concept:
        return "什么是" + concept[1]
    # Located definition frame: "X 在(课本|教材|书)(上|里|中)是怎么定义的".
    located = located_definition(core)
    if located:
        return "什么是" + located
    translation = re.fullmatch(
        r"(?:英语里的|英文中的)?\s*([A-Za-z][A-Za-z ‐‑-]{1,60}?)\s*"
        r"(?:对应哪个中文术语|的中文(?:名称|含义|意思)?是什么|中文怎么说|是什么意思)", core)
    if translation:
        return translation[1].strip()
    definition = re.fullmatch(
        r"(?:是)?(?:怎么解释|如何定义|如何解释|怎样定义)[“「]?([\u3400-\u9fff]{1,30}?)[”」]?的?", core)
    if definition:
        return "什么是" + definition[1]
    definition = re.fullmatch(
        r"[“「]?([\u3400-\u9fff]{1,32}?)[”」]?(?:指的是什么|指什么|是什么意思|的含义是什么)(?:呢)?", core)
    if definition:
        return "什么是" + definition[1]
    return core if core and core != question.strip().rstrip("？?。").strip() else question
