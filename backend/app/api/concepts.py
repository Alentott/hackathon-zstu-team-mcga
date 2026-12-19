import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.ask import AskUsage, Evidence
from app.db import get_db
from app.services.alignment import confirm
from app.services.consent import RemotePreview
from app.services.remote_alignment import suggest as suggest_links
from app.services.ingest import bump, revision
from app.services.retrieval.discovery import discover_candidates
from app.services.retrieval.normalize import match_key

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


# T09: Discovery request/response models
class DiscoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int
    source_id: str
    offset: int = Field(default=0, ge=0)


class DiscoverySection(BaseModel):
    path: list[str]
    label: str


class ConfirmedCandidate(BaseModel):
    candidate_id: str
    concept_id: str


class CandidateDetail(BaseModel):
    candidate_id: str
    title: str
    aliases: list[str]
    section_path: list[str]
    reason: str
    evidence: list[Evidence]
    already_confirmed: bool


class DiscoverResult(BaseModel):
    revision: int
    source_id: str
    source_version: int
    sections: list[DiscoverySection]
    candidates: list[CandidateDetail]
    warnings: list[str]
    total: int
    truncated: bool


# T09: Batch confirm request/response models
class BatchConfirmItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    candidate_id: str


class BatchConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int
    source_id: str
    items: list[BatchConfirmItem] = Field(min_length=1, max_length=50)


class BatchConfirmResult(BaseModel):
    revision: int
    created_count: int
    mapping: list[ConfirmedCandidate]


@router.post("/align", response_model=AlignmentResult)
def suggest(cid: str, body: AlignmentRequest, request: Request, db: sqlite3.Connection = Depends(get_db)):
    revision(db, cid, body.revision)
    return suggest_links(request, db, cid, body)


@router.post("/concepts", status_code=201, response_model=ConceptCreated)
def create_concept(cid: str, body: ConceptRequest, db: sqlite3.Connection = Depends(get_db)):
    revision(db, cid, body.revision)
    concept_id = confirm(db, cid, body.title, body.aliases, [link.model_dump() for link in body.links])
    return {"id": concept_id, "revision": bump(db, cid)}


# T09: Automatic knowledge point discovery endpoint
@router.post("/discover", response_model=DiscoverResult)
def discover(cid: str, body: DiscoverRequest, db: sqlite3.Connection = Depends(get_db)):
    """Discover candidate knowledge points from a textbook source.

    This is a read-only operation that does not modify any data or bump revision.
    It extracts definition blocks, validates them against anti-false-positive rules,
    and returns candidates with their evidence for user confirmation.
    """
    revision(db, cid, body.revision)
    result = discover_candidates(db, cid, body.source_id, offset=body.offset)
    return result


# T09: Batch confirmation endpoint
@router.post("/concepts/batch", response_model=BatchConfirmResult)
def batch_confirm(cid: str, body: BatchConfirmRequest, db: sqlite3.Connection = Depends(get_db)):
    """Confirm multiple candidate knowledge points atomically.

    All items are validated before any are committed. If any item fails validation,
    the entire batch is rejected with no changes to concepts or links.

    Validation includes:
    - Revision check (must match current course revision)
    - Source validity (must be active textbook in this course)
    - Candidate verification (re-compute from scratch to prevent spoofing)
    - No duplicate titles or already-confirmed concepts with same name
    - Evidence integrity (all spans must exist and be valid)

    On success, creates concepts and links atomically, bumps revision once.
    On failure, zero concepts created, zero links created, revision unchanged.
    """
    from app.errors import ApiError

    # Resolve every candidate once from the same revision.
    revision(db, cid, body.revision)
    discovered = discover_candidates(db, cid, body.source_id, max_candidates=None)
    ordered = {c["candidate_id"]: c for c in discovered["candidates"]}

    # Validate the entire selection before any write.
    items_to_confirm = []
    seen_candidate_ids = set()
    seen_titles = set()

    for item in body.items:
        candidate_id = item.candidate_id

        # Check for duplicate candidate IDs in request
        if candidate_id in seen_candidate_ids:
            raise ApiError(422, "DUPLICATE_CANDIDATE_ID", f"重复的候选ID: {candidate_id}")
        seen_candidate_ids.add(candidate_id)

        candidate = ordered.get(candidate_id)
        if candidate is None:
            raise ApiError(422, "INVALID_CANDIDATE", f"候选验证失败: {candidate_id}")

        # Check for duplicate titles in this batch
        title_key = match_key(candidate["title"])
        if title_key in seen_titles:
            raise ApiError(422, "DUPLICATE_TITLE", f"重复的概念标题: {candidate['title']}")
        seen_titles.add(title_key)

        # Check if already confirmed
        if candidate["already_confirmed"]:
            raise ApiError(409, "CONCEPT_ALREADY_CONFIRMED", f"概念 '{candidate['title']}' 已确认")

        items_to_confirm.append((candidate_id, candidate))

    # Confirm in textbook order inside the shared request transaction.
    mapping = []
    positions = {key: index for index, key in enumerate(ordered)}
    items_to_confirm.sort(key=lambda pair: positions[pair[0]])
    for candidate_id, candidate in items_to_confirm:
        # Build links from evidence
        links = []
        for ev in candidate["evidence"]:
            links.append({
                "span_id": ev["id"],
                "kind": "definition",
                "scope_tag": None,
            })

        # Call alignment.confirm for each candidate
        concept_id = confirm(
            db, cid, candidate["title"], candidate["aliases"], links
        )
        mapping.append({
            "candidate_id": candidate_id,
            "concept_id": concept_id,
        })

    # Bump revision once after all confirms succeed
    new_revision = bump(db, cid)

    return {
        "revision": new_revision,
        "created_count": len(mapping),
        "mapping": mapping,
    }
