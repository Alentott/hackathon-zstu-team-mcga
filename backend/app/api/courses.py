import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_db
from app.errors import ApiError
from app.repositories import courses
from app.services.session import open_session, utc_text

router = APIRouter()


class SessionInfo(BaseModel):
    csrf_token: str
    expires_at: str
    generation_available: bool
    can_manage_models: bool
    provider: str | None


class CourseInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=80, pattern=r"^[^\x00]*$")
    mode: Literal["custom", "demo"]


class Course(CourseInput):
    id: str
    revision: int


class CourseList(BaseModel):
    items: list[Course]


@router.post("/session")
def session(request: Request, response: Response, db: sqlite3.Connection = Depends(get_db)) -> SessionInfo:
    return SessionInfo(**open_session(request, response, db))


@router.get("/courses")
def list_courses(request: Request, db: sqlite3.Connection = Depends(get_db)) -> CourseList:
    rows = courses.list_courses(db, request.state.session_id)
    return CourseList(items=[Course(**dict(row)) for row in rows])


@router.post("/courses", status_code=201)
def create_course(body: CourseInput, request: Request, db: sqlite3.Connection = Depends(get_db)) -> Course:
    cid = courses.insert_course(db, request.state.session_id, body.title, body.mode,
                                utc_text(request.app.state.clock()))
    if body.mode == "demo":
        try:
            from app.services.demo import seed_demo
        except ModuleNotFoundError as exc:
            if exc.name != "app.services.demo":
                raise
            raise ApiError(503, "DEMO_NOT_READY", "样课尚未就绪") from None
        seed_demo(db, cid, request.app.state.settings.data_dir)
        db.execute("UPDATE courses SET revision=1 WHERE id=?", (cid,))
    request.state.created_course_id = cid
    return Course(id=cid, title=body.title, mode=body.mode, revision=1)


@router.delete("/courses/{cid}", status_code=204)
def delete_course(cid: str, request: Request, db: sqlite3.Connection = Depends(get_db)) -> Response:
    courses.delete_course(db, request.state.session_id, cid, request.app.state.settings.data_dir)
    return Response(status_code=204)
