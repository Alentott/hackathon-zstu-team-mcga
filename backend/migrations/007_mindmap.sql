CREATE TABLE mindmap_jobs (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    course_id TEXT NOT NULL REFERENCES courses ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES sessions ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision > 0),
    mode TEXT NOT NULL CHECK(mode IN ('strict','tutor')),
    detail TEXT NOT NULL CHECK(detail IN ('brief','standard')),
    scope_json TEXT NOT NULL,
    scope_hash TEXT NOT NULL,
    source_versions_json TEXT NOT NULL,
    state TEXT NOT NULL,
    step_cursor INTEGER NOT NULL DEFAULT 0 CHECK(step_cursor >= 0),
    plan_json TEXT NOT NULL,
    cap_json TEXT NOT NULL,
    usage_json TEXT NOT NULL,
    draft_json TEXT,
    base_snapshot_id TEXT,
    branch_id TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
    snapshot_id TEXT,
    error_code TEXT,
    lease TEXT
);
CREATE INDEX mindmap_jobs_course ON mindmap_jobs(course_id, state, updated_at);
CREATE UNIQUE INDEX mindmap_jobs_active_scope ON mindmap_jobs(course_id, scope_hash)
    WHERE state IN ('awaiting_preview','awaiting_consent','queued','running','cancelling');

CREATE TABLE mindmap_steps (
    job_id TEXT NOT NULL REFERENCES mindmap_jobs ON DELETE CASCADE,
    step_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK(attempt_no >= 1),
    stage TEXT NOT NULL,
    state TEXT NOT NULL,
    input_digest TEXT,
    authorization_digest TEXT,
    expires_at TEXT,
    model_requested TEXT,
    model_actual TEXT,
    template_version TEXT,
    lease TEXT,
    usage_json TEXT,
    result_json TEXT,
    meter_id TEXT,
    idempotency_key TEXT,
    PRIMARY KEY(job_id, step_id, attempt_no)
);
CREATE UNIQUE INDEX mindmap_steps_idempotency ON mindmap_steps(idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE mindmap_snapshots (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    course_id TEXT NOT NULL REFERENCES courses ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES sessions ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision > 0),
    mode TEXT NOT NULL CHECK(mode IN ('strict','tutor')),
    source_versions_json TEXT NOT NULL,
    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','complete','stale')),
    parent_id TEXT,
    cache_key TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'generated'
);
CREATE INDEX mindmap_snapshots_course ON mindmap_snapshots(course_id, created_at);
