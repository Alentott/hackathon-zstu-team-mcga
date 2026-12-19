"""T10: Question draft generation and pair confirmation.

This module handles:
1. Generating candidate question pairs from confirmed concepts with valid evidence
2. Previewing questions without modifying database
3. Atomically confirming and saving question pairs (initial + variant)
"""

import hashlib
import json
from typing import Any

from app.errors import ApiError
from app.services.search import evidence as get_evidence


def _generate_pair_id(
    concept_id: str,
    source_version: int,
    evidence_ids: tuple[str, ...],
    initial_prompt: str,
    variant_prompt: str,
) -> str:
    """Generate deterministic pair_id for stable identification."""
    payload = {
        "concept_id": concept_id,
        "source_version": source_version,
        "evidence_ids": list(evidence_ids),
        "initial_prompt": initial_prompt,
        "variant_prompt": variant_prompt,
    }
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:32]


def _collect_evidence(db, cid: str, concept_id: str) -> list[dict]:
    """Collect all valid definition evidence for a concept.

    Returns list of evidence items sorted by page ordinal and span start.
    Each item has id, quote, page info, etc.
    """
    rows = db.execute(
        """SELECT sp.id,p.id AS page_id,p.source_id,s.name,s.role,s.version,p.ordinal,p.pdf_page,
                  p.printed_label,sp.start,sp.end,p.text AS full_text,
                  substr(p.text,sp.start+1,sp.end-sp.start) AS quote
           FROM links l JOIN spans sp ON sp.id=l.span_id
           JOIN pages p ON p.id=sp.page_id JOIN sources s ON s.id=p.source_id
           WHERE l.concept_id=? AND l.kind='definition' AND l.confirmed=1
             AND s.course_id=? AND s.superseded_at IS NULL
             AND sp.start>=0 AND sp.end>sp.start AND sp.end<=length(p.text)
           ORDER BY s.rowid,p.ordinal,sp.start""",
        (concept_id, cid),
    )
    results = []
    for row in rows:
        item = dict(row)
        quote = item.pop("quote")
        full_text = item.pop("full_text")
        if not quote.strip():
            continue
        # Validate span bounds against full text
        a, b = item["start"], item["end"]
        if not (0 <= a < b <= len(full_text)):
            continue
        # Verify quote matches substring exactly
        expected_quote = full_text[a:b]
        if quote != expected_quote:
            continue
        item["quote"] = quote
        results.append(item)
    return results


def _extract_term_from_definition(evidence_items: list[dict]) -> tuple[str, list[str]] | None:
    """Extract the defined term and aliases from evidence text.

    Looks for patterns like "X（alias）是一种..." or "X是一种...".
    Returns (term, [aliases]) or None if no clear term found.
    """
    if not evidence_items:
        return None

    full_text = "".join(item["quote"] for item in evidence_items)

    # Common definition predicates
    predicates = [
        "是指", "是一种", "称为", "称作", "叫作", "叫做", "定义为",
        "指的是", "等于", "即为", "界定为", "描述为", "记作",
    ]

    # Find first predicate
    predicate_pos = len(full_text)
    for pred in predicates:
        pos = full_text.find(pred)
        if pos != -1 and pos < predicate_pos:
            predicate_pos = pos

    if predicate_pos == len(full_text):
        return None

    subject = full_text[:predicate_pos].strip()

    # Remove leading "如图X所示，" pattern
    import re
    subject = re.sub(r"^如图\s*[\d\-‑.]+\s*所示[，,]\s*", "", subject)

    # Extract English alias in parentheses
    alias_match = re.search(r"[（\(]\s*([A-Za-z][A-Za-z0-9\s‐‑–\-]*?)\s*[）\)]", subject)
    aliases = []
    if alias_match and alias_match.end() == len(subject):
        alias = alias_match[1].strip()
        # Reject units and short codes
        if len(alias.split()) <= 5 and alias not in {"kg", "km", "ms", "Hz", "cm", "mm", "m", "s"}:
            aliases.append(alias)
        subject = subject[:alias_match.start()].strip()

    # Validate subject
    if (not subject or len(subject) > 50 or subject.isnumeric()
            or subject.startswith(("将把", "我们", "如图", "如果", "由于", "当把"))
            or subject.endswith(("操作", "因此", "被", "不", "并非"))):
        return None

    return subject, aliases


