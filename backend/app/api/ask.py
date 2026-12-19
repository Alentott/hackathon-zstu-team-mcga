import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_db
from app.errors import ApiError
from app.services.consent import RemotePreview, consent
from app.services.ingest import revision
from app.services.meter import usage_for_course
from app.services.model_execution import available
from app.services.router import decide, route

router = APIRouter()


class AskInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    revision: int = Field(ge=1)
    concept_id: str | None = Field(default=None, min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=500, pattern=r"^[^\x00]*$")
    intent: Literal["source", "explain", "compare", "scope"]
    allow_remote: bool = False
    consent_token: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class Evidence(BaseModel):
    id: str
    source_id: str
    name: str
    role: Literal["textbook", "slides", "exercise"]
    version: int
    ordinal: int
    pdf_page: int | None
    printed_label: str | None
    start: int
    end: int
    quote: str


class Claim(BaseModel):
    text: str
    kind: Literal["quote", "derived"]
    evidence_ids: list[str] = Field(min_length=1)
    conditions: list[str]


class Counts(BaseModel):
    calls: int
    input_total: int | None
    cached_input: int | None
    output_total: int | None


class AskUsage(Counts):
    usage_state: Literal["known", "unknown"]


class LectureDiagnosis(BaseModel):
    outcome: Literal["rejected", "insufficient"]
    reason_code: Literal[
        "empty_body", "too_long", "json_invalid", "duplicate_key", "root_not_object",
        "schema_invalid", "unsupported_status", "claim_count_mismatch",
        "unknown_evidence", "duplicate_evidence", "missing_evidence", "invalid_role",
        "unsafe_text", "condition_mismatch", "restatement_unverified", "model_insufficient",
    ]
    claim_index: int | None = None
    parser_mode: Literal["raw", "bom", "fenced"] | None = None
    expected_count: int | None = None
    actual_count: int | None = None


class AskResult(BaseModel):
    remote_preview: RemotePreview | None = None
    request_id: str
    status: Literal["quoted", "derived", "conflict", "insufficient", "unavailable"]
    claims: list[Claim]
    evidence: list[Evidence]
    notice: str
    route_reason: str
    cache: Literal["hit", "miss", "bypass"]
    usage: AskUsage
    diagnosis: LectureDiagnosis | None = None


class Totals(Counts):
    unknown_calls: int
    estimated_cost: float | None
    unit: str | None


class StageTotals(Totals):
    stage: str


class RecentCall(BaseModel):
    usage_state: str
    input_total: int | None
    cached_input: int | None
    output_total: int | None
    provider_request_id: str | None
    stage: str
    model: str
    latency_ms: int
    route_reason: str
    status: str


class Usage(BaseModel):
    totals: Totals
    by_stage: list[StageTotals]
    recent: list[RecentCall]


@router.post("/courses/{cid}/ask")
def ask(cid: str, body: AskInput, request: Request, db: sqlite3.Connection = Depends(get_db)) -> AskResult:
    revision(db, cid, body.revision)
    if body.concept_id is not None and not db.execute(
        "SELECT 1 FROM concepts WHERE course_id=? AND id=? AND state='confirmed'", (cid, body.concept_id)
    ).fetchone():
        raise ApiError(404, "CONCEPT_NOT_FOUND", "概念不存在或尚未确认")
    state = request.app.state
    preview = None
    decision = None
    with state.models.lease() as (settings, gateway, nonce):
        if available(settings, gateway) and body.intent in ("explain", "compare"):
            decision = decide(db, cid, body.question, body.intent, engine=settings.retrieval_engine)
            if decision.route_reason == "textbook" and decision.evidence:
                preview = consent(request, cid, settings, nonce, body, decision.evidence, 2)
            elif body.allow_remote and settings.app_mode != "test" and body.consent_token:
                raise ApiError(409, "PREVIEW_CHANGED", "可用依据已变化，请重新查证")
        result, cache, usage, diagnosis = route(
            db, cid, request.state.session_id, body, request.state.request_id,
            settings, state.clock(), gateway, decision=decision,
        )
    # Network attempts release the write lock. Never serve a superseded result.
    revision(db, cid, body.revision)
    return AskResult(request_id=request.state.request_id, cache=cache, usage=usage,
                     remote_preview=preview, diagnosis=diagnosis, **vars(result))


@router.get("/courses/{cid}/usage")
def usage(cid: str, db: sqlite3.Connection = Depends(get_db)) -> Usage:
    return Usage(**usage_for_course(db, cid))
