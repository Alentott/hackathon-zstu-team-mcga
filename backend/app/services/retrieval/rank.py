"""Explainable evidence ranking for the V2 retrieval engine (contract 01 §3.3).

Weights live in one table (:data:`WEIGHTS`) so experiments adjust numbers in a
single place. Scores only order candidates; they never certify a fact, and they
are never returned to the public API.

Formula (``question`` mode: definition / explain / compare)::

    match      exact +30 | single_boundary +30 | terms +22 | alias +22
               | gloss +22 | bigram +0..10 (proportional to coverage)
    coverage   word coverage +0..10
    link       confirmed_definition +18 | confirmed_other +10
    attribute  asked-for attribute/aspect present +20
    kind       definition +24 | body +12 | heading +8
    section    block's section title matches the subject +8
    penalty    summary -18 | overview -18 | example -8 | code/comment -35
               | toc/header/footer -50 | disclaimer sentence -35
               | qualifier/embedded mismatch -30

``locate`` mode (keyword / source / original-text lookup) drops the definition
penalties on code, comment, summary and example, because the requested original
text may well be a code line; toc/header/footer and qualifier mismatches stay
penalized.

A weak similarity (single shared bigram below the coverage threshold) is never
scored. Same input gives the same order: ties break by score desc, then source
order, page ordinal, span start, anchor id.
"""

from dataclasses import dataclass, field

# Central weight table. Values are experimental starting points, not
# probabilities. Only relative ordering is meaningful.
WEIGHTS = {
    # subject match channels (the strongest triggered channel is used)
    "exact": 30.0,
    "single_boundary": 30.0,
    "terms": 22.0,
    "alias": 22.0,
    "gloss": 22.0,
    "bigram": 10.0,
    "coverage_max": 10.0,
    # numeric + unit fact match (measurement rows)
    "numeric_unit": 24.0,
    # confirmed concept link (manual knowledge-point association)
    "confirmed_definition": 18.0,
    "confirmed_other": 10.0,
    # asked-for attribute / aspect
    "attribute": 20.0,
    # structural kind
    "definition": 24.0,
    "body": 12.0,
    "section": 8.0,
    # definition-question penalties
    "summary_penalty": -18.0,
    "overview_penalty": -18.0,
    "example_penalty": -8.0,
    "code_penalty": -35.0,
    # kinds that may never stand in for a definition
    "non_evidence_penalty": -50.0,
    # an explicit disclaimer ("不作定义") is not positive support
    "disclaimer_penalty": -35.0,
    # qualified subject matched only through a generic/embedded sibling
    "qualifier_mismatch_penalty": -30.0,
}

NON_EVIDENCE_KINDS = frozenset({"toc", "header", "footer"})
PENALIZED_DEFINITION_KINDS = frozenset({"summary", "example", "code", "comment"})

# Match channels that identify the subject itself. Used by the T06 support gate.
STRONG_MATCHES = frozenset({"exact", "single_boundary"})
WEAK_MATCHES = frozenset({"alias", "gloss", "terms", "bigram"})


@dataclass(frozen=True)
class Features:
    """Scoring inputs for one (subject, block) pair."""

    kind: str
    matched: str = ""                  # exact|single_boundary|alias|gloss|terms|bigram|""
    numeric: bool = False              # numbers + units present as asked
    coverage: float = 0.0              # 0..1
    section_match: bool = False
    attribute: bool = False
    aspect: str = ""
    confirmed_link: str = ""           # "" | "definition" | "other"
    disclaimer: bool = False
    overview: bool = False
    qualifier_mismatch: bool = False
    weak: bool = False                 # never scored
    extra: tuple = field(default_factory=tuple)  # ((part, value, reason), ...)


