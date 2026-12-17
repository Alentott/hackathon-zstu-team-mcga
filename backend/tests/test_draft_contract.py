"""Offline lecture contract. Synthetic fixtures are not a captured model response."""

import json
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from app.db import connect
from app.providers.base import GatewayError, ModelResult, ModelTask
from app.providers.fake import FakeGateway
from app.providers.platform import PlatformGateway
from app.services.claims import inspect_lecture, parse_object
from app.services.ingest import insert_source
from app.services.router import _cached_answer, plan, visible_diagnosis

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "offline-cases.json").read_text("utf-8"))
ITEMS = FIXTURE["evidence"]
SECRET = "SECRET_DRAFT_DO_NOT_LEAK"


@pytest.fixture
def course(client, settings, app):
    cid = client.post("/api/v1/courses", json={"title": "合成课", "mode": "custom"}).json()["id"]
    with closing(connect(settings)) as db, db:
        insert_source(db, cid, "textbook", "不应外发的文件名", "text", "t", 1, None, [
            "栈遵循后进先出。普通队列遵循先进先出。"
            "动能是指物体由于运动而具有的能量。势能是指物体因位置而具有的能量。"
            "当温度低于0℃时，测试状态是指未开启。"
            "读取栈顶只返回栈顶元素，不移除它。"
            "仅供本地查阅的其他段落。"
        ])
    settings.fast_model_id = "short-test"
    settings.reasoning_model_id = "complex-test"
    settings.review_enabled = False
    settings.review_model_id = "review-test"
    app.state.gateway = FakeGateway([])
    return cid


def ask(client, cid, question, intent="compare", remote=True):
    response = client.post(f"/api/v1/courses/{cid}/ask", json={
        "revision": 1, "question": question, "intent": intent, "allow_remote": remote,
    })
    assert response.status_code == 200, response.text
    return response


def body_of(task, payload):
    return ModelResult(json.dumps(payload, ensure_ascii=False), task.model_id,
                       input_total=80, cached_input=0, output_total=20)


def derived(task, texts=None, ids=None):
    claims = []
    for index, row in enumerate(task.payload["evidence"]):
        claims.append({
            "kind": "derived",
            "text": (texts or [item["text"].replace("遵循", "采用") for item in task.payload["evidence"]])[index],
            "conditions": [],
            "evidence_ids": [(ids or [item["id"] for item in task.payload["evidence"]])[index]],
        })
    return body_of(task, {"status": "derived", "claims": claims})


def review_ok(task):
    return body_of(task, {"checks": [
        {"index": i, "verdict": "supported", "reason_code": "ok"} for i in range(len(task.payload["pairs"]))
    ]})


def report_for(name):
    case = next(row for row in FIXTURE["cases"] if row["name"] == name)
    return inspect_lecture(case["content"], ITEMS, FIXTURE["stage"])


@pytest.mark.parametrize("name", ["normal", "bom", "fenced", "reordered"])
def test_equivalent_shapes_share_one_result(name):
    report = report_for(name)
    assert report.outcome == "accepted" and report.decision.status == "derived"
    assert {claim["text"] for claim in report.decision.claims} == {"栈采用后进先出。", "普通队列采用先进先出。"}
    assert report.parser_mode == {"normal": "raw", "bom": "bom", "fenced": "fenced", "reordered": "raw"}[name]


def test_exact_quotes_are_server_labeled_and_review_stays_strict():
    report = report_for("extract")
    assert report.decision.status == "quoted" and report.decision.route_reason == "verified_extract"
    assert [claim["kind"] for claim in report.decision.claims] == ["quote", "quote"]
    fenced = "```json\n" + json.dumps({"checks": []}, ensure_ascii=False) + "\n```"
    assert parse_object(fenced) is None
    assert report_for("fenced").outcome == "accepted"


@pytest.mark.parametrize("name,code", [
    ("duplicate_key", "duplicate_key"), ("outside", "json_invalid"), ("more", "json_invalid"),
    ("unknown_id", "unknown_evidence"), ("same_id", "duplicate_evidence"),
    ("swapped", "restatement_unverified"), ("missing", "missing_evidence"),
    ("no_claims", "claim_count_mismatch"), ("wrong_direction", "restatement_unverified"),
])
def test_fixture_rejects_have_one_primary_reason(name, code):
    report = report_for(name)
    assert report.outcome == "rejected" and report.reason_code == code and report.decision is None


