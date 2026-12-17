"""Question decomposition for the V2 retrieval engine (contract 01 §2).

``parse`` turns a natural-language question into a ``Query``. It never edits
``Query.raw``: the original sentence is carried through untouched so that a
downstream evidence lookup can still quote the user's own words. Only a
throw-away working copy is trimmed for the purpose of finding subjects.

Contract points enforced here (T02 steps 2–4):

* The original sentence is kept, then the question shell is peeled off.
* A comparison needs two complete objects; a third, unknown object is kept
  rather than truncated (contract §3.4: compare coverage must not silently
  drop one side).
* Aliases come from three sources in order: the course's confirmed aliases
  (the ``aliases`` argument), an explicit bracket gloss in the question, and a
  configurable domain list. At most 4 candidate aliases per subject.
* Negation, time, conditions, qualifiers and the asked-for attribute survive.
* Ambiguity is flagged, never resolved by deleting meaning-bearing words such
  as 容量 / 复杂度 / 空结构 / 双向 / 优先.
"""

import re

from app.services.retrieval import normalize
from app.services.retrieval.types import Query, Subject

# --------------------------------------------------------------------------
# small lexicons (configurable, not tied to any textbook)
# --------------------------------------------------------------------------

# Words that add a qualifier to a concept and must never be dropped just
# because dropping them would make a looser term match.
_QUALIFIERS = (
    "循环", "顺序", "链式", "双向", "环形", "动态", "静态", "优先",
    "单向", "双端", "二叉", "共享", "饱和", "最大", "最小", "多",
)

# Connectors that join two subjects in a comparison or a combined question.
_CONNECTORS = ("以及", "和", "与", "、", "及", "跟", "同", "对比", "比较")

# Question scaffolding removed from the working copy only.
_PREFIXES = (
    "请问", "请解释", "请说明", "请简述", "请分析", "请介绍", "请问一下",
    "解释", "说明", "简述", "描述", "分析", "介绍", "讲讲", "说一下",
    "什么叫作", "什么叫", "什么是", "何谓", "什么是所谓", "所谓",
    "如何", "怎样", "怎么",
)
_SUFFIXES = (
    "各是什么", "分别是什么", "各指什么", "分别指什么", "是什么", "指什么",
    "的定义是什么", "的含义是什么", "的含义", "的意思", "什么意思",
    "表示什么", "代表什么", "意味着什么", "的定义", "是多少",
    "有哪些", "有什么区别", "之间的区别", "的区别", "的差异", "的异同",
    "区别", "差异", "有什么不同", "的不同", "各有什么", "分别有什么",
    # Generic asking tails (会怎样/如何处理 …) — question grammar, not terms.
    "会怎样", "会发生什么", "会发生", "会如何", "会怎么样", "如何处理",
    "怎么办", "怎么做", "如何做", "是怎样的",
    # A trailing possessive modifier is an aspect, not part of the term.
    "的顺序", "的特点", "的性质", "的特征", "的作用", "的用途", "的关系",
    "的优点", "的缺点", "的复杂度", "的优点和缺点", "的实现", "的应用",
    "的典型应用",
)

# Explicit anaphora: the object cannot be resolved from the question alone.
_ANAPHORA = re.compile(r"^(?:那个|这个|那种|这种|它|它们|他们|她|他|某个|某些|某)$|东西$")
_UNRESOLVED_WORDS = ("未知", "不知道", "某个")

# Units are not aliases. Years are not aliases. Formulas are not aliases.
_UNIT_GLOSSES = frozenset({
    "m", "s", "kg", "g", "ms", "km", "cm", "mm", "hz", "kb", "mb", "gb",
    "%", "℃", "°", "米", "秒", "克", "千克", "元", "个", "次", "分", "时",
    "天", "年", "人", "页", "字节", "字符", "位",
})

_YEAR = re.compile(r"^(?:1[89]\d{2}|20\d{2})$")
_DIGITS = re.compile(r"^[\d\s.,]+$")
_NUMERIC_GLOSS = re.compile(r"^\d+(?:\.\d+)?\s*[a-zA-Z%℃°]*$")
_MATH_CHARS = r"A-Za-z0-9\u0391-\u03c9\U0001D400-\U0001D7FF"
_FORMULA = re.compile(rf"[{_MATH_CHARS}]\s*[（(][^（）()]{{1,16}}[）)]")

