import hashlib
import json
import sqlite3
from dataclasses import dataclass
from email.message import Message
from uuid import uuid4

from fastapi import Request, Response

from app.errors import ApiError
from app.repositories.courses import require_course
from app.services.session import authorize, utc_text


def body_hash(request: Request, body: bytes) -> str:
    content = Message()
    content["Content-Type"] = request.headers.get("content-type", "")
    mime = content.get_content_type()
    if mime == "application/json" and body:
        try:
            body = json.dumps(json.loads(body), sort_keys=True, separators=(",", ":"),
                              allow_nan=False).encode()
        except (ValueError, RecursionError):
            raise ApiError(400, "INVALID_INPUT", "JSON 格式不正确") from None
    elif mime == "multipart/form-data":
        # A browser regenerates FormData boundaries even for an identical retry.
        boundary = content.get_boundary()
        if boundary and boundary.isascii():
            body = body.replace(b"--" + boundary.encode(), b"--tracereview", 1)
            body = body.replace(b"\r\n--" + boundary.encode(), b"\r\n--tracereview")
    digest = hashlib.sha256(mime.encode() + b"\0" + request.scope["query_string"] + b"\0")
    path = request.scope["path"]
    if path.endswith(("/ask", "/chat", "/align", "/settings/models/test", "/settings/models/discover",
                      "/preview", "/execute")):
        # An old approval or probe cannot be replayed against a reconfigured provider.
        digest.update(request.app.state.models.nonce)
    digest.update(body)
    return digest.hexdigest()


@dataclass(frozen=True)
class Reservation:
    id: str
    path: str
    key: str
    digest: str
    cid: str | None

    @classmethod
    def for_post(cls, request: Request, cid: str | None, body: bytes) -> "Reservation":
        key = request.headers.get("Idempotency-Key", "").strip()
        if not key or len(key) > 128:
            raise ApiError(400, "INVALID_IDEMPOTENCY_KEY", "需要有效的 Idempotency-Key")
        return cls(uuid4().hex, "POST " + request.scope["path"], key, body_hash(request, body), cid)

    def replay(self, db: sqlite3.Connection, sid: str, request: Request) -> Response | None:
        record = db.execute(
            "SELECT * FROM requests WHERE session_id=? AND path=? AND key=?",
            (sid, self.path, self.key),
        ).fetchone()
        if record is None:
            return None
        if record["state"] == "deleted":
            raise ApiError(404, "COURSE_NOT_FOUND", "课程不存在")
        course = require_course(db, sid, record["course_id"]) if record["course_id"] else None
        if record["body_hash"] != self.digest:
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "同一请求键不能用于不同内容")
        if record["state"] == "unknown":
            raise ApiError(409, "RESULT_UNKNOWN", "上次请求结果未知，请勿自动重试")
        if record["state"] != "done":
            raise ApiError(409, "IN_PROGRESS", "请求正在处理中")
        result = json.loads(record["result_ref"])
        if self.cid and course and result.get("revision") != course["revision"]:
            raise ApiError(409, "STALE_REVISION", "资料已更新，请刷新后查看最新内容")
        if self.path.startswith("POST /api/v1/settings/models/"):
            from app.api.models import ProbeResult, describe

            summary = json.loads(result["body"])
            summary["settings"] = describe(request)
            result["body"] = ProbeResult(**summary).model_dump_json()
        return Response(result["body"], status_code=result["status"], media_type="application/json")

    def reserve(self, request: Request, db: sqlite3.Connection) -> Response | None:
        sid = request.state.session_id
        # WAL readers can see a committed reservation during a long write.
        replay = self.replay(db, sid, request)
        if replay is not None:
            return replay
        db.execute("BEGIN IMMEDIATE")
        session = authorize(request, db, self.cid)
        replay = self.replay(db, sid, request)
        if replay is not None:
            db.rollback()
            return replay
        db.execute(
            """INSERT INTO requests(id,session_id,course_id,key,path,body_hash,state,expires_at,created_at)
               VALUES (?,?,?,?,?,?,'in_progress',?,?)""",
            (self.id, sid, self.cid, self.key, self.path, self.digest, session["expires_at"],
             utc_text(request.app.state.clock())),
        )
        db.commit()
        return None

    def finish(self, db: sqlite3.Connection, request: Request, status: int, body: bytes) -> None:
        cid = getattr(request.state, "created_course_id", self.cid)
        revision = require_course(db, request.state.session_id, cid)["revision"] if cid else None
        if self.path.startswith("POST /api/v1/settings/models/"):
            summary = json.loads(body)
            summary.pop("settings", None)
            body = json.dumps(summary).encode()
        if self.path.endswith("/preview"):
            summary = json.loads(body)
            summary.pop("consent_token", None)
            summary.pop("outbound_preview", None)
            if "/mindmaps/jobs/" in self.path:
                for field in ("derived", "snippets", "idempotency_key"):
                    summary.pop(field, None)
            body = json.dumps(summary, ensure_ascii=False).encode()
        result = json.dumps({"status": status, "body": body.decode(), "revision": revision}, ensure_ascii=False)
        db.execute(
            "UPDATE requests SET state='done',result_ref=?,course_id=? WHERE id=?",
            (result, cid, self.id),
        )

    def abort(self, db: sqlite3.Connection, status: int) -> None:
        with db:
            if self.path.endswith(("/ask", "/chat", "/align", "/settings/models/test")) and status >= 500:
                db.execute("UPDATE requests SET state='unknown' WHERE id=?", (self.id,))
            else:
                db.execute("DELETE FROM requests WHERE id=? AND state='in_progress'", (self.id,))
