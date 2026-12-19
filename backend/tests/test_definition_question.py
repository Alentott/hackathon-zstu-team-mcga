"""P1 regression: complete definition questions must normalize identically.

「栈在书里是怎么定义的？」used to parse the subject as 「栈在书里」, so the
default source intent found zero candidates while explain only worked through
the semantic fallback. unwrap() now normalizes the whole frame to 什么是X, and
both intents must return quoted evidence. Covers 中英文问号、教材/课本/书
variants、未见过的术语, and keeps negation/qualification guards intact.
"""
import pytest

from app.services.retrieval import relations


@pytest.mark.parametrize("question,expected", [
    # The reported defect and its close variants
    ("栈在书里是怎么定义的？", "什么是栈"),
    ("栈在书里是怎么定义的?", "什么是栈"),
    ("栈在书中是怎么定义的？", "什么是栈"),
    ("栈在书里是怎样定义的？", "什么是栈"),
    ("栈在书里是如何定义的？", "什么是栈"),
    ("栈在书里怎么定义的？", "什么是栈"),
    ("队列在书里是怎么定义的？", "什么是队列"),
    ("双向队列在课本里是怎么定义的？", "什么是双向队列"),
    ("双向队列在教材中是怎么定义的？", "什么是双向队列"),
    ("栈在课本上是怎么定义的？", "什么是栈"),
    ("请问栈在书里是怎么定义的？", "什么是栈"),
    # Already-working frames must stay stable
    ("教材中如何定义栈", "什么是栈"),
    ("什么是栈", "什么是栈"),
])
def test_unwrap_definition_frame(question, expected):
    assert relations.unwrap(question) == expected


@pytest.mark.parametrize("question", [
    "栈并不是在书里定义的",                      # negation: never becomes 什么是栈
    "栈在书里是怎么定义",                        # missing final 的: incomplete frame
    "在书里是怎么定义的",                         # no subject at all
    "栈在书里是怎么定义的以及队列是怎么实现的",     # compound, not a single frame
    "栈在书包里",                               # 书包 must not be read as 书 + frame
])
def test_unwrap_keeps_guards(question):
    out = relations.unwrap(question)
    assert out != "什么是栈"
    assert not out.startswith("什么是")


def test_unwrap_keeps_qualifier():
    assert relations.unwrap("循环队列在书里是怎么定义的？") == "什么是循环队列"


# --- interface regression: both intents hit the same evidence (T05 fixture) ---
from test_retrieval_gate import setup_course  # noqa: E402

STACK = "栈（stack）是一种遵循先入后出的逻辑的线性数据结构。"
QUEUE = "队列（queue）是一种遵循先入先出原则的线性数据结构。"


@pytest.mark.parametrize("intent", ["source", "explain"])
@pytest.mark.parametrize("question", [
    "栈在书里是怎么定义的？",
    "队列在书里是怎么定义的?",
])
def test_definition_question_both_intents(setup_course, app, intent, question):
    out = setup_course(STACK, QUEUE)(question, intent)
    assert out["status"] == "quoted", (intent, out)
    expected = STACK if question.startswith("栈") else QUEUE
    assert [e["quote"] for e in out["evidence"]] == [expected]
    # A located-definition question is fully answered by the textbook's own
    # wording: no remote preview, no gateway task, in either intent.
    assert not out["remote_preview"] and not app.state.gateway.tasks


@pytest.mark.parametrize("intent", ["source", "explain"])
def test_definition_question_with_remote_allowed_stays_local(setup_course, app, intent):
    # Even when the caller pre-allows remote, the located frame must not
    # schedule model work (baseline parity with frozen test_local_definition).
    out = setup_course(STACK, QUEUE)("栈在书里是怎么定义的？", intent, remote=True)
    assert out["status"] == "quoted"
    assert [e["quote"] for e in out["evidence"]] == [STACK]
    assert not out["remote_preview"] and not app.state.gateway.tasks


@pytest.mark.parametrize("intent", ["source", "explain"])
def test_unknown_term_is_not_a_short_word_hit(setup_course, app, intent):
    # 二叉树 never appears in the fixture; must stay insufficient, not leak 栈/队列
    out = setup_course(STACK, QUEUE)("二叉树在书里是怎么定义的？", intent)
    assert out["status"] == "insufficient"
    assert not out["evidence"] and not app.state.gateway.tasks
