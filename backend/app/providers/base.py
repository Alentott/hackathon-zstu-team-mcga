from dataclasses import dataclass
from typing import Literal


class Unavailable(Exception):
    pass


class GatewayError(Unavailable):
    """Only expose stable, local error codes to callers and metering."""

    _CODES = frozenset({
        "auth_error", "forbidden", "model_unavailable", "quota", "rate_limited",
        "timeout", "protocol_error", "business_error", "empty_content", "unavailable",
    })

    def __init__(self, code: str, latency_ms: int = 0, *, stage: str | None = None, usage=None):
        self.usage = usage
        self.stage = stage
        self.code = code if isinstance(code, str) and code in self._CODES else "unavailable"
        self.latency_ms = latency_ms if type(latency_ms) is int and latency_ms >= 0 else 0
        super().__init__(self.code)


class RateLimited(Exception):
    pass


@dataclass(frozen=True)
class ModelTask:
    request_id: str
    stage: Literal["align", "rewrite", "explain", "complex", "review", "test"]
    model_id: str
    system_template_version: str
    payload: dict
    max_output_tokens: int
    timeout_ms: int
    disable_thinking: bool = False


@dataclass(frozen=True)
class ModelResult:
    text: str
    model_id: str
    provider_request_id: str | None = None
    input_total: int | None = None
    cached_input: int | None = None
    output_total: int | None = None
    latency_ms: int = 0
    finish_reason: str = "stop"
    usage_state: Literal["known", "unknown"] = "known"
    reasoning_only: bool = False
    reported_total: int | None = None