def _get_distractors(db, cid: str, target_concept_id: str, target_title_key: str, count: int = 3) -> list[dict]:
    """Get distractor concepts from same course.

    Returns up to `count` confirmed concepts that are not synonyms or too similar
    to the target concept.
    """
    from app.services.retrieval.normalize import match_key

    # Get all confirmed concepts except target
    rows = db.execute(
        """SELECT id, title, aliases_json FROM concepts
           WHERE course_id=? AND state='confirmed' AND id!=?
           ORDER BY chapter_order,id""",
        (cid, target_concept_id),
    )

    distractors = []
    seen_keys = {target_title_key}
    for row in rows:
        title_key = match_key(row["title"])
        if title_key in seen_keys:
            continue

        # Check aliases
        try:
            aliases = json.loads(row["aliases_json"])
            alias_keys = {match_key(a) for a in aliases}
        except (json.JSONDecodeError, TypeError):
            alias_keys = set()

        if alias_keys & seen_keys:
            continue

        distractors.append({
            "id": row["id"],
            "title": row["title"],
        })
        seen_keys.add(title_key)
        seen_keys.update(alias_keys)

        if len(distractors) >= count:
            break

    return distractors


def _build_initial_question(term: str, aliases: list[str], evidence_items: list[dict], distractors: list[dict]) -> dict | None:
    """Build initial question: 'What is the term for this definition?'

    Format: Mask the term in the original text and ask what it's called.
    """
    if not evidence_items:
        return None

    # Use first evidence snippet as basis
    base_text = evidence_items[0]["quote"]

    # Create masked prompt
    import re
    # Mask the term and its aliases
    terms_to_mask = [term] + aliases
    masked_text = base_text
    for t in sorted(terms_to_mask, key=len, reverse=True):
        # Escape regex special chars
        escaped = re.escape(t)
        masked_text = re.sub(escaped, "______", masked_text, flags=re.IGNORECASE)

    # If nothing was masked, skip
    if masked_text == base_text:
        return None

    prompt = f"原文把{masked_text}称为什么？"

    # Build choices
    choices = [{"id": "a", "text": term}]
    for i, dist in enumerate(distractors[:3]):
        choice_id = chr(ord("b") + i)
        choices.append({"id": choice_id, "text": dist["title"]})

    # Ensure we have 2-6 choices
    if len(choices) < 2:
        return None

    explanation = f"依据教材定义，这种性质称为{term}。"

    return {
        "prompt": prompt,
        "choices": choices,
        "answer_id": "a",
        "explanation": explanation,
    }


def _build_variant_question(term: str, aliases: list[str], evidence_items: list[dict], distractors: list[dict]) -> dict | None:
    """Build variant question: 'Which description corresponds to this term?'

    Different angle from initial question, not just shuffling options.
    """
    if not evidence_items:
        return None

    # Get definition text
    def_text = evidence_items[0]["quote"]

    prompt = f"依据教材，哪个描述对应{term}？"

    # Build choices: correct answer is the definition, distractors are other concepts' definitions
    choices = [{"id": "a", "text": def_text[:80] + ("..." if len(def_text) > 80 else "")}]

    # Add distractor descriptions (simplified)
    for i, dist in enumerate(distractors[:3]):
        choice_id = chr(ord("b") + i)
        choices.append({"id": choice_id, "text": f"{dist['title']}的相关概念"})

    if len(choices) < 2:
        return None

    explanation = f"依据定义核对，{term}的性质如选项所述。"

    return {
        "prompt": prompt,
        "choices": choices,
        "answer_id": "a",
        "explanation": explanation,
    }


