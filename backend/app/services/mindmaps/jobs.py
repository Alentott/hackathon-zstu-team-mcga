"""Job state machine, preview consent and queued execution."""
from dataclasses import replace
import hmac
import json
from uuid import uuid4

from app.errors import ApiError
from app.providers.base import ModelTask
from app.providers.platform import serialized_messages
from app.services.budget import reserve_daily
from app.services.mindmaps.budget import JOB_CALL_CAP, MapBudget
from app.services.mindmaps.consent import (
    digest_text, expiry_text, preview_fields, provider_name, require_token, sign_preview,
)
from app.services.mindmaps.pipeline import apply_result, needs_fix, outbound_payload, plan_steps, splice_branch
from app.services.mindmaps.scope import load_scope, scope_hash, source_versions_match
from app.services.mindmaps.store import get_snapshot, save_snapshot
from app.services.model_execution import attempt, available
from app.services.model_identity import approved_aliases, provider_scope
from app.services.session import utc_text
from app.services import meter

ACTIVE = {"awaiting_preview", "awaiting_consent", "queued", "running", "cancelling"}
TEMPLATES = {
    "map_outline": "map_outline.v1", "map_read": "map_read.v1", "map_merge": "map_merge.v1",
    "map_check": "map_check.v1", "map_fix": "map_fix.v1",
}


def _job(db, cid, session_id, job_id):
    row = db.execute(
        "SELECT * FROM mindmap_jobs WHERE id=? AND course_id=? AND session_id=?",
        (job_id, cid, session_id),
    ).fetchone()
    if not row:
        raise ApiError(404, "JOB_NOT_FOUND", "导图任务不存在")
    return row


def _plan(row):
    return json.loads(row["plan_json"])


def _next_action(row):
    plan = _plan(row)
    cursor = row["step_cursor"]
    if cursor >= len(plan) or row["state"] not in {"awaiting_preview", "awaiting_consent"}:
        return None
    step = plan[cursor]
    return {"step_id": step["step_id"], "stage": step["stage"]}


def job_view(row) -> dict:
    usage = json.loads(row["usage_json"])
    plan = _plan(row)
    return {
        "job_id": row["id"], "state": row["state"], "revision": row["revision"],
        "mode": row["mode"], "detail": row["detail"],
        "progress": {"done": row["step_cursor"], "total": len(plan)},
        "usage": usage, "snapshot_id": row["snapshot_id"],
        "next_action": _next_action(row), "error_code": row["error_code"],
        "plan": [{"step_id": step["step_id"], "stage": step["stage"]} for step in plan],
    }


def create_job(db, cid, session_id, body) -> dict:
    sources = [item if isinstance(item, dict) else item.model_dump() for item in body.sources]
    bundle = load_scope(db, cid, body.revision, sources)
    if body.branch_id:
        if not body.base_snapshot_id:
            raise ApiError(400, "INVALID_INPUT", "重生成分支需要上一份导图")
        base = get_snapshot(db, cid, session_id, body.base_snapshot_id)
        if body.branch_id not in {node["id"] for node in base["nodes"]}:
            raise ApiError(404, "BRANCH_NOT_FOUND", "要重生成的分支不存在")
    scope = {
        "revision": body.revision, "mode": body.mode, "detail": body.detail,
        "sources": sources, "base_snapshot_id": body.base_snapshot_id, "branch_id": body.branch_id,
    }
    digest = scope_hash(scope)
    active = db.execute(
        """SELECT id FROM mindmap_jobs WHERE course_id=? AND scope_hash=? AND state IN
           ('awaiting_preview','awaiting_consent','queued','running','cancelling')""",
        (cid, digest),
    ).fetchone()
    if active:
        return job_view(_job(db, cid, session_id, active["id"]))
    plan = plan_steps(bundle, body.detail)
    job_id = uuid4().hex
    now = utc_text_now()
    db.execute(
        """INSERT INTO mindmap_jobs(id,course_id,session_id,revision,mode,detail,scope_json,scope_hash,
           source_versions_json,state,step_cursor,plan_json,cap_json,usage_json,draft_json,
           base_snapshot_id,branch_id,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,'awaiting_preview',0,?,?,?,?,?,?,?,?)""",
        (job_id, cid, session_id, body.revision, body.mode, body.detail,
         json.dumps({"scope": scope, "bundle": _public_bundle(bundle)}, ensure_ascii=False),
         digest, json.dumps(bundle["versions"], ensure_ascii=False),
         json.dumps(plan, ensure_ascii=False),
         json.dumps({"calls": 12}, ensure_ascii=False),
         json.dumps({"calls": 0, "usage_state": "known", "input_total": 0, "cached_input": 0, "output_total": 0}),
         json.dumps({"facts": []}, ensure_ascii=False),
         body.base_snapshot_id, body.branch_id, now, now),
    )
    return job_view(_job(db, cid, session_id, job_id))


