"""Textbook structure analysis for the V2 retrieval engine (contract 01 §2).

``analyze`` turns page-ordered ``PageInput`` snapshots into classified
``Block`` values. It never rewrites the source text: every block refers back to
the original spans by id, and a multi-span block is always a sequence of
consecutive original spans in page order.

Design notes (T03):

* Classification is by span, not by page. A single page can hold a code block
  and a definition (the textbook's page 12 does exactly this).
* A predicate broken across a line is joined from at most three consecutive
  same-page spans. The join never crosses a heading, a code boundary, or a
  non-empty span that the predicate did not consume. Cross-page continuation is
  weak adjacency only — two blocks that happen to align, never one quote.
* Recognised structure: chapter / section / subsection headings, repeated
  running headers and footers, table of contents, overview, captions, code and
  comments, definitions, examples, summaries and body. Anything uncertain is
  body or unknown with a rule flag and a confidence value. Nothing is asserted
  as true.
"""

import re
import unicodedata

from app.services.retrieval.types import Block, PageInput, SpanRef

# --------------------------------------------------------------------------
# patterns
# --------------------------------------------------------------------------

# "第 5 章" / "5.1" / "5.1.1" / "1. 重点回顾"
_CHAPTER = re.compile(r"^第\s*[0-9一二三四五六七八九十百]+\s*章")
_SECTION = re.compile(r"^\d+\.\d+(?!\.\d)\s*\S")
_SUBSECTION = re.compile(r"^\d+\.\d+\.\d+\s*\S")
_NUMBERED = re.compile(r"^\d+[.、]\s*\S")

_HEADING_MAX_CHARS = 48

_PAGE_NUMBER = re.compile(r"^\d{1,4}$")
_RUNNING_HEADER = re.compile(r"(?:第\s*\d+\s*章|www\.|https?://|\b第\s*\d+\s*页\b)")
_HEADER_NUMBER_TAIL = re.compile(r"\s\d{1,4}$")

_TOC_DOT = re.compile(r"(?:\.{4,}|…{2,}|·{4,}|-{4,})\s*\d{0,4}")
_TOC_TITLE = re.compile(r"^(?:目\s*录|contents|table of contents)\s*$", re.I)

_OVERVIEW_TITLE = re.compile(
    r"^(?:\d+(?:\.\d+)*\s*)?(?:摘\s*要|abstract|概\s*述|overview|引\s*言|前\s*言)\s*$", re.I)
_SUMMARY_TITLE = re.compile(
    r"^(?:\d+(?:\.\d+)*\s*)?(?:本\s*章\s*)?(?:小\s*结|总\s*结|summary|回顾|重点回顾)\s*$", re.I)
_QA_TITLE = re.compile(r"^(?:\d+[.、]\s*)?q\s*&\s*a", re.I)

_CAPTION_GUARD = re.compile(r"^(?:图|表|figure|table)\s*\d")

_COMMENT = re.compile(r"^\s*(?:#|//|/\*|\*/|\*|<!--)")
_CODE_SIGNAL = re.compile(
    r"(?:\bdef \w+\(|\bclass \w+|^\s*(?:return|import|from|if|for|while|elif|else|try|except|raise|assert)\b|"
    r"^\s*self\.|^\s*[A-Za-z_][\w\.\[\]]*\s*[:=]|=>|\(\s*\)|->\s*\w|\+\+|--|\+=|-=|\*=|/=|%|\bpass\b|"
    r"^\s*[A-Za-z_][\w\.]*\s*\(|^\s*[\"']{3}|^\s*\w+\s*=\s*|\.\w+\()"
)

_PREDICATES = (
    "是指", "是一种", "是一种遵循", "称为", "称作", "叫作", "叫做", "遵循",
    "允许", "可以视为", "可以看作", "被视为", "定义为", "指的是", "指的是指",
    "是用来", "用于", "表示", "代表", "意味着", "即为", "是一种具有",
    "等于", "界定为", "描述为", "记作",
)
_STRONG_PREDICATES = (
    "是指", "是一种", "称为", "称作", "叫作", "叫做", "定义为", "指的是",
    "等于", "即为", "界定为", "描述为", "记作",
)
_NEGATION = re.compile(r"(?:并?不(?:是|称为|叫作|构成|表示|属于)|非|无|未|不是|不属于|并非)")

