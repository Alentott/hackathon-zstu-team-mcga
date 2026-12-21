"""G0/G2/G3 contract tests for AI mind maps. Isolated data, fake gateway only."""
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import ModelResult, ModelTask
from app.providers.fake import FakeGateway
from app.settings import Settings


TEXT = "📐 位移表示位置的变化。\n平均速度等于位移除以所用时间。"


class MapGateway(FakeGateway):
    """Scripted adapter that answers map stages from the outbound payload."""

    def __init__(self):
        super().__init__([])
        self.tasks: list[ModelTask] = []

    def generate(self, task: ModelTask) -> ModelResult:
        self.tasks.append(task)
        payload = task.payload
        if task.stage == "map_read":
            facts = []
            for span in payload.get("spans", []):
                quote = span["text"].strip()
                if not quote:
                    continue
                facts.append({
                    "id": span["sid"],
                    "title": quote[:12],
                    "summary": quote[:80],
                    "kind": "concept",
                    "refs": [{"sid": span["sid"], "quote": quote}],
                    "conditions": [],
                    "uncertain": False,
                })
            body = {"facts": facts}
        elif task.stage == "map_merge":
            facts = payload.get("facts", [])
            children = [{"id": fact["id"], "title": fact["title"]} for fact in facts]
            body = {
                "root": {"id": "root", "title": payload.get("title") or "导图"},
                "groups": [{"id": "g1", "title": "要点", "children": children}],
            }
        elif task.stage == "map_check":
            body = {"items": [
                {"id": item["id"], "verdict": "supported", "reason": "原文可定位", "evidence_ids": item.get("span_ids", [])}
                for item in payload.get("facts", [])
            ]}
        elif task.stage == "map_fix":
            body = {"facts": payload.get("facts", [])}
        elif task.stage == "map_outline":
            body = {"branches": [{"title": "要点", "covers": []}]}
        else:
            body = {"ok": True}
        return ModelResult(json.dumps(body, ensure_ascii=False), task.model_id, input_total=20,
                           cached_input=0, output_total=20)


def _client(tmp_path, gateway=None):
    settings = Settings(app_mode="test", data_dir=tmp_path)
    app = create_app(settings=settings, gateway=gateway)
    client = TestClient(app, headers={"Origin": "http://testserver"})
    session = client.post("/api/v1/session")
    assert session.status_code in (200, 201), session.text
    client.headers["X-CSRF-Token"] = session.json()["csrf_token"]
    return client, app


def _course_with_text(client, text=TEXT, role="exercise"):
    course = client.post("/api/v1/courses", json={"title": "运动学", "mode": "custom"},
                         headers={"Idempotency-Key": str(uuid4())}).json()
    path = f"/api/v1/courses/{course['id']}"
    uploaded = client.post(path + "/sources", data={"role": role, "text": text},
                           headers={"Idempotency-Key": str(uuid4())})
    assert uploaded.status_code in (200, 201), uploaded.text
    source = uploaded.json()["source"]
    return course, path, source, uploaded.json()["revision"]


def test_sample_is_available_without_credentials(tmp_path):
    client, _ = _client(tmp_path)
    sample = client.get("/api/v1/mindmaps/sample")
    assert sample.status_code == 200, sample.text
    body = sample.json()
    assert body["origin"] == "synthetic_fixture"
    assert body["label"] == "自编示例"
    nodes = {node["id"]: node for node in body["snapshot"]["nodes"]}
    assert body["snapshot"]["root_id"] in nodes
    verified = [node for node in nodes.values() if node["status"] == "verified"]
    assert verified and all(node["refs"] for node in verified)
    quote = verified[0]["refs"][0]["quote"]
    page = next(page for page in body["pages"] if page["ordinal"] == verified[0]["refs"][0]["ordinal"])
    ref = verified[0]["refs"][0]
    assert page["text"][ref["start"]:ref["end"]] == quote
    client.close()


def test_create_job_rejects_empty_scope_and_does_not_call_model(tmp_path):
    gateway = MapGateway()
    client, _ = _client(tmp_path, gateway)
    course, path, source, revision = _course_with_text(client)
    empty = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "standard", "sources": [],
    }, headers={"Idempotency-Key": str(uuid4())})
    assert empty.status_code == 400
    created = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "standard",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}],
    }, headers={"Idempotency-Key": str(uuid4())})
    assert created.status_code == 200, created.text
    job = created.json()
    assert job["state"] in {"awaiting_preview", "awaiting_consent"}
    assert job["usage"]["calls"] == 0
    assert gateway.tasks == []
    client.close()


