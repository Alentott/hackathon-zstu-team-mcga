"""Bind one map step to session, course, execute path and exact outbound text."""
import hashlib
import hmac
import json
from datetime import timedelta

from app.errors import ApiError
from app.services.model_config import provider_label
from app.services.session import utc_text

PREVIEW_TTL = timedelta(minutes=5)


def digest_text(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def sign_preview(nonce, fields: dict) -> str:
    packed = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hmac.digest(nonce, packed.encode(), "sha256").hex()


def preview_fields(session_id, cid, job_id, step_id, revision, mode, versions, outbound,
                   derived, provider, model, template, budget, expires_at, idempotency_key, nonce_id):
    return {
        "session_id": session_id, "cid": cid, "job_id": job_id, "step_id": step_id,
        "path": f"/api/v1/courses/{cid}/mindmaps/jobs/{job_id}/execute",
        "revision": revision, "mode": mode, "versions": versions,
        "outbound": digest_text(outbound), "derived": digest_text(derived),
        "provider": provider, "model": model, "template": template, "budget": budget,
        "expires_at": expires_at, "idempotency_key": idempotency_key, "nonce": nonce_id,
    }


def require_token(nonce, fields: dict, token: str) -> None:
    expected = sign_preview(nonce, fields)
    if not token or not hmac.compare_digest(expected, token):
        raise ApiError(403, "CONSENT_REQUIRED", "请先核对本次资料、服务商并重新授权")


def provider_name(settings) -> str:
    return provider_label(settings)


def expiry_text(now) -> str:
    return utc_text(now + PREVIEW_TTL)