_EXAMPLE = re.compile(r"^(?:例|example|例题|样例|例如[:：]?)", re.I)

# a definition predicate must be near the subject, not a dangling phrase
_DEFINING_SPAN_MAX_CHARS = 260


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip()


def _span_text(page: PageInput, span: SpanRef) -> str:
    return page.text[span.start:span.end]


def _page_lines(page: PageInput):
    """Yield (span, stripped_text) in page order."""
    for span in sorted(page.spans, key=lambda s: (s.start, s.end)):
        raw = _span_text(page, span)
        yield span, raw.strip()


def _heading_level(text: str) -> str:
    value = _norm(text)
    if _CHAPTER.match(value):
        return "chapter"
    if _SUBSECTION.match(value):
        return "subsection"
    if _SECTION.match(value):
        return "section"
    if (
        _NUMBERED.match(value)
        and len(value) <= _HEADING_MAX_CHARS
        and not _ends_sentence(value)
    ):
        return "item"
    return ""


# Words that cannot open a heading: they are prose continuations, so a bare
# line starting with one of them is a wrapped sentence fragment, not a title.
_PROSE_OPENERS = (
    "而", "但", "但", "因此", "所以", "如果", "当", "在", "对于", "将", "把",
    "我们", "这", "那", "其", "若", "则", "因为", "由于", "虽", "即使", "只",
    "换句话", "也就是", "例如", "比如", "此外", "另外", "同时", "然后",
    "接着", "最后", "首先", "其次", "由", "从", "向", "被", "使", "让", "要",
    "可以", "若", "比如", "像", "根据", "按照", "对应", "比较",
)


def _balanced_quotes(text: str) -> bool:
    """True when quote and bracket pairs are closed."""
    pairs = (("“", "”"), ("‘", "’"), ("（", "）"), ("(", ")"), ("【", "】"), ("「", "」"))
    return all(text.count(left) == text.count(right) for left, right in pairs)


def _is_heading_text(text: str) -> bool:
    value = _norm(text)
    if len(value) > _HEADING_MAX_CHARS:
        return False
    if _heading_level(value):
        return True
    if _OVERVIEW_TITLE.match(value) or _SUMMARY_TITLE.match(value) or _QA_TITLE.match(value):
        return True
    if re.search(r"[。；;，,：:！!？?]", value):
        return False
    if not _balanced_quotes(value):
        return False
    if value.startswith(_PROSE_OPENERS):
        return False
    # An unnumbered bare line is too weak to call a heading on its own: it is
    # often a table cell, a code line or a wrapped sentence fragment. Only a
    # standalone line that is clearly a title (no code, not a caption, short)
    # earns the label.
    if 2 <= len(value) <= 16 and not _CODE_SIGNAL.search(value) and not _CAPTION_GUARD.match(value):
        return True
    return False


def _is_caption(text: str) -> bool:
    return bool(_CAPTION_GUARD.match(_norm(text)))


def _is_toc(text: str) -> bool:
    return bool(_TOC_DOT.search(text) or _TOC_TITLE.match(_norm(text)))


def _has_predicate(text: str) -> str:
    for predicate in _STRONG_PREDICATES:
        if predicate in text:
            return predicate
    for predicate in _PREDICATES:
        if predicate in text:
            return predicate
    return ""


def _ends_sentence(text: str) -> bool:
    return bool(re.search(r"[。！？!?；;]\s*$", text.strip()))


# --------------------------------------------------------------------------
# cross-line grouping
# --------------------------------------------------------------------------


def _is_joinable(kind: str) -> bool:
    """A span may join a cross-line block only when it is ordinary prose."""
    return kind in ("body", "definition", "summary", "example", "unknown")


