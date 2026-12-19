"""Course-driven local understanding, using only original miniature passages."""
import pytest
from test_retrieval_gate import setup_course
from test_retrieval_rank import db, seed_source
from app.services import router
from app.services.retrieval import store

A = "比热容（specific heat capacity）是单位质量物质温度升高一度所吸收的热量。"
B = "热导率（thermal conductivity）是材料传导热量能力的度量。"


def test_stored_concepts_replace_and_cascade(db):
    seed_source(db, "one", [A, B])
    rows = db.execute("SELECT subject, predicate, alias FROM retrieval_knowledge").fetchall()
    assert ("比热容", "definition", "specificheatcapacity") in [tuple(r) for r in rows]
    blocks = store.load(db, "one", "s1")
    store.replace(db, "one", "s1", 1, blocks[:1])
    assert [r[0] for r in db.execute("SELECT DISTINCT subject FROM retrieval_knowledge")] == ["比热容"]
    db.execute("DELETE FROM retrieval_sources")
    assert not db.execute("SELECT * FROM retrieval_knowledge").fetchall()


def test_no_phantom_subjects(db):
    seed_source(db, "one", ["# 温差是温度差。", "速率不是速度。", "位移是未知的。", "本章小结：力是矢量。"])
    assert not db.execute("SELECT * FROM retrieval_knowledge").fetchall()


@pytest.mark.parametrize("q", [
    "能不能用课本的话说说比热容是啥？", "比热容在书里是怎么定义的？",
    "请问教材中的比热容具体指的是什么？", "specific heat capacity 在中文里叫什么？",
    "比热容对应的英文术语是哪个？",
])
def test_local_definition(setup_course, q, app):
    out = setup_course(A, B)(q, remote=True)
    assert out["status"] == "quoted"
    assert [e["quote"] for e in out["evidence"]] == [A]
    assert not out["remote_preview"] and not app.state.gateway.tasks


@pytest.mark.parametrize("q", ["能举个比热容的例子吗？", "比热容有哪些实际应用？", "为什么要学习比热容？"])
def test_related_is_not_a_proof(setup_course, app, q):
    out = setup_course(A)(q, remote=True)
    assert out["route_reason"] == "related_only" and out["status"] == "insufficient"
    assert not out["claims"] and not out["evidence"] and not out["remote_preview"]
    assert "仅供查阅" in out["notice"] and "比热容" in out["notice"]
    assert not app.state.gateway.tasks


@pytest.mark.parametrize("q", ["平均比热容有哪些实际应用？", "比热容是120吗？", "什么是导热速率？",
                               "比热容和熔点能举个例子吗？", "比热容是不是不重要？"])
def test_missing_or_qualified_is_not_a_hit(setup_course, q, app):
    out = setup_course(A, B)(q, remote=True)
    assert out["status"] == "insufficient" and out["route_reason"] != "related_only"
    assert not out["claims"] and not out["evidence"] and not app.state.gateway.tasks


def test_comparison_without_generic_connectors(setup_course):
    out = setup_course(A, B)("比热容、热导率这两个概念怎么区分？", "compare")
    assert [e["quote"] for e in out["evidence"]] == [A, B]


def test_corrupt_hint_is_not_proof(db):
    seed_source(db, "one", [A])
    db.execute("UPDATE retrieval_knowledge SET subject='熔点'")
    result = router.decide(db, "one", "熔点在书里是怎么定义的？", "explain", engine="v2")
    assert result.status == "insufficient" and not result.evidence


def test_isolated_superseded_and_slides(db):
    seed_source(db, "one", [A])
    seed_source(db, "two", [A], source_id="slides", role="slides")
    seed_source(db, "two", [B], source_id="old")
    db.execute("UPDATE sources SET superseded_at='old' WHERE id='old'")
    for term in ("比热容", "热导率"):
        result = router.decide(db, "two", term+"在书里是怎么定义的？", "explain", engine="v2")
        assert not result.evidence and result.status == "insufficient"


def test_existing_snapshot_upgrade(db, settings):
    from app.db import init_db
    seed_source(db, "one", [A])
    before = [tuple(r) for r in db.execute("SELECT * FROM spans")]
    db.execute("DROP TABLE retrieval_knowledge")
    db.execute("DELETE FROM schema_version WHERE version=6")
    db.commit()
    init_db(settings)
    init_db(settings)
    assert [r[0] for r in db.execute("SELECT subject FROM retrieval_knowledge")] == ["比热容"]
    assert [tuple(r) for r in db.execute("SELECT * FROM spans")] == before


def test_failed_knowledge_write_is_atomic(db, monkeypatch):
    from app.services.retrieval import knowledge
    seed_source(db, "one", [A, B])
    old = store.load(db, "one", "s1")
    def fail(*args):
        raise RuntimeError("injected")
    monkeypatch.setattr(knowledge, "write", fail)
    with pytest.raises(RuntimeError):
        store.replace(db, "one", "s1", 1, old[:1])
    assert store.load(db, "one", "s1") == old
    assert db.execute("SELECT count(*) FROM retrieval_knowledge").fetchone()[0] == 2


@pytest.mark.parametrize("q", ["温差、压力各用什么单位表示？", "温差和压力分别用什么单位？"])
def test_semantic_pair_requires_both_properties(setup_course, q):
    page = "温差是两个温度之差。它的单位是开尔文。压力是垂直作用在物体上的力。它的单位是牛顿。"
    out = setup_course(page)(q)
    assert out["status"] == "quoted" and len(out["evidence"]) == 4
    assert setup_course(page.split("它的单位是牛顿")[0])(q)["status"] == "insufficient"


def test_semantic_boundary_before_embeddings(monkeypatch):
    from app.services.retrieval import semantic, knowledge, hybrid
    monkeypatch.setattr(hybrid, "_available", lambda: True)
    monkeypatch.setattr(hybrid, "_vectors", lambda *args: pytest.fail("unbound qualifier"))
    assert semantic.parse("c", "平均比热容有哪些实际应用？", knowledge.extract(A)) is None


def test_related_vector_is_never_a_claim(monkeypatch, setup_course, app):
    from app.services.retrieval import hybrid
    monkeypatch.setenv("TRACEREVIEW_SEMANTIC", "auto")
    monkeypatch.setattr(hybrid, "_available", lambda: True)
    monkeypatch.setattr(hybrid, "_vectors", lambda *args: [[1.], [.7], [.5], [1.], [.6]])
    out = setup_course(A)("比热容在生活中应用有哪些？", remote=True)
    assert out["status"] == "insufficient" and out["route_reason"] == "related_only"
    assert not out["claims"] and not out["evidence"] and not app.state.gateway.tasks


def test_naming_grammar():
    from app.services.retrieval.knowledge import extract, Entry
    assert extract("如图 8‑3 所示，弹性模量（elastic modulus）是材料的一种参数。") == (
        Entry("弹性模量", "definition", "elasticmodulus"),)
    assert {x.subject for x in extract("把前端称为“入口”，后端叫作“出口”。")} == {"入口", "出口"}
    assert not extract("不能将速度称为“加速度”。")
    assert not extract("以下是一个例子。")
    assert not extract("但是，材料会发生形变。")