_BRACKET = re.compile(r"[（(]([^（）()]{1,64})[）)]")

_ASPECTS = (
    # 区别/比较 outrank 是什么: "栈和队列的区别是什么" asks for a difference,
    # not a definition. Order stays first (先入后出 questions are order probes).
    ("order", ("先入后出", "后进先出", "先进先出", "先入先出", "先来后到",
               "入栈", "出栈", "入队", "出队", "顺序")),
    ("complexity", ("时间复杂度", "空间复杂度", "复杂度", "效率")),
    ("difference", ("区别", "差异", "异同", "对比", "比较", "不同")),
    ("definition", ("什么是", "是什么", "的定义", "含义", "什么叫", "意义")),
    ("attribute", ("属性", "特点", "性质", "特征", "作用")),
)

# Condition markers that must survive as constraints.
#
# Explicit clauses end at a clause boundary, not at the first 时/中 character:
# each structure has its own marker pair, and the body is taken greedily up to
# the LAST legitimate marker inside the span that ends at punctuation. That is
# what keeps 队列中… from closing a 当…时 clause early, and 时间 from doing the
# same. When no reliable clause can be identified nothing is captured (the text
# stays in the raw string), and a failed capture never corrupts the subjects.
_STOP = "，,。；;！？!?"
# 如果/假如 …，则 …  (body stops at the first 则: no premature-split hazard)
_CLAUSE_IF_THEN = re.compile(rf"(?:如果|假如)([^{_STOP}]{{1,28}}?)[，,]?则")
# 当/若/倘若 …时(候)  (greedy body → ends at the last 时 before punctuation)
_CLAUSE_WHEN = re.compile(rf"(?:当|若|倘若)([^{_STOP}]{{1,28}})时(?:候)?[，,]?")
# 在 …中(间) — the only structure that may end at 中
_CLAUSE_IN = re.compile(rf"在([^{_STOP}]{{1,28}})中(?:间|央)?[，,]?")
_CLAUSES = (_CLAUSE_IF_THEN, _CLAUSE_WHEN, _CLAUSE_IN)

# Loose (unmarked) "…时/…中" tails, applied only to the text left after the
# explicit clauses are removed.
_CONDITION = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{2,12}?)(?:时|的时候|情况下|中)"
)

# Characters that bind with 时 into one word (瞬时, 用时, 临时, 按时, 小时 …).
# This rule applies ONLY to the loose pass; explicit 当…时 clauses are bounded
# by their markers and punctuation, so 时间 inside a clause is safe.
_TIME_BOUND_PREFIX = "瞬即临用按及常平小"

# Question scaffolding may never leak into a captured *loose* constraint.
# Bare 是 is deliberately absent: it also appears inside real clauses.
_SHELL_WORDS = ("什么", "多少", "怎么", "怎样", "哪", "是否")

# Values followed by a unit are useful constraints (200 米, -200 米, 10 m/s …).
# Units are matched longest-first and only when the run ends cleanly: an
# unrecognised unit (5 molXQ) is never truncated into a shorter different one
# (5 m). A leading boundary keeps a match from starting in the middle of an
# unsupported number run (3.14.159 never yields 159 米).
_UNITS = (
    # compound / with superscripts first (longest match wins)
    "m/s²", "m/s^2", "km/h", "m/s", "cm²", "cm³", "m³",
    # multi-character CJK
    "千米", "公里", "厘米", "毫米", "分米", "微米", "千克", "公斤", "毫克",
    "分钟", "毫秒", "小时", "字节", "毫升",
    # multi-character latin (any case)
    "ms", "MB", "GB", "KB", "mb", "gb", "kb", "km", "cm", "mm", "kg", "mg",
    # single CJK
    "米", "克", "秒", "升", "吨", "元", "个", "次", "页", "人", "分",
    # symbols and single latin last
    "℃", "°C", "°", "%", "s", "m", "h",
)
_MEASURE = re.compile(
    r"(?<![\d.,\-+\u2212])"
    r"(-|\u2212|\+)?\s*"
    r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
    r"\s*("
    + "|".join(re.escape(unit) for unit in _UNITS)
    + r")"
    r"(?![A-Za-z0-9/\u00b2\u00b3])(?!,\d)"
)