def test_parser_rejects_ambiguous_json_without_repair():
    base = report_for("normal").normalized
    nested = json.dumps(base).replace(
        '"evidence_ids": ["e1"]', '"evidence_ids": ["e1"], "evidence_ids": ["e1"]', 1,
    )
    samples = {
        nested: "duplicate_key",
        "说明：" + json.dumps(base): "json_invalid",
        json.dumps(base) + json.dumps(base): "json_invalid",
        json.dumps(base)[:-1]: "json_invalid",
        "x" * 8001: "too_long",
        "": "empty_body",
        "[1]": "root_not_object",
        '{"status":"derived","claims":[],}': "json_invalid",
        '{"status":"derived","claims":[NaN]}': "json_invalid",
        "```python\n{}\n```": "json_invalid",
        "```json\n{}\n```\n{}": "json_invalid",
    }
    for text, code in samples.items():
        report = inspect_lecture(text, ITEMS, "complex")
        assert report.reason_code == code and report.normalized is None
        assert SECRET not in str(report.diagnosis())


def test_insufficient_is_not_an_empty_or_extended_draft():
    assert report_for("insufficient").outcome == "insufficient"
    assert report_for("insufficient").reason_code == "model_insufficient"
    assert report_for("no_claims").reason_code == "claim_count_mismatch"
    extra = inspect_lecture('{"status":"insufficient","claims":[],"note":"x"}', ITEMS, "complex")
    assert extra.outcome == "rejected" and extra.reason_code == "schema_invalid"


def test_evidence_binding_is_a_bijection():
    assert report_for("reordered").outcome == "accepted"
    swapped = report_for("swapped")
    assert swapped.reason_code == "restatement_unverified" and swapped.claim_index == 0
    missing = report_for("missing")
    assert missing.reason_code == "missing_evidence"
    assert (missing.expected_count, missing.actual_count) == (2, 1)
    assert report_for("same_id").claim_index == 1
    assert report_for("unknown_id").claim_index == 1
    slides = [{**ITEMS[0], "role": "slides"}]
    role = inspect_lecture(report_for("normal").normalized and json.dumps({
        "status": "derived",
        "claims": [{
            "kind": "derived", "text": "栈采用后进先出。", "conditions": [], "evidence_ids": ["e1"],
        }],
    }), slides, "explain")
    assert role.reason_code == "invalid_role" and role.claim_index == 0


@pytest.mark.parametrize("text,code", [
    ("栈采用先进先出。", "restatement_unverified"),
    ("读取栈顶只返回栈顶元素，移除它。", "restatement_unverified"),
    ("测试状态指的是未开启。", "condition_mismatch"),
    ("当温度低于0℉时，测试状态指的是未开启。", "condition_mismatch"),
    ("当温度低于0℃时，测试状态指的是未开启。第 1 页", "unsafe_text"),
])
def test_semantic_changes_do_not_pass(text, code):
    quote = {
        "栈采用先进先出。": "栈遵循后进先出。",
        "读取栈顶只返回栈顶元素，移除它。": "读取栈顶只返回栈顶元素，不移除它。",
    }.get(text, "当温度低于0℃时，测试状态是指未开启。")
    report = inspect_lecture(json.dumps({
        "status": "derived",
        "claims": [{"kind": "derived", "text": text, "conditions": [], "evidence_ids": ["e1"]}],
    }), [{"id": "e1", "role": "textbook", "quote": quote}], "explain")
    assert report.reason_code == code and report.decision is None
    assert text not in str(report.diagnosis())


def test_prompts_state_the_contract_without_the_sample_answer():
    root = Path(__file__).resolve().parents[1] / "prompts"
    for name in ("explain.v1.txt", "complex.v1.txt"):
        text = (root / name).read_text("utf-8")
        assert "只输出一个JSON对象" in text and "不要Markdown" in text
        assert "每个输入ID正好一次" in text and "insufficient" in text
        assert "栈采用后进先出" not in text


def test_public_mode_hides_the_diagnosis():
    report = report_for("outside")
    assert visible_diagnosis("public", report) is None
    assert visible_diagnosis("test", report)["reason_code"] == "json_invalid"


def test_review_enabled_cache_without_review_is_not_accepted(settings):
    settings.review_enabled = True
    selected = plan("compare", ITEMS, settings, "比较栈与普通队列")
    raw = json.dumps({"rewrite": None, "draft": report_for("normal").normalized, "review": None})
    assert _cached_answer(raw, ITEMS, {}, selected, settings) is None
    settings.review_enabled = False
    answer = _cached_answer(raw, ITEMS, {}, selected, settings)
    assert answer is not None and answer.status == "derived"


