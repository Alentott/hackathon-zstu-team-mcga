"""Unified recall and evidence ranking for the V2 retrieval engine (T05).

Public contract (01-技术契约 §2)::

    prepare(db, cid, question, intent) -> Query
    retrieve(db, cid, query, *, role=None, per_subject=8,
             trace=None, stats=None, hybrid=False) -> tuple[Hit, ...]

Recall channels, per subject:

* exact term (standalone normalized mention; a single-character concept must
  stand alone - 栈顶 / 入栈 / 栈帧 are compounds, not the concept);
* normalized terms recorded on the block by the indexer (T04 fills these);
* explicit / confirmed alias (query alias or canonical title);
* Chinese-English bracket gloss (中文（English）or English（中文）);
* confirmed knowledge-point association (link -> block containing the span);
* Chinese bigram coverage (>= 0.6 of the subject's bigrams present);
* section title association (block's section title matches the subject);
* numeric and unit matching (numbers as whole tokens, units, asked-for aspect).

Isolation and validity: only the current course and an un-superseded source
are read. Confirmed links are read live from the concept tables, never cached
into the index. Persistence conventions (T04 indexer + T01 store):

* ``store.load_with_status`` reports ``ok`` / ``missing`` / ``stale`` /
  ``unsupported`` / ``damaged`` per source. A valid empty tuple is a usable
  empty snapshot: it is never rebuilt and never fabricates evidence.
* A valid source without a usable snapshot (``missing``, ``stale``,
  ``unsupported`` or ``damaged``) is rebuilt in memory through
  ``indexer.build_inline``; retrieval never writes to the retrieval tables.
* ``damaged`` snapshots are counted per source in
  ``stats["damaged_snapshots"]`` and their members are never used.
* Loaded groups are additionally re-validated by the retrieval layer (same
  source, valid offsets, same page, consecutive ascending spans); any broken
  group is counted in ``stats["damaged_blocks"]`` and is replaced by an
  in-memory rebuild when one is available, otherwise it is dropped.
* When no builder is available or ``build_inline`` returns ``None`` (resource
  ceiling), the source is listed in ``stats["needs_backfill"]``; no other
  course or source is ever substituted and no silent legacy downgrade occurs.
* ``stats["indexed_sources"]`` counts the sources usable for this request:
  valid snapshots (including valid empty ones) plus sources successfully
  rebuilt in memory. Sources that failed recovery are not counted.
* No remote model or network call is ever made.

Performance: all blocks of the course are loaded once through the T01 store,
span texts once in batched queries, confirmed links in one query. There is no
per-keyword table scan and no per-candidate query. ``stats["sql_count"]``
counts every SQL statement issued by the engine (including store and inline
builder statements) so it can be cross-checked with SQLite's trace callback.
The optional ``trace`` and ``stats`` containers receive diagnostics only
(candidate id, kind, score, score parts, channel, elimination reason, SQL
count, timing); they are never returned to the public API.
"""

from __future__ import annotations

import json
import re
import time

from app.services.retrieval import indexer, normalize, query as query_module, rank, store
from app.services.retrieval.types import Hit, Query, RetrievalIndexError, Subject

# Safety cap per recall channel (contract §3.2 allows at most 20).
CHANNEL_CAP = 20
_BIGRAM_MIN_COVERAGE = 0.6

# Qualifiers that narrow a concept. A qualified subject never falls back to the
# bare object, and the bare object never matches a qualified sibling.
QUALIFIERS = (
    "循环", "顺序", "链式", "双向", "环形", "动态", "静态", "优先", "单向",
    "双端", "二叉", "共享", "饱和", "最大", "最小", "瞬时", "平均",
)

# Characters that may follow a concept at a clause boundary (particles and
# predicate openers). Used to tell "栈是一种..." (concept + predicate) from
# compounds like 栈顶 / 栈帧 / 栈底.
_FOLLOW_OK = frozenset(
    "的是了在有可为与和及或之则也都就中被把将使让时里中上下前后内外一这那每各只仅不非无未"
    "如像似遵循允许表示称叫属指按照按根据通过用来"
    "等衡增减升降反映描代表成会"
)

# A definition sentence that explicitly denies giving a definition.
_DISCLAIMER = re.compile(
    r"(?:不作定义|不做定义|不构成定义|并非定义|不是定义|不视为定义|不定义为|不给定义)")