def utc_text_now():
    from datetime import datetime, timezone
    return utc_text(datetime.now(timezone.utc))


def _public_bundle(bundle):
    return {
        "revision": bundle["revision"], "versions": bundle["versions"], "coverage": bundle["coverage"],
        "spans": bundle["spans"],
        "sources": [{k: source[k] for k in ("source_id", "version", "role", "name", "from_ordinal", "to_ordinal")}
                    | {"pages": [{"ordinal": page["ordinal"], "pdf_page": page["pdf_page"],
                                  "printed_label": page["printed_label"], "parse_state": page["parse_state"]}
                                 for page in source["pages"]]}
                    for source in bundle["sources"]],
    }


def _bundle(row):
    return json.loads(row["scope_json"])["bundle"]


def _scope(row):
    return json.loads(row["scope_json"])["scope"]


def get_job(db, cid, session_id, job_id):
    return job_view(_job(db, cid, session_id, job_id))


def _model_for(settings, stage):
    if stage == "map_check":
        return settings.review_model_id
    if stage in {"map_outline", "map_merge", "map_fix"}:
        return getattr(settings, "map_model_id", "") or settings.reasoning_model_id
    return settings.reasoning_model_id


def _prepare(db, row, settings, gateway, nonce, key, expires, now):
    """Rebuild the same outbound messages for preview, approval and dispatch."""
    if not available(settings, gateway) or getattr(gateway, "revoked", False):
        raise ApiError(422, "MODEL_UNAVAILABLE", "模型配置不可用，请重新预览")
    if not expires or utc_text(now) >= expires:
        raise ApiError(403, "CONSENT_REQUIRED", "授权已过期，请重新预览")
    cid = row["course_id"]
    course = db.execute("SELECT revision,session_id,status FROM courses WHERE id=?", (cid,)).fetchone()
    if (not course or course["status"] != "active" or course["session_id"] != row["session_id"]
            or course["revision"] != row["revision"]):
        raise ApiError(409, "STALE_REVISION", "课程已有更新，请刷新")
    bundle = _bundle(row)
    if not source_versions_match(db, cid, bundle["versions"]):
        raise ApiError(409, "STALE_SOURCE", "资料已换版，旧任务不能继续")
    step = _plan(row)[row["step_cursor"]]
    stage = step["stage"]
    draft = json.loads(row["draft_json"] or "{}")
    title = bundle["sources"][0]["name"] if bundle["sources"] else "导图"
    payload = outbound_payload(step, bundle, draft, title, row["mode"])
    budget = MapBudget(max_tokens=settings.max_tokens_per_request,
                       extended=bool(getattr(settings, "map_extended_budget", False)),
                       attempts=json.loads(row["usage_json"])["calls"])
    model, template = _model_for(settings, stage), TEMPLATES[stage]
    task = ModelTask(key, stage, model, template, payload, budget.limits(stage)[1], 30000,
                     disable_thinking=stage == "map_check")
    outbound = serialized_messages(task)
    ok, input_cap, output_cap = budget.reserve(outbound, stage)
    if not ok:
        raise ApiError(422, "BUDGET_EXCEEDED", "已超出本次预算，请缩小范围")
    limits = {"input_cap": input_cap, "output_cap": output_cap}
    fields = preview_fields(
        row["session_id"], cid, row["id"], step["step_id"], row["revision"], row["mode"],
        bundle["versions"], outbound, json.dumps(draft, ensure_ascii=False, sort_keys=True),
        provider_scope(settings.model_base_url), model, template, limits, expires, key, digest_text(nonce.hex()),
    )
    fields["stage"] = stage
    return replace(task, approved_messages_digest=fields["outbound"]), outbound, fields