def test_platform_preserves_one_json_fence_for_the_lecture_parser():
    fenced = "```json\n" + json.dumps(report_for("normal").normalized, ensure_ascii=False) + "\n```"
    task = ModelTask("local-only", "complex", "qwen3.7-plus", "complex.v1", {"question": "比较"}, 320, 45000)
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json={
            "id": "fixture-id", "model": task.model_id,
            "choices": [{"message": {"content": fenced}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 20,
                      "prompt_tokens_details": {"cached_tokens": 0}},
        })

    gateway = PlatformGateway("https://store.invalid/v1", "synthetic-fixture-value",
                              transport=httpx.MockTransport(handle))
    try:
        result = gateway.generate(task)
    finally:
        gateway.close()
    assert result.text == fenced and len(seen) == 1
    assert json.loads(seen[0].content)["model"] == "qwen3.7-plus"
    assert "response_format" not in json.loads(seen[0].content)
    report = inspect_lecture(result.text, ITEMS, "complex")
    assert report.outcome == "accepted" and report.parser_mode == "fenced"


def test_local_question_sends_nothing(client, course, app):
    response = ask(client, course, "比较栈与普通队列", remote=False)
    assert response.json()["usage"]["calls"] == 0 and app.state.gateway.tasks == []


def test_fenced_and_bom_answers_use_real_span_ids(client, course, app):
    fake = app.state.gateway

    def bom(task):
        return ModelResult("\ufeff" + derived(task).text, task.model_id,
                           input_total=11, cached_input=0, output_total=7)

    def fenced(task):
        return ModelResult("```json\n" + derived(task).text + "\n```", task.model_id,
                           input_total=11, cached_input=0, output_total=7)

    fake.responses.extend([bom, fenced])
    for question in ("比较栈与普通队列", "栈与普通队列的区别"):
        answer = ask(client, course, question).json()
        assert answer["status"] == "derived" and answer["diagnosis"] is None
        assert answer["cache"] == "miss"
        assert [claim["kind"] for claim in answer["claims"]] == ["derived", "derived"]
        assert {claim["evidence_ids"][0] for claim in answer["claims"]} == {row["id"] for row in answer["evidence"]}
    assert [task.stage for task in fake.tasks] == ["complex", "complex"]


def test_user_can_tell_format_evidence_and_refusal_apart(client, course, app):
    fake = app.state.gateway
    def bad(task, text):
        return ModelResult(text, task.model_id, input_total=4, cached_input=0, output_total=4)
    fake.responses.extend([
        lambda task: bad(task, f"说明：{SECRET}"),
        lambda task: derived(task, ids=[task.payload["evidence"][0]["id"], "e9"]),
        lambda task: body_of(task, {"status": "insufficient", "claims": []}),
    ])
    format_error = ask(client, course, "比较栈与普通队列").json()
    evidence_error = ask(client, course, "比较栈与普通队列").json()
    refusal = ask(client, course, "比较栈与普通队列").json()
    assert format_error["notice"] == "讲解格式无法核对，已显示教材原文。"
    assert format_error["diagnosis"]["reason_code"] == "json_invalid"
    assert evidence_error["notice"] == "第 2 条讲解的依据未能核实，已显示教材原文。"
    assert evidence_error["diagnosis"]["reason_code"] == "unknown_evidence"
    assert refusal["status"] == "insufficient" and refusal["route_reason"] == "model_insufficient"
    assert refusal["notice"] == "模型判断现有片段不足以回答，已显示教材原文。"
    assert refusal["evidence"] and "栈遵循后进先出。" in str(refusal["evidence"])
    for answer in (format_error, evidence_error, refusal):
        assert SECRET not in str(answer) and answer["usage"]["calls"] == 1
    assert [task.stage for task in fake.tasks] == ["complex", "complex", "complex"]


def test_rejected_draft_is_not_cached_or_retried(client, course, app, caplog):
    app.state.gateway.responses.append(lambda task: ModelResult(
        f"说明：{SECRET}", task.model_id, input_total=3, cached_input=0, output_total=3))
    with caplog.at_level(0):
        first = ask(client, course, "比较栈与普通队列")
    assert SECRET not in caplog.text and SECRET not in first.text
    app.state.gateway.responses.append(lambda task: derived(task))
    second = ask(client, course, "比较栈与普通队列").json()
    assert second["cache"] == "miss" and second["status"] == "derived"
    assert len(app.state.gateway.tasks) == 2


