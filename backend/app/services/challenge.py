"""Optional error-spotting exercise. Only the reviewed initial stack question qualifies."""

import json
import sqlite3
from uuid import uuid4

from app.errors import ApiError
from app.services.search import evidence


def create(db: sqlite3.Connection, cid: str, attempt_id: str, question: sqlite3.Row, now: str) -> None:
    if question["validator"] != "simulator" or question["family"] != "stack" or question["variant_of"]:
        return
    ids = json.loads(question["evidence_ids_json"])
    accepted = []
    for eid in ids:
        record = evidence(db, cid, eid)
        if record["role"] == "textbook" and "后进先出" in record["quote"]:
            accepted.append(eid)
    if not accepted:
        return
    options = [{"id": "A", "text": "最后压入 8，所以先弹出 8"},
               {"id": "B", "text": "栈后进先出，所以先弹出 2"}]
    db.execute(
        """INSERT INTO challenges
           (id,attempt_id,options_json,answer_id,evidence_ids_json,accepted_ids_json,created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (uuid4().hex, attempt_id, json.dumps(options, ensure_ascii=False), "B",
         json.dumps(ids), json.dumps(accepted), now),
    )


def pending(db: sqlite3.Connection, attempt_id: str) -> dict | None:
    row = db.execute(
        "SELECT * FROM challenges WHERE attempt_id=? AND answered_at IS NULL", (attempt_id,),
    ).fetchone()
    if not row:
        return None
    return dict(id=row["id"], options=json.loads(row["options_json"]),
                evidence_ids=json.loads(row["evidence_ids_json"]))


def submit(db: sqlite3.Connection, attempt_id: str, challenge_id: str,
           option_id: str, evidence_id: str, now: str) -> dict:
    row = db.execute(
        "SELECT * FROM challenges WHERE id=? AND attempt_id=?", (challenge_id, attempt_id),
    ).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "找不到本题的挑战")
    if row["answered_at"]:
        raise ApiError(409, "ALREADY_ANSWERED", "已提交过本次挑战")
    if option_id not in {o["id"] for o in json.loads(row["options_json"])}:
        raise ApiError(422, "INVALID_CHOICE", "请选择一个有效选项")
    if evidence_id not in json.loads(row["evidence_ids_json"]):
        raise ApiError(422, "INVALID_EVIDENCE", "请选择本次挑战提供的证据")
    errors = []
    if option_id != row["answer_id"]:
        errors.append("选项不对，B 才是错误说法。")
    if evidence_id not in json.loads(row["accepted_ids_json"]):
        errors.append("证据不匹配，请核对教材中栈的定义。")
    reason = ("".join(errors) or "判断正确。") + "栈后进先出，最后压入的 8 先弹出。"
    db.execute(
        "UPDATE challenges SET option_id=?,evidence_id=?,correct=?,reason=?,answered_at=? WHERE id=?",
        (option_id, evidence_id, not errors, reason, now, challenge_id),
    )
    return dict(correct=not errors, reason=reason)
