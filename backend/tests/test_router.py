import pytest


@pytest.fixture
def course_url(client):
    response = client.post("/api/v1/courses", json={"title": "证据测试", "mode": "demo"})
    assert response.status_code == 201, response.text
    return "/api/v1/courses/" + response.json()["id"]


def ask(client, course_url, question, intent="explain", **overrides):
    payload = dict(question=question, revision=1, intent=intent, allow_remote=True)
    return client.post(course_url + "/ask", json=payload | overrides)


def test_local_questions_and_original_evidence(client, course_url):
    for question, expected, role in (
        ("栈遵循什么次序？", "后进先出", "textbook"),
        ("普通队列从哪端加入、哪端移出？", "队尾", "textbook"),
        ("看一眼栈顶会少一个元素吗？", "不移除", "textbook"),
        ("本例空栈弹出会返回 0 吗？", "错误", "textbook"),
        ("双端队列是本节要求掌握的内容吗？", "不要求掌握", "slides"),
        ("老师对读取操作的原话是什么？", "了解读取操作", "slides"),
    ):
        result = ask(client, course_url, question).json()
        assert result["status"] == "quoted", result
        assert any(expected in claim["text"] for claim in result["claims"])
        assert result["usage"]["calls"] == 0
        for item in result["evidence"]:
            assert item["role"] == role
            assert client.get(course_url + "/evidence/" + item["id"]).json() == item


def test_deterministic_calculation(client, course_url):
    for label, value, page in (("一", "8", 3), ("二", "2", 4), ("三", "9", 3), ("四", "7", 4)):
        result = ask(client, course_url, f"练习{label}最后返回什么？").json()
        assert result["status"] == "derived", result
        claim = result["claims"][0]
        assert claim["text"].endswith(f"{value}。") and claim["conditions"]
        assert set(claim["evidence_ids"]) == {item["id"] for item in result["evidence"]}
        assert {e["role"] for e in result["evidence"]} == {"exercise", "textbook"}
        assert {e["pdf_page"] for e in result["evidence"] if e["role"] == "textbook"} == {page}
    for sequence, expected in (("甲、乙", ("乙", "甲")), ("-6、3、19", ("19", "-6"))):
        question = f"同样依次放入{sequence}，为什么栈与普通队列第一次取出不同？均从空开始。"
        result = ask(client, course_url, question, "compare").json()
        assert result["status"] == "derived", result
        assert len(result["claims"]) == 2
        for claim, value in zip(result["claims"], expected):
            assert claim["text"].endswith(f"{value}。")
    result = ask(client, course_url, "有人引述“栈遵循后进先出”，却说最早压入的一定最先弹出。对吗？").json()
    assert result["status"] == "derived" and "反例" in result["claims"][0]["text"]


def test_no_support_or_conflict_never_generates(client, course_url):
    for question in ("本次期末栈占几分？", "练习一原题一定会考吗？", "教材给出的循环队列判满公式是什么？",
                     "本课老师指定用哪种编程语言？", "双端队列考不考？", "练习九的答案？",
                     "栈的时间复杂度是多少？", "栈的发明人是谁？", "链栈是否要求掌握？"):
        result = ask(client, course_url, question).json()
        assert result["status"] == "insufficient", result
        assert result["claims"] == [] and result["usage"]["calls"] == 0
    for question in ("循环队列到底考不考？", "链栈能不能直接跳过？", "队列证明题是否必做？", "栈的应用只要了解还是要掌握？"):
        result = ask(client, course_url, question, "scope").json()
        assert result["status"] == "conflict", result
        assert result["claims"] == [] and result["usage"]["calls"] == 0
        assert {e["pdf_page"] for e in result["evidence"]} == {3, 4}
    assert client.get(course_url + "/usage").json()["totals"]["calls"] == 0


def test_ask_rejects_invalid_inputs(client, course_url):
    assert ask(client, course_url, "栈", revision=9).status_code == 409
    assert ask(client, course_url, "栈", concept_id="other").status_code == 404
    for question in (" ", "a" * 501):
        assert ask(client, course_url, question).status_code in (400, 422)
    assert ask(client, course_url, "栈", allow_remote="true").status_code in (400, 422)


