import hashlib
import os
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import Request, Response

from app.errors import ApiError
from app.repositories.courses import cleanup, require_course

COOKIE = "tracereview_session"
if os.getenv("TRACEREVIEW_SERIES") in {"v1", "v2-beta", "v003"}:
    COOKIE += "_" + os.environ["TRACEREVIEW_SERIES"]
LIFETIME = timedelta(hours=24)


def utc_text(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _csrf(token: str) -> str:
    # The per-browser secret is already random; domain-separate the public token.
    return hmac.digest(token.encode(), b"tracereview.csrf.v1", "sha256").hex()


def _lookup(db: sqlite3.Connection, token: str, now: str) -> sqlite3.Row | None:
    if not token:
        return None
    return db.execute(
        "SELECT * FROM sessions WHERE token_hash=? AND expires_at>?", (_digest(token), now),
    ).fetchone()


def check_origin(request: Request) -> None:
    if request.headers.get("Origin") not in request.app.state.settings.allowed_origins:
        raise ApiError(403, "INVALID_ORIGIN", "请求来源不受信任")


def cleanup_if_expired(request: Request, db: sqlite3.Connection) -> None:
    now = utc_text(request.app.state.clock())
    if db.execute("SELECT 1 FROM sessions WHERE expires_at<=? LIMIT 1", (now,)).fetchone():
        cleanup(db, request.app.state.settings.data_dir, now)


def authorize(request: Request, db: sqlite3.Connection, cid: str | None) -> sqlite3.Row:
    session = _lookup(db, request.cookies.get(COOKIE, ""), utc_text(request.app.state.clock()))
    if not session:
        raise ApiError(401, "SESSION_EXPIRED", "会话已过期，请重新连接")
    request.state.session_id = session["id"]
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        check_origin(request)
        csrf = request.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(_digest(csrf), session["csrf_hash"]):
            raise ApiError(403, "INVALID_CSRF", "会话校验失败，请刷新")
    if cid is not None:
        require_course(db, session["id"], cid)
    return session


def open_session(request: Request, response: Response, db: sqlite3.Connection) -> dict:
    from app.api.models import can_manage
    from app.services.model_config import provider_label
    from app.services.model_execution import available

    settings = request.app.state.settings
    now = request.app.state.clock()
    token = request.cookies.get(COOKIE, "")
    session = _lookup(db, token, utc_text(now))
    if session:
        sid, expires = session["id"], session["expires_at"]
    else:
        token = secrets.token_urlsafe(32)
        sid, expires = uuid4().hex, utc_text(now + LIFETIME)
        db.execute(
            """INSERT INTO sessions(id,token_hash,csrf_hash,expires_at,created_at)
               VALUES (?,?,?,?,?)""",
            (sid, _digest(token), _digest(_csrf(token)), expires, utc_text(now)),
        )
        response.set_cookie(COOKIE, token, max_age=int(LIFETIME.total_seconds()),
                            httponly=True, samesite="lax", secure=settings.app_mode == "public")
    request.state.session_id = sid
    response.headers["Cache-Control"] = "no-store"
    active = available(settings, request.app.state.gateway)
    return {
        "csrf_token": _csrf(token),
        "expires_at": expires,
        "generation_available": active,
        "can_manage_models": can_manage(request),
        "provider": provider_label(settings) if active else None,
    }
