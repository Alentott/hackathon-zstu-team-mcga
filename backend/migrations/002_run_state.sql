CREATE UNIQUE INDEX attempts_run_sequence ON attempts(run_id, sequence);

CREATE TABLE challenges (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    attempt_id TEXT NOT NULL UNIQUE REFERENCES attempts ON DELETE CASCADE,
    options_json TEXT NOT NULL,
    answer_id TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    accepted_ids_json TEXT NOT NULL,
    option_id TEXT,
    evidence_id TEXT,
    correct INTEGER CHECK(correct IN (0,1)),
    reason TEXT,
    answered_at TEXT,
    CHECK ((answered_at IS NULL AND option_id IS NULL AND evidence_id IS NULL
            AND correct IS NULL AND reason IS NULL)
        OR (answered_at IS NOT NULL AND option_id IS NOT NULL AND evidence_id IS NOT NULL
            AND correct IS NOT NULL AND reason IS NOT NULL))
);