def _matches_record(step, token, outbound):
    return (hmac.compare_digest(step["authorization_digest"], digest_text(token))
            and hmac.compare_digest(step["input_digest"], digest_text(outbound)))


def preview_job(request, db, cid, job_id, revision, step_id):
    session_id = request.state.session_id
    row = _job(db, cid, session_id, job_id)
    if row["revision"] != revision:
        raise ApiError(409, "STALE_REVISION", "课程已有更新，请刷新")
    if row["state"] not in {"awaiting_preview", "awaiting_consent"}:
        raise ApiError(409, "STEP_CONFLICT", "当前步骤不能预览")
    action = _next_action(row)
    if not action or action["step_id"] != step_id:
        raise ApiError(409, "STEP_CONFLICT", "步骤已变化，请刷新任务")
    now = request.app.state.clock()
    expires, key = expiry_text(now), uuid4().hex
    with request.app.state.models.lease() as (settings, gateway, nonce):
        task, outbound, fields = _prepare(db, row, settings, gateway, nonce, key, expires, now)
        token = sign_preview(nonce, fields)
    model, template = task.model_id, task.system_template_version
    snippets = [message["content"] for message in json.loads(outbound)]
    db.execute(
        """INSERT OR REPLACE INTO mindmap_steps(job_id,step_id,attempt_no,stage,state,input_digest,
           authorization_digest,expires_at,model_requested,template_version,idempotency_key)
           VALUES (?,?,1,?,'previewed',?,?,?,?,?,?)""",
        (job_id, step_id, action["stage"], digest_text(outbound), digest_text(token), expires,
         model, template, key),
    )
    db.execute("UPDATE mindmap_jobs SET state='awaiting_consent', updated_at=? WHERE id=?",
               (utc_text(now), job_id))
    return {
        "job_id": job_id, "step_id": step_id, "stage": action["stage"],
        "provider": provider_name(settings), "model": model, "template": template,
        "snippets": snippets, "derived": task.payload.get("facts", []),
        "budget": {**fields["budget"], "calls_used": json.loads(row["usage_json"])["calls"],
                   "calls_cap": JOB_CALL_CAP},
        "consent_token": token, "idempotency_key": key, "expires_at": expires,
        "outbound_preview": outbound,
    }


def execute_job(request, db, cid, job_id, revision, step_id, token):
    session_id = request.state.session_id
    row = _job(db, cid, session_id, job_id)
    if row["cancel_requested"]:
        raise ApiError(409, "JOB_CANCELLED", "任务已取消")
    if row["revision"] != revision:
        raise ApiError(409, "STALE_REVISION", "课程已有更新，请刷新")
    action = _next_action(row) or {}
    if row["state"] not in {"awaiting_consent", "queued", "running"} or action.get("step_id") != step_id:
        if row["state"] in {"queued", "running", "completed", "awaiting_preview"}:
            return job_view(row)
        raise ApiError(409, "STEP_CONFLICT", "当前步骤不能执行")
    step = db.execute(
        "SELECT * FROM mindmap_steps WHERE job_id=? AND step_id=? ORDER BY attempt_no DESC LIMIT 1",
        (job_id, step_id),
    ).fetchone()
    if not step:
        raise ApiError(403, "CONSENT_REQUIRED", "请先预览并授权本次发送")
    key = request.headers.get("Idempotency-Key", "")
    if step["state"] != "previewed" or key != step["idempotency_key"]:
        raise ApiError(403, "CONSENT_REQUIRED", "请使用最新预览返回的请求键")
    now = request.app.state.clock()
    with request.app.state.models.lease() as (settings, gateway, nonce):
        _, outbound, fields = _prepare(db, row, settings, gateway, nonce, key, step["expires_at"], now)
        require_token(nonce, fields, token)
        if not _matches_record(step, token, outbound):
            raise ApiError(403, "CONSENT_REQUIRED", "预览已改变，请重新授权")
    claimed = db.execute(
        """UPDATE mindmap_jobs SET state='queued', lease=?, updated_at=? WHERE id=? AND state='awaiting_consent'""",
        (uuid4().hex, utc_text(now), job_id),
    )
    if claimed.rowcount != 1:
        raise ApiError(409, "STEP_CONFLICT", "当前步骤已变更")
    db.execute("UPDATE mindmap_steps SET state='queued' WHERE job_id=? AND step_id=? AND attempt_no=?",
               (job_id, step_id, step["attempt_no"]))
    return job_view(_job(db, cid, session_id, job_id))