def generate_drafts(db, cid: str, concept_ids: list[str]) -> dict[str, Any]:
    """Generate question drafts for given concepts.

    This is read-only: does not modify database.

    Returns dict with:
    - revision: current course revision
    - pairs: list of generated question pairs
    - skipped: list of concepts that couldn't generate questions with reasons
    """
    from app.services.ingest import revision as check_revision

    # Validate inputs
    if not concept_ids:
        raise ApiError(422, "INVALID_INPUT", "概念列表不能为空")
    if len(concept_ids) > 50:
        raise ApiError(422, "INVALID_INPUT", "最多支持50个概念")
    if len(set(concept_ids)) != len(concept_ids):
        raise ApiError(422, "INVALID_INPUT", "概念ID不能重复")

    current_revision = check_revision(db, cid)

    pairs = []
    skipped = []

    for concept_id in concept_ids:
        # Check concept exists and is confirmed
        concept = db.execute(
            "SELECT id, title, aliases_json FROM concepts WHERE id=? AND course_id=? AND state='confirmed'",
            (concept_id, cid),
        ).fetchone()

        if not concept:
            skipped.append({
                "concept_id": concept_id,
                "reason": "OUT_OF_SCOPE",
            })
            continue

        # Collect evidence
        evidence_items = _collect_evidence(db, cid, concept_id)
        if len(evidence_items) < 1:
            skipped.append({
                "concept_id": concept_id,
                "reason": "INSUFFICIENT_EVIDENCE",
            })
            continue

        # Extract term
        from app.services.retrieval.normalize import match_key
        result = _extract_term_from_definition(evidence_items)
        if result is None:
            skipped.append({
                "concept_id": concept_id,
                "reason": "INSUFFICIENT_EVIDENCE",
            })
            continue

        term, aliases = result
        title_key = match_key(term)

        # Get distractors
        distractors = _get_distractors(db, cid, concept_id, title_key, count=3)
        if len(distractors) < 1:
            skipped.append({
                "concept_id": concept_id,
                "reason": "NO_DISTRACTOR",
            })
            continue

        # Build questions
        initial = _build_initial_question(term, aliases, evidence_items, distractors)
        variant = _build_variant_question(term, aliases, evidence_items, distractors)

        if initial is None or variant is None:
            skipped.append({
                "concept_id": concept_id,
                "reason": "INSUFFICIENT_EVIDENCE",
            })
            continue

        # Check if already has questions
        existing = db.execute(
            "SELECT id FROM questions WHERE concept_id=? AND variant_of IS NULL LIMIT 1",
            (concept_id,),
        ).fetchone()
        if existing:
            # Check if variant exists
            has_variant = db.execute(
                "SELECT id FROM questions WHERE concept_id=? AND variant_of=? LIMIT 1",
                (concept_id, existing["id"]),
            ).fetchone()
            if has_variant:
                skipped.append({
                    "concept_id": concept_id,
                    "reason": "ALREADY_PAIRED",
                })
                continue
            else:
                skipped.append({
                    "concept_id": concept_id,
                    "reason": "EXISTING_QUESTION",
                })
                continue

        # Generate pair_id
        evidence_ids = tuple(item["id"] for item in evidence_items[:50])  # Max 50
        pair_id = _generate_pair_id(
            concept_id=concept_id,
            source_version=evidence_items[0]["version"],
            evidence_ids=evidence_ids,
            initial_prompt=initial["prompt"],
            variant_prompt=variant["prompt"],
        )

        pairs.append({
            "concept_id": concept_id,
            "pair_id": pair_id,
            "title": term,
            "evidence_ids": list(evidence_ids),
            "initial": initial,
            "variant": variant,
        })

    return {
        "revision": current_revision,
        "pairs": pairs,
        "skipped": skipped,
    }