def test_preview_does_not_call_model_and_execute_requires_consent(tmp_path):
    gateway = MapGateway()
    client, _ = _client(tmp_path, gateway)
    _, path, source, revision = _course_with_text(client)
    job = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "standard",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}],
    }, headers={"Idempotency-Key": str(uuid4())}).json()
    preview = client.post(path + f"/mindmaps/jobs/{job['job_id']}/preview", json={
        "revision": revision, "step_id": job["next_action"]["step_id"],
    }, headers={"Idempotency-Key": str(uuid4())})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["consent_token"] and body["snippets"]
    assert "位移" in "".join(body["snippets"])
    assert gateway.tasks == []
    denied = client.post(path + f"/mindmaps/jobs/{job['job_id']}/execute", json={
        "revision": revision, "step_id": body["step_id"], "consent_token": "0" * 64,
    }, headers={"Idempotency-Key": body["idempotency_key"]})
    assert denied.status_code == 403
    assert gateway.tasks == []
    client.close()


def _drain(client, path, job_id, revision, gateway):
    for _ in range(16):
        state = client.get(path + f"/mindmaps/jobs/{job_id}").json()
        if state["state"] in {"completed", "partial", "failed", "cancelled", "interrupted"}:
            return state
        action = state.get("next_action") or {}
        if state["state"] in {"awaiting_preview", "awaiting_consent"} and action.get("step_id"):
            preview = client.post(path + f"/mindmaps/jobs/{job_id}/preview", json={
                "revision": revision, "step_id": action["step_id"],
            }, headers={"Idempotency-Key": str(uuid4())}).json()
            executed = client.post(path + f"/mindmaps/jobs/{job_id}/execute", json={
                "revision": revision, "step_id": preview["step_id"],
                "consent_token": preview["consent_token"],
            }, headers={"Idempotency-Key": preview["idempotency_key"]})
            assert executed.status_code in (200, 202), executed.text
        else:
            import time
            time.sleep(0.05)
    raise AssertionError(client.get(path + f"/mindmaps/jobs/{job_id}").json())


def test_pipeline_saves_snapshot_with_locatable_quotes(tmp_path):
    gateway = MapGateway()
    client, _ = _client(tmp_path, gateway)
    _, path, source, revision = _course_with_text(client)
    job = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "standard",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}],
    }, headers={"Idempotency-Key": str(uuid4())}).json()
    done = _drain(client, path, job["job_id"], revision, gateway)
    assert done["state"] == "completed", done
    assert done["snapshot_id"]
    assert gateway.tasks
    snap = client.get(path + f"/mindmaps/snapshots/{done['snapshot_id']}").json()
    facts = [node for node in snap["nodes"] if node["kind"] != "group"]
    assert facts
    for node in facts:
        assert node["status"] in {"verified", "pending", "conflict"}
        for ref in node["refs"]:
            evidence = client.get(path + f"/evidence/{ref['span_id']}").json()
            assert ref["quote"] in evidence["quote"] or evidence["quote"] == ref["quote"]
    exported = client.get(path + f"/mindmaps/snapshots/{done['snapshot_id']}/export", params={"format": "markdown"})
    assert exported.status_code == 200
    assert "位移" in exported.text
    assert "sk-" not in exported.text
    client.close()


def test_schema_rejects_cycle_and_forged_verified(tmp_path):
    from app.services.mindmaps.schema import validate_snapshot
    from app.errors import ApiError

    good = {
        "schema_version": 1, "mode": "strict", "revision": 1, "root_id": "root",
        "nodes": [
            {"id": "root", "parent_id": None, "kind": "group", "title": "根", "summary": "",
             "status": "structural", "refs": []},
            {"id": "a", "parent_id": "root", "kind": "concept", "title": "位移", "summary": "位移",
             "status": "pending", "refs": [{
                 "source_id": "s", "version": 1, "ordinal": 1, "span_id": "sp",
                 "start": 0, "end": 2, "quote": "位移",
             }]},
        ],
        "links": [],
        "coverage": {"selected": 1, "processed": 1, "filtered": 0, "pending": 0},
    }
    validate_snapshot(good)
    cyclic = json.loads(json.dumps(good))
    cyclic["nodes"][0]["parent_id"] = "a"
    with pytest.raises((ApiError, ValueError)):
        validate_snapshot(cyclic)
    forged = json.loads(json.dumps(good))
    forged["nodes"][1]["status"] = "verified"
    forged["nodes"][1]["refs"] = []
    with pytest.raises((ApiError, ValueError)):
        validate_snapshot(forged)