_OVERVIEW_SECTION = re.compile(
    r"(?:摘\s*要|概\s*述|abstract|overview|引\s*言|前\s*言|preface|introduction)", re.I)

# Generic aspect cues (language-level, never textbook-specific).
_ASPECT_CUES = {
    "order": ("先入后出", "后进先出", "先进先出", "先入先出", "先来后到",
              "顺序", "次序", "入栈", "出栈", "入队", "出队", "栈顶", "队首", "队尾"),
    "complexity": ("复杂度", "时间复杂度", "空间复杂度", "效率"),
    "difference": ("区别", "不同", "差异", "相比", "分别", "相反", "前者", "后者", "一致"),
    "attribute": ("属性", "特点", "性质", "特征", "作用", "原则", "规则"),
}

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SECTION_NUMBER = re.compile(r"^\s*\d+(?:\.\d+)*[\.、]?\s+")
_UNIT = re.compile(
    r"米|秒|分钟|小时|天|年|千克|克|元|个|次|页|%|℃|°|"
    r"(?<![A-Za-z])(?:kg|km|cm|mm|ms|m|s|g)(?![A-Za-z])")


# --------------------------------------------------------------------------
# prepare
# --------------------------------------------------------------------------


def _confirmed_concepts(db, cid):
    """Return [(title, aliases)] of confirmed concepts in this course."""
    rows = db.execute(
        "SELECT title, aliases_json FROM concepts "
        "WHERE course_id=? AND state='confirmed' ORDER BY title", (cid,)).fetchall()
    out = []
    for row in rows:
        try:
            aliases = tuple(item for item in json.loads(row["aliases_json"] or "[]") if item)
        except (TypeError, ValueError):
            aliases = ()
        out.append((row["title"], aliases))
    return out


def _alias_index(concepts):
    """alias match-key -> ordered canonical titles (ambiguity preserved)."""
    mapping: dict[str, list[str]] = {}
    for title, aliases in concepts:
        for alias in aliases:
            key = normalize.match_key(alias)
            if key:
                bucket = mapping.setdefault(key, [])
                if title not in bucket:
                    bucket.append(title)
    return mapping


def _parse_aliases(concepts, alias_index):
    """Alias map in the shape ``query.parse`` expects: key -> canonical titles."""
    mapping: dict[str, list[str]] = {}
    for key, titles in alias_index.items():
        mapping[key] = list(titles)
    for title, aliases in concepts:
        key = normalize.match_key(title)
        if key and key in mapping:
            # A query on the canonical title resolves through the same bucket.
            continue
    return mapping


def prepare(db, cid, question, intent):
    """Decompose a question using the course's confirmed aliases.

    Confirmed aliases are read live, so confirming a concept takes effect
    without reindexing. If one alias maps to several confirmed concepts the
    query is flagged ambiguous and every reading stays in ``alternatives``;
    the caller can ask for clarification instead of guessing.

    A ``普通`` prefix (普通队列) expands to its generic core (队列) because the
    question itself says "the plain one". True narrowing qualifiers (循环 /
    双向 / 优先 / 瞬时 / 平均 ...) are never stripped.
    """
    if not isinstance(question, str):
        raise TypeError("question must be a string")
    concepts = _confirmed_concepts(db, cid)
    alias_index = _alias_index(concepts)
    parsed = query_module.parse(question, intent, _parse_aliases(concepts, alias_index))

    subjects = []
    ambiguous = parsed.ambiguous
    for subject in parsed.subjects:
        surface = subject.surface
        alternatives = list(subject.alternatives)
        surface_key = normalize.match_key(surface)

        # The query surface is a confirmed alias of one or more concepts.
        titles_for_alias = alias_index.get(surface_key, [])
        for title in titles_for_alias:
            if normalize.match_key(title) != surface_key:
                alternatives.append(title)
        if len(titles_for_alias) > 1:
            ambiguous = True

        # The query surface is a canonical title: expose its aliases.
        for title, aliases in concepts:
            if normalize.match_key(title) != surface_key:
                continue
            for alias in aliases:
                if normalize.match_key(alias) != surface_key:
                    alternatives.append(alias)
                owners = alias_index.get(normalize.match_key(alias), [])
                if len(owners) > 1:
                    ambiguous = True
                    for other in owners:
                        if normalize.match_key(other) != surface_key:
                            alternatives.append(other)

        # 普通X: the generic object written out in the question.
        if len(surface) >= 3 and surface.startswith("普通"):
            alternatives.append(surface[2:])

        trimmed = []
        seen = {surface_key}
        for item in alternatives:
            key = normalize.match_key(item)
            if not key or key in seen:
                continue
            seen.add(key)
            trimmed.append(item)
            if len(trimmed) == 4:
                break
        subjects.append(Subject(surface, tuple(trimmed), subject.qualifiers))

    if not subjects and parsed.subjects:
        subjects = list(parsed.subjects)
    return Query(
        raw=parsed.raw,
        intent=parsed.intent,
        subjects=tuple(subjects),
        aspect=parsed.aspect,
        constraints=parsed.constraints,
        ambiguous=ambiguous,
    )


