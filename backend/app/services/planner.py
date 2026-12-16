"""Deterministic, evidence-bounded route selection."""

import sqlite3

from app.services.evidence_gate import conflicts
from app.services.graph import Concept, load_concepts


_PRIORITY = ("confident_wrong", "wrong", "required", "unseen", "revisit")


def _reason(concept: Concept) -> str:
    if concept.state == "needs_review":
        return "confident_wrong" if concept.row["last_confidence"] == "high" else "wrong"
    if concept.state == "unseen":
        return "required" if "required" in concept.tags else "unseen"
    return "revisit"


def ranked_steps(db: sqlite3.Connection, cid: str, warnings: list[dict] | None = None) -> list[dict]:
    concepts = load_concepts(db, cid, conflicts(db, cid) if warnings is None else warnings)
    # Evidence supplied with manual questions need not all be links on the map.
    rows = db.execute(
        """SELECT q.id,q.concept_id,q.variant_of FROM questions q
           JOIN concepts c ON c.id=q.concept_id
           WHERE c.course_id=? AND c.state='confirmed' AND json_array_length(q.evidence_ids_json)>0
             AND NOT EXISTS (
                 SELECT 1 FROM json_each(q.evidence_ids_json) e
                 LEFT JOIN spans sp ON sp.id=e.value LEFT JOIN pages p ON p.id=sp.page_id
                 LEFT JOIN sources s ON s.id=p.source_id
                 WHERE s.course_id IS NOT c.course_id OR s.superseded_at IS NOT NULL OR sp.end>length(p.text)
             )
           ORDER BY q.created_at,q.id""", (cid,),
    )
    initials, variants = {}, {}
    for row in rows:
        if row["variant_of"] is None:
            initials.setdefault(row["concept_id"], row["id"])
        else:
            variants.setdefault((row["concept_id"], row["variant_of"]), row["id"])

    steps = []
    for key, concept in concepts.items():
        if concept.stale or concept.disputed or "excluded" in concept.tags or key not in initials:
            continue
        qid = initials[key]
        steps.append(dict(concept_id=key, label=concept.row["title"], reason=_reason(concept),
                          state="pending", initial=qid, variant=variants.get((key, qid))))
    # Stable sorts retain the chapter/id order from load_concepts for equal timestamps.
    steps.sort(key=lambda step: concepts[step["concept_id"]].row["last_wrong_at"] or "", reverse=True)
    steps.sort(key=lambda step: _PRIORITY.index(step["reason"]))
    return steps