def test_duplicate_execute_is_idempotent(tmp_path):
    gateway = MapGateway()
    client, _ = _client(tmp_path, gateway)
    _, path, source, revision = _course_with_text(client)
    job = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "brief",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}],
    }, headers={"Idempotency-Key": str(uuid4())}).json()
    preview = client.post(path + f"/mindmaps/jobs/{job['job_id']}/preview", json={
        "revision": revision, "step_id": job["next_action"]["step_id"],
    }, headers={"Idempotency-Key": str(uuid4())}).json()
    first = client.post(path + f"/mindmaps/jobs/{job['job_id']}/execute", json={
        "revision": revision, "step_id": preview["step_id"], "consent_token": preview["consent_token"],
    }, headers={"Idempotency-Key": preview["idempotency_key"]})
    second = client.post(path + f"/mindmaps/jobs/{job['job_id']}/execute", json={
        "revision": revision, "step_id": preview["step_id"], "consent_token": preview["consent_token"],
    }, headers={"Idempotency-Key": preview["idempotency_key"]})
    assert first.status_code in (200, 202)
    assert second.status_code in (200, 202)
    assert first.json()["job_id"] == second.json()["job_id"]
    client.close()


def test_cancel_and_cross_course_isolation(tmp_path):
    gateway = MapGateway()
    client, _ = _client(tmp_path, gateway)
    _, path, source, revision = _course_with_text(client)
    job = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "standard",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}],
    }, headers={"Idempotency-Key": str(uuid4())}).json()
    cancelled = client.post(path + f"/mindmaps/jobs/{job['job_id']}/cancel", json={"revision": revision},
                            headers={"Idempotency-Key": str(uuid4())})
    assert cancelled.status_code == 200
    assert cancelled.json()["state"] in {"cancelled", "cancelling"}
    other = client.post("/api/v1/courses", json={"title": "另一门", "mode": "custom"},
                        headers={"Idempotency-Key": str(uuid4())}).json()
    hidden = client.get(f"/api/v1/courses/{other['id']}/mindmaps/jobs/{job['job_id']}")
    assert hidden.status_code == 404
    client.close()


def test_branch_regen_requires_existing_branch(tmp_path):
    gateway = MapGateway()
    client, _ = _client(tmp_path, gateway)
    _, path, source, revision = _course_with_text(client)
    job = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "brief",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}],
    }, headers={"Idempotency-Key": str(uuid4())}).json()
    done = _drain(client, path, job["job_id"], revision, gateway)
    missing = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "brief",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}],
        "base_snapshot_id": done["snapshot_id"], "branch_id": "no-such-branch",
    }, headers={"Idempotency-Key": str(uuid4())})
    assert missing.status_code == 404
    snap = client.get(path + f"/mindmaps/snapshots/{done['snapshot_id']}").json()
    branch = next(node["id"] for node in snap["nodes"] if node["parent_id"] == snap["root_id"])
    regen = client.post(path + "/mindmaps/jobs", json={
        "revision": revision, "mode": "strict", "detail": "brief",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}],
        "base_snapshot_id": done["snapshot_id"], "branch_id": branch,
    }, headers={"Idempotency-Key": str(uuid4())})
    assert regen.status_code == 200, regen.text
    finished = _drain(client, path, regen.json()["job_id"], revision, gateway)
    assert finished["state"] == "completed", finished
    merged = client.get(path + f"/mindmaps/snapshots/{finished['snapshot_id']}").json()
    assert any(node["id"] == branch for node in merged["nodes"])
    old = client.get(path + f"/mindmaps/snapshots/{done['snapshot_id']}")
    assert old.status_code == 200
    client.close()