def _split_clauses(text: str):
    """Return (captured clause bodies, remaining text without the clauses)."""
    bodies = []
    rest = text
    for pattern in _CLAUSES:
        for match in pattern.finditer(rest):
            value = (match.group(1) or "").strip()
            if len(value) >= 2 and value not in bodies:
                bodies.append(value)
        rest = pattern.sub(" ", rest)
        rest = " ".join(rest.split())
    return bodies, rest


def _is_alias_candidate(gloss: str) -> bool:
    """True when a bracket gloss can name the subject, not measure it."""
    text = gloss.strip()
    if not text or len(text) < 2:
        return False
    if _DIGITS.match(text) or _YEAR.match(text):
        return False
    if _NUMERIC_GLOSS.match(text):
        return False
    if text in _UNIT_GLOSSES:
        return False
    if _FORMULA.fullmatch(text):
        return False
    return True


def _aspect(question: str) -> str:
    for name, words in _ASPECTS:
        if any(word in question for word in words):
            return name
    return ""


def _strip_shell(working: str) -> str:
    value = working.strip()
    for prefix in _PREFIXES:
        if value.startswith(prefix):
            value = value[len(prefix):].strip()
            break
    # Peel repeatedly: "…的区别是什么？" exposes 的区别 only once the trailing
    # shell and punctuation are off, and each peel can expose another.
    changed = True
    while changed and value:
        changed = False
        stripped = value.strip("?？。！!，,；;：: 　")
        if stripped != value:
            value = stripped
            changed = True
        for suffix in _SUFFIXES:
            if value.endswith(suffix) and len(value) >= len(suffix):
                # When the whole remainder *is* the scaffolding (会发生什么),
                # an empty subject beats a fake one; a longer value keeps its head.
                value = value[: -len(suffix)].strip()
                changed = True
                break
        while value and value[-1] in "吗呢吧啊了呀":
            value = value[:-1].rstrip()
            changed = True
    # A connective leftover like "队列有" only counts as scaffolding when the
    # asking verb it completed is itself question grammar ("有什么…", "有多…").
    # Terms such as 私有 / 占有 keep their final 有.
    value = re.sub(r"(?<=[\u4e00-\u9fff]{2})有(?=什么|多|如何|怎)", "", value).strip()
    for tail in ("各", "分别", "都", "又", "一共", "总共"):
        if value.endswith(tail) and len(value) > len(tail):
            value = value[: -len(tail)].rstrip()
    return value


def _protected_spans(working: str, aliases: dict) -> list:
    """Intervals of course terms that themselves contain a connector character.

    e.g. 饱和溶液 contains 和; the course vocabulary wins over the connector
    heuristic (T02 step 2).
    """
    if not aliases:
        return []
    spans = []
    for term in sorted(aliases, key=len, reverse=True):
        if not term:
            continue
        start = working.find(term)
        while start != -1:
            spans.append((start, start + len(term)))
            start = working.find(term, start + 1)
    return spans


def _split_outer(working: str, protected=()) -> list:
    """Split on connectors outside brackets and outside protected spans."""
    parts = []
    depth = 0
    start = 0
    index = 0
    while index < len(working):
        char = working[index]
        if char in "（(":
            depth += 1
        elif char in "）)":
            depth = max(0, depth - 1)
        if depth == 0 and not any(a <= index < b for a, b in protected):
            matched = None
            for connector in _CONNECTORS:
                if working.startswith(connector, index):
                    matched = connector
                    break
            if matched:
                parts.append(working[start:index])
                index += len(matched)
                start = index
                continue
        index += 1
    parts.append(working[start:])
    return [part.strip().strip("，,。;；") for part in parts if part.strip().strip("，,。;；")]


def _split_subjects(working: str, aliases: dict) -> list:
    return _split_outer(working, _protected_spans(working, aliases))


def _known_aliases(surface: str, aliases: dict) -> tuple:
    if not aliases:
        return ()
    key = normalize.match_key(surface)
    found = []
    for term, values in aliases.items():
        if normalize.match_key(term) == key:
            for value in values or ():
                if value:
                    found.append(value)
    return tuple(found)


