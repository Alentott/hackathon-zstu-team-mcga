import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api.ask import Evidence
from app.db import get_db
from app.errors import ApiError
from app.repositories.files import file_path
from app.services.ingest import bump, ingest, revision as course_revision, sources
from app.services.pdf_extract import MAX_BYTES
from app.services.search import evidence, search

router = APIRouter(prefix="/courses/{cid}")
Role = Literal["textbook", "slides", "exercise"]


class PageLabel(BaseModel):
    printed_label: str | None = Field(max_length=64)
    revision: int


class Source(BaseModel):
    id: str
    name: str
    role: Role
    kind: Literal["pdf", "text"]
    version: int
    page_count: int
    empty_ordinals: list[int]


class SourceList(BaseModel):
    items: list[Source]


class PageWarning(BaseModel):
    ordinal: int
    code: str


class UploadResult(BaseModel):
    source: Source
    revision: int
    deduplicated: bool
    warnings: list[PageWarning]


class SearchResult(BaseModel):
    revision: int
    items: list[Evidence]


@router.get("/sources", response_model=SourceList)
def list_sources(cid: str, db: sqlite3.Connection = Depends(get_db)):
    return {"items": sources(db, cid)}


def _read_limited(file: UploadFile) -> bytes:
    result = bytearray()
    while chunk := file.file.read(64 * 1024):
        if len(result) + len(chunk) > MAX_BYTES:
            raise ApiError(413, "SOURCE_TOO_LARGE", "文件不能超过 10 MiB")
        result.extend(chunk)
    return bytes(result)


@router.post("/sources", status_code=201, response_model=UploadResult, responses={200: {"model": UploadResult}})
def create_source(
    cid: str, request: Request, response: Response, role: Role = Form(),
    file: UploadFile | None = File(None), text: str | None = Form(None),
    name: str | None = Form(None, max_length=200), replace_id: str | None = Form(None),
    revision: int | None = Form(None, ge=1),
    db: sqlite3.Connection = Depends(get_db),
):
    settings = request.app.state.settings
    if settings.app_mode == "public":
        raise ApiError(403, "DEMO_ONLY", "公网仅开放样课")
    if revision is not None:
        course_revision(db, cid, revision)
    if (file is None) == (text is None):
        raise ApiError(400, "INVALID_INPUT", "请选择上传文件或粘贴练习，不能同时提交")
    display = (name or (file.filename if file else "练习") or "资料").replace("\\", "/")
    display = display.split("/")[-1].strip()[:200] or "资料"
    result = ingest(db, cid, settings.data_dir, role, display,
                    _read_limited(file) if file is not None else text, replace_id,
                    engine=settings.retrieval_engine, filename=file.filename if file else None)
    if result["deduplicated"]:
        response.status_code = 200
    return result


@router.patch("/sources/{sid}/pages/{ordinal}", response_model=PageLabel)
def update_page(cid: str, sid: str, ordinal: int, body: PageLabel, db: sqlite3.Connection = Depends(get_db)):
    course_revision(db, cid, body.revision)
    updated = db.execute(
        """UPDATE pages SET printed_label=? WHERE ordinal=? AND source_id IN
           (SELECT id FROM sources WHERE id=? AND course_id=? AND kind='pdf' AND superseded_at IS NULL)""",
        (body.printed_label, ordinal, sid, cid),
    )
    if updated.rowcount != 1:
        raise ApiError(404, "PAGE_NOT_FOUND", "PDF 页面不存在")
    return {"revision": bump(db, cid), "printed_label": body.printed_label}


@router.get("/sources/{sid}/file", response_class=FileResponse,
            responses={200: {"content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}}})
def source_file(cid: str, sid: str, request: Request, db: sqlite3.Connection = Depends(get_db)):
    row = db.execute(
        """SELECT storage_key FROM sources
           WHERE id=? AND course_id=? AND kind='pdf' AND superseded_at IS NULL""", (sid, cid),
    ).fetchone()
    if not row:
        raise ApiError(404, "SOURCE_NOT_FOUND", "PDF 不存在")
    path = file_path(request.app.state.settings.data_dir, row["storage_key"])
    if not path.is_file():
        raise ApiError(404, "SOURCE_NOT_FOUND", "PDF 不存在")
    return FileResponse(path, media_type="application/pdf", headers={"Cache-Control": "private,no-store"})


@router.get("/search", response_model=SearchResult)
def search_course(
    request: Request, cid: str, q: str = Query(max_length=500), role: Role | None = None,
    limit: int = Query(4, ge=1, le=12), db: sqlite3.Connection = Depends(get_db),
):
    # Same configuration source as the upload route (app Settings, not the
    # process environment): re-read per request so two apps never share a mode.
    engine = request.app.state.settings.retrieval_engine
    return {"revision": course_revision(db, cid), "items": search(db, cid, q, role, limit, engine)}


@router.get("/evidence/{eid}", response_model=Evidence)
def get_evidence(cid: str, eid: str, db: sqlite3.Connection = Depends(get_db)):
    return evidence(db, cid, eid)
