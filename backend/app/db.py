import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from fastapi import Request

from app.settings import Settings

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def connect(settings: Settings) -> sqlite3.Connection:
    # One request at a time owns this handle; sync dependencies may change workers.
    db = sqlite3.connect(settings.db_path, timeout=5, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def init_db(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(connect(settings)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        )""")
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name[:3])
            if db.execute("SELECT 1 FROM schema_version WHERE version=?", (version,)).fetchone():
                continue
            # executescript commits any pending transaction before running its SQL.
            statement = ""
            for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
            if statement.strip():
                db.execute(statement)
            if path.name == "006_knowledge.sql":
                from app.services.retrieval.knowledge import upgrade
                upgrade(db)
            db.execute("INSERT INTO schema_version(version) VALUES (?)", (version,))


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    """Share the middleware transaction so response replay and writes commit together."""
    yield request.state.db
