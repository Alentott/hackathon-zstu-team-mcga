"""Mind map HTTP routes. Session, CSRF and course ownership stay in middleware."""
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from urllib.parse import quote

from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_db
from app.services.mindmaps.export import export_json, export_markdown, safe_filename
from app.services.mindmaps.jobs import cancel_job, create_job, execute_job, get_job, preview_job
from app.services.mindmaps.sample import sample_payload
from app.services.mindmaps.store import get_snapshot, list_snapshots

router = APIRouter()
course_router = APIRouter(prefix="/courses/{cid}/mindmaps")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SourceRange(Strict):
    source_id: str = Field(min_length=1, max_length=128)
    version: int = Field(ge=1)
    from_ordinal: int = Field(ge=1)
    to_ordinal: int = Field(ge=1)


class JobCreate(Strict):
    revision: int = Field(ge=1)
    mode: Literal["strict", "tutor"] = "strict"
    detail: Literal["brief", "standard"] = "standard"
    sources: list[SourceRange] = Field(min_length=0, max_length=8)
    base_snapshot_id: str | None = None
    branch_id: str | None = None


class StepRef(Strict):
    revision: int = Field(ge=1)
    step_id: str = Field(min_length=1, max_length=64)


class ExecuteBody(StepRef):
    consent_token: str = Field(pattern="^[0-9a-f]{64}$")


class CancelBody(Strict):
    revision: int = Field(ge=1)


@router.get("/mindmaps/sample")
def sample():
    return sample_payload()


@course_router.post("/jobs")
def create(cid: str, body: JobCreate, request: Request, db=Depends(get_db)):
    if not body.sources:
        from app.errors import ApiError
        raise ApiError(400, "INVALID_INPUT", "请至少选择一份资料")
    return create_job(db, cid, request.state.session_id, body)


@course_router.get("/jobs/{jid}")
def read_job(cid: str, jid: str, request: Request, db=Depends(get_db)):
    return get_job(db, cid, request.state.session_id, jid)


@course_router.post("/jobs/{jid}/preview")
def preview(cid: str, jid: str, body: StepRef, request: Request, db=Depends(get_db)):
    return preview_job(request, db, cid, jid, body.revision, body.step_id)


@course_router.post("/jobs/{jid}/execute", status_code=202)
def execute(cid: str, jid: str, body: ExecuteBody, request: Request, db=Depends(get_db)):
    return execute_job(request, db, cid, jid, body.revision, body.step_id, body.consent_token)


@course_router.post("/jobs/{jid}/cancel")
def cancel(cid: str, jid: str, body: CancelBody, request: Request, db=Depends(get_db)):
    return cancel_job(db, cid, request.state.session_id, jid, body.revision)


@course_router.get("/snapshots")
def snapshots(cid: str, request: Request, db=Depends(get_db)):
    return {"items": list_snapshots(db, cid, request.state.session_id)}


@course_router.get("/snapshots/{sid}")
def snapshot(cid: str, sid: str, request: Request, db=Depends(get_db)):
    return get_snapshot(db, cid, request.state.session_id, sid)


@course_router.get("/snapshots/{sid}/export")
def export_snapshot(
    cid: str, sid: str, request: Request, db=Depends(get_db),
    format: Literal["json", "markdown"] = Query("json"),
    quotes: bool = Query(False),
):
    payload = get_snapshot(db, cid, request.state.session_id, sid)
    title = next((node["title"] for node in payload["nodes"] if node["id"] == payload["root_id"]), "mindmap")
    if format == "markdown":
        body = export_markdown(payload, title)
        filename = safe_filename(title, "md")
        media = "text/markdown; charset=utf-8"
    else:
        body = export_json(payload, include_quotes=quotes)
        filename = safe_filename(title, "json")
        media = "application/json; charset=utf-8"
    ascii_name = filename.encode("ascii", "ignore").decode() or ("mindmap.md" if format == "markdown" else "mindmap.json")
    return Response(body, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "no-store",
    })
