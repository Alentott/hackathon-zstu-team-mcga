CREATE TABLE sessions (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    token_hash TEXT NOT NULL UNIQUE,
    csrf_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX sessions_expiry ON sessions(expires_at);

CREATE TABLE courses (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    session_id TEXT NOT NULL REFERENCES sessions ON DELETE CASCADE,
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 80),
    mode TEXT NOT NULL CHECK(mode IN ('custom','demo')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','deleting')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX courses_owner ON courses(session_id,status);

CREATE TABLE sources (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    course_id TEXT NOT NULL REFERENCES courses ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('textbook','slides','exercise')),
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('pdf','text')),
    sha256 TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0),
    storage_key TEXT,
    page_count INTEGER NOT NULL CHECK(page_count > 0),
    superseded_at TEXT,
    CHECK(kind='text' OR storage_key IS NOT NULL)
);
CREATE UNIQUE INDEX sources_current ON sources(course_id,role,sha256) WHERE superseded_at IS NULL;
CREATE INDEX sources_course ON sources(course_id);

CREATE TABLE pages (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    source_id TEXT NOT NULL REFERENCES sources ON DELETE CASCADE,
    pdf_page INTEGER CHECK(pdf_page >= 1),
    ordinal INTEGER NOT NULL CHECK(ordinal >= 1),
    printed_label TEXT,
    text TEXT NOT NULL,
    parse_state TEXT NOT NULL CHECK(parse_state IN ('ok','empty')),
    UNIQUE(source_id,ordinal)
);

CREATE TABLE spans (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    page_id TEXT NOT NULL REFERENCES pages ON DELETE CASCADE,
    start INTEGER NOT NULL CHECK(start >= 0),
    end INTEGER NOT NULL CHECK(end > start),
    section TEXT,
    norm_for_search TEXT NOT NULL
);
CREATE INDEX spans_page ON spans(page_id,start);

CREATE TABLE concepts (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    course_id TEXT NOT NULL REFERENCES courses ON DELETE CASCADE,
    title TEXT NOT NULL COLLATE NOCASE,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    chapter_order INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK(state IN ('proposed','confirmed')),
    UNIQUE(course_id,title)
);

CREATE TABLE links (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    concept_id TEXT NOT NULL REFERENCES concepts ON DELETE CASCADE,
    span_id TEXT NOT NULL REFERENCES spans ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('definition','scope','practice')),
    origin TEXT NOT NULL CHECK(origin IN ('manual','rule','model')),
    confirmed INTEGER NOT NULL CHECK(confirmed IN (0,1)),
    scope_tag TEXT CHECK(scope_tag IN ('required','understand','excluded','included','optional','unknown')),
    UNIQUE(concept_id,span_id,kind)
);
CREATE INDEX links_span ON links(span_id);

CREATE TABLE questions (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    concept_id TEXT NOT NULL REFERENCES concepts ON DELETE CASCADE,
    prompt TEXT NOT NULL,
    choices_json TEXT NOT NULL,
    answer_id TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    family TEXT NOT NULL,
    difficulty INTEGER NOT NULL,
    variant_of TEXT REFERENCES questions ON DELETE CASCADE,
    validator TEXT NOT NULL CHECK(validator IN ('simulator','key')),
    explanation TEXT NOT NULL
);
CREATE INDEX questions_concept ON questions(concept_id);
CREATE INDEX questions_variant ON questions(variant_of);

CREATE TABLE runs (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    course_id TEXT NOT NULL REFERENCES courses ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    minutes INTEGER NOT NULL CHECK(minutes IN (5,15)),
    steps_json TEXT NOT NULL,
    cursor INTEGER NOT NULL DEFAULT 0 CHECK(cursor >= 0),
    state TEXT NOT NULL DEFAULT 'active' CHECK(state IN ('active','finished')),
    finished_at TEXT,
    current_question_id TEXT REFERENCES questions ON DELETE SET NULL,
    next_action TEXT NOT NULL DEFAULT 'answer' CHECK(next_action IN ('answer','review','advance','summary')),
    last_attempt_id TEXT REFERENCES attempts ON DELETE SET NULL
);
CREATE INDEX runs_course ON runs(course_id,revision);
CREATE INDEX runs_question ON runs(current_question_id);
CREATE INDEX runs_attempt ON runs(last_attempt_id);

CREATE TABLE attempts (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    run_id TEXT NOT NULL REFERENCES runs ON DELETE CASCADE,
    question_id TEXT NOT NULL REFERENCES questions ON DELETE CASCADE,
    choice_id TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK(confidence IN ('high','low')),
    correct INTEGER NOT NULL CHECK(correct IN (0,1)),
    phase TEXT NOT NULL CHECK(phase IN ('initial','retest')),
    sequence INTEGER NOT NULL,
    UNIQUE(run_id,question_id)
);
CREATE INDEX attempts_question ON attempts(question_id);

CREATE TABLE progress (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    course_id TEXT NOT NULL REFERENCES courses ON DELETE CASCADE,
    concept_id TEXT NOT NULL REFERENCES concepts ON DELETE CASCADE,
    state TEXT NOT NULL CHECK(state IN ('unseen','needs_review','passed','retested')),
    last_wrong_at TEXT,
    last_confidence TEXT CHECK(last_confidence IN ('high','low')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(course_id,concept_id)
);
CREATE INDEX progress_concept ON progress(concept_id);

CREATE TABLE requests (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    session_id TEXT NOT NULL REFERENCES sessions ON DELETE CASCADE,
    course_id TEXT REFERENCES courses ON DELETE CASCADE,
    key TEXT NOT NULL,
    path TEXT NOT NULL,
    body_hash TEXT NOT NULL,
    state TEXT NOT NULL,
    result_ref TEXT,
    expires_at TEXT NOT NULL,
    UNIQUE(session_id,path,key)
);
CREATE INDEX requests_course ON requests(course_id);

CREATE TABLE model_calls (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    course_id TEXT NOT NULL REFERENCES courses ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    model TEXT NOT NULL,
    route_reason TEXT NOT NULL,
    input_total INTEGER,
    cached_input INTEGER,
    output_total INTEGER,
    latency_ms INTEGER NOT NULL,
    status TEXT NOT NULL,
    tariff_version TEXT,
    estimated_cost REAL,
    usage_state TEXT NOT NULL
);
CREATE INDEX model_calls_course ON model_calls(course_id,created_at);
CREATE INDEX model_calls_request ON model_calls(request_id);

CREATE TABLE answer_cache (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    course_id TEXT NOT NULL REFERENCES courses ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    key_hash TEXT NOT NULL,
    result_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    UNIQUE(course_id,key_hash)
);