@pytest.mark.parametrize("question,intent,text", [
    ("栈的顺序", "explain", "栈采用先进先出。"),
    ("解释读取栈顶", "explain", "读取栈顶只返回栈顶元素，移除它。"),
    ("解释测试状态", "explain", "测试状态指的是未开启。"),
    ("解释测试状态", "explain", "当温度低于0℉时，测试状态指的是未开启。"),
])
def test_unsafe_paraphrase_does_not_leak(client, course, app, question, intent, text):
    app.state.gateway.responses.append(lambda task: derived(task, texts=[text]))
    response = ask(client, course, question, intent)
    answer = response.json()
    assert answer["status"] == "quoted" and answer["route_reason"] == "rejected"
    assert text not in response.text
    assert answer["claims"][0]["text"] != text
    assert answer["usage"]["calls"] == 1 and len(app.state.gateway.tasks) == 1


def test_verbatim_quote_does_not_call_review(client, course, settings, app):
    settings.review_enabled = True
    app.state.gateway.responses.append(
        lambda task: derived(task, texts=[row["text"] for row in task.payload["evidence"]]))
    answer = ask(client, course, "比较栈与普通队列").json()
    assert answer["status"] == "quoted" and answer["route_reason"] == "verified_extract"
    assert [task.stage for task in app.state.gateway.tasks] == ["complex"]


def test_reviewed_paraphrase_is_exactly_two_calls(client, course, settings, app):
    settings.review_enabled = True
    app.state.gateway.responses.extend([derived, review_ok])
    answer = ask(client, course, "比较栈与普通队列").json()
    assert answer["status"] == "derived" and answer["usage"]["calls"] == 2
    assert [(task.stage, task.model_id) for task in app.state.gateway.tasks] == [
        ("complex", "complex-test"), ("review", "review-test")]
    assert ask(client, course, "比较栈与普通队列").json()["cache"] == "hit"


def test_failed_or_fenced_review_discards_the_draft(client, course, settings, app):
    settings.review_enabled = True
    fenced = "```json\n" + json.dumps({"checks": [
        {"index": 0, "verdict": "supported", "reason_code": "ok"},
        {"index": 1, "verdict": "supported", "reason_code": "ok"},
    ]}) + "\n```"
    app.state.gateway.responses.extend([
        derived, lambda task: ModelResult(fenced, task.model_id, input_total=8, cached_input=0, output_total=8),
    ])
    answer = ask(client, course, "比较栈与普通队列").json()
    assert answer["status"] == "quoted" and "采用" not in str(answer["claims"])
    assert [task.stage for task in app.state.gateway.tasks] == ["complex", "review"]
    assert answer["usage"]["calls"] == 2


def test_review_budget_does_not_pass_the_draft(client, course, settings, app):
    from dataclasses import replace

    settings.review_enabled = True
    app.state.gateway.responses.append(lambda task: replace(derived(task), reported_total=2750))
    answer = ask(client, course, "比较栈与普通队列").json()
    assert answer["route_reason"] == "review_budget" and answer["status"] == "quoted"
    assert [task.stage for task in app.state.gateway.tasks] == ["complex"]


def test_meter_fixture_counts_one_failed_call_and_skips_review(client, course, settings, app):
    """274/0/1504 is a synthetic meter row, not this round's provider invoice."""
    settings.review_enabled = True
    app.state.gateway.responses.append(lambda task: ModelResult(
        '{"status":"derived","claims":[]}', task.model_id,
        input_total=274, cached_input=0, output_total=1504, latency_ms=25144))
    answer = ask(client, course, "比较栈与普通队列").json()
    usage = answer["usage"]
    assert usage == {
        "calls": 1, "input_total": 274, "cached_input": 0, "output_total": 1504, "usage_state": "known",
    }
    assert usage["input_total"] + usage["cached_input"] + usage["output_total"] == 1778
    assert [task.stage for task in app.state.gateway.tasks] == ["complex"]
    assert answer["route_reason"] == "rejected"
    assert answer["diagnosis"]["reason_code"] == "claim_count_mismatch"


def test_gateway_errors_are_not_relabeled_by_the_lecture_parser(client, course, app):
    app.state.gateway.responses.extend([
        GatewayError("empty_content"),
        lambda task: ModelResult("{}", task.model_id, input_total=1, cached_input=0, output_total=1,
                                 finish_reason="length"),
    ])
    empty = ask(client, course, "比较栈与普通队列").json()
    truncated = ask(client, course, "比较栈与普通队列").json()
    assert empty["route_reason"] == "empty_content" and empty["diagnosis"] is None
    assert truncated["route_reason"] == "truncated" and truncated["diagnosis"] is None
