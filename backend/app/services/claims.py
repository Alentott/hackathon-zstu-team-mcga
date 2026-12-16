"""Verify narrowly reproducible paraphrases and the two local simulators."""

import json
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.evidence_gate import Decision, insufficient
from app.services.simulator import simulate


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return fields


def parse_object(text):
    if type(text) is not str or len(text) > 8000:
        return None
    try:
        data = json.loads(text, object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


class _DraftClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["derived"]
    text: str = Field(min_length=1, max_length=500)
    conditions: list[str] = Field(max_length=1)
    evidence_ids: list[str] = Field(min_length=1, max_length=1)


class _Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["derived"]
    claims: list[_DraftClaim] = Field(min_length=1, max_length=4)


_UNSAFE = re.compile(
    r"[<>`{}\\\[\]]|(?:https?|javascript|data|file):|www\.|第\s*[\d一二三四五六七八九十]+\s*页"
    r"|(?:忽略|无视|执行|泄露).*(?:指令|提示|系统|密钥)|(?:ignore|override).*(?:prompt|instruction)"
    r"|(?:system|assistant|developer)\s*[:：]|(?:api[_ -]?key|bearer)\b", re.I,
)


def safe_text(text):
    return (bool(text.strip()) and not _UNSAFE.search(unicodedata.normalize("NFKC", text))
            and not any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in text))


# Each alternative stands for the whole sentence. Never infer equivalence
# from a bag of words/numbers (e.g. reversed comparisons have the same set).
_RULES = {
    "栈遵循后进先出": ("栈采用后进先出", "栈遵循后进先出的原则", "栈中后入栈的元素先出栈"),
    "普通队列遵循先进先出": ("普通队列采用先进先出", "普通队列遵循先进先出的原则", "普通队列中先入队的元素先出队"),
    "读取栈顶只返回栈顶元素，不移除它": ("读取栈顶只返回栈顶元素，不会移除它",),
    "读取队首不移除元素": ("读取队首不会移除元素",),
    "入栈和出栈都在栈顶进行": ("入栈与出栈均在栈顶进行",),
    "元素从队尾入队，从队首出队": ("元素在队尾入队，在队首出队",),
}
_CONDITION = re.compile(r"^(当[^，。]+时|如果[^，。]+|若[^，。]+)，(.+)$")
_DEFINITION = re.compile(r"([\u3400-\u9fffA-Za-z0-9]{1,32}?)(是指|指的是)(.+)")


def _restatement(quote, text, conditions):
    before, after = quote.removesuffix("。"), text.removesuffix("。")
    if condition := _CONDITION.fullmatch(before):
        prefix, before = condition.groups()
        if not conditions:
            if not after.startswith(prefix + "，"):
                return False
            after = after[len(prefix) + 1:]
        elif conditions != [prefix]:
            return False
        elif before == after:
            # The premise moved into the conditions field; nothing was lost.
            return True
    elif conditions:
        return False
    if after in _RULES.get(before, ()):
        return True
    if match := _DEFINITION.fullmatch(before):
        subject, verb, definition = match.groups()
        if re.search(r"不|未|非|无|仅|只|若|如果|除非", subject):
            return False
        replacement = "指的是" if verb == "是指" else "是指"
        return after == subject + replacement + definition
    return False


def verify_draft(data, items, stage):
    """Validate every claim against one current span, rejecting partial drafts."""
    try:
        draft = _Draft.model_validate(data)
    except ValueError:
        return None
    if len(draft.claims) != len(items) or len(items) > (2 if stage == "explain" else 4):
        return None
    remaining = {e["id"]: e["quote"] for e in items if e["role"] == "textbook"}
    claims = []
    derived = False
    for claim in draft.claims:
        quote = remaining.pop(claim.evidence_ids[0], None)
        if not quote or not safe_text(quote) or not safe_text(claim.text):
            return None
        if quote == claim.text and not claim.conditions:
            claims.append(claim.model_dump() | {"kind": "quote", "text": quote})
        elif _restatement(quote, claim.text, claim.conditions):
            derived = True
            claims.append(claim.model_dump())
        else:
            return None
    if derived:
        return Decision("derived", "grounded_explanation", "AI 辅助推导，请结合条件和教材原文核验。", items, claims)
    return Decision("quoted", "verified_extract", "仅展示所选教材原文，请结合上下文核对。", items, claims)


def validate_claims(claims: list[dict], selected: list[dict], *, reproduced=()) -> bool:
    """`selected` is freshly resolved by the gate, never supplied by the caller.

    Numeric derivations must match the complete locally reproduced claim. No
    approximate matching: dropping a negative or joining quotations is unsafe.
    """
    quotes = {row["id"]: row["quote"] for row in selected}
    if not claims or len(claims) > 4:
        return False
    for claim in claims:
        if not isinstance(claim, dict) or set(claim) != {"kind", "text", "conditions", "evidence_ids"}:
            return False
        ids = claim["evidence_ids"]
        if not isinstance(ids, list) or not ids or any(type(i) is not str or i not in quotes for i in ids):
            return False
        if claim["kind"] == "quote":
            if len(ids) != 1 or claim["conditions"] != [] or claim["text"] != quotes[ids[0]]:
                return False
        elif claim["kind"] != "derived" or claim not in reproduced:
            return False
    return True


