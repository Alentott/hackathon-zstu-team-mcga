"""End-to-end ask tests using local courses and a recording model double."""
from contextlib import closing

import pytest

from app.db import connect
from app.providers.fake import FakeGateway
from app.services.ingest import insert_source
from app.services.alignment import confirm


@pytest.fixture
def setup_course(client, app, settings):
    settings.retrieval_engine = "v2"
    app.state.gateway = FakeGateway([])

    def setup(*pages):
        cid = client.post("/api/v1/courses", json={"mode": "custom", "title": "验证"}).json()["id"]
        with closing(connect(settings)) as db, db:
            insert_source(db, cid, "textbook", "课本", "text", "test", 1, None, pages, engine="v2")

        def ask(question, intent="explain", remote=False):
            response = client.post(f"/api/v1/courses/{cid}/ask", json={
                "revision": 1, "question": question, "intent": intent, "allow_remote": remote})
            assert response.status_code == 200, response.text
            return response.json()
        return ask
    return setup


@pytest.mark.parametrize("page,question", [
    ("注：瞬时速度需要极限概念，本语料不作定义。", "什么是瞬时速度"),
    ("第 2 章 需求理论", "什么是需求"),
    ("队列是一种遵循先入先出的数据结构。", "什么是优先队列"),
    ("动能是物体运动产生的能量。", "比较动能与势能"),
    ("栈（stack）是一种线性数据结构。", "栈的顺序"),
    ("栈遵循后进先出。", "栈的时间复杂度"),
    ("栈遵循后进先出。", "比较栈和队列和树"),
    ("位移 1200 米用时 50 秒。", "位移 200 米用时多少"),
    ("位移 -200 米用时 50 秒。", "位移 200 米用时多少"),
])
def test_no_partial_answer_or_generation(setup_course, app, page, question):
    out = setup_course(page)(question, remote=True)
    assert out["status"] == "insufficient"
    assert not out["evidence"] and not out["remote_preview"] and not app.state.gateway.tasks


def test_both_sides_current_and_local(setup_course, app):
    ask = setup_course("栈（stack）是一种遵循先入后出逻辑的线性数据结构。",
                       "队列（queue）是一种遵循先入先出规则的线性数据结构。")
    out = ask("比较栈与普通队列", "compare")
    assert out["status"] == "quoted"
    assert [item["ordinal"] for item in out["evidence"]] == [1, 2]
    assert not app.state.gateway.tasks


def test_order_conflict(setup_course, app):
    out = setup_course("栈遵循后进先出。", "栈遵循先进先出。")("栈的顺序", remote=True)
    assert out["status"] == "conflict" and len(out["evidence"]) == 2
    assert not app.state.gateway.tasks


def test_cross_line_definition(setup_course):
    ask = setup_course("双向队列（double-ended queue）提\n供更高的灵活性，允许在两端添加和删除元素。")
    out = ask("什么是双向队列")
    assert [x["quote"] for x in out["evidence"]] == [
        "双向队列（double-ended queue）提", "供更高的灵活性，允许在两端添加和删除元素。"]


def test_v2_alias_preview_checks_each_confirmed_title(client, settings, app):
    settings.retrieval_engine = "v2"
    app.state.gateway = FakeGateway([])
    cid = client.post("/api/v1/courses", json={"mode": "custom", "title": "物理"}).json()["id"]
    definitions = {"动能": "动能是指物体由于运动而具有的能量。", "势能": "势能是指物体因位置而具有的能量。"}
    with closing(connect(settings)) as db, db:
        sid = insert_source(db, cid, "textbook", "教材", "text", "test", 1, None,
                            list(definitions.values()) + ["热能是另一种能量。"], engine="v2")
        spans = db.execute("SELECT sp.id FROM spans sp JOIN pages p ON p.id=sp.page_id "
                           "WHERE p.source_id=? ORDER BY p.ordinal", (sid,)).fetchall()
        for title, row in zip(definitions, spans[:2], strict=True):
            confirm(db, cid, title, ["能量别称"], [
                {"span_id": row["id"], "kind": "definition", "scope_tag": None}])
    result = client.post(f"/api/v1/courses/{cid}/ask", json={
        "revision": 1, "question": "解释能量别称", "intent": "explain", "allow_remote": False,
    }).json()
    assert result["status"] == "quoted"
    assert {item["id"] for item in result["evidence"]} == {row["id"] for row in spans[:2]}
    assert not app.state.gateway.tasks


@pytest.mark.parametrize("page,question,intent", [
    ("动量（linear momentum）是物体质量与速度的乘积。", "“动量”用英文怎么说", "explain"),
    ("光的反射定律指出：反射角等于入射角。", "光的反射定律说了什么", "explain"),
    ("路程 300 米用时 20 秒。", "物体路程 300 米，用时是多少", "explain"),
    ("甲类是固体，乙类是液体。", "甲类和乙类是一回事吗", "compare"),
    ("日常说的“成本”不等于管理学中的费用：成本还包括其他支出。", "“成本”和管理学里的“费用”一样吗", "compare"),
    ("热敏材料是指温度升高时电阻减少的材料。", "热敏材料在温度升高时电阻如何变化", "explain"),
])
def test_general_textbook_forms(setup_course, page, question, intent):
    result = setup_course(page)(question, intent)
    assert result["status"] == "quoted"
    assert len(result["evidence"]) == 1


