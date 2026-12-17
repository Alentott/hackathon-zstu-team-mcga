"""Bound the cost of a single authorized task, including unsuccessful attempts."""
from collections.abc import Callable
from dataclasses import replace
from typing import NamedTuple

from app.errors import ApiError
from app.providers.base import GatewayError, ModelResult, RateLimited, Unavailable
from app.providers.fake import FakeGateway
from app.services import meter
from app.services.budget import Budget, reserve_daily
from app.services.ingest import revision as check_revision
from app.services.claims import LectureRefusal
from app.services.model_identity import classify_model_match, safe_finish, safe_model_id


class Attempt(NamedTuple):
    value: object
    status: str
    usage: dict
    latency_ms: int
    actual_model: str | None
    provider_request_id: str | None
    match_kind: str
    finish_reason: str | None
    requested_model: str | None
    protocol_stage: str | None = None
    reported_total: int | None = None


def available(settings, gateway) -> bool:
    if settings.app_mode == "test":
        return isinstance(gateway, FakeGateway)
    from app.providers.platform import PlatformGateway

    return (settings.generation_available and isinstance(gateway, PlatformGateway)
            and not getattr(gateway, "revoked", False))


def combine_usage(usages: list[dict]) -> dict:
    calls = sum(row["calls"] for row in usages)
    if any(row["usage_state"] != "known" for row in usages):
        return {"calls": calls, **meter.normalize(None, None, None)}
    return {"calls": calls, **meter.normalize(*(sum(row[k] for row in usages)
                                               for k in meter.TOKEN_FIELDS))}


def attempt(gateway, task, validate: Callable, *, provider_scope="", approved_aliases=()):
    unknown = meter.normalize(None, None, None)
    requested = safe_model_id(task.model_id)

    def failed(status, usage=unknown, latency=0):
        return Attempt(None, status, usage, latency, None, None, "unknown", None, requested)

    try:
        result = gateway.generate(task)
    except GatewayError as exc:
        return failed(exc.code, exc.usage or unknown, exc.latency_ms)._replace(protocol_stage=exc.stage)
    except (TimeoutError, RateLimited, Unavailable) as exc:
        status = ("timeout" if isinstance(exc, TimeoutError) else
                  "rate_limited" if isinstance(exc, RateLimited) else "unavailable")
        return failed(status)
    if not isinstance(result, ModelResult):
        return failed("protocol_error")
    usage = meter.normalize(result.input_total, result.cached_input, result.output_total)
    if result.usage_state != "known":
        usage = unknown
    latency = result.latency_ms if type(result.latency_ms) is int and 0 <= result.latency_ms < 2**63 else None
    actual = safe_model_id(result.model_id)
    finish = safe_finish(result.finish_reason)
    if latency is None or requested is None or actual is None or finish is None:
        return failed("protocol_error", usage, 0 if latency is None else latency)
    kind = classify_model_match(provider_scope, requested, actual, approved_aliases)
    value = None
    if kind == "unknown":
        return failed("protocol_error", usage, latency)
    if kind == "mismatch":
        status = "model_mismatch"
    elif finish != "stop":
        status = "truncated" if finish == "length" else "incomplete"
    elif result.reasoning_only:
        status = "reasoning_only"
    else:
        try:
            value = validate(result.text)
        except LectureRefusal as refusal:
            value = None
            status = "model_insufficient" if refusal.code == "model_insufficient" else "rejected"
        except (ValueError, TypeError, RecursionError):
            value = None
            status = "rejected"
        else:
            status = "ok" if value is not None else "rejected"
    provider_id = result.provider_request_id if status != "protocol_error" else None
    return Attempt(value, status, usage, latency, actual, provider_id, kind, finish, requested,
                   reported_total=result.reported_total)


def invoke(db, cid, session_id, revision, settings, now, gateway, budget: Budget,
           task, reason: str, input_cap: int, validate: Callable):
    from app.providers.platform import serialized_messages
    from app.services.model_identity import approved_aliases, provider_scope as scope_for

    zero = combine_usage([])
    if not available(settings, gateway):
        return None, "unavailable", zero
    check_revision(db, cid, revision)
    previous = budget.reserved
    try:
        messages = serialized_messages(task)
    except GatewayError as exc:
        return None, exc.code, zero
    if task.stage == "review":
        cap = budget.review_cap(messages, task.max_output_tokens)
        if not cap:
            return None, "review_budget", zero
        task = replace(task, max_output_tokens=cap)
    if (not budget.reserve(messages, input_cap, task.max_output_tokens)
            or not reserve_daily(db, session_id, now, settings.session_daily_limit, settings.global_daily_limit)):
        return None, "budget_exhausted", zero

    # In-flight attempts count toward the two-batch alignment limit. Reserve
    # the same row we'll finalize, in the same transaction as both daily caps.
    attempt_id = meter.record(db, cid, task, reason, "pending",
                              meter.normalize(None, None, None), 0, now)
    db.commit()
    try:
        outcome = attempt(gateway, task, validate, provider_scope=scope_for(settings.model_base_url),
                          approved_aliases=approved_aliases())
    finally:
        db.execute("BEGIN IMMEDIATE")
    budget.settle(previous, outcome.usage, outcome.reported_total)
    row = db.execute("SELECT revision FROM courses WHERE id=? AND session_id=? AND status='active'",
                     (cid, session_id)).fetchone()
    if not row:
        raise ApiError(404, "COURSE_NOT_FOUND", "课程不存在")
    stale = row["revision"] != revision
    status = outcome.status
    result = outcome.value
    if getattr(gateway, "revoked", False):
        result, status = None, "configuration_changed"
    meter.record(db, cid, task, reason, "stale_revision" if stale else status,
                 outcome.usage, outcome.latency_ms, now, actual_model=outcome.actual_model,
                 provider_request_id=outcome.provider_request_id, attempt_id=attempt_id)
    if stale:
        db.commit()
        raise ApiError(409, "STALE_REVISION", "资料已更新，已丢弃过期回答")
    return result, status, {"calls": 1, **outcome.usage}