def _group_spans(page: PageInput, classified: list, locked=frozenset()) -> list:
    """Group consecutive spans into candidate blocks.

    ``classified`` is ``(span, text, kind)`` in page order. Returns
    ``(span_ids, kind, flags, confidence)`` groups.

    The join is driven by *reading* the window: a line break inside a word or
    predicate is only visible after the two pieces are put next to each other
    (the textbook's 提 / 供了 is exactly this). So a span that does not finish a
    sentence opens a window of at most 3 consecutive joinable spans, and the
    window is classified as a definition only when the concatenation actually
    carries a defining predicate. A window never crosses a heading, a code
    boundary or a non-empty span it cannot use.

    ``locked`` holds span ids whose kind was decided by page scope (overview or
    summary). Those are never promoted to a formal definition, no matter what
    predicate the text happens to contain.
    """
    groups = []
    index = 0
    total = len(classified)
    while index < total:
        span, text, kind = classified[index]
        if not _is_joinable(kind):
            groups.append(((span.id,), kind, ("rule:line",), 0.75))
            index += 1
            continue

        # Open a window and pull continuation spans while the accumulated text
        # is still cut by a line break.
        ids = [span.id]
        member_texts = [text]
        member_kinds = [kind]
        look = index + 1
        while look < total and len(ids) < 3:
            if _ends_sentence("".join(member_texts)):
                break
            next_span, next_text, next_kind = classified[look]
            if not _is_joinable(next_kind):
                break
            if not next_text.strip():
                break
            ids.append(next_span.id)
            member_texts.append(next_text)
            member_kinds.append(next_kind)
            look += 1

        combined = "".join(member_texts)
        predicate = _has_predicate(combined)
        # A span whose kind came from overview/summary scope is never promoted
        # to a formal definition.
        is_locked = any(sid in locked for sid in ids)
        if (
            not is_locked
            and predicate
            and len(combined) <= _DEFINING_SPAN_MAX_CHARS
            and not _NEGATION.search(combined)
        ):
            joined = len(ids) > 1
            groups.append((
                tuple(ids), "definition",
                ("rule:predicate", "join:cross-line" if joined else "join:single"),
                0.86 if joined else 0.82,
            ))
            index = look
            continue

        # Not a definition: keep the first span and let the rest be reconsidered.
        groups.append((
            (span.id,), kind,
            ("rule:line", "join:single"),
            0.78 if kind == "body" else 0.75,
        ))
        index += 1
    return groups


def _merge_continuation_blocks(page: PageInput, groups: list, span_text: dict) -> list:
    """Merge consecutive body fragments that read as one wrapped sentence.

    Only body spans are merged, at most 3, and only while the previous span did
    not end a sentence. This is presentation grouping; the spans stay separate
    original spans and nothing is rewritten.
    """
    merged = []
    index = 0
    while index < len(groups):
        ids, kind, flags, confidence = groups[index]
        if kind == "body":
            block_ids = list(ids)
            look = index + 1
            while look < len(groups):
                next_ids, next_kind, _, _ = groups[look]
                if next_kind != "body" or len(block_ids) >= 3:
                    break
                if _ends_sentence(span_text[block_ids[-1]]):
                    break
                if not span_text[next_ids[0]].strip():
                    break
                block_ids.extend(next_ids)
                look += 1
            joined = len(block_ids) > 1
            merged.append((
                tuple(block_ids), "body",
                ("rule:line", "join:cross-line" if joined else "join:single"),
                confidence,
            ))
            index = look
            continue
        merged.append((ids, kind, flags, confidence))
        index += 1
    return merged


# --------------------------------------------------------------------------
# classification of one span
# --------------------------------------------------------------------------


def _classify_span(text: str, heading_scope: dict, header_keys: dict, ordinal: int) -> str:
    value = text.strip()
    if not value:
        return "unknown"
    normal = _norm(value)

    if _PAGE_NUMBER.match(normal):
        return "header"

    header_key = _header_key(value)
    if header_key and header_keys.get(header_key, 0) > 1:
        return "header"

    if _RUNNING_HEADER.search(value) and _HEADER_NUMBER_TAIL.search(value):
        return "header"

    if _is_toc(value):
        return "toc"

    if _is_caption(value):
        return "caption"

    if _COMMENT.match(value):
        return "comment"

    if _CODE_SIGNAL.search(value):
        return "code"

    if _is_heading_text(value):
        return "heading"

    predicate = _has_predicate(value)
    if predicate and len(value) <= _DEFINING_SPAN_MAX_CHARS:
        if not _NEGATION.search(value):
            return "definition"

    if _EXAMPLE.match(value):
        return "example"

    return "body"


