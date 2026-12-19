"""New transfer cases. No private cases or answer keys are inputs to this suite."""
import pytest
from test_retrieval_gate import setup_course

FIELDS = "电压（voltage）是电势差，单位是伏特；电流（current）是电荷的定向移动，单位是安培。"
LAW = "实验定律指出：导体电流的大小与电压成正比，与电阻成反比。"
RULE = "其他因素不变时，温度升高，电阻增大。"
RATIO = "平均功率（average power）等于总功与所用时间的比值。"


@pytest.mark.parametrize("page,q", [
    (FIELDS, "电压和电流的单位分别是什么？"),
    (FIELDS, "电压的计量单位是什么？"),
    (FIELDS, "电流用什么单位表示？"),
    (FIELDS, "电压的英文怎么写？"),
    (LAW, "导体电流与电阻是正比还是反比？"),
    (LAW, "电压和导体电流的关系是什么？"),
    (RULE, "其他因素不变时，温度上升，电阻会怎么变？"),
    (RULE, "如果温度升高，电阻会怎样变化？"),
    ("温度升高时电阻减小。", "当温度上升时，电阻会怎样变化？"),
    (RATIO, "平均功率的计算公式是什么？"),
    (RATIO, "平均功率是怎么求的？"),
    ("灵敏度衡量仪表对输入变化的响应程度。", "灵敏度衡量的是什么？"),
    ("电势是标量，电场强度是矢量。", "电势和电场强度分别是标量还是矢量？"),
    ("热敏材料是指温度升高时电阻减少的材料。", "温度上升时，热敏材料的电阻会怎么变？"),
    ("实验定律指出：温度越高，阻值越大。", "请概述实验定律的主要内容。"),
    ("电阻（resistance）是导体对电流的阻碍作用。", "resistance 的中文含义是什么？"),
    ("表面张力是液体表面的一种性质。", "怎样理解表面张力这一概念？"),
])
def test_explicit_fact(setup_course, page, q):
    out = setup_course(page)(q)
    assert out["status"] == "quoted"
    # Import splits semicolon-separated clauses into distinct spans.
    expected = [page]
    if page == FIELDS:
        voltage, current = page.split("；")
        expected = [voltage + "；", current]
        if "分别" not in q:
            expected = expected[:1] if "电压" in q else expected[1:]
    assert [e["quote"] for e in out["evidence"]] == expected


@pytest.mark.parametrize("page,q", [
    ("电压是电势差，电流是电荷的定向移动，单位是安培。", "电压和电流的单位分别是什么？"),
    ("电压是电势差，单位是伏特，电流是电荷的定向移动。", "电压和电流的单位分别是什么？"),
    ("电压是电势差，单位是未知的。", "电压的单位是什么？"),
    ("电荷的计算公式尚未给出。", "电荷怎么计算？"),
    ("电流等于未知值。", "电流怎么计算？"),
    ("电流是标量函数。", "电流是什么物理量？"),
    ("电阻是导体对电流的阻碍作用。", "电阻是如何测量的？"),
    ("功率是单位时间内完成的功。", "功率是多少？"),
    ("速度是位移与时间的比值。", "速度是如何变化的？"),
    ("温度升高，电阻增大还是减小尚不清楚。", "温度升高时电阻如何变化？"),
    (RULE, "其他因素改变时，温度升高，电阻会怎么变？"),
    (RULE, "当温度降低时，电阻如何变化？"),
    (FIELDS, "电压和电流的计算公式分别是什么？"),
    ("灵敏度是一个指标。", "灵敏度衡量的是什么？"),
    ("实验定律指出：电阻与电压成正比，功率与电流成反比。", "电阻与电流成什么关系？"),
    ("电压30伏时电流5安培。", "电压30伏时电流多少安培秒？"),
])
def test_missing_specific_fact(setup_course, page, q, app):
    out = setup_course(page)(q, remote=True)
    assert out["status"] == "insufficient" and not out["evidence"]
    assert not app.state.gateway.tasks


@pytest.mark.parametrize("page,q,expected", [
    ("电阻是阻碍电流的物理量。", "电阻是如何产生的", False),
    ("电容是储存电荷的能力。", "电容是不是越大越好", False),
    ("位移是矢量。", "位移是矢量吗？", True),
    ("位移是矢量，时间是标量。", "位移是标量吗？", False),
    ("位移是矢量，时间是标量。", "位移和时间哪个是标量？", True),
    ("位移是矢量。", "位移和时间哪个是标量？", False),
    ("灵敏度衡量仪表对输入变化的响应程度。", "灵敏度用来衡量什么？", True),
    ("材料价格是一个关键指标。", "材料价格怎么变化？", False),
    ("电阻与长度无关。", "电阻与长度是正比还是反比？", False),
    ("热功率等于两者的比值尚未确定。", "热功率的计算公式是什么？", False),
    ("电流等于3安培。", "电流的计算公式是什么？", False),
    ("电流的单位是安培。", "电流的国际单位是什么？", False),
    ("匀加速运动指加速度恒定的运动。", "请解释一下什么叫匀加速运动。", True),
])
def test_target_binding(setup_course, page, q, expected):
    assert setup_course(page)(q)["status"] == ("quoted" if expected else "insufficient")
