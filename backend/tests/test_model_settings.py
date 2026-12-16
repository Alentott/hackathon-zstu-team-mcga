from contextlib import closing
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import create_app
from app.services.model_identity import ApprovedAlias, classify_model_match
from app.settings import Settings

ROOT = "/api/v1"
MODELS = ROOT + "/settings/models"
ORIGIN = "http://127.0.0.1:8000"


class Store:
    def __init__(self):
        self.entries = {}

    def get_password(self, service, account):
        return self.entries.get((service, account))

    def set_password(self, service, account, value):
        self.entries[service, account] = value

    def delete_password(self, service, account):
        self.entries.pop((service, account), None)


def browser(app, origin=ORIGIN, address="127.0.0.1"):
    client = TestClient(app, base_url=origin, headers={"Origin": origin}, client=(address, 40101))
    client.headers["X-CSRF-Token"] = client.post(ROOT + "/session").json()["csrf_token"]
    return client


@pytest.fixture
def local(tmp_path, monkeypatch):
    for name in ("MODEL_BASE_URL", "MODEL_API_KEY", "GENERATION_ENABLED", "SESSION_DAILY_LIMIT",
                 "GLOBAL_DAILY_LIMIT", "FAST_MODEL_ID", "REASONING_MODEL_ID", "REVIEW_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)
    return Settings(data_dir=tmp_path, app_mode="local", allowed_origins=(ORIGIN,))


def test_management_is_local_only(local, tmp_path):
    public = Settings(app_mode="public", data_dir=tmp_path, allowed_origins=("https://example.org",))
    assert MODELS not in create_app(public).openapi()["paths"]
    assert not public.generation_available
    app = create_app(local)
    assert browser(app, address="192.0.2.1").get(MODELS).status_code == 403
    client = browser(app)
    assert client.get(MODELS, headers={"Host": "example.org"}).status_code == 403
    assert client.get(MODELS, headers={"Origin": "https://example.org"}).status_code == 403
    assert client.put(MODELS, headers={"X-CSRF-Token": ""}, json={"enabled": True}).status_code == 403


def test_save_and_bind_secret_to_endpoint(local):
    store = Store()
    sample = uuid4().hex
    app = create_app(local, credential_store=store)
    client = browser(app)
    assert client.get(MODELS).json()["status"] == "unconfigured"
    response = client.put(MODELS, json={"api_key": sample, "enabled": True})
    assert response.status_code == 200 and response.json()["key_storage"] == "system"
    assert sample not in response.text
    assert client.post(ROOT + "/session").json()["generation_available"]
    assert not any(sample.encode() in path.read_bytes() for path in local.data_dir.iterdir() if path.is_file())
    changed = client.put(MODELS, json={"base_url": "https://replacement.example/v1"})
    assert changed.status_code in (400, 422)
    assert client.get(MODELS).json()["generation_available"]
    reloaded = browser(create_app(local, credential_store=store))
    assert reloaded.get(MODELS).json()["has_key"]
    assert reloaded.delete(MODELS + "/key").json()["has_key"] is False
    assert not store.entries
    assert not reloaded.post(ROOT + "/session").json()["generation_available"]


def test_env_precedence_memory_only_and_no_credential_persistence(local, monkeypatch):
    monkeypatch.setenv("FAST_MODEL_ID", "Readonly")
    configured = Settings(data_dir=local.data_dir)
    client = browser(create_app(configured, credential_store=None))
    assert "fast_model_id" in client.get(MODELS).json()["readonly_fields"]
    assert client.put(MODELS, json={"fast_model_id": "Other"}).status_code == 403
    response = client.put(MODELS, json={"api_key": uuid4().hex, "enabled": True})
    assert response.json()["key_storage"] == "memory"
    restarted = browser(create_app(configured, credential_store=None))
    assert not restarted.get(MODELS).json()["has_key"]


def test_probes_explicit_isolated_and_idempotent(local):
    requests = []

    def handle(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"code": 500, "data": None, "msg": "private"})
        return httpx.Response(200, json={"model": "Qwen3.8-flash",
            "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 2, "prompt_tokens_details": {"cached_tokens": 1}}})

    app = create_app(local, credential_store=None, model_transport=httpx.MockTransport(handle))
    client = browser(app)
    secret = uuid4().hex
    assert client.put(MODELS, json={"enabled": True, "api_key": secret}).is_success
    assert not requests
    headers = {"Idempotency-Key": str(uuid4())}
    assert client.post(MODELS + "/test", json={}, headers=headers).status_code == 400
    assert not requests
    failed = client.post(MODELS + "/discover", json={}, headers=headers)
    assert not failed.json()["ok"] and "private" not in failed.text
    for _ in range(2):
        result = client.post(MODELS + "/test", json={"confirmed": True}, headers=headers)
        body = result.json()
        assert body["ok"] is True and body["match_kind"] == "exact"
        assert body["requested_model"] == body["actual_model"] == "Qwen3.8-flash"
        assert body["finish_reason"] == "stop"
        assert body["settings"]["status"] == "verified"
        assert body["settings"]["usage"]["calls"] == 1
        assert secret not in result.text
    assert len(requests) == 2
    assert requests[1].url.path == "/v1/chat/completions"
    with closing(connect(local)) as db:
        assert secret not in "".join(db.iterdump())
        assert not db.execute("SELECT 1 FROM requests WHERE result_ref LIKE '%base_url%'").fetchone()


def test_replacing_stored_key_is_atomic_when_store_fails(local, monkeypatch):
    store = Store()
    client = browser(create_app(local, credential_store=store))
    assert client.put(MODELS, json={"api_key": uuid4().hex, "enabled": True}).is_success
    prior = store.entries.copy()

    def fail(*_args):
        raise OSError("store unavailable")

    monkeypatch.setattr(store, "set_password", fail)
    response = client.put(MODELS, json={"api_key": uuid4().hex, "enabled": False})
    assert response.status_code == 503
    assert store.entries == prior
    assert client.get(MODELS).json()["generation_available"]
    assert browser(create_app(local, credential_store=store)).get(MODELS).json()["has_key"]


def test_environment_address_does_not_rebind_or_erase_saved_key(local, monkeypatch):
    store = Store()
    client = browser(create_app(local, credential_store=store))
    assert client.put(MODELS, json={"api_key": uuid4().hex}).is_success
    with monkeypatch.context() as env:
        env.setenv("MODEL_BASE_URL", "https://other.invalid/v1")
        override = Settings(data_dir=local.data_dir, allowed_origins=(ORIGIN,))
        changed = browser(create_app(override, credential_store=store))
        assert not changed.put(MODELS, json={"enabled": True}).json()["has_key"]
        assert not browser(create_app(override, credential_store=store)).get(MODELS).json()["has_key"]
    restored = browser(create_app(local, credential_store=store))
    assert restored.get(MODELS).json()["has_key"]


SCOPE = "https://aistore.hztele.com.cn/v1"
FLASH = "Qwen3.8-flash"
ALIAS = ApprovedAlias(SCOPE, FLASH, "vendor/Qwen3.8-flash", "offline fixture", "2026-12-16T00:00:00Z")


def test_only_exact_or_directed_aliases_match():
    assert classify_model_match(SCOPE, FLASH, FLASH, ()) == "exact"
    assert classify_model_match(SCOPE, FLASH, "qwen3.8-flash", ()) == "mismatch"
    assert classify_model_match(SCOPE, FLASH, "Qwen3.8-flash-2026", ()) == "mismatch"
    assert classify_model_match(SCOPE, FLASH, "vendor/Qwen3.8-flash", (ALIAS,)) == "approved_alias"
    assert classify_model_match(SCOPE, "vendor/Qwen3.8-flash", FLASH, (ALIAS,)) == "mismatch"
    assert classify_model_match("https://other.invalid/v1", FLASH, "vendor/Qwen3.8-flash", (ALIAS,)) == "mismatch"
    assert classify_model_match(SCOPE, "review-test", "short-test", (ALIAS,)) == "mismatch"
    assert classify_model_match(SCOPE, FLASH, "bad\nname", ()) == "unknown"
    assert classify_model_match(SCOPE, FLASH, "sk-fixture", ()) == "unknown"
    assert classify_model_match("", FLASH, FLASH, ()) == "unknown"


def _ready(local, transport):
    app = create_app(local, credential_store=None, model_transport=transport)
    client = browser(app)
    assert client.put(MODELS, json={
        "enabled": True, "api_key": uuid4().hex, "fast_model_id": FLASH,
    }).is_success
    return app, client


def _reply(model, content="OK", reason="stop", usage=None):
    body = {
        "model": model,
        "choices": [{"message": {"content": content}, "finish_reason": reason}],
    }
    if usage is not False:
        body["usage"] = usage or {
            "prompt_tokens": 20, "completion_tokens": 2,
            "prompt_tokens_details": {"cached_tokens": 0},
        }
    return httpx.Response(200, json=body)


def _test(local, reply, aliases=()):
    requests = []

    def handle(request):
        requests.append(request)
        if isinstance(reply, Exception):
            raise reply
        return reply

    _app, client = _ready(local, httpx.MockTransport(handle))
    if aliases:
        from app.services import model_identity
        previous = model_identity.APPROVED_ALIASES
        model_identity.APPROVED_ALIASES = aliases
    try:
        result = client.post(MODELS + "/test", json={"confirmed": True},
                             headers={"Idempotency-Key": str(uuid4())})
    finally:
        if aliases:
            from app.services import model_identity
            model_identity.APPROVED_ALIASES = previous
    return result, requests


def test_aistore_confirmed_flash_mapping(local):
    from app.services.model_identity import approved_aliases

    actual = "qwen3.8-flash"
    result, requests = _test(local, _reply(actual))
    body = result.json()
    assert body["ok"] and body["match_kind"] == "approved_alias"
    assert (body["requested_model"], body["actual_model"]) == (FLASH, actual)
    assert len(requests) == 1
    assert classify_model_match(SCOPE, actual, FLASH, approved_aliases()) == "mismatch"
    assert classify_model_match("https://other.invalid/v1", FLASH, actual, approved_aliases()) == "mismatch"
    for reply, expected in [(_reply(actual, reason="length"), "truncated"), (_reply(actual, content="NO"), "rejected")]:
        result, requests = _test(local, reply)
        assert result.json()["code"] == expected and len(requests) == 1


@pytest.mark.parametrize(("reply", "hint"), [
    (httpx.Response(200, text="private-body"), "JSON"),
    (httpx.Response(200, json={"choices": []}), "choices[0]"),
    (httpx.Response(200, json={"choices": [{}]}), "message.content"),
    (_reply(None), "model"),
    (_reply(FLASH, reason=None), "finish_reason"),
    (_reply(FLASH, content=[]), "正文"),
])
def test_safe_protocol_hint(local, reply, hint):
    result, requests = _test(local, reply)
    assert result.json()["code"] == "protocol_error"
    assert hint in result.json()["message"]
    assert "private-body" not in result.text and len(requests) == 1


def test_unconfirmed_case_or_suffix_is_reported_not_accepted(local):
    for actual in ("QWEN3.8-flash", "Qwen3.8-flash-20261216"):
        result, requests = _test(local, _reply(actual, usage={
            "prompt_tokens": 70, "completion_tokens": 22,
            "prompt_tokens_details": {"cached_tokens": 0},
        }))
        body = result.json()
        usage = body["settings"]["usage"]
        assert result.status_code == 200 and body["ok"] is False
        assert body["code"] == "model_mismatch" and body["match_kind"] == "mismatch"
        assert (body["requested_model"], body["actual_model"], body["finish_reason"]) == (FLASH, actual, "stop")
        assert body["settings"]["status"] == "failed"
        assert (usage["calls"], usage["input_total"], usage["cached_input"], usage["output_total"]) == (1, 70, 0, 22)
        assert usage["input_total"] + usage["output_total"] == 92
        assert len(requests) == 1
        assert actual in result.text and "OK" not in result.text


def test_approved_alias_is_scoped_and_still_checks_the_answer(local, monkeypatch):
    from app.services import model_identity

    monkeypatch.setattr(model_identity, "APPROVED_ALIASES", (ALIAS,))
    passed, calls = _test(local, _reply("vendor/Qwen3.8-flash"), (ALIAS,))
    body = passed.json()
    assert body["ok"] is True and body["match_kind"] == "approved_alias"
    assert body["message"].startswith("已核准别名")
    assert (body["requested_model"], body["actual_model"]) == (FLASH, "vendor/Qwen3.8-flash")
    assert body["settings"]["status"] == "verified" and len(calls) == 1

    monkeypatch.setattr(model_identity, "APPROVED_ALIASES", (ALIAS,))
    client = browser(create_app(local, credential_store=None, model_transport=httpx.MockTransport(
        lambda request: _reply(FLASH))))
    assert client.put(MODELS, json={
        "enabled": True, "api_key": uuid4().hex, "fast_model_id": "vendor/Qwen3.8-flash",
    }).is_success
    denied = client.post(MODELS + "/test", json={"confirmed": True},
                         headers={"Idempotency-Key": str(uuid4())}).json()
    assert denied["code"] == "model_mismatch" and denied["actual_model"] == FLASH

    other = ApprovedAlias("https://other.invalid/v1", FLASH, "vendor/Qwen3.8-flash", "offline", "2026-12-16T00:00:00Z")
    monkeypatch.setattr(model_identity, "APPROVED_ALIASES", (other,))
    foreign, _ = _test(local, _reply("vendor/Qwen3.8-flash"), (other,))
    assert foreign.json()["match_kind"] == "mismatch"
    monkeypatch.setattr(model_identity, "APPROVED_ALIASES", (ALIAS,))
    clipped, _ = _test(local, _reply("vendor/Qwen3.8-flash", reason="length"), (ALIAS,))
    wrong, _ = _test(local, _reply("vendor/Qwen3.8-flash", content="NO"), (ALIAS,))
    assert clipped.json()["code"] == "truncated" and clipped.json()["match_kind"] == "approved_alias"
    assert clipped.json()["settings"]["status"] != "verified"
    assert wrong.json()["code"] == "rejected" and wrong.json()["ok"] is False


@pytest.mark.parametrize(("reply", "code"), [
    (_reply("bad\nname"), "protocol_error"),
    (_reply("sk-fixture"), "protocol_error"),
    (httpx.Response(200, json={"code": 500, "data": None, "msg": "系统异常"}), "business_error"),
    (httpx.Response(401, text="hidden"), "auth_error"),
    (httpx.Response(429), "rate_limited"),
    (httpx.ReadTimeout("hidden"), "timeout"),
])
def test_transport_failures_keep_their_codes(local, reply, code):
    result, requests = _test(local, reply)
    body = result.json()
    assert body["ok"] is False and body["code"] == code and body["code"] != "model_mismatch"
    assert body["match_kind"] == "unknown" and body["actual_model"] is None
    assert "hidden" not in result.text and "系统异常" not in result.text and "sk-fixture" not in result.text
    assert len(requests) == 1


def test_missing_usage_stays_unknown_and_discovery_has_no_diagnosis(local):
    result, _ = _test(local, _reply(FLASH, usage=False))
    usage = result.json()["settings"]["usage"]
    assert result.json()["ok"] is True and usage["unknown_calls"] == 1 and usage["input_total"] is None
    _app, client = _ready(local, httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": [{"id": FLASH}]})))
    found = client.post(MODELS + "/discover", json={}, headers={"Idempotency-Key": str(uuid4())}).json()
    assert found["ok"] is True
    assert found["requested_model"] is found["actual_model"] is found["match_kind"] is found["finish_reason"] is None


def test_a_late_response_cannot_verify_a_replaced_configuration(local):
    holder = {}

    def late(_request):
        holder["app"].state.models.update({"reasoning_model_id": "qwen3.7-plus-b"})
        return _reply(FLASH)

    app = create_app(local, credential_store=None, model_transport=httpx.MockTransport(late))
    holder["app"] = app
    client = browser(app)
    assert client.put(MODELS, json={"enabled": True, "api_key": uuid4().hex}).is_success
    body = client.post(MODELS + "/test", json={"confirmed": True},
                       headers={"Idempotency-Key": str(uuid4())}).json()
    assert body["ok"] is False and body["code"] == "configuration_changed"
    assert body["match_kind"] == "unknown" and body["actual_model"] is None
    assert body["settings"]["status"] != "verified"
    assert body["settings"]["reasoning_model_id"] == "qwen3.7-plus-b"
    assert body["settings"]["usage"]["calls"] == 0
