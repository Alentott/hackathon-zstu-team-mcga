"""Automatic knowledge-point discovery from textbook sources (T09).

This module extracts candidate concepts from verified textbook sources by
analysing definition blocks, collecting evidence in reading order, and
generating stable candidate identifiers for user confirmation.

Key design principles:
- Only ``definition`` blocks are used as primary candidates.
- Anti-false-positive rules reject directory entries, headers/footers, code,
  captions, summaries, exercise answers, chapter overviews, negated definitions,
  and sentences that only state properties without defining.
- Cross-line evidence must be from the same source, same page, consecutive spans
  in original order, never crossing headings, code, headers or arbitrary non-empty
  fragments.
- Duplicate detection uses ``normalize.match_key``; display and storage keep
  original text.
- ``candidate_id`` is deterministic based on course, source, version, extractor
  version, section path, name and ordered evidence IDs — never uses Python's
  ``hash()``, random IDs or timestamps.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from app.services.retrieval import normalize, store
from app.services.retrieval.types import Block
from app.errors import ApiError

EXTRACTOR_VERSION = "t09-v2"

# Definition predicates recognised in structure analysis
_DEFINITION_PREDICATES = (
    "是指", "是一种", "是一种遵循", "称为", "称作", "叫作", "叫做", "遵循",
    "允许", "可以视为", "可以看作", "被视为", "定义为", "指的是", "指的是指",
    "是用来", "用于", "表示", "代表", "意味着", "即为", "是一种具有",
    "提供了", "等于", "界定为", "描述为", "记作",
)

_STRONG_PREDICATES = (
    "是指", "是一种", "称为", "称作", "叫作", "叫做", "定义为", "指的是",
    "等于", "即为", "界定为", "描述为", "记作",
)

_NEGATION = re.compile(r"(?:并?不(?:是|称为|叫作|构成|表示|属于)|并非|未定义|不作定义|不是|不属于|并非)")

# Patterns to reject as false positives
_CAPTION = re.compile(r"^(?:图|表|figure|table)\s*\d")
_EXERCISE_ANSWER = re.compile(r"^(?:答案|解答|解[:：]|答[:：])")
_CHAPTER_OVERVIEW = re.compile(
    r"^(?:本章将介绍|在本章中|我们将学习|学习目标|学完本章后)", re.I)
_PROPERTY_ONLY = re.compile(
    r"^(?:具有|拥有|包含|由.*组成|分为|包括|特点是|特性是)", re.I)

# English parenthetical aliases: only extract when clearly a term, not a formula
_ENGLISH_ALIAS = re.compile(r"[（\(]\s*([A-Za-z][A-Za-z0-9\s‐‑–\-]*?)\s*[）\)]")


def _is_valid_definition(block: Block, text_pieces: list[str]) -> bool:
    """Check if a block qualifies as a valid definition candidate.

    Returns False for:
    - Negated definitions ("X is NOT Y")
    - Property-only statements ("X has property Y")
    - Chapter overviews, captions, exercise answers
    - Code, comments, TOC entries
    - Blocks without clear subject + predicate structure
    """
    full_text = "".join(text_pieces)
    normed = normalize.match_key(full_text)

    # Reject negated definitions
    if _NEGATION.search(full_text):
        return False

    # Reject property-only statements
    if _PROPERTY_ONLY.match(full_text.strip()):
        return False

    # Reject chapter overviews
    if _CHAPTER_OVERVIEW.search(full_text):
        return False

    # Reject captions
    if _CAPTION.match(full_text.strip()):
        return False

    # Reject exercise answers
    if _EXERCISE_ANSWER.match(full_text.strip()):
        return False

    # Must contain at least one definition predicate
    has_predicate = any(pred in full_text for pred in _DEFINITION_PREDICATES)
    if not has_predicate:
        return False

    # Block kind should be definition or body with high confidence
    if block.kind == "definition":
        return True

    # For body blocks, require strong predicate and reasonable length
    if block.kind == "body" and block.confidence >= 0.7:
        has_strong = any(pred in full_text for pred in _STRONG_PREDICATES)
        if has_strong and len(normed) < 200:
            return True

    return False


def _extract_title_and_aliases(text: str) -> tuple[str, list[str]] | None:
    """Extract concept title and aliases from definition text.

    Supports:
    - Chinese terms with English parenthetical: "栈（stack）是一种..."
    - Pure Chinese: "栈是一种..."
    - English with Chinese explanation

    Rules:
    - Title must have a clear subject before the predicate
    - English aliases only extracted when clearly a term (not formula/unit)
    - Preserve single-character terms and qualifiers
    - Never use book names, question numbers, fixed page numbers
    """
    # Find the first definition predicate
    predicate_pos = len(text)
    predicate_used = None
    for pred in _DEFINITION_PREDICATES:
        pos = text.find(pred)
        if pos != -1 and pos < predicate_pos:
            predicate_pos = pos
            predicate_used = pred

    if predicate_pos == len(text):
        return None

    subject = re.sub(r"^如图\s*[\d\-‑.]+\s*所示[，,]\s*", "", text[:predicate_pos].strip())
    match = _ENGLISH_ALIAS.search(subject)
    aliases = []
    if match and match.end() == len(subject):
        alias = match[1].strip()
        if len(alias.split()) <= 5 and alias not in {"kg", "km", "ms", "Hz", "cm", "mm", "m", "s"}:
            aliases.append(alias)
        subject = subject[:match.start()].strip()
    if (not re.fullmatch(r"[\w\-‐‑ ]{1,50}", subject)
            or subject.isnumeric() or subject.startswith(("将把", "我们", "如图", "如果", "由于", "当把"))
            or subject.endswith(("操作", "因此", "被", "不", "并非"))):
        return None
    if predicate_used in ("提供了", "允许", "用于", "遵循") and not aliases:
        return None
    return subject, aliases


def _source_evidence(db, cid, source_id):
    rows = db.execute("""
        SELECT sp.id,p.source_id,s.name,s.role,s.version,p.ordinal,p.pdf_page,
               p.printed_label,sp.start,sp.end,substr(p.text,sp.start+1,sp.end-sp.start) AS quote
        FROM spans sp JOIN pages p ON sp.page_id=p.id JOIN sources s ON s.id=p.source_id
        WHERE s.course_id=? AND s.id=? AND s.superseded_at IS NULL
          AND sp.start>=0 AND sp.end>sp.start AND sp.end<=length(p.text)
        """, (cid, source_id))
    return {r["id"]: dict(r) for r in rows if r["quote"].strip()}


def _generate_candidate_id(
    course_id: str,
    source_id: str,
    source_version: int,
    extractor_version: str,
    section_path: tuple[str, ...],
    title: str,
    evidence_ids: tuple[str, ...],
) -> str:
    """Generate a deterministic candidate identifier.

    Uses SHA-256 of serialized components to ensure:
    - Same inputs always produce same ID
    - No Python hash(), random IDs or timestamps
    - Stable across repeated discoveries
    """
    payload = {
        "course_id": course_id,
        "source_id": source_id,
        "source_version": source_version,
        "extractor_version": extractor_version,
        "section_path": list(section_path),
        "title": normalize.match_key(title),
        "evidence_ids": list(evidence_ids),
    }
    # Use sort_keys for deterministic serialization
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:32]


def _get_section_path(block: Block) -> tuple[str, ...]:
    """Get the section path from a block."""
    return block.section_path


def discover_candidates(
    db,
    course_id: str,
    source_id: str,
    *,
    max_candidates: int | None = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """Discover candidate knowledge points from a textbook source.

    Args:
        db: Database connection
        course_id: Course identifier
        source_id: Source (textbook) identifier
        max_candidates: Maximum number of candidates to return

    Returns:
        Dictionary with revision, source_id, source_version, sections,
        candidates, warnings, total, and truncated fields.

    Raises:
        ApiError: If source is invalid, superseded or not a textbook
    """
    from app.services.ingest import revision as check_revision

    # Step 1: Verify course permission and source validity
    source_row = db.execute(
        """SELECT s.id, s.version, s.role, s.name
           FROM sources s
           WHERE s.id=? AND s.course_id=? AND s.superseded_at IS NULL""",
        (source_id, course_id),
    ).fetchone()

    if not source_row:
        raise ApiError(404, "SOURCE_NOT_FOUND", "资料不存在或已失效")

    if source_row["role"] != "textbook":
        raise ApiError(422, "INVALID_SOURCE_ROLE", "只能从教材中提取知识点")

    current_revision = check_revision(db, course_id)
    source_version = source_row["version"]

    # Step 2: Load index snapshot or build inline
    blocks = store.load_with_status(db, course_id, source_id)[0]
    if blocks is None:
        from app.services.retrieval.indexer import build_inline

        blocks_result = build_inline(db, course_id, source_id)
        if blocks_result is None:
            raise ApiError(413, "INDEX_TOO_LARGE", "索引过大，请先后台构建")
        blocks = blocks_result

    if not blocks:
        return {
            "revision": current_revision,
            "source_id": source_id,
            "source_version": source_version,
            "sections": [],
            "candidates": [],
            "warnings": ["EMPTY_INDEX"],
            "total": 0,
            "truncated": False,
        }

    # Step 3: Group blocks by section path
    sections_map: dict[tuple[str, ...], list[Block]] = {}
    for block in blocks:
        path = _get_section_path(block)
        sections_map.setdefault(path, []).append(block)

    # Build sections list (sorted by appearance order)
    sections = []
    for path in sections_map:
        sections.append({
            "path": list(path) if path else [],
            "label": " / ".join(path) if path else "未分节",
        })

    # Step 4: Extract candidates from definition blocks
    candidates = []
    seen_keys: set[tuple[str, str]] = set()
    already_confirmed = _load_confirmed_titles(db, course_id)

    spans = _source_evidence(db, course_id, source_id)
    for block in blocks:
        if block.kind not in ("definition", "body"):
            continue
        if any(sid not in spans for sid in block.span_ids):
            raise ApiError(422, "INVALID_EVIDENCE", "定义证据不完整，请补建索引")
        evidence_items = [spans[sid] for sid in block.span_ids]
        text_pieces = [item["quote"] for item in evidence_items]

        # Validate as true definition
        if not _is_valid_definition(block, text_pieces):
            continue

        # Extract title and aliases
        full_text = "".join(text_pieces)
        result = _extract_title_and_aliases(full_text)
        if result is None:
            continue

        title, aliases = result

        # Check for duplicates using match_key
        title_key = normalize.match_key(title)
        dedup_key = (title_key, normalize.match_key(full_text))
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        confirmed = title_key in already_confirmed or any(
            normalize.match_key(alias) in already_confirmed for alias in aliases
        )

        # Generate stable candidate ID
        evidence_ids = tuple(ev["id"] for ev in evidence_items)
        candidate_id = _generate_candidate_id(
            course_id=course_id,
            source_id=source_id,
            source_version=source_version,
            extractor_version=EXTRACTOR_VERSION,
            section_path=block.section_path,
            title=title,
            evidence_ids=evidence_ids,
        )

        candidates.append({
            "candidate_id": candidate_id,
            "title": title,
            "aliases": aliases,
            "section_path": list(block.section_path),
            "reason": "教材定义",
            "evidence": evidence_items,
            "already_confirmed": confirmed,
        })

    # Sort candidates by reading order (first evidence page ordinal)
    candidates.sort(key=lambda c: c["evidence"][0]["ordinal"] if c["evidence"] else 0)

    end = offset + max_candidates if max_candidates is not None else len(candidates)
    truncated = len(candidates) > end
    titles = {normalize.match_key(c["title"]) for c in candidates}
    warnings = ["AMBIGUOUS_TITLE"] if len(titles) < len(candidates) else []

    return {
        "revision": current_revision,
        "source_id": source_id,
        "source_version": source_version,
        "sections": sections,
        "candidates": candidates[offset:end],
        "warnings": warnings,
        "total": len(candidates),
        "truncated": truncated,
    }


def _load_confirmed_titles(db, course_id: str) -> set[str]:
    """Load all confirmed concept titles and their aliases for deduplication."""
    confirmed = set()
    rows = db.execute(
        "SELECT title, aliases_json FROM concepts WHERE course_id=? AND state='confirmed'",
        (course_id,),
    )
    for row in rows:
        confirmed.add(normalize.match_key(row["title"]))
        try:
            aliases = json.loads(row["aliases_json"])
            for alias in aliases:
                confirmed.add(normalize.match_key(alias))
        except (json.JSONDecodeError, TypeError):
            pass
    return confirmed
