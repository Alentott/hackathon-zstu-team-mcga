CREATE TABLE IF NOT EXISTS daily_calls (
    day TEXT NOT NULL,
    session_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL CHECK (attempts > 0),
    PRIMARY KEY(day, session_hash)
);