def _header_key(text: str) -> str:
    """Key for repeated running-header detection, ignoring the page number."""
    value = _norm(text)
    value = _HEADER_NUMBER_TAIL.sub("", value)
    return value


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------


def analyze(pages) -> tuple:
    """Classify every span of every page into :class:`Block` values.

    ``pages`` must be ordered by source then ordinal. Spans are never created,
    reordered or rewritten: a block references existing :class:`SpanRef` ids.
    """
    pages = tuple(pages)
    if not pages:
        return ()

    # 1. Count running-header repeated keys per source (needs the whole source).
    header_counts = {}
    for page in pages:
        for span, text in _page_lines(page):
            key = _header_key(text)
            if key and (_RUNNING_HEADER.search(_norm(text)) or _PAGE_NUMBER.match(_norm(text))):
                header_counts[key] = header_counts.get(key, 0) + 1

    blocks = []
    current_source = None
    scope = []          # persisted across pages of the same source
    section_path = []
    overview_active = False
    summary_active = False

    for page in pages:
        if page.source_id != current_source:
            current_source = page.source_id
            scope = []
            section_path = []
            overview_active = False
            summary_active = False

        classified = []
        for span, text in _page_lines(page):
            kind = _classify_span(text, {}, header_counts, page.ordinal)
            classified.append([span, text, kind])

        # Walk the page in order. A heading updates the scope as it is met, so
        # every span is classified under the scope that precedes it.
        resolved = []       # (span, text, kind, section_path_snapshot, locked)
        for span, text, kind in classified:
            if kind == "heading":
                value = _norm(text)
                level = _heading_level(value) or "item"
                if _OVERVIEW_TITLE.match(value):
                    scope = [("overview", value)]
                    kind = "summary"
                elif _SUMMARY_TITLE.match(value) or _QA_TITLE.match(value):
                    scope = [("summary", value)]
                elif level in ("chapter", "section"):
                    scope = [(level, value)]
                elif level == "subsection":
                    scope = [entry for entry in scope if entry[0] in ("chapter", "section")]
                    scope.append((level, value))
                else:
                    scope.append((level, value))
                section_path = [entry[1] for entry in scope]
                overview_active = any(entry[0] == "overview" for entry in scope)
                summary_active = any(entry[0] == "summary" for entry in scope)
                resolved.append((span, text, kind, tuple(section_path), True))
                continue

            locked = False
            if kind in ("header", "footer", "toc", "caption", "code", "comment"):
                pass
            elif kind == "definition" and (overview_active or summary_active):
                # An overview/summary sentence is not a formal definition.
                kind = "summary" if summary_active else "body"
                locked = True
            elif kind == "body" and summary_active:
                kind = "summary"
                locked = True
            resolved.append((span, text, kind, tuple(section_path), locked))

        plain = [(span, text, kind) for span, text, kind, _, _ in resolved]
        snapshots = {span.id: path for span, _, _, path, _ in resolved}
        span_text = {span.id: text for span, text, _ in plain}
        locked_ids = frozenset(span.id for span, _, _, _, is_locked in resolved if is_locked)
        groups = _group_spans(page, plain, locked=locked_ids)
        groups = _merge_continuation_blocks(page, groups, span_text)

        for ids, kind, flags, confidence in groups:
            if kind == "heading":
                text = span_text[ids[0]]
                level = _heading_level(_norm(text)) or "item"
                path = snapshots[ids[0]]
                blocks.append(Block(
                    source_id=page.source_id,
                    span_ids=ids,
                    section_path=path,
                    kind="heading",
                    terms=(),
                    flags=(*flags, "rule:heading", f"level:{level}"),
                    confidence=confidence,
                ))
                continue
            # A cross-line group takes the scope of its first span.
            blocks.append(Block(
                source_id=page.source_id,
                span_ids=ids,
                section_path=snapshots[ids[0]],
                kind=kind,
                terms=(),
                flags=tuple(flags),
                confidence=confidence,
            ))

    return tuple(blocks)


__all__ = ["analyze"]