# --------------------------------------------------------------------------
# text helpers
# --------------------------------------------------------------------------


def _is_word_char(ch):
    return (
        "\u3400" <= ch <= "\u4fff"
        or "\u4e00" <= ch <= "\u9fff"
        or "\uf900" <= ch <= "\ufaff"
        or (ch.isascii() and ch.isalnum())
    )


def _single_positions(text, char):
    """Standalone occurrences of a single CJK character (never a compound)."""
    positions = []
    for index, current in enumerate(text):
        if current != char:
            continue
        before = text[index - 1] if index > 0 else ""
        after = text[index + 1] if index + 1 < len(text) else ""
        before_free = not before or not _is_word_char(before)
        after_free = not after or not _is_word_char(after)
        if before_free and after_free:
            positions.append(index)
        elif before_free and after in _FOLLOW_OK:
            positions.append(index)
        elif after_free and before in _FOLLOW_OK:
            positions.append(index)
    return positions


def _in_brackets(text, start, length):
    """True when text[start:start+length] sits inside (...) after normalization."""
    depth = 0
    for index in range(start - 1, -1, -1):
        char = text[index]
        if char == ")":
            depth += 1
        elif char == "(":
            if depth == 0:
                return text.find(")", start + length) != -1
            depth -= 1
    return False


def _occurrences(text, key, qualifiers):
    """Return (standalone_positions, qualified_positions) for one key.

    ``qualified_positions`` are occurrences that belong to a qualified sibling
    (双向队列 for a plain 队列 query). For short keys, an occurrence followed by
    a word character that is not a clause boundary is treated as embedded in a
    longer word (需求量 is not 需求).
    """
    if not key:
        return [], []
    if len(key) == 1:
        if "\u3400" <= key <= "\u9fff" or "\u4e00" <= key <= "\u9fff":
            return _single_positions(text, key), []
        return ([i for i in range(len(text)) if text.startswith(key, i)], [])
    standalone = []
    qualified = []
    start = text.find(key)
    while start != -1:
        prefix = text[:start]
        owner = ""
        for qualifier in qualifiers:
            if not key.startswith(qualifier) and prefix.endswith(qualifier):
                owner = qualifier
                break
        end = start + len(key)
        after = text[end] if end < len(text) else ""
        embedded = (
            len(key) <= 2 and after and _is_word_char(after) and after not in _FOLLOW_OK
        )
        if owner:
            qualified.append(start)
        elif embedded:
            pass
        else:
            standalone.append(start)
        start = text.find(key, start + 1)
    return standalone, qualified


def _bigram_coverage(text, key):
    """Fraction of ``key``'s bigrams present in ``text``.

    A two-character key has itself as its only bigram; if it did not occur
    standalone it is an embedded word fragment and coverage is zero.
    """
    grams = [key[i:i + 2] for i in range(len(key) - 1)]
    if not grams:
        return 0.0
    hit = sum(1 for gram in grams if gram in text)
    return hit / len(grams)


def _mentions_block_subject(text, key):
    """Whether ``key`` is present in ``text`` (standalone-aware)."""
    if not key:
        return False
    standalone, _ = _occurrences(text, key, QUALIFIERS)
    return bool(standalone)


def _bigram_for_key(text, key, subject_qualifiers):
    if len(key) <= 2:
        # For short keys, require a standalone occurrence; otherwise the
        # bigram equal to the key is just an embedded fragment (需求量).
        standalone, _ = _occurrences(text, key, QUALIFIERS)
        if not standalone:
            return 0.0
        return _bigram_coverage(text, key)
    return _bigram_coverage(text, key)


def _is_disclaimer(text):
    return bool(_DISCLAIMER.search(text))


def _wants_locate(intent):
    return intent in ("keyword", "source", "locate", "original")


