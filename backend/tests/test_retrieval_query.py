"""T02 acceptance: term normalization and question decomposition.

Every case here is written against the contract in 01-共享技术契约 §2:

    normalize.match_key(text: str) -> str
    query.parse(question: str, intent: str, aliases: dict[str, tuple[str, ...]]) -> Query

The original question string is never rewritten: ``Query.raw`` must stay
byte-identical to the argument. Only match-time copies are normalized.
"""

import pytest

from app.services.retrieval import normalize, query
from app.services.retrieval.types import Query, Subject


# --------------------------------------------------------------------------
# normalize.match_key
# --------------------------------------------------------------------------


def test_nfkc_and_case_and_width_fold_to_one_key():
    assert normalize.match_key("Stack") == normalize.match_key("stack")
    assert normalize.match_key("ＳＴＡＣＫ") == normalize.match_key("Stack")
    # Full-width and ASCII brackets are the same bracket for matching.
    assert normalize.match_key("栈（stack）") == normalize.match_key("栈(stack)")


def test_soft_hyphen_and_pdf_spacing_do_not_split_a_term():
    # PDF extraction often splits a word with a soft hyphen or stray spaces
    # between CJK and Latin runs.
    assert normalize.match_key("double\u00adended") == normalize.match_key("doubleended")
    assert normalize.match_key("栈 stack") == normalize.match_key("栈stack")


def test_match_key_is_pure_and_never_mutates_input():
    text = "Stack（栈）"
    before = text
    normalize.match_key(text)
    assert text == before


# --------------------------------------------------------------------------
# alias family: bracket glosses are candidate aliases, not new subjects
# --------------------------------------------------------------------------


def test_bracket_gloss_becomes_alias_of_the_same_subject():
    q = query.parse("栈（stack）是什么", "explain", {})
    assert len(q.subjects) == 1
    subject = q.subjects[0]
    assert subject.surface == "栈"
    assert "stack" in subject.alternatives
    assert q.raw == "栈（stack）是什么"


def test_units_years_and_formulas_are_not_aliases():
    # A parenthesised unit, a year and a formula are not aliases of the
    # surrounding term.
    q = query.parse("时间复杂度 O(1) 的含义", "explain", {})
    for subject in q.subjects:
        assert "1" not in subject.alternatives
    q2 = query.parse("栈（2024）", "explain", {})
    for subject in q2.subjects:
        assert "2024" not in subject.alternatives


def test_alias_expansion_uses_confirmed_course_aliases():
    aliases = {"双向队列": ("double-ended queue", "deque")}
    q = query.parse("双向队列是什么", "explain", aliases)
    subject = q.subjects[0]
    assert subject.surface == "双向队列"
    assert "double-ended queue" in subject.alternatives or "deque" in subject.alternatives


def test_alias_expansion_is_capped_at_four_candidates():
    aliases = {"术语": tuple(f"alias-{i}" for i in range(10))}
    q = query.parse("术语是什么", "explain", aliases)
    subject = q.subjects[0]
    # surface + at most 4 candidate aliases
    assert len(subject.alternatives) <= 4


# --------------------------------------------------------------------------
# subject extraction: single-character subjects and qualifiers survive
# --------------------------------------------------------------------------


def test_single_character_subject_is_kept():
    q = query.parse("栈是什么", "explain", {})
    assert len(q.subjects) == 1
    assert q.subjects[0].surface == "栈"


def test_definition_strips_question_shell_but_keeps_original_sentence():
    q = query.parse("什么是栈？", "explain", {})
    assert q.raw == "什么是栈？"
    assert q.subjects and q.subjects[0].surface == "栈"


def test_negation_and_qualifiers_are_preserved():
    q = query.parse("栈是不是先进后出的结构", "explain", {})
    assert q.raw == "栈是不是先进后出的结构"
    # negation must not be silently dropped
    assert "不" in q.raw

    q2 = query.parse("顺序栈和链式栈的区别", "compare", {})
    surfaces = {s.surface for s in q2.subjects}
    assert any("顺序" in s for s in surfaces)


def test_specialized_concept_qualifier_is_not_dropped():
    # "循环队列" must not collapse to "队列"; the qualifier carries meaning.
    q = query.parse("循环队列的队首指针", "explain", {})
    joined = " ".join(
        " ".join((s.surface, *s.qualifiers, *s.alternatives)) for s in q.subjects
    )
    assert "循环" in joined


# --------------------------------------------------------------------------
# compare: two complete objects, an unknown third object is not truncated
# --------------------------------------------------------------------------


def test_compare_keeps_both_complete_objects():
    q = query.parse("栈和队列的区别", "compare", {})
    surfaces = [s.surface for s in q.subjects]
    assert surfaces == ["栈", "队列"]
    assert q.intent == "compare"


def test_compare_with_unknown_third_object_is_kept_not_truncated():
    q = query.parse("栈、队列和未知名词的区别", "compare", {})
    surfaces = [s.surface for s in q.subjects]
    assert len(surfaces) >= 3
    assert surfaces[-1] == "未知名词"


def test_compare_marks_ambiguity_when_object_is_unresolved():
    q = query.parse("栈和那个东西的区别", "compare", {})
    assert q.ambiguous is True


# --------------------------------------------------------------------------
# aspect / constraints
# --------------------------------------------------------------------------


def test_order_question_recognises_order_relation():
    q = query.parse("栈是先进先出还是后进先出", "explain", {})
    assert q.aspect == "order"


def test_definition_question_recognises_definition_aspect():
    q = query.parse("什么是栈", "explain", {})
    assert q.aspect == "definition"


