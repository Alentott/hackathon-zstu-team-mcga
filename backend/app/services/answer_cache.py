import hashlib
import json
from datetime import timedelta
from uuid import uuid4

from app.services.session import utc_text
from app.services.retrieval import types as retrieval


def cache_key(session_id, cid, body, evidence, plan, templates, settings, alternatives):
    from app.services.model_identity import approved_aliases, policy_digest, provider_scope

    # Never serialize the settings object or credentials, even into a digest.
    scope = provider_scope(settings.model_base_url)
    parts = [
        "grounded-v3", session_id, cid, body.revision, body.question, body.intent, body.concept_id,
        [(e["id"], e["source_id"], e["version"], e["role"], e["quote"]) for e in evidence],
        alternatives, plan.stage, plan.model, plan.caps, templates,
        settings.app_mode, settings.model_base_url, settings.model_id, settings.fast_model_id,
        settings.reasoning_model_id, settings.review_enabled, settings.review_model_id,
        settings.review_output_tokens, settings.disable_review_thinking,
        settings.retrieval_engine, retrieval.INDEX_VERSION, retrieval.POLICY_VERSION,
        settings.max_tokens_per_request, settings.session_daily_limit, settings.global_daily_limit,
        policy_digest(scope, approved_aliases()),
    ]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def read(db, cid, revision, key, now):
    row = db.execute(
        """SELECT result_json FROM answer_cache
           WHERE course_id=? AND revision=? AND key_hash=? AND expires_at>?""",
        (cid, revision, key, utc_text(now)),
    ).fetchone()
    return row["result_json"] if row else None


def write(db, cid, revision, key, result, now):
    db.execute(
        """INSERT INTO answer_cache(id,course_id,revision,key_hash,result_json,expires_at)
           VALUES (?,?,?,?,?,?) ON CONFLICT(course_id,key_hash) DO UPDATE SET
           result_json=excluded.result_json, expires_at=excluded.expires_at""",
        (uuid4().hex, cid, revision, key, result, utc_text(now + timedelta(hours=1))),
    )
