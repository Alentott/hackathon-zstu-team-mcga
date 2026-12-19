-- A derived lookup, never the authority for a quotation.
CREATE TABLE retrieval_knowledge (
    source_id TEXT NOT NULL,
    anchor_span_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    predicate TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(source_id,anchor_span_id,subject,predicate),
    FOREIGN KEY(source_id,anchor_span_id)
        REFERENCES retrieval_blocks(source_id,anchor_span_id) ON DELETE CASCADE
);
CREATE INDEX retrieval_subject ON retrieval_knowledge(source_id,subject);