def _subject(part: str, aliases: dict) -> Subject:
    base = part.strip()
    glosses = []

    def _note(match):
        glosses.append(match.group(1).strip())
        return " "

    base_wo_gloss = _BRACKET.sub(_note, base).strip()
    base_wo_gloss = " ".join(base_wo_gloss.split())
    if not base_wo_gloss:
        base_wo_gloss = base

    # A clause like "栈是先进后出" keeps only its leading subject when the
    # question has no connector (handled by caller via _strip_shell).
    candidates = []

    for gloss in glosses:
        if _is_alias_candidate(gloss):
            candidates.append(gloss)

    candidates.extend(_known_aliases(base_wo_gloss, aliases))

    surface_key = normalize.match_key(base_wo_gloss)
    seen = {surface_key}
    alternatives = []
    for value in candidates:
        key = normalize.match_key(value)
        if key in seen:
            continue
        seen.add(key)
        alternatives.append(value)
        if len(alternatives) == 4:
            break

    qualifiers = tuple(q for q in _QUALIFIERS if q in base_wo_gloss)
    return Subject(base_wo_gloss, tuple(alternatives), qualifiers)


def _constraints(question: str) -> tuple:
    found = []

    # Explicit clauses first: each structure keeps its own boundary marker, and
    # the body is captured verbatim (negation, 是, inner 时/中 words included).
    bodies, rest = _split_clauses(question)
    for value in bodies:
        if value not in found:
            found.append(value)

    # Loose pass on what is left: only here can a word-internal 时 (瞬时, 用时)
    # be mistaken for a marker, and only here do shell words invalidate a hit.
    for match in _CONDITION.finditer(rest):
        value = (match.group(1) or "").strip()
        if len(value) < 2:
            continue
        if value[-1] in _TIME_BOUND_PREFIX:
            continue
        if any(word in value for word in _SHELL_WORDS):
            continue
        if value not in found:
            found.append(value)

    # Numeric facts keep sign and full unit; boundaries make an unsupported
    # number run yield nothing rather than a truncated, wrong value. A Unicode
    # minus (−) stays as written — signs are never rewritten (round-2 rule).
    for match in _MEASURE.finditer(question):
        sign = match.group(1) or ""
        value = f"{sign}{match.group(2)} {match.group(3)}"
        if value not in found:
            found.append(value)
    return tuple(found)


def parse(question: str, intent: str, aliases: dict) -> Query:
    """Decompose ``question`` into a :class:`Query` without altering it."""
    if not isinstance(question, str):
        raise TypeError("question must be a string")
    aliases = dict(aliases or {})

    raw = question
    working = question.strip()
    if not working:
        return Query(raw=raw, intent=intent)

    aspect = _aspect(working)

    # Explicit clause structures (当…时 / 如果…则 / 在…中) are context, not
    # the object being asked about. Cut them out of the subject working copy;
    # _constraints keeps the clause bodies verbatim.
    _, core = _split_clauses(working)
    trimmed = _strip_shell(core)

    # Drop formulas and pure math tokens from the working copy only.
    cleaned = _FORMULA.sub(" ", trimmed)
    cleaned = " ".join(cleaned.split())

    # A single clause with no connector keeps the part before 是 as subject.
    parts = _split_subjects(cleaned, aliases)
    if len(parts) == 1 and "是" in cleaned and not any(c in cleaned for c in _CONNECTORS):
        head = cleaned.split("是", 1)[0].strip()
        if head:
            parts = [head]

    subjects = []
    seen = set()
    for part in parts:
        candidate = part.strip()
        if not candidate:
            continue
        if _DIGITS.match(candidate) or _FORMULA.fullmatch(candidate):
            continue
        key = normalize.match_key(candidate)
        if key in seen:
            continue
        seen.add(key)
        subjects.append(_subject(candidate, aliases))

    ambiguous = False
    for subject in subjects:
        surface = subject.surface
        if _ANAPHORA.match(surface) or _ANAPHORA.search(surface):
            ambiguous = True
        if any(word in surface for word in _UNRESOLVED_WORDS):
            ambiguous = True

    return Query(
        raw=raw,
        intent=intent,
        subjects=tuple(subjects),
        aspect=aspect,
        constraints=_constraints(working),
        ambiguous=ambiguous,
    )


__all__ = ["parse"]
