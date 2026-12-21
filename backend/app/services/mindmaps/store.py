"""Persist snapshots and mark stale maps after source replacement."""
import json
from uuid import uuid4

from app.errors import ApiError
from app.services.mindmaps.schema import validate_snapshot
from app.services.mindmaps.scope import source_versions_match
from app.services.session import utc_text


def save_snapshot(db, cid, session_id, revision, mode, versions, snapshot, cache_key, parent_id=None, origin="generated"):
    payload = validate_snapshot(snapshot)
    sid = uuid4().hex
    db.execute(
        """INSERT INTO mindmap_snapshots(id,course_id,session_id,revision,mode,source_versions_json,
           schema_version,payload_json,status,parent_id,cache_key,origin,created_at)
           VALUES (?,?,?,?,?,?,1,?, 'complete', ?,?,?,?)""",
        (sid, cid, session_id, revision, mode, json.dumps(versions, ensure_ascii=False),
         json.dumps(payload, ensure_ascii=False), parent_id, cache_key, origin, utc_text_now(db)),
    )
    return sid


def utc_text_now(db):
    row = db.execute("SELECT strftime('%Y-%m-%dT%H:%M:%fZ','now') AS now").fetchone()
    return row["now"]


def list_snapshots(db, cid, session_id):
    rows = db.execute(
        """SELECT id, revision, mode, status, origin, created_at, source_versions_json, payload_json
           FROM mindmap_snapshots WHERE course_id=? AND session_id=? ORDER BY created_at DESC LIMIT 50""",
        (cid, session_id),
    ).fetchall()
    items = []
    for row in rows:
        versions = json.loads(row["source_versions_json"])
        stale = (not source_versions_match(db, cid, versions)) or row["status"] == "stale"
        payload = json.loads(row["payload_json"])
        items.append({
            "snapshot_id": row["id"], "revision": row["revision"], "mode": row["mode"],
            "status": "stale" if stale else row["status"], "origin": row["origin"],
            "created_at": row["created_at"], "stale": stale,
            "title": next((n["title"] for n in payload["nodes"] if n["id"] == payload["root_id"]), "导图"),
            "node_count": len(payload["nodes"]),
        })
    return items


def get_snapshot(db, cid, session_id, sid):
    row = db.execute(
        """SELECT * FROM mindmap_snapshots WHERE id=? AND course_id=? AND session_id=?""",
        (sid, cid, session_id),
    ).fetchone()
    if not row:
        raise ApiError(404, "SNAPSHOT_NOT_FOUND", "导图不存在")
    versions = json.loads(row["source_versions_json"])
    stale = (not source_versions_match(db, cid, versions)) or row["status"] == "stale"
    payload = json.loads(row["payload_json"])
    payload.update({
        "snapshot_id": row["id"], "course_id": cid, "created_at": row["created_at"],
        "origin": row["origin"], "stale": stale, "source_versions": versions,
        "status": "stale" if stale else row["status"],
    })
    return payload