def score(features: Features, mode: str = "question"):
    """Return ``(score, parts, reasons)`` for one candidate.

    ``parts`` maps a component name to its signed value; ``reasons`` repeats the
    same information as stable, human-readable tokens (``match:exact(+30)``).
    """
    if features.weak:
        return 0.0, {}, ("eliminated:weak_only",)

    parts = {}
    reasons = []

    def add(name, value, label):
        if value:
            parts[name] = round(parts.get(name, 0.0) + value, 2)
            reasons.append(f"{label}({value:+.0f})")

    if features.matched in WEIGHTS and features.matched not in (
            "coverage_max", "definition", "body", "section", "attribute",
            "numeric_unit", "confirmed_definition",
            "confirmed_other", "summary_penalty", "overview_penalty",
            "example_penalty", "code_penalty", "non_evidence_penalty",
            "disclaimer_penalty", "qualifier_mismatch_penalty"):
        if features.matched == "bigram":
            # partial expression only: proportional to bigram coverage
            add("match", round(WEIGHTS["bigram"] * features.coverage, 2),
                "match:bigram")
        else:
            add("match", WEIGHTS[features.matched], f"match:{features.matched}")

    if features.numeric:
        add("numeric", WEIGHTS["numeric_unit"], "numeric:unit")

    coverage = max(0.0, min(1.0, features.coverage)) * WEIGHTS["coverage_max"]
    if coverage > 0:
        add("coverage", round(coverage, 2), "coverage")

    if features.confirmed_link == "definition":
        add("link", WEIGHTS["confirmed_definition"], "link:confirmed_definition")
    elif features.confirmed_link == "other":
        add("link", WEIGHTS["confirmed_other"], "link:confirmed_other")

    if features.attribute:
        label = f"aspect:{features.aspect}" if features.aspect else "attribute:match"
        add("attribute", WEIGHTS["attribute"], label)

    kind = features.kind
    if kind == "definition":
        add("kind", WEIGHTS["definition"], "kind:definition")
    elif kind == "body":
        add("kind", WEIGHTS["body"], "kind:body")
    elif kind == "heading":
        add("kind", WEIGHTS["section"], "kind:heading")

    if features.section_match:
        add("section", WEIGHTS["section"], "section:heading")

    if features.qualifier_mismatch:
        add("qualifier", WEIGHTS["qualifier_mismatch_penalty"],
            "penalty:qualifier_mismatch")

    if kind in NON_EVIDENCE_KINDS:
        add("structure", WEIGHTS["non_evidence_penalty"], f"penalty:{kind}")

    if mode != "locate":
        if kind == "summary":
            add("structure", WEIGHTS["summary_penalty"], "penalty:summary")
        elif kind == "example":
            add("structure", WEIGHTS["example_penalty"], "penalty:example")
        elif kind in ("code", "comment"):
            add("structure", WEIGHTS["code_penalty"], "penalty:code")
        if features.overview:
            add("overview", WEIGHTS["overview_penalty"], "penalty:overview")

    if features.disclaimer:
        add("disclaimer", WEIGHTS["disclaimer_penalty"], "penalty:disclaimer")

    for item in features.extra:
        add(item[0], item[1], item[2])

    total = round(sum(parts.values()), 2)
    return total, parts, tuple(reasons)


def select(ordered, per_subject):
    """Apply the per-subject cap to already ordered ``(sort_key, hit)`` pairs.

    ``ordered`` is sorted globally by the complete stable key (score desc, then
    source order, page order, span start, anchor id) so the kept sequence is
    deterministic. ``per_subject`` limits how many hits one subject may
    contribute; the rest are returned as dropped with a diagnostic reason.
    """
    kept = []
    dropped = []
    counts = {}
    for key, hit in ordered:
        count = counts.get(hit.subject_index, 0)
        if count >= per_subject:
            dropped.append((hit.subject_index, hit, "per_subject_cap"))
            continue
        counts[hit.subject_index] = count + 1
        kept.append(hit)
    return tuple(kept), dropped


def interleave(hits):
    """Round-robin over subjects while preserving each side's own order.

    Used by ``/search`` for a comparison query so one side never crowds out the
    other before truncation; ``retrieve`` itself stays in pure score order.
    """
    buckets = {}
    for hit in hits:
        buckets.setdefault(hit.subject_index, []).append(hit)
    order = sorted(buckets)
    out = []
    position = 0
    while True:
        added = False
        for index in order:
            if position < len(buckets[index]):
                out.append(buckets[index][position])
                added = True
        if not added:
            break
        position += 1
    return tuple(out)


__all__ = [
    "Features", "NON_EVIDENCE_KINDS", "PENALIZED_DEFINITION_KINDS",
    "STRONG_MATCHES", "WEAK_MATCHES", "WEIGHTS", "interleave", "score", "select",
]
