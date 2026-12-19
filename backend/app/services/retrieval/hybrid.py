"""V2 local dense recall. Only caller-validated textbook groups enter the pool."""
from array import array
from collections import OrderedDict
from dataclasses import replace
from hashlib import sha256
import json
import math
import operator
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock

from .types import Hit

_ENCODER = Path.home() / "Library/Application Support/TraceReview/local/encode-zh-v1"
_DIM = 640
_CACHE_LIMIT = 2048
_MAX_BLOCKS = 512
_cache = OrderedDict()
_lock = Lock()


def _encode(rows):
    rows = [text.rstrip("。！？?! .\n") or text for text in rows]
    result = subprocess.run([str(_ENCODER)], input=json.dumps(rows, ensure_ascii=False).encode(),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=4, check=True, env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"})
    if len(result.stdout) != len(rows) * _DIM * 4:
        raise ValueError("invalid local vector shape")
    floats = array("f")
    floats.frombytes(result.stdout)
    if not all(map(math.isfinite, floats)):
        raise ValueError("invalid local vector")
    return [floats[i:i + _DIM] for i in range(0, len(floats), _DIM)]


def _vectors(cid, rows, stats):
    # No plaintext queries or quotes in the cache. Never look up a source by cache key.
    keys = [(cid, sha256(text.encode()).digest()) for text in rows]
    with _lock:
        missing = {k: text for k, text in zip(keys, rows) if k not in _cache}
        stats["dense_misses"] = len(missing)
        if missing:
            for key, vector in zip(missing, _encode(list(missing.values())), strict=True):
                _cache[key] = vector
        vectors = [_cache[k] for k in keys]
        for key in keys:
            _cache.move_to_end(key)
        while len(_cache) > _CACHE_LIMIT:
            _cache.popitem(last=False)
        return vectors


def _fuse(index, lexical, dense, limit):
    """Weighted reciprocal rank fusion. Keep lexical evidence, including conflicts."""
    scored = {}
    for rank, hit in enumerate(lexical, 1):
        scored[hit.block.span_ids] = (1 / (16 + rank), hit)
    for rank, block in enumerate(dense, 1):
        anchor = block.span_ids
        old, hit = scored.get(anchor, (0, Hit(index, block, 0, ())))
        scored[anchor] = (old + 0.75 / (16 + rank),
                          replace(hit, reasons=hit.reasons + ("local:semantic",)))
    # Do not evict a lexical hit merely because another block is similar.
    ordered = sorted(scored.values(), key=lambda pair: -pair[0])
    lexical_ids = {h.block.span_ids for h in lexical}
    remaining = limit - len(lexical_ids)
    result = []
    for value, hit in ordered:
        if hit.block.span_ids not in lexical_ids:
            if remaining <= 0:
                continue
            remaining -= 1
        result.append(replace(hit, score=value))
    return result


def _available():
    return sys.platform == "darwin" and _ENCODER.is_file()


def fuse(ctx, query, hits, limit, stats):
    stats["dense_status"] = "disabled"
    if os.getenv("TRACEREVIEW_SEMANTIC", "auto").lower() in {"off", "false", "0"}:
        return hits
    if not _available():
        stats["dense_status"] = "unavailable"
        return hits
    if query.ambiguous or not 1 <= len(query.subjects) <= 2 or stats.get("needs_backfill"):
        return hits
    pool = [b for b in ctx.blocks if b.kind in {"definition", "body"}
            and not any("overview" in flag for flag in b.flags)]
    if not pool or len(pool) > _MAX_BLOCKS:
        stats["dense_status"] = "empty" if not pool else "over_limit"
        return hits
    texts = [ctx.quote(b)[:384] for b in pool]
    prompts = [query.raw[:384]] if len(query.subjects) == 1 else [
        s.surface[:128] + "。" + query.raw[:256] for s in query.subjects]
    if query.aspect == "reverse_definition":
        prompts = [query.subjects[0].surface[:128]]
    try:
        vectors = _vectors(ctx.cid, prompts + texts, stats)
    except (OSError, subprocess.SubprocessError, ValueError):
        stats["dense_status"] = "fallback"
        return hits
    stats["dense_status"] = "active"
    stats["dense_pool"] = len(pool)
    merged = []
    for index, prompt in enumerate(vectors[:len(prompts)]):
        distances = [(sum(map(operator.mul, prompt, vec)), block)
                     for vec, block in zip(vectors[len(prompts):], pool)]
        distances.sort(key=lambda row: -row[0])
        # Short definition fragments have less shared punctuation and lower
        # absolute scores. Keep only near-neighbours of their best match.
        floor = max(0.90, distances[0][0] - 0.008) if query.aspect == "reverse_definition" else 0.96
        dense = [b for similarity, b in distances[:limit] if similarity >= floor]
        lexical = [h for h in hits if h.subject_index == index]
        merged.extend(_fuse(index, lexical, dense, limit))
    stats["dense_added"] = sum(h.reasons == ("local:semantic",) for h in merged)
    return tuple(merged)
