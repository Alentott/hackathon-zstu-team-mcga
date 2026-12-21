import sqlite3
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from fastapi.routing import iter_route_contexts
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api import ask, concepts, courses, chat, learning, mindmaps, models, sources
from app.db import connect, init_db
from app.errors import ApiError, error_response, install_handlers
from app.repositories.courses import cleanup
from app.repositories.files import pending_pdfs
from app.services.idempotency import Reservation
from app.services.model_config import AUTO_STORE, ModelConfig
from app.services.session import authorize, check_origin, cleanup_if_expired, utc_text
from app.settings import Settings

API = "/api/v1"
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
MAX_POST_BYTES = 11 * 1024 * 1024  # 10 MiB PDF plus form metadata


def _initialize(app: FastAPI) -> None:
    settings = app.state.settings
    init_db(settings)
    app.state.models.load()
    with closing(connect(settings)) as db:
        cleanup(db, settings.data_dir, utc_text(app.state.clock()))
        from app.services.mindmaps.jobs import interrupt_open_jobs
        interrupt_open_jobs(db)
        db.commit()
    from app.services.mindmaps.worker import MapWorker
    worker = getattr(app.state, "mindmap_worker", None)
    if worker is None:
        worker = MapWorker(app)
        app.state.mindmap_worker = worker
        worker.start()
    app.state.initialized = True


@asynccontextmanager
async def _lifespan(app: FastAPI):
    await run_in_threadpool(_initialize, app)
    try:
        yield
    finally:
        worker = getattr(app.state, "mindmap_worker", None)
        if worker:
            worker.close()
        app.state.models.close()


async def _frontend(scope: Scope, receive: Receive, send: Send):
    request = Request(scope)
    path = scope["path"].lstrip("/")
    if request.method in ("GET", "HEAD") and path.split("/")[0] != "api":
        root = DIST.resolve()
        file = (root / path).resolve()
        if file.is_relative_to(root) and file.is_file():
            return await FileResponse(file)(scope, receive, send)
        if (request.headers.get("sec-fetch-mode", "navigate") == "navigate"
                and "text/html" in request.headers.get("accept", "") and not file.suffix
                and (root / "index.html").is_file()):
            return await FileResponse(root / "index.html")(scope, receive, send)
    response = error_response(request, ApiError(404, "NOT_FOUND", "资源不存在"))
    await response(scope, receive, send)


def _protected_route(request: Request) -> dict | None:
    path = request.scope["path"]
    if not path.startswith(API + "/") or path == API + "/health":
        return None
    # Match the effective path including all router prefixes before authorization.
    for route in iter_route_contexts(request.app.routes):
        if route.methods and request.method in route.methods:
            match = route.path_regex.match(path)
            if match:
                return match.groupdict()
    return None


async def _read_post(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_POST_BYTES:
            raise ApiError(413, "SOURCE_TOO_LARGE", "请求内容过大")
        body.extend(chunk)
    return bytes(body)


class RequestContext:
    """Check ownership before body parsing and finish writes before sending success."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        request.state.request_id = uuid4().hex
        request.state.session_id = ""
        settings = request.app.state.settings

        async def send_with_id(message: Message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-Id"] = request.state.request_id
                if scope["path"].startswith(API + "/settings/"):
                    MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        try:
            if settings.app_mode == "desktop" and request.url.hostname not in {
                "127.0.0.1", "localhost", "::1",
            }:
                raise ApiError(403, "INVALID_HOST", "仅允许本机访问")
            params = _protected_route(request)
            if params is None:
                return await self.app(scope, receive, send_with_id)
            if not request.app.state.initialized:
                await run_in_threadpool(_initialize, request.app)
            with closing(connect(settings)) as db:
                request.state.db = db
                await self._dispatch(request, params.get("cid"), receive, send_with_id)
        except ApiError as exc:
            await error_response(request, exc)(scope, receive, send_with_id)
        except sqlite3.OperationalError:
            exc = ApiError(503, "DATABASE_UNAVAILABLE", "数据暂时不可用")
            await error_response(request, exc)(scope, receive, send_with_id)

    async def _dispatch(self, request: Request, cid: str | None, receive: Receive, send: Send):
        db = request.state.db
        opening = request.scope["path"] == API + "/session"
        if opening:
            check_origin(request)
        await run_in_threadpool(cleanup_if_expired, request, db)
        if not opening:
            authorize(request, db, cid)
        if request.scope["path"].startswith(API + "/settings/"):
            # The dependency alone runs too late for an idempotent replay.
            models.require_manager(request)
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return await self.app(request.scope, receive, send)

        reservation = None
        if request.method == "POST" and not opening:
            body = await _read_post(request)
            reservation = Reservation.for_post(request, cid, body)
            replay = await run_in_threadpool(reservation.reserve, request, db)
            if replay is not None:
                return await replay(request.scope, receive, send)

            original_receive = receive
            delivered = False

            async def replay_body():
                nonlocal delivered
                if delivered:
                    return await original_receive()
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}

            receive = replay_body

        # Only writes are buffered; GETs (including private PDF streams) pass through.
        messages: list[Message] = []

        async def buffer(message: Message):
            messages.append(message)

        try:
            await run_in_threadpool(db.execute, "BEGIN IMMEDIATE")
            if not opening:
                authorize(request, db, cid)
            with pending_pdfs() as files:
                await self.app(request.scope, receive, buffer)
                status = messages[0]["status"]
                if 200 <= status < 300:
                    if reservation:
                        data = b"".join(m.get("body", b"") for m in messages)
                        reservation.finish(db, request, status, data)
                    db.commit()
                    files.pop_all()
                else:
                    db.rollback()
                    if reservation:
                        reservation.abort(db, status)
        except BaseException:
            db.rollback()
            if reservation:
                reservation.abort(db, 500)
            raise
        for message in messages:
            await send(message)


class Health(BaseModel):
    status: str
    build: str


def create_app(settings=None, clock=None, gateway=None, *, credential_store=AUTO_STORE, model_transport=None) -> FastAPI:
    application = FastAPI(title="TraceReview", version="0.00.3", lifespan=_lifespan)
    application.state.settings = settings if settings is not None else Settings()
    application.state.clock = clock or (lambda: datetime.now(timezone.utc))
    application.state.gateway = gateway
    application.state.models = ModelConfig(application.state, credential_store, model_transport)
    application.state.initialized = False
    application.add_middleware(RequestContext)
    install_handlers(application)
    application.router.default = _frontend

    @application.exception_handler(Exception)
    async def unexpected(request: Request, _exc: Exception):
        return error_response(request, ApiError(500, "INTERNAL_ERROR", "服务内部错误"))

    @application.get(API + "/health")
    def health() -> Health:
        return Health(status="ok", build=application.version)

    for module in (courses, sources, concepts, learning, ask, chat):
        application.include_router(module.router, prefix=API)
    application.include_router(mindmaps.router, prefix=API)
    application.include_router(mindmaps.course_router, prefix=API)
    if application.state.models.local:
        application.include_router(models.router, prefix=API)
    return application


app = create_app()
