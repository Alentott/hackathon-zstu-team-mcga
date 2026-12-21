"""Synchronous OpenAI-compatible AI Store adapter. No automatic retries."""

import hashlib
import json
import re
from pathlib import Path
from time import monotonic_ns

import httpx

from app.providers.base import GatewayError, ModelResult, ModelTask
from app.services.meter import normalize


_PROMPTS = Path(__file__).resolve().parents[2] / "prompts"
_TEMPLATES = {"chat.tutor.v1", "chat.v1", "explain.v1", "complex.v1", "align.v1", "rewrite.v1", "review.v1", "test.v1",
              "map_outline.v1", "map_read.v1", "map_merge.v1", "map_check.v1", "map_fix.v1"}
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_FINISH = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_HTTP_ERRORS = {
    401: "auth_error", 402: "quota", 403: "forbidden", 404: "model_unavailable",
    408: "timeout", 429: "rate_limited", 504: "timeout",
}
_PROVIDER_ERRORS = {
    "invalid_api_key": "auth_error", "authentication_error": "auth_error",
    "permission_denied": "forbidden", "model_not_found": "model_unavailable",
    "model_unavailable": "model_unavailable", "insufficient_quota": "quota",
    "quota_exceeded": "quota", "rate_limit_exceeded": "rate_limited",
}


def _compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _messages(task: ModelTask) -> list[dict[str, str]]:
    version = task.system_template_version
    if version not in _TEMPLATES or (version != f"{task.stage}.v1" and not (task.stage == "chat" and version == "chat.tutor.v1")):
        raise GatewayError("protocol_error")
    try:
        prompt = (_PROMPTS / f"{version}.txt").read_text("utf-8")
    except FileNotFoundError:
        if version != "test.v1":
            raise GatewayError("unavailable") from None
        prompt = "只回答 OK"
    except (OSError, UnicodeError):
        raise GatewayError("unavailable") from None
    if not prompt.strip():
        raise GatewayError("unavailable")
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": _compact(task.payload)},
    ]


def serialized_messages(task: ModelTask) -> str:
    """Match the compact UTF-8 messages array sent by httpx's JSON encoder."""
    return _compact(_messages(task))


def _error_code(status: int, body: object) -> str | None:
    if 300 <= status < 400:
        return "protocol_error"
    if status in (401, 403):
        return _HTTP_ERRORS[status]
    data = body if isinstance(body, dict) else {}
    error = data.get("error")
    detail = error if isinstance(error, dict) else {}
    code = data.get("code")
    for value in (detail.get("code"), detail.get("type"), code):
        if isinstance(value, str) and value.lower() in _PROVIDER_ERRORS:
            return _PROVIDER_ERRORS[value.lower()]
    if status in _HTTP_ERRORS:
        return _HTTP_ERRORS[status]
    if status >= 500:
        return "unavailable"
    if not 200 <= status < 300 or not isinstance(body, dict):
        return "protocol_error"
    if error is not None or data.get("success") is False or code not in (None, 0, "0", 200, "200"):
        return "business_error"
    return None


def _usage(data: object) -> dict:
    usage = data if isinstance(data, dict) else {}
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    hits = usage.get("prompt_cache_hit_tokens")
    if cached is None:
        cached = hits
    elif hits is not None and (type(hits) is not int or hits != cached):
        cached = None
    # prompt_tokens already includes cached tokens.
    return normalize(usage.get("prompt_tokens"), cached, usage.get("completion_tokens"))


def _reported_total(usage):
    counts = [usage.get("total_tokens")]
    inputs, outputs = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if all(type(n) is int and n >= 0 for n in (inputs, outputs)):
        counts.append(inputs + outputs)
    return max((n for n in counts if type(n) is int and n >= 0), default=None)


def _final_text(content, latency, usage):
    if isinstance(content, list):
        if not content or not all(isinstance(part, dict) and part.get("type") == "text"
                                  and isinstance(part.get("text"), str) for part in content):
            raise GatewayError("protocol_error", latency, stage="content", usage=usage)
        return "".join(part["text"] for part in content)
    if content is None:
        return ""
    if not isinstance(content, str):
        raise GatewayError("protocol_error", latency, stage="content", usage=usage)
    return content


