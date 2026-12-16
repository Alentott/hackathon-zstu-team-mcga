import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.ask import AskUsage
from app.db import get_db
from app.services.alignment import confirm
from app.services.consent import RemotePreview
from app.services.remote_alignment import suggest as suggest_links
from app.services.ingest import bump, revision

router = APIRouter(prefix="/courses/{cid}")
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class AlignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int
    section: Name
    allow_remote: bool = False
    consent_token: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class Link(BaseModel):
    span_id: str
    kind: Literal["definition", "scope", "practice"]
    scope_tag: Literal["required", "understand", "excluded", "included", "optional", "unknown"] | None = None


class ConceptRequest(BaseModel):
    revision: int
    title: Name
    aliases: list[Name] = Field(default_factory=list, max_length=30)
    links: list[Link] = Field(min_length=1)


class Candidate(BaseModel):
    title: str
    links: list[Link]
    origin: Literal["rule", "manual", "model"]


class AlignmentResult(BaseModel):
    revision: int
    candidates: list[Candidate]
    notice: str
    usage: AskUsage
    cache: Literal["hit", "miss", "bypass"]
    remote_preview: RemotePreview | None = None


class ConceptCreated(BaseModel):
    id: str
    revision: int


@router.post("/align", response_model=AlignmentResult)
def suggest(cid: str, body: AlignmentRequest, request: Request, db: sqlite3.Connection = Depends(get_db)):
    revision(db, cid, body.revision)
    return suggest_links(request, db, cid, body)


@router.post("/concepts", status_code=201, response_model=ConceptCreated)
def create_concept(cid: str, body: ConceptRequest, db: sqlite3.Connection = Depends(get_db)):
    revision(db, cid, body.revision)
    concept_id = confirm(db, cid, body.title, body.aliases, [link.model_dump() for link in body.links])
    return {"id": concept_id, "revision": bump(db, cid)}
