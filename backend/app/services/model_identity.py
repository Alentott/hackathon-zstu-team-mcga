"""Directed model-identity checks scoped to an individual provider."""
import hashlib
import json
import re
from dataclasses import dataclass

_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_FINISH = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")


@dataclass(frozen=True)
class ApprovedAlias:
    provider_scope: str
    requested: str
    actual: str
    source: str
    confirmed_at: str


APPROVED_ALIASES: tuple[ApprovedAlias, ...] = (
    ApprovedAlias(
        provider_scope="https://aistore.hztele.com.cn/v1",
        requested="Qwen3.8-flash",
        actual="qwen3.8-flash",
        source="用户核准的 AI Store 连接测试响应",
        confirmed_at="2026-12-16",
    ),
)


def approved_aliases() -> tuple[ApprovedAlias, ...]:
    return APPROVED_ALIASES


def provider_scope(base_url: str) -> str:
    return base_url.rstrip("/")


def safe_model_id(value: object) -> str | None:
    if not isinstance(value, str) or not _MODEL.fullmatch(value):
        return None
    if value.lower().startswith("sk-") or ".." in value or "//" in value or "://" in value:
        return None
    return value


def safe_finish(value: object) -> str | None:
    if isinstance(value, str) and _FINISH.fullmatch(value):
        return value
    return None


def classify_model_match(provider_scope: str, requested: str, actual: str, approved_aliases) -> str:
    """Return exact, approved_alias, mismatch, or unknown. Never fuzzy-matches names."""
    if (not isinstance(provider_scope, str) or not provider_scope
            or safe_model_id(requested) != requested or safe_model_id(actual) != actual):
        return "unknown"
    if requested == actual:
        return "exact"
    allowed = {
        item.actual for item in approved_aliases
        if item.provider_scope == provider_scope and item.requested == requested
        and safe_model_id(item.requested) == item.requested and safe_model_id(item.actual) == item.actual
    }
    if actual in allowed:
        return "approved_alias"
    return "mismatch"


def policy_digest(scope: str, aliases) -> str:
    rows = sorted(
        (item.requested, item.actual, item.confirmed_at)
        for item in aliases if item.provider_scope == scope
    )
    blob = json.dumps([scope, rows], separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()
