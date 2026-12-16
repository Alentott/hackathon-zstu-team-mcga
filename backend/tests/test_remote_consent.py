import json
from uuid import uuid4

import httpx

from app.main import create_app
from app.settings import Settings
from test_model_settings import MODELS, ORIGIN, ROOT, browser


def test_preview_is_scoped_and_one_shot_for_ask_and_alignment(tmp_path, monkeypatch):
    for name in ("MODEL_BASE_URL", "MODEL_API_KEY", "GENERATION_ENABLED", "FAST_MODEL_ID",
                 "REVIEW_ENABLED", "SESSION_DAILY_LIMIT", "GLOBAL_DAILY_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    sent = []

    def handle(request):
        wire = json.loads(request.content)
        sent.append(wire)
        data = json.loads(wire["messages"][1]["content"])
        if "section" in data:
            output = {"pairs": [{"concept_id": data["concepts"][0]["id"],
                                 "span_id": data["spans"][0]["id"], "kind": "definition"}]}
        else:
            item = data["evidence"][0]
            output = {"status": "derived", "claims": [{"text": item["text"], "conditions": [],
                      "kind": "derived", "evidence_ids": [item["id"]]}]}
        return httpx.Response(200, json={"model": wire["model"], "id": uuid4().hex,
            "choices": [{"message": {"content": json.dumps(output)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 33, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 5}}})

    settings = Settings(app_mode="local", data_dir=tmp_path, allowed_origins=(ORIGIN,))
    app = create_app(settings, credential_store=None, model_transport=httpx.MockTransport(handle))
    client = browser(app)
    assert client.put(MODELS, json={"enabled": True, "api_key": uuid4().hex}).is_success

    def post(path, data, key=None):
        return client.post(path, json=data, headers={"Idempotency-Key": key or str(uuid4())})

    courses = ROOT + "/courses"
    cid = post(courses, {"mode": "demo", "title": "不外发的课程名"}).json()["id"]
    course = f"{courses}/{cid}"
    for action, data in (("/ask", {"question": "栈的顺序", "intent": "explain"}),
                         ("/align", {"section": "读取栈顶"})):
        path = course + action
        body = dict(data, revision=1, allow_remote=False)
        count = len(sent)
        preview = post(path, body).json()["remote_preview"]
        assert preview and preview["snippets"] and len(sent) == count
        key = preview["idempotency_key"]
        approved = dict(body, allow_remote=True, consent_token=preview["token"])
        assert post(path, approved).status_code == 403
        changed = dict(approved, **{next(iter(data)): "队列"})
        assert post(path, changed, key).status_code == 403
        assert len(sent) == count
        result = post(path, approved, key)
        assert result.status_code == 200
        assert post(path, approved, key).json() == result.json()
        assert len(sent) == count + 1
        if action == "/align":
            assert result.json()["candidates"][0]["origin"] == "model"
        else:
            assert result.json()["usage"]["calls"] == 1
            assert result.json()["route_reason"] not in {"rejected", "unavailable"}
        assert "不外发的课程名" not in str(sent) and ".pdf" not in str(sent)
    assert client.get(course + "/usage").json()["totals"]["calls"] == 2
    assert len(client.get(course + "/map").json()["nodes"]) == 10
