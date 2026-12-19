"""Public offline transfer cases. No frozen evaluation data."""
import pytest
from test_retrieval_gate import setup_course
from test_retrieval_rank import db

POWER = "功率（power）是做功快慢的物理量。"
UNIT = "它的单位是瓦特。"
KIND = "它是标量。"
QUESTION = "功率的定义和单位分别是什么？"


@pytest.mark.parametrize("page,q", [
    (POWER + UNIT, QUESTION),
    (POWER + UNIT, "功率的单位是什么？"),
    (POWER + UNIT, "功率的英文和单位是什么？"),
    (POWER + UNIT + KIND, "功率的定义、单位和类型分别是什么？"),
    ("温差是两个温度之差。其单位为开尔文。", "什么是温差？它的单位是什么？"),
    ("电荷量是物体所带电荷的多少。电荷量的单位是库仑。", "电荷量的含义及单位是什么？"),
    ("库存是未售出的商品数量。它的单位是件。", "库存的定义和单位是什么？"),
    ("电压是电势差。其单位为伏特。电流是电荷的定向移动。其单位为安培。",
     "电压和电流的单位分别是什么？"),
    ("电阻的大小与长度成正比。与横截面积成反比。", "电阻与横截面积有什么关系？"),
    ("压力保持不变时，温度升高，体积增大。", "压力保持不变时，温度上升，体积怎么变？"),
    ("弹性衡量数量对价格变化的敏感程度。", "弹性反映的是什么？"),
    ("热容是吸收热量与温度变化量的比值。", "吸收热量与温度变化量之比称为什么？"),
    ("成本是生产中的支出。收益是生产带来的收入。", "成本与收益分别指什么？"),
])
def test_complete_proof(setup_course, app, page, q):
    out = setup_course(page)(q)
    assert out["status"] == "quoted"
    assert "".join(x["quote"] for x in out["evidence"]) == page
    assert len(set(x["id"] for x in out["evidence"])) == len(out["evidence"])
    assert not app.state.gateway.tasks


@pytest.mark.parametrize("pages,q", [
    ((POWER,), QUESTION),
    ((POWER + UNIT,), "功率的定义、单位和类型分别是什么？"),
    ((POWER, UNIT), QUESTION),
    ((POWER + "电流是电荷的定向移动。" + UNIT,), QUESTION),
    ((POWER + "见后面的例题。" + UNIT,), QUESTION),
    ((POWER + "它的单位尚未给出。",), QUESTION),
    ((POWER + "它的单位不是焦耳。",), QUESTION),
    ((POWER + "# 它的单位是焦耳。",), QUESTION),
    ((POWER + "它的单位是瓦特吗？",), QUESTION),
    ((POWER + "能量的单位是焦耳。",), QUESTION),
    ((POWER + UNIT,), "平均功率的定义和单位是什么？"),
    (("平均功率是功与时间的比值。" + UNIT,), QUESTION),
    ((POWER + UNIT,), "功率和温差的单位分别是什么？"),
    (("温差是两个温度之差，压力是单位面积上的力。其单位是帕斯卡。",), "温差的定义和单位是什么？"),
    (("热容是吸收热量与温度变化量的比值。",), "温度变化量与吸收热量之比称为什么？"),
    (("电阻与长度成正比。电压与电流成正比。与面积成反比。",), "电阻和面积有什么关系？"),
    (("库存是未售出的商品数量。其单位是件。",), "库存的定义和计算方法是什么？"),
])
def test_no_cross_binding(setup_course, app, pages, q):
    out = setup_course(*pages)(q, remote=True)
    assert out["status"] == "insufficient" and not out["evidence"]
    assert not out["remote_preview"] and not app.state.gateway.tasks


def test_conflicting_units(setup_course, app):
    out = setup_course(POWER + UNIT, POWER + "其单位是焦耳。")(QUESTION, remote=True)
    assert out["status"] == "conflict"
    assert len(out["evidence"]) == 4
    assert not app.state.gateway.tasks


def test_new_path_stays_local(setup_course, app):
    out = setup_course(POWER + UNIT)(QUESTION, remote=True)
    assert out["status"] == "quoted" and not out["remote_preview"]
    assert not app.state.gateway.tasks

ROWS = "电压10伏时电流2安。电压20伏时电流4安。"


@pytest.mark.parametrize("q", [
    "电流为4安时，对应的电压是多少伏？",
    "根据表格，电压为20伏时电流是多少安？",
    "查表，电流4安对应的电压是多少？",
])
def test_measurement_pair(setup_course, q, app):
    out = setup_course(ROWS)(q, remote=True)
    assert out["status"] == "quoted"
    assert [x["quote"] for x in out["evidence"]] == ["电压20伏时电流4安。"]
    assert not app.state.gateway.tasks


@pytest.mark.parametrize("q", [
    "电流为-4安时，对应的电压是多少伏？",
    "电流为4安时，对应的电压是多少千伏？",
    "查表，电流14安对应的电压是多少？",
    "查表，电流4安对应的功率是多少？",
])
def test_incompatible_measurement(setup_course, q):
    assert setup_course(ROWS)(q)["status"] == "insufficient"


def test_nonunique_reverse_lookup(setup_course, app):
    out = setup_course(ROWS + "电压25伏时电流4安。")("电流4安时电压是多少伏？", remote=True)
    assert out["status"] == "conflict"
    assert len(out["evidence"]) == 2 and not app.state.gateway.tasks


def test_no_encoder_or_remote_required(monkeypatch, setup_course, app):
    from app.services.retrieval import hybrid
    monkeypatch.setattr(hybrid, "fuse", lambda *a: pytest.fail("unnecessary embedding"))
    out = setup_course(POWER + UNIT)(QUESTION, remote=True)
    assert out["status"] == "quoted" and not app.state.gateway.tasks


def test_fact_provenance_and_binding():
    from app.services.retrieval.facts import Fact, extract
    facts = extract("功率", [(("a",), POWER), (("b",), UNIT), (("c",), KIND)])
    assert Fact("功率", "english", "power", ("a",)) in facts
    assert Fact("功率", "unit", "瓦特", ("a", "b")) in facts
    assert Fact("功率", "class", "标量", ("a", "b", "c")) in facts


def test_no_join_across_sources(db):
    from test_retrieval_rank import seed_source
    from app.services import router
    seed_source(db, "c1", [POWER], source_id="source1")
    seed_source(db, "c1", [UNIT], source_id="source2")
    out = router.decide(db, "c1", QUESTION, "explain", engine="v2")
    assert out.status == "insufficient"


@pytest.mark.parametrize("text,status", [
    ("路程 10 米耗时 2 秒，路程 30 米耗时 6 秒。", "quoted"),
    ("路程 30 米耗时 6 秒，路程 10 米耗时 2 秒。", "quoted"),
    ("路程 30 米耗时 6 秒，路程 30 米耗时 7 秒。", "insufficient"),
    ("路程 10 米耗时 2 秒，路程 30 米。", "insufficient"),
    ("路程 10 米耗时 2 秒，路程 130 米耗时 6 秒。", "insufficient"),
])
def test_multiple_measurements_in_one_span(setup_course, text, status):
    result = setup_course(text)("路程 30 米耗时多少")
    assert result["status"] == status
    assert result["usage"]["calls"] == 0
