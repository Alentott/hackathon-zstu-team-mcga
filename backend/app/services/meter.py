import re
from collections import defaultdict
from uuid import uuid4

from app.services.pricing import TARIFF
from app.services.session import utc_text


TOKEN_FIELDS = ("input_total", "cached_input", "output_total")
_MODEL_ID = re.compile(r"(?!sk-)[a-z0-9][a-z0-9._:/-]{0,127}", re.IGNORECASE | re.ASCII)
_PROVIDER_DIGEST = re.compile(r"[0-9a-f]{16,64}")


def normalize(inputs, hits, outputs):
    valid = all(type(n) is int and 0 <= n <= 2**63 - 1 for n in (inputs, hits, outputs))
    if not valid or hits > inputs:
        return dict.fromkeys(TOKEN_FIELDS) | {"usage_state": "unknown"}
    return dict(zip(TOKEN_FIELDS, (inputs, hits, outputs))) | {"usage_state": "known"}


def aggregate(rows):
    known = [row for row in rows if row["usage_state"] == "known"
             and normalize(*(row[k] for k in TOKEN_FIELDS))["usage_state"] == "known"]
    totals = {k: sum(r[k] for r in known) if known or not rows else None for k in TOKEN_FIELDS}
    return totals | {
        "calls": len(rows), "unknown_calls": len(rows) - len(known),
        "estimated_cost": None, "unit": None,
    }


def record(db, cid, task, reason, status, usage, latency_ms, now, *,
           actual_model=None, provider_request_id=None, attempt_id=None):
    """Record an external attempt. The gateway supplies a digest, never a raw request ID."""
    if not isinstance(actual_model, str) or not _MODEL_ID.fullmatch(actual_model) or "://" in actual_model:
        actual_model = None
    if not isinstance(provider_request_id, str) or not _PROVIDER_DIGEST.fullmatch(provider_request_id):
        provider_request_id = None
    usage = (normalize(*(usage.get(field) for field in TOKEN_FIELDS))
             if usage.get("usage_state") == "known" else normalize(None, None, None))
    attempt_id = attempt_id or uuid4().hex
    db.execute(
        """INSERT INTO model_calls
           (id,course_id,request_id,stage,model,actual_model,provider_request_id,route_reason,
            input_total,cached_input,output_total,
            latency_ms,status,tariff_version,usage_state,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET actual_model=excluded.actual_model,
           provider_request_id=excluded.provider_request_id, input_total=excluded.input_total,
           cached_input=excluded.cached_input, output_total=excluded.output_total,
           latency_ms=excluded.latency_ms, status=excluded.status, usage_state=excluded.usage_state""",
        (attempt_id, cid, task.request_id, task.stage, task.model_id, actual_model, provider_request_id, reason,
         *(usage[field] for field in TOKEN_FIELDS), latency_ms, status,
         TARIFF["version"], usage["usage_state"], utc_text(now)),
    )
    return attempt_id


def usage_for_course(db, cid):
    rows = db.execute(
        """SELECT stage,COALESCE(actual_model,model) AS model,latency_ms,route_reason,status,
                  usage_state,input_total,cached_input,output_total,provider_request_id
           FROM model_calls WHERE course_id=? ORDER BY created_at DESC, rowid DESC""", (cid,)
    ).fetchall()
    stages = defaultdict(list)
    for row in rows:
        stages[row["stage"]].append(row)
    return {
        "totals": aggregate(rows),
        "by_stage": [{"stage": stage, **aggregate(group)} for stage, group in sorted(stages.items())],
        "recent": [dict(row) for row in rows[:20]],
    }
