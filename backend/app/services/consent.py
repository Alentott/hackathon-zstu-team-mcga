"""Bind an opt-in to one request key, course snapshot, provider and exact outbound text."""
import hmac
import json
from uuid import uuid4

from pydantic import BaseModel

from app.errors import ApiError
from app.services.model_config import provider_label
from app.services.retrieval import types as retrieval


class RemotePreview(BaseModel):
    provider: str
    token: str
    idempotency_key: str
    snippets: list[str]
    max_calls: int
    terms: list[str] | None = None


def consent(request, cid, settings, nonce, body, items, calls=1, terms=None):
    if settings.app_mode == "test":
        return None  # Only the scripted adapter is accepted in this mode.
    key = request.headers.get("Idempotency-Key") if body.allow_remote else str(uuid4())
    fields = body.model_dump(exclude={"allow_remote", "consent_token"})
    snippets = [item["quote"] for item in items]
    payload = [request.state.session_id, cid, request.scope["path"], key, fields,
               [(item["id"], item["quote"]) for item in items], calls, terms,
               settings.retrieval_engine, retrieval.INDEX_VERSION, retrieval.POLICY_VERSION]
    token = hmac.digest(nonce, json.dumps(payload, sort_keys=True).encode(), "sha256").hex()
    if body.allow_remote:
        if not hmac.compare_digest(token, body.consent_token or ""):
            raise ApiError(403, "CONSENT_REQUIRED", "请先核对本次资料、服务商并重新授权")
        return None
    return RemotePreview(provider=provider_label(settings), token=token, idempotency_key=key,
                         snippets=snippets, max_calls=calls, terms=terms)