@pytest.mark.parametrize("page,question,intent", [
    ("动量是物体质量与速度的乘积。", "“动量”用英文怎么说", "explain"),
    ("甲类是固体，乙类另见下章。", "甲类和乙类是一回事吗", "compare"),
    ("路程 -300 米用时 20 秒。", "物体路程 300 米，用时是多少", "explain"),
    ("热敏材料是指温度下降时电阻减少的材料。", "热敏材料在温度升高时电阻如何变化", "explain"),
])
def test_incomplete_textbook_forms(setup_course, page, question, intent):
    assert setup_course(page)(question, intent)["status"] == "insufficient"


@pytest.mark.parametrize("question,passage,expected", [
    ("电压为30伏时的电流是多少", "电压30伏时电流5安。", True),
    ("如何区分电阻和电压", "电阻是对电流的阻碍，电压是电势差。", True),
    ("温度是什么物理量？", "温度是标量。", True),
    ("温度是什么物理量？", "温度是描述物体冷热程度的物理量。", False),
    ("电荷是否由颜色决定？", "电荷是物质的一种属性。", False),
    ("电流的单位是什么", "电流密度是电流与面积之比，单位是安培每平方米。", False),
    ("什么叫做电容？", "电容是描述储存电荷能力的物理量。", True),
    ("如何理解通胀", "通胀是价格总水平持续上涨的现象。", True),
    ("动量的英文名称是什么", "动量（momentum）是质量和速度的乘积。", True),
    ("momentum 是什么意思", "动量（momentum）是质量和速度的乘积。", True),
    ("电流的单位是什么", "电流是电荷的定向移动，单位是安培。", True),
    ("电流的单位是什么", "电流是电荷的定向移动。", False),
    ("电流的单位是什么", "电流是电荷的定向移动，电压的单位是伏特。", False),
    ("电阻与长度成什么关系", "电阻与长度成正比。", True),
    ("电阻与长度成什么关系", "电阻和长度是两个不同的物理量。", False),
    ("当温度降低时，电阻如何变化", "温度降低时，电阻减小。", True),
    ("当温度降低时，电阻如何变化", "温度升高时，电阻增大。", False),
    ("电压为 30 伏时，电流是多少", "电压 30 伏时电流 5 安。", True),
    ("电压为 30 伏时，电流是多少", "电压 130 伏时电流 5 安。", False),
    ("电压为 30 伏时，电流是多少", "电压 -30 伏时电流 5 安。", False),
    ("电压为 30 伏时，电流是多少", "电压 30 伏时电流未测。", False),
    ("什么是电能", "电能是怎样产生的？", False),
    ("成本是什么", "成本是否固定要看生产规模。", False),
    ("机会成本是什么意思", "机会成本指为了选择某一方案而放弃的最佳替代收益。", True),
    ("电压和电流有何不同", "电压是电势差，电流是电荷的定向移动。", True),
    ("频率是如何计算的", "频率是单位时间内重复的次数。", False),
    ("频率的计算公式是什么", "频率的计算公式为 f=1/T。", True),
    ("瞬时功率的定义", "平均功率是功与时间的比值。", False),
    ("加速度是由温度决定的吗", "加速度是速度变化量与时间的比值。", False),
])
def test_transfer_questions(setup_course, question, passage, expected):
    out = setup_course(passage)(question)
    assert out["status"] == ("quoted" if expected else "insufficient")
    assert bool(out["evidence"]) == expected
    if expected:
        assert out["evidence"][0]["quote"] == passage


@pytest.mark.parametrize("question,passage,expected", [
    ("课本里是怎么解释“重力”的？", "重力是地球对物体的吸引力。", True),
    ("请用一句话概括蒸发的含义", "蒸发是液体在表面发生的汽化现象。", True),
    ("书上所说的“电场”是什么意思？", "电场是电荷周围的一种物质。", True),
    ("电容指的是什么呢", "电容是描述储存电荷能力的物理量。", True),
    ("英语里的 linear momentum 对应哪个中文术语？", "动量（linear momentum）是质量和速度的乘积。", True),
    ("教材中密度是用什么来衡量的？", "密度等于质量和体积的比值。", True),
    ("光强跟距离有什么关系？", "光强与距离成反比。", True),
    ("当单价为 4 元时，销量为多少件？", "单价4元时销量25件。", True),
    ("当单价为 4 元时，销量为多少吨？", "单价4元时销量25件。", False),
    ("电阻的大小与什么有关？", "电阻的大小与导体材料有关。", True),
    ("教材里的相对密度是什么？", "密度是单位体积的质量。", False),
    ("热量的单位是千克吗？", "热量的单位是焦耳。", False),
    ("两倍电流时，电阻如何变化？", "电阻是导体对电流的阻碍作用。", False),
    ("气温上升时，湿度如何变化？", "气温上升时，湿度变化未知。", False),
    ("电容指的是什么呢", "电容并非本章讨论的内容。", False),
])
def test_rephrased_questions(setup_course, question, passage, expected):
    result = setup_course(passage)(question)
    assert result["status"] == ("quoted" if expected else "insufficient")
    if expected:
        assert result["evidence"][0]["quote"] == passage


def test_definition_with_textbook_frame(setup_course):
    ask = setup_course("栈（stack）是一种遵循先入后出逻辑的线性数据结构。")
    assert ask("栈在书里是怎么定义的？", "source")["status"] == "quoted"
