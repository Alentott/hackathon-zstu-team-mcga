"""Loopback-only controls. Global middleware verifies session, CSRF and POST replay."""
import sqlite3
from ipaddress import ip_address
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.db import get_db
from app.errors import ApiError
from app.providers.base import GatewayError, ModelTask
from app.providers.platform import serialized_messages
from app.services.budget import Budget, reserve_daily
from app.services.model_execution import attempt, available
from app.services.model_identity import approved_aliases, provider_scope, safe_model_id


def can_manage(request: Request) -> bool:
    settings = request.app.state.settings
    if settings.app_mode not in ("local", "desktop") or not request.client:
        return False
    try:
        if not ip_address(request.client.host).is_loopback:
            return False
        if request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
            return False
    except ValueError:
        return False
    site = f"{request.url.scheme}://{request.headers.get('host', '')}"
    origin = request.headers.get("origin")
    # Browsers omit Origin on same-origin GET. Require Fetch Metadata in its place.
    return site in settings.allowed_origins and (
        origin == site or (origin is None and request.method == "GET"
                           and request.headers.get("sec-fetch-site") == "same-origin"))


def require_manager(request: Request):
    if not can_manage(request):
        raise ApiError(403, "LOCAL_ONLY", "请从本机同源页面管理模型服务")


router = APIRouter(prefix="/settings/models", dependencies=[Depends(require_manager)])


class ProbeUsage(BaseModel):
    calls: int
    unknown_calls: int
    input_total: int | None
    cached_input: int | None
    output_total: int | None


class ModelSettings(BaseModel):
    enabled: bool
    configured: bool
    generation_available: bool
    has_key: bool
    key_storage: Literal["none", "memory", "environment", "system"]
    status: Literal["unconfigured", "saved", "listed", "verified", "failed"]
    base_url: str
    fast_model_id: str
    reasoning_model_id: str
    review_model_id: str
    review_enabled: bool
    session_daily_limit: int
    global_daily_limit: int
    max_tokens_per_request: int
    readonly_fields: list[str]
    usage: ProbeUsage


class ModelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    enabled: bool | None = None
    base_url: str | None = None
    api_key: SecretStr | None = None
    fast_model_id: str | None = None
    reasoning_model_id: str | None = None
    review_model_id: str | None = None
    review_enabled: bool | None = None
    session_daily_limit: int | None = None
    global_daily_limit: int | None = None
    max_tokens_per_request: int | None = None


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmed: bool = Field(strict=True)


class ProbeResult(BaseModel):
    ok: bool
    code: str
    message: str
    models: list[str]
    settings: ModelSettings
    requested_model: str | None = None
    actual_model: str | None = None
    match_kind: Literal["exact", "approved_alias", "mismatch", "unknown"] | None = None
    finish_reason: str | None = None


@router.get("")
def describe(request: Request) -> ModelSettings:
    return ModelSettings(**request.app.state.models.describe())


@router.put("")
def update(request: Request, body: ModelUpdate) -> ModelSettings:
    changes = body.model_dump(exclude_unset=True)
    if "api_key" in changes:
        if not body.api_key:
            raise ApiError(422, "INVALID_KEY", "删除密钥请使用专用按钮")
        changes["api_key"] = body.api_key.get_secret_value()
    return ModelSettings(**request.app.state.models.update(changes))


@router.delete("/key")
def delete_key(request: Request) -> ModelSettings:
    return ModelSettings(**request.app.state.models.update({}, delete=True))


PROTOCOL_MESSAGES = {
    "request_model": "请求的模型 ID 格式无效，请检查快速模型设置。",
    "redirect": "接口返回重定向，未跟随。请核对 Base URL。",
    "json": "接口未返回有效 JSON，请核对 Base URL 和接口协议。",
    "response": "响应顶层不是预期的 JSON 对象，或 HTTP 状态异常。",
    "choices": "响应缺少有效的 choices[0]，请确认接口支持非流式对话。",
    "message": "响应缺少 choices[0].message.content。",
    "content": "返回正文不是可安全读取的文本。",
    "model": "响应中的 model 字段缺失或格式无效。",
    "finish": "响应中的 finish_reason 字段缺失或格式无效。",
}