class PlatformGateway:
    available = True

    def __init__(self, base_url: str, api_key: str, *, transport=None):
        if not api_key or not api_key.isascii() or not api_key.isprintable() or api_key.isspace():
            raise GatewayError("auth_error")
        self._api_key = api_key
        self._client = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=5.0, trust_env=False, follow_redirects=False,
            transport=transport if transport is not None else httpx.HTTPTransport(retries=0, trust_env=False),
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs) -> tuple[dict, str | None, int]:
        start = monotonic_ns()
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.TimeoutException:
            raise GatewayError("timeout", (monotonic_ns() - start) // 1_000_000) from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise GatewayError("unavailable", (monotonic_ns() - start) // 1_000_000) from None
        latency = (monotonic_ns() - start) // 1_000_000
        stage = "response"
        try:
            body = response.json()
        except (ValueError, RecursionError):
            body = None
            stage = "json"
        if code := _error_code(response.status_code, body):
            if 300 <= response.status_code < 400:
                stage = "redirect"
            raise GatewayError(code, latency, stage=stage)
        raw_id = response.headers.get("x-request-id") or body.get("id")
        request_id = None
        if isinstance(raw_id, str) and raw_id and raw_id.isascii() and self._api_key not in raw_id:
            request_id = hashlib.sha256(raw_id.encode()).hexdigest()[:24]
        return body, request_id, latency

    def _identifier(self, value: object, latency: int, pattern=_MODEL, *, stage="model") -> str:
        if (not isinstance(value, str) or not pattern.fullmatch(value)
                or self._api_key in value or value.lower().startswith("sk-")
                or ".." in value or "//" in value):
            raise GatewayError("protocol_error", latency, stage=stage)
        return value

    def discover(self) -> list[str]:
        body, _, latency = self._request("GET", "models")
        entries = body.get("data")
        if not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries):
            raise GatewayError("protocol_error", latency)
        return [self._identifier(item.get("id"), latency) for item in entries]

    def generate(self, task: ModelTask) -> ModelResult:
        payload = {
            "model": self._identifier(task.model_id, 0, stage="request_model"),
            "messages": _messages(task),
            "stream": False,
            "max_tokens": task.max_output_tokens,
        }
        if task.stage.startswith("map_"):
            digest = hashlib.sha256(_compact(payload["messages"]).encode()).hexdigest()
            if digest != task.approved_messages_digest or getattr(self, "revoked", False):
                raise GatewayError("protocol_error")
        if task.stage in {"review", "map_check"} and task.disable_thinking and task.model_id.lower() in {
            "deepseek-v4.1-flash", "deepseek-v4.1-flash-1017"
        }:
            payload["thinking"] = {"type": "disabled"}
        body, request_id, latency = self._request(
            "POST", "chat/completions", json=payload, timeout=task.timeout_ms / 1000,
        )
        raw_usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        usage = _usage(raw_usage)
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise GatewayError("protocol_error", latency, stage="choices", usage=usage)
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, dict):
            raise GatewayError("protocol_error", latency, stage="message", usage=usage)
        details = raw_usage.get("completion_tokens_details")
        reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
        has_reasoning = bool(message.get("reasoning_content")) or (type(reasoning) is int and reasoning > 0)
        if "content" not in message and not has_reasoning:
            raise GatewayError("protocol_error", latency, stage="message", usage=usage)
        text = _final_text(message.get("content"), latency, usage)
        if not text.strip() and not has_reasoning and choice.get("finish_reason") == "stop":
            raise GatewayError("empty_content", latency, usage=usage)
        if self._api_key in text:
            raise GatewayError("protocol_error", latency, stage="content", usage=usage)
        # The caller meters actual usage before rejecting aliases or incomplete results.
        return ModelResult(
            text=text, model_id=self._identifier(body.get("model"), latency),
            finish_reason=self._identifier(choice.get("finish_reason"), latency, _FINISH, stage="finish"),
            provider_request_id=request_id, latency_ms=latency, **usage,
            reasoning_only=has_reasoning and not text.strip(), reported_total=_reported_total(raw_usage),
        )