def _section_title(block):
    """Section titles without their numeric prefix (5.2 队列 -> 队列)."""
    titles = [normalize.match_key(_SECTION_NUMBER.sub("", item or ""))
              for item in block.section_path]
    return " ".join(item for item in titles if item)


def _overview_section(section_path):
    return any(_OVERVIEW_SECTION.search(title or "") for title in section_path)


def _aspect_cues(query):
    cues = list(_ASPECT_CUES.get(query.aspect, ()))
    for constraint in query.constraints:
        key = normalize.match_key(constraint)
        if key:
            cues.append(key)
    return tuple(cues)


def _surface_keys(subject):
    keys = []
    seen = set()

    def add(text):
        key = normalize.match_key(text)
        if key and key not in seen:
            seen.add(key)
            keys.append(key)

    add(subject.surface)
    for alternative in subject.alternatives:
        add(alternative)
    return keys


def _aliases_of(subject):
    surface_key = normalize.match_key(subject.surface)
    keys = []
    for alternative in subject.alternatives:
        key = normalize.match_key(alternative)
        if key and key != surface_key and key not in keys:
            keys.append(key)
    return keys


# --------------------------------------------------------------------------
# context: one load per retrieve() call
# --------------------------------------------------------------------------


def _page_order(meta):
    """Page-local span order keyed by span id, used to validate adjacency."""
    by_page = {}
    for row in meta.values():
        by_page.setdefault(row["page_id"], []).append(row)
    order = {}
    for page_id, page_rows in by_page.items():
        ordered = sorted(page_rows, key=lambda r: (r["start"], r["end"], r["id"]))
        order[page_id] = {row["id"]: index for index, row in enumerate(ordered)}
    return order


class _CountingDB:
    """Delegating connection that counts every SQL statement executed."""

    __slots__ = ("_db", "_owner")

    def __init__(self, db, owner):
        self._db = db
        self._owner = owner

    def execute(self, sql, params=()):
        self._owner.sql_count += 1
        return self._db.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._db, name)