def test_fake_requires_consent_validates_and_caches(client, course_url, app):
    import json

    from app.providers.base import ModelResult
    from app.providers.fake import FakeGateway

    def reply(task):
        item = task.payload["evidence"][0]
        claim = {"text": item["text"], "kind": "derived", "conditions": [], "evidence_ids": [item["id"]]}
        return ModelResult(text=json.dumps({"status": "derived", "claims": [claim]}),
                           model_id=task.model_id, input_total=80, cached_input=5, output_total=20)

    gateway = app.state.gateway = FakeGateway([reply])
    question = "请解释栈的出入顺序"
    assert ask(client, course_url, question, allow_remote=False).json()["usage"]["calls"] == 0
    assert ask(client, course_url, question, "source").json()["usage"]["calls"] == 0
    assert not gateway.tasks
    first = ask(client, course_url, question).json()
    assert first["cache"] == "miss" and first["usage"]["calls"] == 1
    again = ask(client, course_url, question).json()
    assert again["cache"] == "hit" and again["usage"]["calls"] == 0
    assert first["request_id"] != again["request_id"]
    assert ask(client, course_url, question, allow_remote=False).json()["cache"] == "bypass"
    assert len(gateway.tasks) == 1 and gateway.tasks[0].stage == "explain"
    assert "name" not in gateway.tasks[0].payload["evidence"][0]
    usage = client.get(course_url + "/usage").json()
    assert usage["totals"]["calls"] == 1 and usage["totals"]["input_total"] == 80
    assert "question" not in str(usage)


def test_invalid_fake_outputs_never_escape(client, course_url, app):
    from app.providers.base import ModelResult, RateLimited
    from app.providers.fake import FakeGateway

    fake = app.state.gateway = FakeGateway([
        TimeoutError(), RateLimited(), ModelResult("```", "Qwen3.8-flash"),
        ModelResult('{"status":"derived","claims":[{"kind":"derived","text":"假结论",'
                    '"conditions":[],"evidence_ids":["e999"]}]}', "Qwen3.8-flash"),
        ModelResult("partial", "Qwen3.8-flash", finish_reason="length"),
    ])
    for _ in range(5):
        result = ask(client, course_url, "解释栈的顺序").json()
        assert result["status"] == "quoted" and result["cache"] != "hit"
        assert result["usage"]["calls"] == 1 and result["usage"]["usage_state"] == "unknown"
        assert "假结论" not in str(result)
    assert len(fake.tasks) == 5
    assert client.get(course_url + "/usage").json()["totals"]["unknown_calls"] == 5


def test_changed_workbook_and_explicit_notices(client, settings):
    from contextlib import closing

    from app.db import connect
    from app.services.ingest import insert_source

    cid = client.post("/api/v1/courses", json={"title": "自带课程", "mode": "custom"}).json()["id"]
    url = f"/api/v1/courses/{cid}"
    with closing(connect(settings)) as db, db:
        insert_source(db, cid, "slides", "通知", "text", "s", 1, None,
                      ["栈的应用占8分。链栈占4分。练习七原题一定会考。循环队列不考。"])
        insert_source(db, cid, "textbook", "教材", "text", "t", 1, None,
                      ["栈遵循后进先出。循环队列的判满公式为 (rear+1)%n=front。"])
        insert_source(db, cid, "exercise", "作业", "text", "w", 1, None,
                      ["练习七：空栈先压入11、-2，弹出一次，再压入93，弹出一个。"])
    answer = ask(client, url, "练习七最后返回什么？").json()
    assert answer["status"] == "derived" and "93" in answer["claims"][0]["text"]
    for q in ("栈的应用占几分？", "练习七原题一定会考吗？", "循环队列判满公式是什么？"):
        assert ask(client, url, q).json()["status"] == "quoted", q
    for q in ("栈占几分？", "练习七第二个压入什么值？", "练习六原题一定会考吗？",
              "循环队列要求掌握吗？", "栈的发明时间是什么？"):
        assert ask(client, url, q).json()["status"] == "insufficient", q


def test_budget_and_non_test_gateway(client, course_url, app):
    from app.providers.fake import FakeGateway

    fake = app.state.gateway = FakeGateway([TimeoutError()])
    app.state.settings.global_daily_limit = 1
    app.state.settings.app_mode = "local"
    assert ask(client, course_url, "栈的顺序").json()["usage"]["calls"] == 0
    app.state.settings.app_mode = "test"
    first = ask(client, course_url, "栈与普通队列顺序比较", intent="compare").json()
    assert first["usage"]["calls"] == 1 and fake.tasks[0].stage == "complex"
    assert client.delete(course_url).status_code == 204
    cid = client.post("/api/v1/courses", json={"title": "新课程", "mode": "demo"}).json()["id"]
    second = ask(client, f"/api/v1/courses/{cid}", "栈的顺序").json()
    assert second["usage"]["calls"] == 0 and second["route_reason"] == "budget_exhausted"
