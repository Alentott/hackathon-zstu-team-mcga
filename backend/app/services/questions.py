"""Server-only question bank and validation of manually confirmed questions."""

import json
import sqlite3
from dataclasses import dataclass
from uuid import uuid4

from app.errors import ApiError
from app.services.search import evidence
from app.services.simulator import simulate


@dataclass(frozen=True)
class Exercise:
    prompt: str
    choices: tuple[str, ...]
    answer: str
    explanation: str
    kind: str
    values: tuple[int, ...]
    read_twice: bool = False

    def steps(self) -> list[dict]:
        put, remove, read = ("push", "pop", "peek") if self.kind == "stack" else ("enqueue", "dequeue", "front")
        operations = [{"op": put, "value": v} for v in self.values]
        operations.extend([{"op": read}, {"op": read}] if self.read_twice else [{"op": remove}])
        return simulate(self.kind, operations)


_BANK = {
    "stack": (
        Exercise("空栈依次压入 2、5、8，首次弹出返回什么？", ("2", "8", "5"), "8",
                 "栈后进先出，最后压入的 8 先弹出。", "stack", (2, 5, 8)),
        Exercise("空栈依次压入 3、6、1，首次弹出返回什么？", ("6", "3", "1"), "1",
                 "最后压入的是 1，因此先弹出 1。", "stack", (3, 6, 1)),
    ),
    "queue": (
        Exercise("普通空队列依次入队 2、5、8，首次出队返回什么？", ("2", "5", "8"), "2",
                 "普通队列先进先出，最早入队的 2 先出队。", "queue", (2, 5, 8)),
        Exercise("普通空队列依次入队 3、6、1，首次出队返回什么？", ("1", "3", "6"), "3",
                 "最早入队的是 3，因此先移出 3。", "queue", (3, 6, 1)),
    ),
    "read": (
        Exercise("空栈依次压入 4、7，连续读取栈顶两次，依次返回什么？", ("4、4", "7、4", "7、7"), "7、7",
                 "读取不移除栈顶，两次都返回 7。", "stack", (4, 7), True),
        Exercise("普通空队列依次入队 4、7，连续读取队首两次，依次返回什么？", ("4、7", "4、4", "7、7"), "4、4",
                 "读取不移除队首，两次都返回 4。", "queue", (4, 7), True),
    ),
}


def trace(q: sqlite3.Row) -> list[str]:
    if q["validator"] == "key":
        return []
    exercise = _BANK[q["family"]][int(q["variant_of"] is not None)]
    return [f"{s['op']} {s.get('value', s['returned'])}" for s in exercise.steps()]


def check_revision(db: sqlite3.Connection, cid: str, revision: int) -> sqlite3.Row:
    course = db.execute("SELECT mode, revision FROM courses WHERE id=?", (cid,)).fetchone()
    if not course:
        raise ApiError(404, "NOT_FOUND", "课程不存在")
    if revision != course["revision"]:
        raise ApiError(409, "STALE_REVISION", "课程版本已更新，请刷新后重新开始")
    return course


def _save(db, concept_id, prompt, choices, answer_id, evidence_ids, family, variant_of, validator, explanation):
    qid = uuid4().hex
    db.execute(
        """INSERT INTO questions
           (id,concept_id,prompt,choices_json,answer_id,evidence_ids_json,family,difficulty,
            variant_of,validator,explanation) VALUES (?,?,?,?,?,?,?,1,?,?,?)""",
        (qid, concept_id, prompt, json.dumps(choices, ensure_ascii=False), answer_id,
         json.dumps(evidence_ids), family, variant_of, validator, explanation),
    )
    return qid


def seed_questions(db: sqlite3.Connection, cid: str) -> None:
    concepts = db.execute(
        """SELECT id, chapter_order FROM concepts WHERE course_id=? AND state='confirmed'
           AND chapter_order BETWEEN 1 AND 3 ORDER BY chapter_order""", (cid,),
    ).fetchall()
    if [row["chapter_order"] for row in concepts] != [1, 2, 3]:
        raise ValueError("样课缺少唯一的三站映射")
    for concept, (family, pair) in zip(concepts, _BANK.items(), strict=True):
        links = db.execute(
            """SELECT span_id FROM links WHERE concept_id=? AND confirmed=1
               AND kind IN ('definition','practice') ORDER BY kind,span_id""", (concept["id"],),
        )
        records = [evidence(db, cid, link["span_id"]) for link in links]
        initial = None
        for exercise in pair:
            textbook_page = 3 if exercise.kind == "stack" else 4
            practice_page = 2 if exercise.read_twice else 1
            # The demo loader has already matched each link to its unique source sentence.
            definitions = [e["id"] for e in records if e["role"] == "textbook" and e["ordinal"] == textbook_page]
            practice = [e["id"] for e in records if e["role"] == "exercise" and e["ordinal"] == practice_page]
            if not definitions or not practice:
                raise ValueError(f"样课 {family} 依据不完整")
            results = [str(s["returned"]) for s in exercise.steps() if s["returned"] is not None]
            if ("、".join(results) != exercise.answer or exercise.answer not in exercise.choices
                    or len(set(exercise.choices)) != len(exercise.choices)
                    or not 2 <= len(exercise.choices) <= 4 or pair[0].prompt == pair[1].prompt):
                raise ValueError("样课题目与模拟结果不一致")
            choices = [{"id": uuid4().hex, "text": text} for text in exercise.choices]
            answer_id = next(c["id"] for c in choices if c["text"] == exercise.answer)
            qid = _save(db, concept["id"], exercise.prompt, choices, answer_id,
                        definitions + practice, family, initial, "simulator", exercise.explanation)
            if initial is None:
                initial = qid


def add_question(db: sqlite3.Connection, cid: str, *, revision: int, concept_id: str,
                 prompt: str, choices: list[dict], answer_id: str, evidence_ids: list[str],
                 explanation: str, variant_of: str | None, now: str) -> dict:
    course = check_revision(db, cid, revision)
    if course["mode"] != "custom":
        raise ApiError(422, "DEMO_READ_ONLY", "样课不开放改题")
    if not db.execute(
        "SELECT 1 FROM concepts WHERE id=? AND course_id=? AND state='confirmed'", (concept_id, cid),
    ).fetchone():
        raise ApiError(404, "NOT_FOUND", "找不到已确认的概念")
    ids = {item["id"] for item in choices}
    if (not 2 <= len(choices) <= 6 or len(ids) != len(choices)
            or len({item["text"] for item in choices}) != len(choices) or answer_id not in ids):
        raise ApiError(422, "INVALID_CHOICES", "选项编号和内容须唯一，并指定有效答案")
    if not evidence_ids:
        raise ApiError(422, "INVALID_EVIDENCE", "请为题目选择至少一条可核验依据")
    for eid in evidence_ids:
        evidence(db, cid, eid)
    if variant_of is not None:
        parent = db.execute(
            "SELECT prompt FROM questions WHERE id=? AND concept_id=? AND variant_of IS NULL",
            (variant_of, concept_id),
        ).fetchone()
        if not parent or parent["prompt"] == prompt:
            raise ApiError(422, "INVALID_VARIANT", "复测题必须关联同概念的首题且题干不同")
    qid = _save(db, concept_id, prompt, choices, answer_id, list(dict.fromkeys(evidence_ids)),
                "manual", variant_of, "key", explanation)
    db.execute("UPDATE courses SET revision=revision+1,updated_at=? WHERE id=?", (now, cid))
    return {"id": qid, "revision": revision + 1}
