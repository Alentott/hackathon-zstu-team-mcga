"""Load the same confirmed concept/link snapshot for maps and route planning."""

import json
import sqlite3
from dataclasses import dataclass, field

from app.services.evidence_gate import conflicts


@dataclass
class Concept:
    row: sqlite3.Row
    links: list[sqlite3.Row] = field(default_factory=list)
    stale: bool = False
    disputed: bool = False

    @property
    def state(self) -> str:
        return "unseen" if self.stale else self.row["state"]

    @property
    def tags(self) -> set:
        return {link["scope_tag"] for link in self.links if link["kind"] == "scope"}


def load_concepts(db: sqlite3.Connection, cid: str, warnings: list[dict]) -> dict[str, Concept]:
    rows = db.execute(
        """SELECT c.id,c.title,c.aliases_json,c.chapter_order,COALESCE(p.state,'unseen') state,
                  p.last_wrong_at,p.last_confidence
           FROM concepts c LEFT JOIN progress p ON p.concept_id=c.id AND p.course_id=c.course_id
           WHERE c.course_id=? AND c.state='confirmed' ORDER BY c.chapter_order,c.id""", (cid,),
    )
    concepts = {row["id"]: Concept(row) for row in rows}
    labels = {w["label"] for w in warnings}
    for concept in concepts.values():
        names = {concept.row["title"], *json.loads(concept.row["aliases_json"])}
        concept.disputed = bool(names & labels)
    links = db.execute(
        """SELECT l.id,l.concept_id,l.span_id,l.kind,l.scope_tag,s.name,p.ordinal,s.superseded_at,
                  sp.end<=length(p.text) AND s.course_id=c.course_id AS valid
           FROM links l JOIN concepts c ON c.id=l.concept_id
           JOIN spans sp ON sp.id=l.span_id JOIN pages p ON p.id=sp.page_id
           JOIN sources s ON s.id=p.source_id
           WHERE c.course_id=? AND c.state='confirmed' AND l.confirmed=1
           ORDER BY c.chapter_order,c.id,l.kind,s.name,p.ordinal,sp.start,l.id""", (cid,),
    )
    for link in links:
        concept = concepts[link["concept_id"]]
        if link["superseded_at"] is not None or not link["valid"]:
            concept.stale = True
        else:
            concept.links.append(link)
    return concepts


def concept_map(db: sqlite3.Connection, cid: str) -> dict:
    revision = db.execute("SELECT revision FROM courses WHERE id=?", (cid,)).fetchone()["revision"]
    warnings = conflicts(db, cid)
    concepts = load_concepts(db, cid, warnings)
    nodes, edges = [], []
    for key, concept in concepts.items():
        center = f"concept:{key}"
        definition = next((l["span_id"] for l in concept.links if l["kind"] == "definition"), None)
        nodes.append(dict(id=center, layer="concept", concept_id=key, label=concept.row["title"],
                          state=concept.state, evidence_id=definition))
        if concept.stale:
            warnings.append({"label": f"{concept.row['title']}：资料已替换，请重新确认", "evidence_ids": []})
        for link in concept.links:
            kind = link["kind"]
            if kind == "definition":
                continue
            node = f"{kind}:{key}:{link['id']}"
            label = f"{link['name']} · 第 {link['ordinal']} 页"
            state = "conflict" if kind == "scope" and concept.disputed else "neutral"
            nodes.append(dict(id=node, layer=kind, concept_id=key, label=label,
                              state=state, evidence_id=link["span_id"]))
            source, target, edge_state = node, center, "normal"
            if kind == "practice":
                source, target = center, node
                edge_state = {"needs_review": "broken", "retested": "repaired"}.get(concept.state, "normal")
            edges.append(dict(id=f"edge:{link['id']}", source=source, target=target, kind=kind, state=edge_state))
    return dict(revision=revision, nodes=nodes, edges=edges, warnings=warnings)
