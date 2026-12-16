import sqlite3
from pathlib import Path
from uuid import uuid4

from app.errors import ApiError
from app.repositories.files import file_path


def require_course(db: sqlite3.Connection, session_id: str, cid: str) -> sqlite3.Row:
    course = db.execute(
        "SELECT * FROM courses WHERE id=? AND session_id=? AND status='active'",
        (cid, session_id),
    ).fetchone()
    if not course:
        raise ApiError(404, "COURSE_NOT_FOUND", "课程不存在")
    return course


def list_courses(db: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return db.execute(
        """SELECT id,title,mode,revision FROM courses
           WHERE session_id=? AND status='active' ORDER BY created_at DESC,rowid DESC""",
        (session_id,),
    ).fetchall()


def insert_course(db: sqlite3.Connection, session_id: str, title: str, mode: str, now: str) -> str:
    cid = uuid4().hex
    db.execute(
        "INSERT INTO courses(id,session_id,title,mode,created_at,updated_at) VALUES (?,?,?,?,?,?)",
        (cid, session_id, title, mode, now, now),
    )
    return cid


def purge_course(db: sqlite3.Connection, cid: str, data_dir: Path) -> None:
    """A 'deleting' row is a durable retry marker if file cleanup is interrupted."""
    keys = db.execute("SELECT storage_key FROM sources WHERE course_id=? AND kind='pdf'", (cid,))
    try:
        for row in keys:
            file_path(data_dir, row["storage_key"]).unlink(missing_ok=True)
    except (OSError, ValueError):
        raise ApiError(503, "DELETE_PENDING", "文件清理尚未完成，请稍后重试") from None
    # Keep only a tombstone for POST /courses until its session expires. Other
    # request records and all learning data cascade with the course.
    db.execute(
        """UPDATE requests SET course_id=NULL,result_ref=NULL,state='deleted'
           WHERE course_id=? AND path='POST /api/v1/courses'""", (cid,),
    )
    db.execute("DELETE FROM courses WHERE id=? AND status='deleting'", (cid,))


def delete_course(db: sqlite3.Connection, session_id: str, cid: str, data_dir: Path) -> None:
    require_course(db, session_id, cid)
    db.execute("UPDATE courses SET status='deleting' WHERE id=?", (cid,))
    db.commit()
    purge_course(db, cid, data_dir)


def cleanup(db: sqlite3.Connection, data_dir: Path, now: str) -> None:
    """Retry interrupted deletions and expire anonymous sessions."""
    with db:
        db.execute(
            """UPDATE courses SET status='deleting' WHERE session_id IN
               (SELECT id FROM sessions WHERE expires_at<=?)""", (now,),
        )
    pending = db.execute("SELECT id FROM courses WHERE status='deleting'").fetchall()
    for row in pending:
        try:
            with db:
                purge_course(db, row["id"], data_dir)
        except ApiError as exc:
            if exc.code != "DELETE_PENDING":
                raise
    with db:
        db.execute(
            """DELETE FROM sessions WHERE expires_at<=? AND NOT EXISTS
               (SELECT 1 FROM courses WHERE courses.session_id=sessions.id)""", (now,),
        )