def test_splice_branch_keeps_locked_parent():
    from app.services.mindmaps.pipeline import splice_branch

    base = {
        "schema_version": 1, "mode": "strict", "revision": 1, "root_id": "root", "links": [],
        "coverage": {"selected": 1, "processed": 1, "filtered": 0, "pending": 0},
        "nodes": [
            {"id": "root", "parent_id": None, "kind": "group", "title": "根", "summary": "", "status": "structural", "refs": []},
            {"id": "g1", "parent_id": "root", "kind": "group", "title": "旧支", "summary": "", "status": "structural", "refs": []},
            {"id": "old", "parent_id": "g1", "kind": "concept", "title": "旧点", "summary": "旧点", "status": "pending",
             "refs": [{"source_id": "s", "version": 1, "ordinal": 1, "span_id": "sp", "start": 0, "end": 2, "quote": "位移"}]},
            {"id": "g2", "parent_id": "root", "kind": "group", "title": "保留", "summary": "", "status": "structural", "refs": []},
        ],
    }
    generated = {
        "schema_version": 1, "mode": "strict", "revision": 1, "root_id": "root", "links": [],
        "coverage": {"selected": 1, "processed": 1, "filtered": 0, "pending": 0},
        "nodes": [
            {"id": "root", "parent_id": None, "kind": "group", "title": "新根", "summary": "", "status": "structural", "refs": []},
            {"id": "n1", "parent_id": "root", "kind": "concept", "title": "新点", "summary": "新点", "status": "verified",
             "refs": [{"source_id": "s", "version": 1, "ordinal": 1, "span_id": "sp", "start": 0, "end": 2, "quote": "位移"}]},
        ],
    }
    merged = splice_branch(base, generated, "g1")
    ids = {node["id"] for node in merged["nodes"]}
    assert "g1" in ids and "g2" in ids and "old" not in ids
    assert any(node["title"] == "新点" and node["parent_id"] == "g1" for node in merged["nodes"])


@pytest.mark.parametrize("summary,quote,valid", [
    ("速度为 2 m/s", "速度为 12 m/s", False),
    ("位移为 5 米", "位移为 -5 米", False),
    ("位移为 − 5 米", "位移为 -5米", True),
    ("用时 5 秒", "用时 5 毫秒", False),
    ("长度 5 m", "长度 5 ms", False),
    ("速度 5 m/s", "加速度 5 m/s²", False),
    ("长度 5 米", "长度 3 米，时间 5 秒", False),
    ("质量 2 kg", "质量 2.5 kg", False),
    ("距离 1,000 米", "距离 1000 米", True),
    ("比例为 5%", "比例为 15%", False),
    ("允许插入", "不允许插入", False),
    ("禁止入队", "允许入队", False),
    ("入队", "禁止入队。允许出队。", False),
    ("栈非空", "栈为空", False),
    ("不能弹出", "不能弹出", True),
    ("时间 5 ms", "时间 5 ms", True),
])
def test_review_guard(summary, quote, valid):
    from app.services.mindmaps.verify import apply_review
    fact = dict(id="f", summary=summary, located=True, refs=[dict(quote=quote)])
    review = {"items": [{"id": "f", "verdict": "supported"}]}
    assert (apply_review([fact], review)[0]["status"] == "verified") == valid


@pytest.mark.parametrize("change", ["nonce", "expired", "payload", "revision", "none"])
def test_dispatch_rechecks_consent(tmp_path, monkeypatch, change):
    from datetime import timedelta
    from app.db import connect
    from app.services.mindmaps import jobs, worker
    from app.providers.platform import serialized_messages
    monkeypatch.setattr(worker.MapWorker, "start", lambda self: None)
    gateway = MapGateway()
    client, app = _client(tmp_path, gateway)
    _, path, source, revision = _course_with_text(client)
    def send(suffix, data, key=None):
        return client.post(path + "/mindmaps/jobs" + suffix, json={"revision": revision, **data},
                           headers={"Idempotency-Key": key or str(uuid4())})
    job = send("", {"mode":"strict", "detail":"brief", "sources":[
        {"source_id":source["id"], "version":source["version"], "from_ordinal":1, "to_ordinal":1}
    ]}).json()
    jid = "/" + job["job_id"]
    step = {"step_id":job["next_action"]["step_id"]}
    preview = send(jid + "/preview", step).json()
    assert send(jid + "/execute", {**step, "consent_token":preview["consent_token"]},
                preview["idempotency_key"]).status_code == 202
    if change == "nonce":
        app.state.models.nonce = b"x"*32
    elif change == "expired":
        later = app.state.clock() + timedelta(minutes=6)
        app.state.clock = lambda: later
    elif change == "payload":
        original = jobs.outbound_payload
        monkeypatch.setattr(jobs, "outbound_payload", lambda *args: {**original(*args), "extra":"changed"})
    elif change == "revision":
        with connect(app.state.settings) as db:
            db.execute("UPDATE courses SET revision=revision+1")
    assert jobs.process_queued(app)
    if change == "none":
        assert len(gateway.tasks) == 1
        assert serialized_messages(gateway.tasks[0]) == preview["outbound_preview"]
    else:
        assert not gateway.tasks
    client.close()


