"""Frozen internal types for the V2 retrieval engine (contract 01, section 2).

Sequences are tuples. These types never reach the API layer directly and must
not carry private scoring data into Evidence payloads.
"""

from dataclasses import dataclass

# Index layout version and ranking/gating policy version evolve separately.
INDEX_VERSION = 1
POLICY_VERSION = 1

KINDS = frozenset({
    "heading", "definition", "body", "example", "summary", "code",
    "comment", "caption", "toc", "header", "footer", "unknown",
})


class RetrievalIndexError(Exception):
    """Raised when a derived index snapshot is missing, stale or inconsistent."""


@dataclass(frozen=True)
class SpanRef:
    id: str
    start: int
    end: int

    def __post_init__(self):
        if not self.id:
            raise ValueError("SpanRef.id must not be empty")
        if not 0 <= self.start < self.end:
            raise ValueError("SpanRef offsets must satisfy 0 <= start < end")


@dataclass(frozen=True)
class PageInput:
    source_id: str
    ordinal: int
    text: str
    spans: tuple[SpanRef, ...] = ()

    def __post_init__(self):
        if not self.source_id:
            raise ValueError("PageInput.source_id must not be empty")
        if self.ordinal < 1:
            raise ValueError("PageInput.ordinal is 1-based")
        for span in self.spans:
            if span.end > len(self.text):
                raise ValueError("SpanRef exceeds page text")


@dataclass(frozen=True)
class Block:
    source_id: str
    span_ids: tuple[str, ...]
    section_path: tuple[str, ...] = ()
    kind: str = "unknown"
    terms: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    confidence: float = 0.0

    def __post_init__(self):
        if not self.source_id:
            raise ValueError("Block.source_id must not be empty")
        if not self.span_ids or len(set(self.span_ids)) != len(self.span_ids):
            raise ValueError("Block.span_ids must be a non-empty unique sequence")
        if self.kind not in KINDS:
            raise ValueError(f"Invalid block kind: {self.kind}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("Block.confidence must be within 0..1")


@dataclass(frozen=True)
class Subject:
    surface: str
    alternatives: tuple[str, ...] = ()
    qualifiers: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.surface:
            raise ValueError("Subject.surface must not be empty")


@dataclass(frozen=True)
class Query:
    raw: str
    intent: str
    subjects: tuple[Subject, ...] = ()
    aspect: str = ""
    constraints: tuple[str, ...] = ()
    ambiguous: bool = False


@dataclass(frozen=True)
class Hit:
    subject_index: int
    block: Block
    score: float
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class Support:
    ok: bool
    groups: tuple[Hit, ...] = ()
    reason: str = ""