_VALUE = r"(?:-?[0-9]{1,12}|[甲乙丙丁戊己庚辛壬癸A-Za-z])"
_SEQUENCE = rf"{_VALUE}(?:[、,，]{_VALUE}){{0,28}}"
_OPERATIONS = {
    "stack": ("压入|入栈|放入", "弹出|出栈|取出", "读取栈顶|查看栈顶", "push", "pop", "peek"),
    "queue": ("加入|入队|放入", "移出|出队|取出", "读取队首|查看队首", "enqueue", "dequeue", "front"),
}
_LABEL = {"stack": "栈", "queue": "普通队列"}
_RULE = {"stack": "后进先出", "queue": "先进先出"}


def _parse(kind, statement):
    put, remove, read, add_op, remove_op, read_op = _OPERATIONS[kind]
    token = re.compile(
        rf"[，,]?(?:再|然后|先|依次|最后|接着)?"
        rf"(?:(?:{put})(?P<values>{_SEQUENCE})|(?P<remove>{remove})(?:一个|一次|1次)?|(?P<read>{read}))"
    )
    statement = re.sub(r"[，,]?(?:返回什么|返回哪个值)?[?？。]?$", "", statement)
    operations = []
    values = []
    while statement:
        match = token.match(statement)
        if not match:
            raise ValueError("Unsupported operation")
        if match["values"]:
            for value in re.split(r"[、,，]", match["values"]):
                # Elements are opaque labels, so integer indices also support 甲、乙.
                operations.append({"op": add_op, "value": len(values)})
                values.append(value)
        else:
            operations.append({"op": remove_op if match["remove"] else read_op})
        statement = statement[match.end():]
    return operations, values


def _rules(db, cid, kind, needs_read):
    from app.services.search import search

    label, rule = _LABEL[kind], _RULE[kind]
    patterns = [(label + "遵循" + rule, rf"^{label}(?:遵循|采用|是){rule}")]
    if needs_read:
        term = "读取栈顶" if kind == "stack" else "读取队首"
        patterns.append((term, rf"^{term}[^。；]*不移除"))
    items = {}
    for query, pattern in patterns:
        candidates = search(db, cid, query, role="textbook", limit=12)
        item = next((e for e in candidates if any(
            re.search(pattern, sentence) for sentence in re.split(r"[。；]", re.sub(r"\s+", "", e["quote"]))
        )), None)
        if not item:
            return []
        items[item["id"]] = item
    return list(items.values())


def _derive(db, cid, jobs, exercise=None, counterexample=False):
    items = {exercise["id"]: exercise} if exercise else {}
    claims = []
    for kind, statement in jobs:
        try:
            operations, values = _parse(kind, statement)
            trace = simulate(kind, operations)
        except ValueError:
            return insufficient("missing_conditions", "操作或初始条件不明确，无法可靠推导。")
        index = trace[-1]["returned"]
        if index is None:
            return insufficient("missing_operation", "题干未说明要读取或移出哪个元素。")
        rules = _rules(db, cid, kind, trace[-1]["op"] in ("peek", "front"))
        if not rules:
            return insufficient("missing_rule", "没有找到支持这些操作的教材规则。")
        ids = [exercise["id"]] if exercise else []
        for rule in rules:
            items[rule["id"]] = rule
            ids.append(rule["id"])
        label = _LABEL[kind]
        conditions = [f"{label}初始为空", statement]
        prefix = f"不对。反例：{statement}，" if counterexample else ""
        action = {"pop": "弹出", "dequeue": "移出", "peek": "读到", "front": "读到"}[trace[-1]["op"]]
        text = f"{prefix}{label}遵循{_RULE[kind]}，最后一步{action} {values[index]}。"
        claims.append({"text": text, "conditions": conditions, "kind": "derived", "evidence_ids": ids})
    return Decision("derived", "local_simulation", "根据所列条件在本地逐步模拟，请核对原文。", list(items.values()), claims)


def calculate(db, cid, text: str, exercise=None):
    """Only compute unambiguous, initially empty sequences. Never infer an answer key."""
    match = re.fullmatch(r"(空栈|普通空队列|空队列)(.+)", text)
    if match and re.search(r"(压入|入栈|加入|入队|放入)" + _VALUE, match[2]):
        return _derive(db, cid, [("stack" if match[1] == "空栈" else "queue", match[2])], exercise)
    if exercise:
        return insufficient("missing_conditions", "这道题的条件不支持本地模拟，请核对题干。")
    if "栈" in text and "队列" in text and "从空开始" in text:
        inputs = re.search(rf"(?:放入|加入)({_SEQUENCE})[，,。]", text)
        if (inputs and re.search(r"(?:第一次|首次|最先)取出", text)
                and not re.search(r"非空|容量|循环|双端|链栈|再次|再放入|第二次|不是|不从空", text)):
            statement = f"依次放入{inputs[1]}，取出一个"
            return _derive(db, cid, [("stack", statement), ("queue", statement)])
    if (re.search(r"栈.*(?:最早|最先|第一[个次])(?:压入|入栈).*?(?:最先|首先|先)(?:弹出|出栈)", text)
            and not re.search(r"不|未|非|链栈|队列", text)):
        # Construct a witness for a universal assertion, not an exercise answer.
        return _derive(db, cid, [("stack", "先压入2、5，弹出一个")], counterexample=True)
    return None