@pytest.mark.parametrize("text,fragment", [
    ("不允许插入", "允许插入"), ("时间 15 ms", "5 ms"),
    ("位移 − 5 米", "5 米"), ("速度为 5 m/s", "5 m"),
])
def test_cropped_evidence_cannot_hide_context(text, fragment):
    from app.services.mindmaps.verify import locate_quote
    span = dict(text=text, sid="s", source_id="a", start=0, version=1, ordinal=1)
    assert locate_quote(span, fragment) is None
    assert locate_quote(span, text)["quote"] == text


def test_map_gateway_only_sends_approved_messages():
    import httpx
    from dataclasses import replace
    from app.providers.base import GatewayError
    from app.providers.platform import PlatformGateway, serialized_messages
    from app.services.mindmaps.consent import digest_text
    calls = []
    def capture(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"model":"test-model","choices":[
            {"message":{"content":"ok"},"finish_reason":"stop"}]})
    gateway = PlatformGateway("https://example.invalid/v1", uuid4().hex, transport=httpx.MockTransport(capture))
    try:
        task = ModelTask("job", "map_check", "test-model", "map_check.v1",
                         {"facts":[{"title":"速度","summary":"位移"*1200+"末尾","quotes":["原文"]}]}, 1000, 30000)
        raw = serialized_messages(task)
        assert len(raw) > 2000
        approved = replace(task, approved_messages_digest=digest_text(raw))
        with pytest.raises(GatewayError):
            gateway.generate(replace(approved, payload={"extra":"other"}))
        assert not calls
        gateway.generate(approved)
        assert calls[0]["messages"] == json.loads(raw)
    finally:
        gateway.close()


def test_long_preview_rotation_and_dispatch(tmp_path, monkeypatch):
    from app.services.mindmaps import jobs, worker
    from app.providers.platform import serialized_messages
    monkeypatch.setenv("MAP_EXTENDED_BUDGET", "1")
    monkeypatch.setattr(worker.MapWorker, "start", lambda self: None)
    gateway = MapGateway()
    client, app = _client(tmp_path, gateway)
    _, path, source, revision = _course_with_text(client, "位移" * 1050 + "核对末尾。")
    path += "/mindmaps/jobs"
    job = client.post(path, json={
        "revision": revision, "mode": "strict", "detail": "brief",
        "sources": [{"source_id": source["id"], "version": source["version"],
                     "from_ordinal": 1, "to_ordinal": 1}]
    }, headers={"Idempotency-Key": str(uuid4())}).json()
    path += "/" + job["job_id"]
    step = {"revision": revision, "step_id": job["next_action"]["step_id"]}

    def preview():
        response = client.post(path + "/preview", json=step, headers={"Idempotency-Key":str(uuid4())})
        assert response.status_code == 200, response.text
        return response.json()

    def execute(body):
        return client.post(path + "/execute", json={**step, "consent_token":body["consent_token"]},
                           headers={"Idempotency-Key":body["idempotency_key"]})

    old, current = preview(), preview()
    assert execute(old).status_code in (403, 409)
    assert not gateway.tasks
    assert "核对末尾" in current["outbound_preview"][2000:]
    assert execute(current).status_code == 202
    assert jobs.process_queued(app)
    assert len(gateway.tasks) == 1
    assert serialized_messages(gateway.tasks[0]) == current["outbound_preview"]
    assert gateway.tasks[0].max_output_tokens == current["budget"]["output_cap"]
    client.close()