class _Context:
    def __init__(self, db, cid, role, stats):
        self.cid = cid
        self.stats = stats
        self.sql_count = 0
        self.db = _CountingDB(db, self)
        self.sources = self._query(
            """SELECT id FROM sources
               WHERE course_id=? AND superseded_at IS NULL
                 AND (? IS NULL OR role=?)
               ORDER BY rowid""", (cid, role, role))
        self.source_ids = [row["id"] for row in self.sources]
        self.source_rank = {source_id: index for index, source_id in enumerate(self.source_ids)}
        self.blocks = []
        self.span_text = {}
        self.span_page = {}
        self.span_start = {}
        self._load_blocks()
        self._load_spans()
        self.links = self._load_links()
        self.stats["sources"] = len(self.source_ids)
        self.stats["blocks_scanned"] = len(self.blocks)

    def _query(self, sql, params=()):
        return self.db.execute(sql, params).fetchall()

    def _inline_build(self, source_id):
        """In-memory rebuild of one source through the T04 indexer (read-only).

        Returns the blocks, or None when no builder is available or the source
        exceeds the resource limit (``build_inline`` returns None). It never
        writes to the retrieval tables and never looks at another course.
        Database failures are not swallowed.
        """
        builder = getattr(indexer, "build_inline", None)
        if builder is None:
            return None
        try:
            return builder(self.db, self.cid, source_id)
        except (RetrievalIndexError, ValueError):
            # Unbuildable source data: treat like an unusable index; no
            # damaged groups are ever read. Database errors still propagate.
            return None

    def _load_blocks(self):
        # Step 1: per source, a status-aware snapshot read. A valid snapshot
        # (including a valid empty one) is used directly; missing, stale,
        # unsupported or damaged snapshots are rebuilt in memory.
        candidates = []  # (source_id, blocks, rebuilt)
        inline_sources = []
        needs_backfill = []
        damaged_snapshots = 0
        for source_id in self.source_ids:
            blocks, status = store.load_with_status(self.db, self.cid, source_id)
            if status == "ok":
                # A valid empty tuple is a legitimate empty snapshot: no
                # rebuild, no fabricated evidence.
                candidates.append((source_id, blocks, False))
                continue
            if status == "damaged":
                # Storage layer rejected the whole snapshot: count it once
                # per source and never touch its members.
                damaged_snapshots += 1
            # missing / stale / unsupported / damaged: the source itself is
            # active, belongs to this course and is at its current version
            # (the sources query above already filtered course/superseded).
            rebuilt = self._inline_build(source_id)
            if rebuilt is None:
                needs_backfill.append(source_id)
                continue
            inline_sources.append(source_id)
            candidates.append((source_id, rebuilt, True))

        # Step 2: fetch span metadata once for every candidate, then validate
        # groups. A damaged group triggers a clean in-memory rebuild when one
        # is available; without one only that group is dropped (never quoted)
        # and the source is flagged for backfill.
        meta = {}

        def load_meta(extra_blocks):
            wanted = sorted({sid for source_blocks in extra_blocks
                             for block in source_blocks for sid in block.span_ids}
                            - set(meta))
            for start in range(0, len(wanted), 400):
                chunk = wanted[start:start + 400]
                marks = ",".join("?" * len(chunk))
                rows = self._query(
                    f"""SELECT sp.id, sp.start, sp.end, p.id AS page_id, p.text,
                               p.ordinal, p.source_id
                        FROM spans sp JOIN pages p ON p.id=sp.page_id
                        WHERE sp.id IN ({marks})""", tuple(chunk))
                for row in rows:
                    meta[row["id"]] = row

        load_meta([blocks for _, blocks, _ in candidates])
        indexed = 0
        damaged_blocks = 0
        final_blocks = []
        for source_id, blocks, rebuilt in candidates:
            page_order = _page_order(meta)
            valid = [block for block in blocks
                     if self._group_valid(block, source_id, meta, page_order)]
            broken = len(blocks) - len(valid)
            damaged_blocks += broken
            if broken and not rebuilt:
                clean = self._inline_build(source_id)
                if clean is not None:
                    load_meta([clean])
                    page_order = _page_order(meta)
                    clean_valid = [block for block in clean
                                   if self._group_valid(block, source_id, meta, page_order)]
                    inline_sources.append(source_id)
                    indexed += 1
                    final_blocks.extend(clean_valid)
                    continue
                needs_backfill.append(source_id)
            if valid or not broken:
                # A source left with zero usable groups after failed recovery
                # is not counted as usable for this request.
                indexed += 1
            final_blocks.extend(valid)
        self.blocks = final_blocks
        self._meta = meta
        self.stats["indexed_sources"] = indexed
        self.stats["inline_sources"] = inline_sources
        self.stats["needs_backfill"] = needs_backfill
        self.stats["damaged_snapshots"] = damaged_snapshots
        self.stats["damaged_blocks"] = damaged_blocks

    @staticmethod
    def _group_valid(block, source_id, meta, page_order):
        """A group must stay on one valid source/page, ordered and non-empty."""
        if block.source_id != source_id or not block.span_ids:
            return False
        if len(set(block.span_ids)) != len(block.span_ids):
            return False
        rows = []
        for sid in block.span_ids:
            row = meta.get(sid)
            if row is None or row["source_id"] != source_id:
                return False
            text, a, b = row["text"], row["start"], row["end"]
            if not 0 <= a < b <= len(text) or not text[a:b].strip():
                return False
            rows.append(row)
        if len(rows) > 1:
            if len({row["page_id"] for row in rows}) != 1:
                return False
            order = page_order.get(rows[0]["page_id"], {})
            positions = [order.get(sid) for sid in block.span_ids]
            if None in positions:
                return False
            if positions != list(range(positions[0], positions[0] + len(positions))):
                return False
        return True

    def _load_spans(self):
        used = {sid for block in self.blocks for sid in block.span_ids}
        for sid in used:
            row = self._meta.get(sid)
            if row is None:
                continue
            text = row["text"]
            a, b = row["start"], row["end"]
            self.span_text[sid] = text[a:b] if 0 <= a < b <= len(text) else ""
            self.span_page[sid] = (row["source_id"], row["ordinal"])
            self.span_start[sid] = a

    def _load_links(self):
        rows = self._query(
            """SELECT l.span_id, l.kind, c.title
               FROM links l JOIN concepts c ON c.id=l.concept_id
               JOIN spans sp ON sp.id=l.span_id
               JOIN pages p ON p.id=sp.page_id
               JOIN sources s ON s.id=p.source_id
               WHERE c.course_id=? AND c.state='confirmed' AND l.confirmed=1
                 AND s.course_id=? AND s.superseded_at IS NULL""", (self.cid, self.cid))
        mapping = {}
        for row in rows:
            mapping.setdefault(row["span_id"], []).append((row["kind"], row["title"]))
        return mapping

    def quote(self, block):
        return "".join(self.span_text.get(sid, "") for sid in block.span_ids)

    def text_key(self, block):
        return normalize.match_key(self.quote(block))

    def sort_key(self, block):
        anchor = block.span_ids[0]
        source_id, ordinal = self.span_page.get(anchor, (block.source_id, 0))
        start = self.span_start.get(anchor, 0)
        return (
            self.source_rank.get(source_id, len(self.source_rank)),
            ordinal,
            start,
            anchor,
        )

    def link_kind(self, block, titles=()):
        """Confirmed link type covering any span of this block."""
        kinds = []
        for span_id in block.span_ids:
            for kind, _title in self.links.get(span_id, ()):
                kinds.append(kind)
        if not kinds:
            return ""
        if "definition" in kinds:
            return "definition"
        return "other"


