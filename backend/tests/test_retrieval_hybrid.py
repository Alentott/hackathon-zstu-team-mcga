"""Offline tests. Force even implausible pairs to have maximal similarity."""
from collections import OrderedDict
import subprocess
import sys

import pytest

from test_retrieval_rank import db, seed_source
from test_retrieval_gate import setup_course
from app.services.retrieval import hybrid, engine, support


@pytest.fixture
def forced(monkeypatch):
    calls = []
    monkeypatch.setenv("TRACEREVIEW_SEMANTIC", "auto")
    monkeypatch.setattr(hybrid, "_available", lambda: True)
    monkeypatch.setattr(hybrid, "_cache", OrderedDict())

    def encode(rows):
        calls.append(rows)
        return [[1.] for _ in rows]
    monkeypatch.setattr(hybrid, "_encode", encode)
    return calls


def retrieve(db, q, cid="c1", **kwargs):
    query = support.refine(engine.prepare(db, cid, q, "explain"))
    return engine.retrieve(db, cid, query, role="textbook", **kwargs)


def test_independent_candidate_and_trace(db, forced):
    seed_source(db, "c1", ["犬在草坪上跑动。"])
    seed_source(db, "c1", ["其他课程。"], source_id="old", superseded=True, persist=False)
    seed_source(db, "c1", ["课件。"], source_id="notes", role="slides")
    seed_source(db, "c2", ["不同课程。"], source_id="other")
    q = "小狗正在绿地奔跑"
    assert not retrieve(db, q)
    stats, trace = {}, []
    hits = retrieve(db, q, hybrid=True, stats=stats, trace=trace)
    assert stats["dense_added"] == 1 and hits[0].block.source_id == "s1"
    assert any("local:semantic" in r["channels"] and r["accepted"] for r in trace)
    assert forced == [[q, "犬在草坪上跑动。"]]
    assert hits == retrieve(db, q, hybrid=True) and len(forced) == 1
    retrieve(db, q, cid="c2", hybrid=True)
    assert forced[-1] == [q, "不同课程。"]


@pytest.mark.parametrize("reason", ["off", "timeout", "invalid", "over_limit", "unavailable"])
def test_lexical_fallback(db, forced, monkeypatch, reason):
    seed_source(db, "c1", ["动量是质量和速度的乘积。"])
    q = "什么是动量"
    base = retrieve(db, q)
    assert base
    if reason == "off":
        monkeypatch.setenv("TRACEREVIEW_SEMANTIC", "off")
    elif reason == "unavailable":
        monkeypatch.setattr(hybrid, "_available", lambda: False)
    elif reason == "over_limit":
        monkeypatch.setattr(hybrid, "_MAX_BLOCKS", 0)
    else:
        def fail(rows):
            raise ValueError() if reason == "invalid" else subprocess.TimeoutExpired("encoder", 4)
        monkeypatch.setattr(hybrid, "_encode", fail)
    assert retrieve(db, q, hybrid=True) == base and not forced


@pytest.mark.parametrize("q", ["什么是瞬时速度", "比较速度与动量", "什么是加速度", "路程除以时间叫什么"])
def test_even_maximal_similarity_is_not_proof(setup_course, forced, q, app):
    out = setup_course("速度是位移与时间的比值。")(q, remote=True)
    assert out["status"] == "insufficient" and not app.state.gateway.tasks


@pytest.mark.parametrize("text,q", [
    ("密度是单位体积的质量。", "单位体积的质量叫什么？"),
    ("平均成本是单位产量的成本。", "每单位产量的成本称为什么？"),
    ("速度是位移与时间的比值。", "位移除以时间叫什么？"),
])
def test_reverse_lookup(setup_course, forced, text, q):
    out = setup_course(text)(q)
    assert out["status"] == "quoted" and out["evidence"][0]["quote"] == text


@pytest.mark.skipif(sys.platform != "darwin" or not hybrid._ENCODER.is_file(), reason="native encoder absent")
def test_native_semantics(db, monkeypatch):
    monkeypatch.setenv("TRACEREVIEW_SEMANTIC", "auto")
    seed_source(db, "c1", ["一只犬在草坪上跑动。", "矩阵乘法。"])
    stats = {}
    hits = retrieve(db, "小狗在草地上奔跑", hybrid=True, stats=stats)
    assert stats["dense_status"] == "active" and hits[0].block.span_ids == ("s1-p1-0",)


@pytest.mark.parametrize("text,q,ok", [
    ("电流的大小与电压成正比，与电阻成反比。", "电流与电阻成什么比例？", True),
    ("电流的大小与电压成正比，功率与电阻成反比。", "电流与电阻成什么比例？", False),
    ("动量（momentum）是矢量。", "动量是矢量还是标量？", True),
    ("动量是基本量。", "动量是矢量还是标量？", False),
    ("价格只与供给和库存有关。", "价格取决于哪些因素？", True),
    ("成本由投入共同决定。", "成本由什么决定？", True),
    ("总成本由投入共同决定。", "成本由什么决定？", False),
    ("密度等于质量与体积的比值。", "体积除以质量叫什么？", False),
    ("速度不是位移与时间的比值。", "位移除以时间叫什么？", False),
])
def test_transfer(setup_course, forced, text, q, ok):
    out = setup_course(text)(q)
    assert out["status"] == ("quoted" if ok else "insufficient")


@pytest.mark.skipif(sys.platform != "darwin" or not hybrid._ENCODER.is_file(), reason="native encoder absent")
def test_native_answer_is_local_only(db, monkeypatch):
    from app.services import router
    seed_source(db, "c1", ["密度是质量与体积的比值。", "单价是总价与数量的比值。"])
    q = "质量除以体积叫什么？"
    monkeypatch.setenv("TRACEREVIEW_SEMANTIC", "off")
    assert router.decide(db, "c1", q, "explain", engine="v2").status == "insufficient"
    monkeypatch.setenv("TRACEREVIEW_SEMANTIC", "auto")
    result = router.decide(db, "c1", q, "explain", engine="v2")
    assert result.status == "quoted" and result.route_reason == "local_only"
    assert result.evidence[0]["quote"] == "密度是质量与体积的比值。"
