import sqlite3

from app.services.evidence_gate import conflicts
from app.services.planner import ranked_steps
from app.services.runs import load


def report(db: sqlite3.Connection, cid: str, rid: str) -> dict:
    run = load(db, cid, rid, history=True)
    stale = run["revision"] != run["course_revision"]
    attempts = db.execute(
        """SELECT q.concept_id,a.correct,a.phase FROM attempts a
           JOIN questions q ON q.id=a.question_id JOIN concepts c ON c.id=q.concept_id
           WHERE a.run_id=? AND c.course_id=? ORDER BY a.sequence""", (rid, cid),
    ).fetchall()
    latest = {a["concept_id"]: a["correct"] for a in attempts}
    needs_review = [
        dict(concept_id=s["concept_id"], label=s["label"]) for s in run["steps"]
        if latest.get(s["concept_id"]) == 0
    ]
    # Only a current report may link to live sources or recommend a new station.
    unresolved = [] if stale else conflicts(db, cid)
    ranked = [] if stale else ranked_steps(db, cid, unresolved)
    return dict(
        state=run["state"], stale=stale, attempt_count=len(attempts),
        first_correct=sum(a["correct"] for a in attempts if a["phase"] == "initial"),
        retested_count=sum(a["correct"] for a in attempts if a["phase"] == "retest"),
        needs_review=needs_review, unresolved=unresolved,
        next_concept_id=ranked[0]["concept_id"] if ranked else None,
    )