# --------------------------------------------------------------------------
# per-block evaluation
# --------------------------------------------------------------------------


def _evaluate_block(block, text, quote, subject, ctx, mode, aspect, cues, numbers, units):
    """Return (features, extra_reasons, channels) or (None, reason, None)."""
    surface_keys = _surface_keys(subject)
    alias_keys = _aliases_of(subject)
    surface_key = surface_keys[0] if surface_keys else ""
    qualifiers = tuple(q for q in subject.qualifiers if q in QUALIFIERS)
    if not qualifiers:
        qualifiers = tuple(q for q in QUALIFIERS if q in subject.surface)

    matched = ""
    channels = []
    matched_key = ""
    standalone_pos = None
    gloss = False

    # 1. exact / gloss on the subject surface (and the generic core of 普通X)
    generic_core = surface_key[2:] if surface_key.startswith("普通") and len(surface_key) > 2 else ""
    for key in surface_keys:
        if key != surface_key and key != generic_core:
            continue
        positions, _qualified = _occurrences(text, key, QUALIFIERS)
        if not positions:
            continue
        matched_key = key
        standalone_pos = positions[0]
        if _in_brackets(text, standalone_pos, len(key)):
            matched = "gloss"
            channels.append("gloss")
        elif len(key) == 1:
            matched = "single_boundary"
            channels.append("single_boundary")
        else:
            matched = "exact"
            channels.append("exact")
        break

    # 2. normalized terms recorded on the block by the indexer (T04)
    if not matched and block.terms:
        term_keys = {normalize.match_key(term) for term in block.terms if term}
        for key in surface_keys:
            if key in term_keys:
                matched = "terms"
                matched_key = key
                channels.append("terms")
                break

    # 3. explicit / confirmed alias
    if not matched:
        for key in alias_keys:
            positions, qualified = _occurrences(text, key, QUALIFIERS)
            if positions:
                matched = "gloss" if _in_brackets(text, positions[0], len(key)) else "alias"
                matched_key = key
                standalone_pos = positions[0]
                channels.append("gloss" if matched == "gloss" else "alias")
                break

    # 4. section title association (heading corresponds to the subject).
    #    A heading title only pulls prose inside that section; code, comments,
    #    captions and non-evidence kinds need their own textual match.
    section_match = False
    if not matched and block.section_path and block.kind in (
            "definition", "body", "summary", "example", "unknown"):
        title = normalize.match_key(_section_title(block))
        for key in surface_keys:
            positions, _qualified = _occurrences(title, key, QUALIFIERS)
            if positions:
                section_match = True
                matched_key = key
                channels.append("section")
                break
    elif matched and block.section_path:
        title = normalize.match_key(_section_title(block))
        for key in surface_keys:
            positions, _qualified = _occurrences(title, key, QUALIFIERS)
            if positions:
                section_match = True
                break

    # 5. Chinese bigram coverage
    weak = False
    coverage = 0.0
    if not matched:
        best = 0.0
        best_key = ""
        for key in surface_keys:
            ratio = _bigram_for_key(text, key, qualifiers)
            if ratio > best:
                best = ratio
                best_key = key
        if best >= _BIGRAM_MIN_COVERAGE:
            matched = "bigram"
            matched_key = best_key
            channels.append("bigram")
            coverage = best
        elif best > 0:
            weak = True

    if matched and matched != "bigram":
        base = matched_key or surface_key
        present = sum(1 for ch in base if ch in text)
        coverage = present / max(1, len(base))

    # 6. numeric + unit channel
    numeric_hit = False
    if numbers:
        number_ok = all(re.search(rf"(?<!\d){re.escape(num)}(?!\d)", quote) for num in numbers)
        unit_ok = all(unit in quote for unit in units)
        if number_ok and unit_ok:
            numeric_hit = True
    if numeric_hit:
        coverage = 1.0
        channels.append("numeric:unit")

    # confirmed concept link (manual knowledge-point association)
    confirmed_link = ctx.link_kind(block)
    if confirmed_link:
        channels.append("link")

    if not matched and not confirmed_link and not section_match and not numeric_hit:
        if weak:
            return None, "weak_similarity", None
        return None, None, None

    # qualifier mismatch: the block mentions a qualified sibling of a bare
    # object (双向队列 for a 队列 query) or lacks the qualifier the subject has.
    qualifier_mismatch = False
    if not qualifiers:
        for key in surface_keys:
            for qualifier in QUALIFIERS:
                if not key.startswith(qualifier) and (qualifier + key) in text:
                    qualifier_mismatch = True
                    break
            if qualifier_mismatch:
                break
    elif matched in ("bigram", "gloss") or (not matched):
        if not any(qualifier in text for qualifier in qualifiers):
            qualifier_mismatch = True

    attribute = False
    if cues:
        attribute = any(cue in text for cue in cues)

    disclaimed = _is_disclaimer(quote)
    features = rank.Features(
        kind=block.kind,
        matched=matched,
        numeric=numeric_hit,
        coverage=coverage,
        section_match=section_match,
        attribute=attribute,
        aspect=aspect if attribute else "",
        confirmed_link=confirmed_link,
        disclaimer=disclaimed,
        overview=_overview_section(block.section_path),
        qualifier_mismatch=qualifier_mismatch,
    )
    return features, channels, numeric_hit