def confirm_pair(db, cid: str, revision: int, concept_id: str, pair_id: str, now: str) -> dict:
    """Confirm and save a question pair atomically.

    Re-generates the pair from server state, validates pair_id matches,
    then writes both questions and bumps revision once.

    Returns dict with revision, concept_id, pair_id, initial_id, variant_id.
    """
    from app.services.questions import check_revision

    # Validate revision
    course = check_revision(db, cid, revision)
    if course["mode"] != "custom":
        raise ApiError(422, "DEMO_READ_ONLY", "样课不开放改题")

    # Validate concept
    concept = db.execute(
        "SELECT id, title FROM concepts WHERE id=? AND course_id=? AND state='confirmed'",
        (concept_id, cid),
    ).fetchone()
    if not concept:
        raise ApiError(404, "NOT_FOUND", "找不到已确认的概念")

    # Check if already has initial question
    existing_initial = db.execute(
        "SELECT id FROM questions WHERE concept_id=? AND variant_of IS NULL LIMIT 1",
        (concept_id,),
    ).fetchone()
    if existing_initial:
        # Check if already paired
        has_variant = db.execute(
            "SELECT id FROM questions WHERE concept_id=? AND variant_of=? LIMIT 1",
            (concept_id, existing_initial["id"]),
        ).fetchone()
        if has_variant:
            raise ApiError(409, "ALREADY_PAIRED", "该概念已有完整题对")
        else:
            raise ApiError(409, "EXISTING_QUESTION", "该概念已有首题但无复测题")

    # Regenerate pair from server state
    drafts = generate_drafts(db, cid, [concept_id])
    if not drafts["pairs"]:
        raise ApiError(422, "INVALID_SELECTION", "无法生成有效题对")

    matched_pair = None
    for pair in drafts["pairs"]:
        if pair["concept_id"] == concept_id and pair["pair_id"] == pair_id:
            matched_pair = pair
            break

    if matched_pair is None:
        raise ApiError(409, "STALE_PAIR", "题对ID与当前状态不匹配，请刷新后重试")

    # Validate evidence
    evidence_ids = matched_pair["evidence_ids"]
    if not evidence_ids:
        raise ApiError(422, "INVALID_EVIDENCE", "题对缺少有效证据")

    for eid in evidence_ids:
        get_evidence(db, cid, eid)

    # Write questions using internal function that doesn't bump revision
    initial_qid = _save_question_no_bump(
        db, concept_id,
        matched_pair["initial"]["prompt"],
        matched_pair["initial"]["choices"],
        matched_pair["initial"]["answer_id"],
        evidence_ids,
        "manual", None, "key",
        matched_pair["initial"]["explanation"],
    )

    variant_qid = _save_question_no_bump(
        db, concept_id,
        matched_pair["variant"]["prompt"],
        matched_pair["variant"]["choices"],
        matched_pair["variant"]["answer_id"],
        evidence_ids,
        "manual", initial_qid, "key",
        matched_pair["variant"]["explanation"],
    )

    # Bump revision once
    from app.services.ingest import bump
    new_revision = bump(db, cid)

    return {
        "revision": new_revision,
        "concept_id": concept_id,
        "pair_id": pair_id,
        "initial_id": initial_qid,
        "variant_id": variant_qid,
    }


def _save_question_no_bump(db, concept_id: str, prompt: str, choices: list[dict],
                           answer_id: str, evidence_ids: list[str], family: str,
                           variant_of: str | None, validator: str, explanation: str) -> str:
    """Save a question without bumping course revision.

    Internal helper extracted from questions.add_question for atomic pair writes.
    """
    from uuid import uuid4

    qid = uuid4().hex
    db.execute(
        """INSERT INTO questions
           (id,concept_id,prompt,choices_json,answer_id,evidence_ids_json,family,difficulty,
            variant_of,validator,explanation) VALUES (?,?,?,?,?,?,?,1,?,?,?)""",
        (qid, concept_id, prompt, json.dumps(choices, ensure_ascii=False), answer_id,
         json.dumps(evidence_ids), family, variant_of, validator, explanation),
    )
    return qid