def cancel_job(db, cid, session_id, job_id, revision):
    row = _job(db, cid, session_id, job_id)
    if row["revision"] != revision:
        raise ApiError(409, "STALE_REVISION", "课程已有更新，请刷新")
    if row["state"] in {"completed", "failed", "cancelled"}:
        return job_view(row)
    state = "cancelling" if row["state"] in {"queued", "running"} else "cancelled"
    db.execute(
        "UPDATE mindmap_jobs SET cancel_requested=1, state=?, updated_at=? WHERE id=?",
        (state, utc_text_now(), job_id),
    )
    return job_view(_job(db, cid, session_id, job_id))


def process_queued(app) -> bool:
    from contextlib import closing
    from app.db import connect

    settings = app.state.settings
    with closing(connect(settings)) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM mindmap_jobs WHERE state='queued' AND cancel_requested=0 ORDER BY updated_at LIMIT 1"
        ).fetchone()
        if not row:
            db.commit()
            return False
        lease = uuid4().hex
        db.execute("UPDATE mindmap_jobs SET state='running', lease=?, updated_at=? WHERE id=? AND state='queued'",
                   (lease, utc_text_now(), row["id"]))
        db.commit()
        job_id = row["id"]
    _run_step(app, job_id, lease)
    return True


def _run_step(app, job_id, lease):
    from contextlib import closing
    from app.db import connect

    settings = app.state.settings
    with app.state.models.lease() as (settings, gateway, nonce), closing(connect(settings)) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM mindmap_jobs WHERE id=?", (job_id,)).fetchone()
        if not row or row["lease"] != lease:
            return
        if row["cancel_requested"]:
            db.execute("UPDATE mindmap_jobs SET state='cancelled', updated_at=? WHERE id=?", (utc_text_now(), job_id))
            db.commit()
            return
        plan = _plan(row)
        step = plan[row["step_cursor"]]
        bundle = _bundle(row)
        draft = json.loads(row["draft_json"] or "{}")
        title = bundle["sources"][0]["name"] if bundle["sources"] else "导图"
        record = db.execute(
            "SELECT * FROM mindmap_steps WHERE job_id=? AND step_id=? AND state='queued'",
            (job_id, step["step_id"]),
        ).fetchone()
        if not record or row["state"] != "running":
            _fail(db, job_id, "consent_required")
            return
        now = app.state.clock()
        try:
            task, outbound, fields = _prepare(db, row, settings, gateway, nonce,
                                              record["idempotency_key"], record["expires_at"], now)
        except ApiError as exc:
            _fail(db, job_id, exc.code.lower())
            return
        except Exception:
            _fail(db, job_id, "protocol_error")
            return
        if not _matches_record(record, sign_preview(nonce, fields), outbound):
            _fail(db, job_id, "consent_required")
            return
        db.execute("UPDATE mindmap_steps SET state='running' WHERE job_id=? AND step_id=?",
                   (job_id, step["step_id"]))
        if not reserve_daily(db, row["session_id"], now, settings.session_daily_limit, settings.global_daily_limit):
            db.rollback()
            _fail(db, job_id, "daily_limit")
            return
        meter_id = meter.record(db, row["course_id"], task, "mindmap", "pending",
                                meter.normalize(None, None, None), 0, now)
        db.commit()
        outcome = attempt(gateway, task, lambda text: text,
                          provider_scope=provider_scope(settings.model_base_url),
                          approved_aliases=approved_aliases())
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT * FROM mindmap_jobs WHERE id=?", (job_id,)).fetchone()
        course = db.execute("SELECT revision, session_id, status FROM courses WHERE id=?", (row["course_id"],)).fetchone()
        if (not current or current["lease"] != lease or current["cancel_requested"]
                or not course or course["status"] != "active" or course["session_id"] != row["session_id"]
                or course["revision"] != row["revision"]
                or not source_versions_match(db, row["course_id"], bundle["versions"])):
            meter.record(db, row["course_id"], task, "mindmap", "stale_revision", outcome.usage,
                         outcome.latency_ms, now, actual_model=outcome.actual_model, attempt_id=meter_id)
            db.execute("UPDATE mindmap_jobs SET state=?, error_code=?, updated_at=? WHERE id=?",
                       ("cancelled" if current and current["cancel_requested"] else "stale",
                        "stale", utc_text_now(), job_id))
            db.commit()
            return
        meter.record(db, row["course_id"], task, "mindmap", outcome.status, outcome.usage,
                     outcome.latency_ms, now, actual_model=outcome.actual_model,
                     provider_request_id=outcome.provider_request_id, attempt_id=meter_id)
        usage = json.loads(current["usage_json"])
        usage["calls"] = usage.get("calls", 0) + 1
        if outcome.status != "ok" or not outcome.value:
            code = {"truncated": "truncated", "timeout": "timeout", "model_mismatch": "identity_mismatch",
                    "reasoning_only": "invalid_json"}.get(outcome.status, outcome.status or "invalid_json")
            db.execute("UPDATE mindmap_jobs SET state='failed', error_code=?, usage_json=?, updated_at=? WHERE id=?",
                       (code, json.dumps(usage), utc_text_now(), job_id))
            db.commit()
            return
        try:
            draft = apply_result(step, outcome.value, bundle, draft, title, row["mode"], row["revision"])
        except ApiError as exc:
            db.execute("UPDATE mindmap_jobs SET state='failed', error_code=?, usage_json=?, updated_at=? WHERE id=?",
                       (exc.code.lower(), json.dumps(usage), utc_text_now(), job_id))
            db.commit()
            return
        cursor = row["step_cursor"] + 1
        snapshot_id = current["snapshot_id"]
        state = "awaiting_preview"
        if step["stage"] == "map_check" and needs_fix(draft) and not draft.get("fixed"):
            plan = plan + [{"step_id": "fix", "stage": "map_fix"}, {"step_id": "recheck", "stage": "map_check"}]
        if cursor >= len(plan):
            snapshot = draft.get("snapshot")
            if not snapshot:
                db.execute("UPDATE mindmap_jobs SET state='failed', error_code='review_incomplete', usage_json=?, updated_at=? WHERE id=?",
                           (json.dumps(usage), utc_text_now(), job_id))
                db.commit()
                return
            if row["branch_id"] and row["base_snapshot_id"]:
                base = get_snapshot(db, row["course_id"], row["session_id"], row["base_snapshot_id"])
                snapshot = splice_branch(base, snapshot, row["branch_id"])
            snapshot_id = save_snapshot(
                db, row["course_id"], row["session_id"], row["revision"], row["mode"],
                bundle["versions"], snapshot, row["scope_hash"], row["base_snapshot_id"],
            )
            state = "completed"
        db.execute(
            """UPDATE mindmap_jobs SET state=?, step_cursor=?, draft_json=?, plan_json=?, snapshot_id=?,
               usage_json=?, lease=NULL, updated_at=? WHERE id=?""",
            (state, cursor, json.dumps(draft, ensure_ascii=False), json.dumps(plan, ensure_ascii=False),
             snapshot_id, json.dumps(usage), utc_text_now(), job_id),
        )
        db.commit()


def _fail(db, job_id, code):
    db.execute("UPDATE mindmap_jobs SET state='failed', error_code=?, updated_at=? WHERE id=?",
               (code, utc_text_now(), job_id))
    db.commit()


def interrupt_open_jobs(db):
    db.execute(
        """UPDATE mindmap_jobs SET state='interrupted', error_code='interrupted', updated_at=?
           WHERE state IN ('queued','running')""",
        (utc_text_now(),),
    )
