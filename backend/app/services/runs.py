"""Run transitions. The request owns the transaction, including replay and progress."""

import json
import sqlite3
from uuid import uuid4

from app.errors import ApiError
from app.services import challenge, questions
from app.services.planner import ranked_steps


def load(db: sqlite3.Connection, cid: str, rid: str, *, history: bool = False) -> dict:
    row = db.execute(
        """SELECT r.*,c.revision AS course_revision FROM runs r JOIN courses c ON c.id=r.course_id
           WHERE r.course_id=? AND r.id=?""", (cid, rid),
    ).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "找不到本课程的路线")
    if not history and row["revision"] != row["course_revision"]:
        raise ApiError(409, "STALE_REVISION", "课程版本已更新，请重新开始")
    run = dict(row)
    run["steps"] = json.loads(run.pop("steps_json"))
    return run


def public(run: dict) -> dict:
    steps = run["steps"]
    return {
        **{k: run[k] for k in ("id", "revision", "state", "cursor", "current_question_id", "next_action")},
        "steps": [{k: step[k] for k in ("concept_id", "label", "reason", "state")} for step in steps],
        "has_retest": run["next_action"] == "review" and steps[run["cursor"]]["variant"] is not None,
    }


def create(db: sqlite3.Connection, cid: str, revision: int, minutes: int, now: str) -> dict:
    questions.check_revision(db, cid, revision)
    steps = ranked_steps(db, cid)[:1 if minutes == 5 else 3]
    if not steps:
        raise ApiError(422, "NO_PRACTICE", "没有可练习的概念，请确认资料并录入可判分的题目")
    steps[0]["state"] = "learning"
    rid = uuid4().hex
    db.execute(
        """INSERT INTO runs (id,course_id,revision,minutes,steps_json,current_question_id,created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (rid, cid, revision, minutes, json.dumps(steps, ensure_ascii=False), steps[0]["initial"], now),
    )
    return public(load(db, cid, rid))


def _save(db: sqlite3.Connection, run: dict) -> None:
    db.execute(
        """UPDATE runs SET steps_json=?,cursor=?,state=?,current_question_id=?,next_action=?,
           last_attempt_id=?,finished_at=? WHERE id=? AND course_id=?""",
        (json.dumps(run["steps"], ensure_ascii=False), run["cursor"], run["state"],
         run["current_question_id"], run["next_action"], run["last_attempt_id"], run["finished_at"],
         run["id"], run["course_id"]),
    )


def _question(db: sqlite3.Connection, run: dict) -> sqlite3.Row:
    step = run["steps"][run["cursor"]]
    q = db.execute(
        """SELECT q.* FROM questions q JOIN concepts c ON c.id=q.concept_id
           WHERE c.course_id=? AND c.id=? AND q.id=?""",
        (run["course_id"], step["concept_id"], run["current_question_id"]),
    ).fetchone()
    if not q:
        raise ApiError(409, "STALE_REVISION", "题目已变更，请重新开始")
    return q


def _feedback(db: sqlite3.Connection, run: dict, q: sqlite3.Row) -> dict:
    attempt = db.execute(
        "SELECT id,choice_id,correct FROM attempts WHERE id=? AND run_id=? AND question_id=?",
        (run["last_attempt_id"], run["id"], q["id"]),
    ).fetchone()
    choices = {item["id"]: item for item in json.loads(q["choices_json"])}
    answer = choices[q["answer_id"]]
    prefix = "按录入答案比对：" if q["validator"] == "key" else ""
    return dict(question_id=q["id"], prompt=q["prompt"], choice_id=attempt["choice_id"],
                choice_text=choices[attempt["choice_id"]]["text"],
                correct=bool(attempt["correct"]), answer_id=answer["id"], answer_text=answer["text"],
                explanation=prefix + q["explanation"], evidence_ids=json.loads(q["evidence_ids_json"]),
                trace=questions.trace(q), challenge=challenge.pending(db, attempt["id"]))


def current(db: sqlite3.Connection, cid: str, rid: str) -> dict:
    run = load(db, cid, rid)
    question, feedback = None, None
    if run["state"] == "active":
        q = _question(db, run)
        if run["next_action"] == "answer":
            question = dict(id=q["id"], prompt=q["prompt"], choices=json.loads(q["choices_json"]),
                            phase="retest" if q["variant_of"] else "initial")
        else:
            feedback = _feedback(db, run, q)
    return dict(run=public(run), question=question, last_feedback=feedback)


def _conflict() -> ApiError:
    return ApiError(409, "RUN_STATE_CHANGED", "路线已变化，请刷新并查看当前题目")


def attempt(db: sqlite3.Connection, cid: str, rid: str, *, question_id: str, choice_id: str,
            confidence: str, revision: int, now: str) -> dict:
    run = load(db, cid, rid)
    questions.check_revision(db, cid, revision)
    if run["next_action"] != "answer" or run["current_question_id"] != question_id:
        raise _conflict()
    q = _question(db, run)
    if choice_id not in {item["id"] for item in json.loads(q["choices_json"])}:
        raise ApiError(422, "INVALID_CHOICE", "选项不属于当前题目")
    correct = q["answer_id"] == choice_id
    phase = "retest" if q["variant_of"] else "initial"
    sequence = db.execute("SELECT COUNT(*)+1 FROM attempts WHERE run_id=?", (rid,)).fetchone()[0]
    attempt_id = uuid4().hex
    db.execute(
        """INSERT INTO attempts (id,run_id,question_id,choice_id,confidence,correct,phase,sequence,created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (attempt_id, rid, question_id, choice_id, confidence, correct, phase, sequence, now),
    )
    state = "needs_review"
    if correct:
        state = "retested" if phase == "retest" else "passed"
    db.execute(
        """INSERT INTO progress
           (id,course_id,concept_id,state,last_wrong_at,last_confidence,updated_at)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(course_id,concept_id) DO UPDATE SET state=excluded.state,
             last_wrong_at=COALESCE(excluded.last_wrong_at,progress.last_wrong_at),
             last_confidence=excluded.last_confidence,updated_at=excluded.updated_at""",
        (uuid4().hex, cid, q["concept_id"], state, None if correct else now, confidence, now),
    )
    review = not correct and phase == "initial"
    if review and confidence == "high":
        challenge.create(db, cid, attempt_id, q, now)
    run["steps"][run["cursor"]]["state"] = state
    run.update(last_attempt_id=attempt_id, next_action="review" if review else "advance")
    _save(db, run)
    return dict(run=public(run), feedback=_feedback(db, run, q))


def challenge_answer(db: sqlite3.Connection, cid: str, rid: str, **data) -> dict:
    run = load(db, cid, rid)
    if run["next_action"] != "review":
        raise _conflict()
    result = challenge.submit(db, run["last_attempt_id"], **data)
    return dict(run=public(run), **result)


def advance(db: sqlite3.Connection, cid: str, rid: str, *, expected_cursor: int,
            after_question_id: str, now: str) -> dict:
    run = load(db, cid, rid)
    if (run["next_action"] not in ("review", "advance") or expected_cursor != run["cursor"]
            or after_question_id != run["current_question_id"]):
        raise _conflict()
    steps = run["steps"]
    step = steps[expected_cursor]
    run["last_attempt_id"] = None
    if run["next_action"] == "review" and step["variant"]:
        run.update(current_question_id=step["variant"], next_action="answer")
    elif expected_cursor + 1 < len(steps):
        target = steps[expected_cursor + 1]
        target["state"] = "learning"
        run.update(cursor=expected_cursor + 1, current_question_id=target["initial"], next_action="answer")
    else:
        run.update(state="finished", finished_at=now, current_question_id=None, next_action="summary")
    _save(db, run)
    return public(run)