MESSAGES = {
    "auth_error": "认证失败，请在本机核对密钥。",
    "forbidden": "没有使用此模型的权限。",
    "quota": "供应商额度不足。",
    "model_unavailable": "模型或接口不可用，请核对模型 ID。",
    "rate_limited": "请求过于频繁，请稍后手动重试。",
    "timeout": "请求超时，未自动重试。",
    "business_error": "平台返回业务错误，不能据此判定密钥无效。",
    "empty_content": "平台没有返回可用正文。",
    "reasoning_only": "平台仅返回推理信息，没有最终正文。",
    "protocol_error": "返回格式不符合预期。",
    "truncated": "生成结果被截断。",
    "model_mismatch": "服务已响应，但返回模型未获确认。请核对服务商模型 ID。未启用此映射。",
    "rejected": "未收到预期的测试答案。",
    "configuration_changed": "配置已变化，请重新验证。",
}


def _probe(request, db, *, generate):
    state = request.app.state
    config = state.models
    with config.lease() as (settings, gateway, nonce):
        if gateway is None or (generate and not available(settings, gateway)):
            raise ApiError(422, "MODEL_DISABLED", "请先保存密钥，生成测试还需要启用服务与额度")
        if generate:
            task = ModelTask(request.state.request_id, "test", settings.fast_model_id, "test.v1",
                             {"question": "Reply OK"}, 16, 8000)
            if not Budget(settings.max_tokens_per_request).reserve(serialized_messages(task), 300, 16):
                raise ApiError(422, "TOKEN_LIMIT", "单次预算不足")
            if not reserve_daily(db, request.state.session_id, state.clock(),
                                 settings.session_daily_limit, settings.global_daily_limit):
                raise ApiError(429, "DAILY_LIMIT", "已达到每日调用上限")
        db.commit()
        models, usage, code = [], None, "ok"
        requested = actual = finish = match_kind = None
        protocol_stage = None
        try:
            if generate:
                outcome = attempt(
                    gateway, task, lambda text: True if text.strip().upper() == "OK" else None,
                    provider_scope=provider_scope(settings.model_base_url),
                    approved_aliases=approved_aliases(),
                )
                code, usage = outcome.status, outcome.usage
                protocol_stage = outcome.protocol_stage
                requested, actual = outcome.requested_model, outcome.actual_model
                finish, match_kind = outcome.finish_reason, outcome.match_kind
            else:
                models = gateway.discover()
        except GatewayError as exc:
            code = exc.code
            protocol_stage = exc.stage
            if generate:
                match_kind = "unknown"
                requested = safe_model_id(settings.fast_model_id)
        finally:
            db.execute("BEGIN IMMEDIATE")
        with config.lock:
            if nonce != config.nonce:
                code, models = "configuration_changed", []
                requested = actual = finish = None
                match_kind = "unknown"
            else:
                if usage is not None:
                    config.probes.append(usage)
                if code != "ok":
                    config.status = "failed"
                elif generate:
                    config.status = "verified"
                elif config.status != "verified":
                    config.status = "listed"
            if code == "ok" and match_kind == "approved_alias":
                message = "已核准别名，生成已验证。"
            elif code == "ok":
                message = "生成已验证" if generate else "模型列表可用"
            else:
                message = MESSAGES.get(code, "服务暂不可用，请稍后手动重试。")
                if code == "protocol_error":
                    message = PROTOCOL_MESSAGES.get(protocol_stage, message)
                if not generate and code != "configuration_changed":
                    message += " 仍可手填模型并单独测试生成。"
            if not generate and code != "configuration_changed":
                requested = actual = finish = match_kind = None
            return ProbeResult(
                ok=code == "ok", code=code, message=message, models=models, settings=describe(request),
                requested_model=requested, actual_model=actual, match_kind=match_kind, finish_reason=finish,
            )


@router.post("/discover")
def discover(request: Request, db: sqlite3.Connection = Depends(get_db)) -> ProbeResult:
    return _probe(request, db, generate=False)


@router.post("/test")
def test_generation(body: Confirmation, request: Request,
                    db: sqlite3.Connection = Depends(get_db)) -> ProbeResult:
    if not body.confirmed:
        raise ApiError(400, "CONFIRM_REQUIRED", "生成测试可能计费，请先明确同意")
    return _probe(request, db, generate=True)