def test_attribute_question_recognises_attribute_aspect():
    q = query.parse("栈的时间复杂度是多少", "explain", {})
    assert q.aspect in ("attribute", "complexity", "efficiency", "time_complexity")


def test_conditions_and_time_are_kept_as_constraints():
    q = query.parse("数组扩容时栈的时间复杂度", "explain", {})
    text = " ".join(q.constraints)
    assert "扩容" in text


# --------------------------------------------------------------------------
# non-ASCII math and negative signs
# --------------------------------------------------------------------------


def test_non_ascii_math_symbols_survive_parsing():
    q = query.parse("时间复杂度 𝑂(1) 与 𝑂(𝑛) 的区别", "compare", {})
    assert q.raw == "时间复杂度 𝑂(1) 与 𝑂(𝑛) 的区别"


def test_negative_sign_is_not_lost():
    q = query.parse("栈顶指针 -1 表示什么", "explain", {})
    assert "-1" in q.raw


# --------------------------------------------------------------------------
# multiple subjects
# --------------------------------------------------------------------------


def test_two_subjects_in_a_single_question():
    q = query.parse("栈和队列各是什么", "compare", {})
    assert len(q.subjects) >= 2


def test_no_subject_question_is_handled_without_crashing():
    q = query.parse("什么是不存在的", "explain", {})
    assert isinstance(q, Query)


def test_parse_returns_query_with_original_intent():
    q = query.parse("栈", "source", {})
    assert q.intent == "source"
    assert isinstance(q, Query)


def test_parse_is_pure_and_does_not_mutate_alias_mapping():
    aliases = {"栈": ("stack",)}
    snapshot = dict(aliases)
    query.parse("栈是什么", "explain", aliases)
    assert aliases == snapshot


# --------------------------------------------------------------------------
# raw string invariance across the whole suite
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "栈是什么",
        "什么是队列？",
        "栈（stack）和队列（queue）的区别",
        "时间复杂度 𝑂(1) 与 𝑂(𝑛) 的区别",
        "栈顶指针 -1 表示什么",
        "循环队列的队首指针",
        "栈、队列和未知名词的区别",
    ],
)
def test_raw_is_byte_identical_for_every_question(text):
    q = query.parse(text, "explain", {})
    assert q.raw == text


# --------------------------------------------------------------------------
# fixes: phantom conditions, measurement values, trailing question shells
# --------------------------------------------------------------------------


def test_instantaneous_word_does_not_become_a_phantom_condition():
    # "瞬时" is one word; the 时 inside it is not a condition marker, and a
    # constraint may never swallow question scaffolding like 什么是.
    q = query.parse("什么是瞬时速度", "explain", {})
    assert q.subjects and q.subjects[0].surface == "瞬时速度"
    assert not any("什么" in c for c in q.constraints)
    assert all("瞬" not in c for c in q.constraints)
    assert q.aspect == "definition"


def test_measurement_keeps_number_and_unit_without_mangled_condition():
    # "用时" is one word here too: no 米用 pseudo-condition; the number and its
    # unit are the useful parts and survive as a constraint.
    q = query.parse("位移 200 米用时多少", "explain", {})
    assert all("米用" not in c for c in q.constraints)
    assert any("200" in c and "米" in c for c in q.constraints)
    assert any("位移" in s.surface for s in q.subjects)
    assert q.raw == "位移 200 米用时多少"


def test_compare_shell_after_the_object_is_fully_peeled():
    # A trailing ？/是什么 must not block the 的区别 peel: two subjects and a
    # difference aspect, not 队列的区别是什么.
    q = query.parse("栈和队列的区别是什么？", "compare", {})
    assert [s.surface for s in q.subjects] == ["栈", "队列"]
    assert q.aspect == "difference"
    assert q.raw == "栈和队列的区别是什么？"


# --------------------------------------------------------------------------
# unseen same-shape questions (generalisation, not the three fixes above)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "什么是平均速度",
        "什么是有向无环图",
        "简述瞬时速度的概念",
        "解释加速度的含义",
    ],
)
def test_unseen_definition_questions_have_no_phantom_conditions(text):
    q = query.parse(text, "explain", {})
    assert all("什么" not in c for c in q.constraints)
    assert q.subjects  # the subject still comes out


@pytest.mark.parametrize(
    "text, number",
    [
        ("路程 300 公里用时多少", "300"),
        ("时间 5 分钟走了多远", "5"),
        ("速度 60 km/h 相当于多少", "60"),
    ],
)
def test_unseen_measurement_questions_keep_value_and_unit(text, number):
    q = query.parse(text, "explain", {})
    assert any(number in c for c in q.constraints)
    assert all("米用" not in c and "什么" not in c for c in q.constraints)
    assert q.raw == text


@pytest.mark.parametrize(
    "text, surfaces",
    [
        ("栈和链表的区别是什么？", ["栈", "链表"]),
        ("队列和优先队列有什么区别？", ["队列", "优先队列"]),
        ("数组与链表的不同是什么？", ["数组", "链表"]),
    ],
)
def test_unseen_compare_variants_split_cleanly(text, surfaces):
    q = query.parse(text, "compare", {})
    assert [s.surface for s in q.subjects] == surfaces
    assert q.aspect == "difference"


def test_real_condition_markers_still_survive():
    # The fix must not throw away genuine 当/在…时 clauses.
    q = query.parse("当数组扩容时栈的复杂度是多少", "explain", {})
    assert any("扩容" in c for c in q.constraints)
