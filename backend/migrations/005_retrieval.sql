CREATE TABLE retrieval_sources (
    source_id TEXT PRIMARY KEY NOT NULL REFERENCES sources ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    source_version INTEGER NOT NULL CHECK(source_version > 0),
    index_version INTEGER NOT NULL,
    block_count INTEGER NOT NULL CHECK(block_count >= 0)
);

CREATE TABLE retrieval_blocks (
    source_id TEXT NOT NULL REFERENCES retrieval_sources ON DELETE CASCADE,
    anchor_span_id TEXT NOT NULL REFERENCES spans ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK(position >= 0),
    span_ids_json TEXT NOT NULL,
    section_path_json TEXT NOT NULL DEFAULT '[]',
    kind TEXT NOT NULL CHECK(kind IN ('heading','definition','body','example','summary','code','comment','caption','toc','header','footer','unknown')),
    terms_json TEXT NOT NULL DEFAULT '[]',
    flags_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0 CHECK(confidence BETWEEN 0 AND 1),
    PRIMARY KEY (source_id, anchor_span_id)
);
CREATE INDEX retrieval_blocks_kind ON retrieval_blocks(source_id, kind);
