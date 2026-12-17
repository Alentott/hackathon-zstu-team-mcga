"""V2 retrieval engine internals. Never imported by the API layer directly."""

from app.services.retrieval import store
from app.services.retrieval.types import (
    INDEX_VERSION, POLICY_VERSION, Block, Hit, PageInput, Query,
    RetrievalIndexError, SpanRef, Subject, Support,
)

__all__ = [
    "INDEX_VERSION", "POLICY_VERSION", "Block", "Hit", "PageInput", "Query",
    "RetrievalIndexError", "SpanRef", "Subject", "Support", "store",
]