# --------------------------------------------------------------------------
# retrieve
# --------------------------------------------------------------------------


def retrieve(db, cid, query, *, role=None, per_subject=8, trace=None, stats=None, hybrid=False):
    """Recall, filter and rank evidence groups for every subject of ``query``.

    Returns a tuple of :class:`Hit` in ``(subject_index, score desc, source
    order, page order, span start, anchor id)`` order with at most
    ``per_subject`` groups per subject. ``trace`` (list, optional) receives
    per-candidate diagnostics; ``stats`` (dict, optional) receives counts and
    timing. Neither is part of the public response.
    """
    started = time.perf_counter()
    if stats is None:
        stats = {}
    if not isinstance(per_subject, int) or per_subject < 1:
        raise ValueError("per_subject must be a positive integer")
    ctx = _Context(db, cid, role, stats)
    mode = "locate" if _wants_locate(query.intent) else "question"
    aspect = query.aspect
    if role == "textbook" and mode == "question" and aspect in ("facts", "row_fact"):
        # Exact predicates are mandatory for these requests. Ranking by similarity
        # would discard conflicts and spend time encoding unrelated paragraphs.
        from .facts import candidates as fact_candidates
        kept = fact_candidates(ctx, query, (), per_subject, stats)
        stats.update(candidates_all=len(kept), candidates_kept=len(kept),
                     channel_cap=CHANNEL_CAP, dropped_per_subject=0, sql_count=ctx.sql_count,
                     dense_status="structured", elapsed_ms=round((time.perf_counter() - started) * 1000, 3))
        if trace is not None:
            for hit in kept:
                trace.append(dict(subject_index=hit.subject_index, block_id=hit.block.span_ids[0],
                                  kind=hit.block.kind, score=hit.score, parts={},
                                  channels=["local:fact"], reasons=list(hit.reasons),
                                  accepted=True, reason="verified_candidate"))
        return kept
    cues = _aspect_cues(query)
    numbers = _NUMBER.findall(query.raw or "")
    units = _UNIT.findall(query.raw or "")

    candidates = []
    channel_counts = {}
    trace_rows = []
    for subject_index, subject in enumerate(query.subjects):
        for block in ctx.blocks:
            quote = ctx.quote(block)
            if not quote:
                continue
            text = normalize.match_key(quote)
            features, extra, numeric = _evaluate_block(
                block, text, quote, subject, ctx, mode, aspect, cues, numbers, units)
            if features is None:
                if extra == "weak_similarity":
                    trace_rows.append({
                        "subject_index": subject_index,
                        "block_id": block.span_ids[0],
                        "kind": block.kind,
                        "score": 0.0,
                        "parts": {},
                        "channels": [],
                        "reasons": [],
                        "accepted": False,
                        "reason": "weak_similarity",
                    })
                continue
            channels = list(extra) if isinstance(extra, list) else []
            primary = channels[0] if channels else "link"
            key = (subject_index, primary)
            if channel_counts.get(key, 0) >= CHANNEL_CAP:
                trace_rows.append({
                    "subject_index": subject_index,
                    "block_id": block.span_ids[0],
                    "kind": block.kind,
                    "score": 0.0,
                    "parts": {},
                    "channels": channels,
                    "reasons": [],
                    "accepted": False,
                    "reason": "channel_cap",
                })
                continue
            channel_counts[key] = channel_counts.get(key, 0) + 1

            # In question mode, structural non-evidence and bare headings are
            # never returned as support (still present in locate mode).
            if mode != "locate" and (block.kind in rank.NON_EVIDENCE_KINDS
                                     or block.kind == "heading"):
                trace_rows.append({
                    "subject_index": subject_index,
                    "block_id": block.span_ids[0],
                    "kind": block.kind,
                    "score": 0.0,
                    "parts": {},
                    "channels": channels,
                    "reasons": [],
                    "accepted": False,
                    "reason": "non_evidence_kind",
                })
                continue

            value, parts, reasons = rank.score(features, mode)
            record = {
                "subject_index": subject_index,
                "block_id": block.span_ids[0],
                "kind": block.kind,
                "score": value,
                "parts": parts,
                "channels": channels,
                "reasons": list(reasons),
                "accepted": True,
                "reason": "kept",
            }
            trace_rows.append(record)
            candidates.append((subject_index, value, ctx.sort_key(block), block, reasons))

    # Sort globally: score desc, source order, page order, span start, anchor.
    candidates.sort(key=lambda item: (-item[1], item[2]))
    # For literal, single-term searches, confirmed concept links should not
    # outrank the requested phrase itself. Keep group order within each tier.
    if query.intent == "keyword" and len(query.subjects) == 1:
        literal = normalize.match_key(query.raw)
        candidates.sort(key=lambda item: literal not in ctx.text_key(item[3]))
    hits = []
    order_state = {}
    for subject_index, value, sort_key, block, reasons in candidates:
        hit = Hit(subject_index=subject_index, block=block, score=value, reasons=reasons)
        hits.append(((subject_index, sort_key), hit))
        order_state[hit.block.span_ids[0], subject_index] = value

    ordered_simple = [((key[0], key[1]), hit) for key, hit in hits]
    kept, dropped = rank.select(ordered_simple, per_subject)
    if hybrid and role == "textbook" and mode == "question":
        from .hybrid import fuse
        kept = fuse(ctx, query, kept, per_subject, stats)
        if trace is not None:
            for hit in kept:
                if "local:semantic" not in hit.reasons:
                    continue
                trace_rows.append(dict(subject_index=hit.subject_index,
                                       block_id=hit.block.span_ids[0], kind=hit.block.kind,
                                       score=hit.score, parts={}, channels=["local:semantic"],
                                       reasons=list(hit.reasons), accepted=True, reason="fused"))
    if role == "textbook" and mode == "question" and query.aspect == "relation":
        from .facts import candidates as fact_candidates
        kept = fact_candidates(ctx, query, kept, per_subject, stats)
    stats["candidates_all"] = len(candidates) + stats.get("fact_groups", 0) + stats.get("dense_added", 0)
    stats["candidates_kept"] = len(kept)
    stats["channel_cap"] = CHANNEL_CAP
    stats["dropped_per_subject"] = len(dropped)
    stats["sql_count"] = ctx.sql_count
    stats["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)

    if trace is not None:
        by_anchor = {}
        for record in trace_rows:
            if record["accepted"]:
                by_anchor[(record["subject_index"], record["block_id"])] = record
        kept_ids = {(hit.subject_index, hit.block.span_ids[0]) for hit in kept}
        for record in trace_rows:
            if record["accepted"] and (record["subject_index"], record["block_id"]) not in kept_ids:
                record["accepted"] = False
                record["reason"] = "per_subject_cap"
        trace.extend(trace_rows)
    return kept


__all__ = ["CHANNEL_CAP", "QUALIFIERS", "prepare", "retrieve"]
