import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.db import get_db
from app.services import graph, question_drafts, questions, report, runs
from app.services.session import utc_text

router = APIRouter(prefix="/courses/{cid}")
DB = Annotated[sqlite3.Connection, Depends(get_db)]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Choice(Input):
    id: Identifier
    text: Text


class QuestionInput(Input):
    revision: int
    concept_id: Identifier
    prompt: Text
    choices: list[Choice]
    answer_id: Identifier
    evidence_ids: list[Identifier] = Field(max_length=50)
    explanation: Text
    variant_of: Identifier | None = None


class QuestionCreated(BaseModel):
    id: str
    revision: int


class RunInput(Input):
    minutes: Literal[5, 15]
    revision: int


class AttemptInput(Input):
    revision: int
    question_id: Identifier
    choice_id: Identifier
    confidence: Literal["high", "low"]


class ChallengeInput(Input):
    challenge_id: Identifier
    option_id: Identifier
    evidence_id: Identifier


class NextInput(Input):
    expected_cursor: int
    after_question_id: Identifier


class MapNode(BaseModel):
    id: str
    layer: Literal["concept", "scope", "practice"]
    label: str
    state: Literal["neutral", "conflict", "unseen", "needs_review", "passed", "retested"]
    concept_id: str
    evidence_id: str | None


class MapEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: Literal["scope", "practice"]
    state: Literal["normal", "broken", "repaired"]


class WarningItem(BaseModel):
    label: str
    evidence_ids: list[str]


class ConceptMap(BaseModel):
    revision: int
    nodes: list[MapNode]
    edges: list[MapEdge]
    warnings: list[WarningItem]


class Station(BaseModel):
    concept_id: str
    label: str


class Step(Station):
    reason: Literal["confident_wrong", "wrong", "required", "unseen", "revisit"]
    state: Literal["pending", "learning", "passed", "retested", "needs_review"]


class Run(BaseModel):
    id: str
    revision: int
    state: Literal["active", "finished"]
    cursor: int
    steps: list[Step]
    current_question_id: str | None
    next_action: Literal["answer", "review", "advance", "summary"]
    has_retest: bool


class Question(BaseModel):
    id: str
    prompt: str
    choices: list[Choice]
    phase: Literal["initial", "retest"]


class Challenge(BaseModel):
    id: str
    options: list[Choice]
    evidence_ids: list[str]


class Feedback(BaseModel):
    question_id: str
    prompt: str
    choice_id: str
    choice_text: str
    correct: bool
    answer_id: str
    answer_text: str
    explanation: str
    evidence_ids: list[str]
    trace: list[str]
    challenge: Challenge | None


class Current(BaseModel):
    run: Run
    question: Question | None
    last_feedback: Feedback | None


class AttemptResult(BaseModel):
    run: Run
    feedback: Feedback


class ChallengeResult(BaseModel):
    correct: bool
    reason: str
    run: Run


class Report(BaseModel):
    state: Literal["active", "finished"]
    stale: bool
    attempt_count: int
    first_correct: int
    retested_count: int
    needs_review: list[Station]
    unresolved: list[WarningItem]
    next_concept_id: str | None


# T10: Question draft models
class QuestionDraftInput(Input):
    revision: int
    concept_ids: list[Identifier] = Field(min_length=1, max_length=50)


class QuestionChoice(BaseModel):
    id: str
    text: str


class QuestionDetail(BaseModel):
    prompt: str
    choices: list[QuestionChoice]
    answer_id: str
    explanation: str


class QuestionPair(BaseModel):
    concept_id: str
    pair_id: str
    title: str
    evidence_ids: list[str]
    initial: QuestionDetail
    variant: QuestionDetail


class SkippedConcept(BaseModel):
    concept_id: str
    reason: Literal[
        "INSUFFICIENT_EVIDENCE", "AMBIGUOUS", "NO_DISTRACTOR",
        "ALREADY_PAIRED", "EXISTING_QUESTION", "OUT_OF_SCOPE"
    ]


class QuestionDraftResult(BaseModel):
    revision: int
    pairs: list[QuestionPair]
    skipped: list[SkippedConcept]


class QuestionPairConfirmInput(Input):
    revision: int
    concept_id: Identifier
    pair_id: Identifier


class QuestionPairConfirmed(BaseModel):
    revision: int
    concept_id: str
    pair_id: str
    initial_id: str
    variant_id: str


@router.post("/questions", status_code=201, response_model=QuestionCreated)
def add_question(cid: str, body: QuestionInput, request: Request, db: DB):
    return questions.add_question(db, cid, **body.model_dump(), now=utc_text(request.app.state.clock()))


@router.get("/map", response_model=ConceptMap)
def concept_map(cid: str, db: DB):
    return graph.concept_map(db, cid)


@router.post("/runs", status_code=201, response_model=Run)
def create_run(cid: str, body: RunInput, request: Request, db: DB):
    return runs.create(db, cid, **body.model_dump(), now=utc_text(request.app.state.clock()))


@router.get("/runs/{rid}", response_model=Run)
def get_run(cid: str, rid: str, db: DB):
    return runs.public(runs.load(db, cid, rid, history=True))


@router.get("/runs/{rid}/current", response_model=Current)
def current(cid: str, rid: str, db: DB):
    return runs.current(db, cid, rid)


@router.post("/runs/{rid}/attempts", response_model=AttemptResult)
def submit_attempt(cid: str, rid: str, body: AttemptInput, request: Request, db: DB):
    return runs.attempt(db, cid, rid, **body.model_dump(), now=utc_text(request.app.state.clock()))


@router.post("/runs/{rid}/challenge", response_model=ChallengeResult)
def submit_challenge(cid: str, rid: str, body: ChallengeInput, request: Request, db: DB):
    return runs.challenge_answer(db, cid, rid, **body.model_dump(), now=utc_text(request.app.state.clock()))


@router.post("/runs/{rid}/next", response_model=Run)
def next_step(cid: str, rid: str, body: NextInput, request: Request, db: DB):
    return runs.advance(db, cid, rid, **body.model_dump(), now=utc_text(request.app.state.clock()))


@router.get("/runs/{rid}/report", response_model=Report)
def get_report(cid: str, rid: str, db: DB):
    return report.report(db, cid, rid)


# T10: Question draft preview (read-only)
@router.post("/question-drafts", response_model=QuestionDraftResult)
def preview_question_drafts(cid: str, body: QuestionDraftInput, db: DB):
    """Preview question pairs for confirmed concepts without modifying database."""
    return question_drafts.generate_drafts(db, cid, body.concept_ids)


# T10: Question pair confirmation
@router.post("/question-pairs", status_code=201, response_model=QuestionPairConfirmed)
def confirm_question_pair(cid: str, body: QuestionPairConfirmInput, request: Request, db: DB):
    """Confirm and save a question pair atomically."""
    return question_drafts.confirm_pair(
        db, cid, body.revision, body.concept_id, body.pair_id,
        now=utc_text(request.app.state.clock()),
    )
