from contextlib import closing

import pytest

from app.db import connect


@pytest.fixture
def course(client):
    course = client.post("/api/v1/courses", json={"mode": "demo", "title": "检索"}).json()
    return "/api/v1/courses/" + course["id"]


def test_retrieval(client, course):
    def search(q, **kw):
        return client.get(course + "/search", params={"q": q, **kw}).json()["items"]

    item = search("读取栈顶")[0]
    assert (item["pdf_page"], item["printed_label"]) == (3, "1")
    assert client.get(course + "/evidence/" + item["id"]).json() == item
    assert search("普通队列")[0]["pdf_page"] == 4
    assert all("循环队列" not in s["quote"] for s in search("普通队列"))
    for i in "一二三四":
        task, definition = search("练习" + i, limit=2)
        assert task["quote"].startswith("练习" + i + "：")
        assert definition["role"] == "textbook"
        assert definition["ordinal"] == (3 if i in "一三" else 4)
    assert search("压入", role="textbook")[0]["quote"].startswith("入栈")
    for question in ("栈与普通队列", "栈和普通队列有什么区别？", "比较栈与普通队列的不同"):
        assert {s["pdf_page"] for s in search(question, role="textbook", limit=2)} == {3, 4}
    assert not any(search(q) for q in ("掌握", "?!", "量子力学"))


def test_alignment_is_only_a_proposal(client, course):
    draft = {"revision": 1, "section": "双端队列", "allow_remote": False}
    result = client.post(course + "/align", json=draft).json()
    assert result["revision"] == 1
    links = result["candidates"][0]["links"]
    assert len(links) == 1 and links[0]["scope_tag"] == "unknown"
    confirm = {"revision": 1, "title": "双端队列", "aliases": [], "links": links}
    bad = {**confirm, "links": [{**links[0], "kind": "practice"}]}
    assert client.post(course + "/concepts", json=bad).status_code == 422
    saved = client.post(course + "/concepts", json=confirm)
    assert saved.status_code == 201 and saved.json()["revision"] == 2
    assert client.post(course + "/align", json=draft).status_code == 409


def test_alignment_rejects_a_different_model_and_does_not_cache_it(client, app, settings):
    from app.providers.base import ModelResult
    from app.providers.fake import FakeGateway

    course = client.post("/api/v1/courses", json={"mode": "demo", "title": "对齐"}).json()["id"]
    leaked = "不应写入候选"
    gateway = FakeGateway([lambda task: ModelResult(
        '{"pairs":[{"concept_id":"c0","span_id":"%s","kind":"definition"}]}' % leaked,
        "not-the-fast-model", input_total=70, cached_input=0, output_total=22)])
    app.state.gateway = gateway
    result = client.post(f"/api/v1/courses/{course}/align", json={
        "revision": 1, "section": "双端队列", "allow_remote": True,
    })
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["usage"]["calls"] == 1
    assert (body["usage"]["input_total"], body["usage"]["output_total"]) == (70, 22)
    assert all(item["origin"] != "model" for item in body["candidates"])
    assert leaked not in result.text and "返回模型未获确认" in body["notice"]
    assert len(gateway.tasks) == 1
    with closing(connect(settings)) as db:
        assert not db.execute("SELECT 1 FROM answer_cache").fetchone()
