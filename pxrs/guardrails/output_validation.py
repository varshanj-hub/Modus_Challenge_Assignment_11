"""Output guardrails.

Schema validation in core.schemas bounds *what shape* a model may return. This
module bounds *whether the result is admissible*: is the claim grounded in the
source it cites, does the edge connect legal node types, is the value in range.

Every function here is pure, so all of it is unit tested without a database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pxrs.core.models import RELATION_DOMAIN, Edge, NodeType, Relation

STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "for", "in", "on", "with", "by",
    "is", "are", "be", "as", "at", "from", "that", "this", "it", "its", "into",
    "management", "manage", "managing", "process", "activity", "business",
}

MIN_GROUNDING_OVERLAP = 0.30


class OutputRejected(ValueError):
    """Raised when a model output fails an admissibility check."""


def tokenise(text: str) -> set[str]:
    """Lowercase alphanumeric tokens, stopwords and very short words removed."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def token_overlap(left: str, right: str) -> float:
    """Jaccard-style containment, normalised by the smaller token set.

    Containment rather than Jaccard because an activity name is often a short
    phrase inside a much longer task statement, and plain Jaccard punishes that
    length asymmetry unfairly.
    """
    a, b = tokenise(left), tokenise(right)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


@dataclass
class GroundingResult:
    grounded: bool
    overlap: float
    missing: tuple[str, ...] = ()


def check_grounding(claim: str, source_text: str,
                    threshold: float = MIN_GROUNDING_OVERLAP) -> GroundingResult:
    """Verify a claim's key terms actually appear in the source it cites.

    Cheap, and it catches hallucination and successful injection in one check:
    an injected instruction that produces an unrelated claim will not overlap
    with the retrieved text it supposedly came from.
    """
    claim_tokens = tokenise(claim)
    if not claim_tokens:
        return GroundingResult(grounded=False, overlap=0.0)
    source_tokens = tokenise(source_text)
    present = claim_tokens & source_tokens
    overlap = len(present) / len(claim_tokens)
    return GroundingResult(
        grounded=overlap >= threshold,
        overlap=round(overlap, 4),
        missing=tuple(sorted(claim_tokens - source_tokens))[:10],
    )


@dataclass
class InvariantReport:
    ok: bool = True
    violations: list[str] = field(default_factory=list)

    def fail(self, message: str) -> None:
        self.ok = False
        self.violations.append(message)


def check_edge(edge: Edge, source_type: NodeType,
               target_type: NodeType) -> InvariantReport:
    """Structural rules an edge must satisfy before it may be written."""
    report = InvariantReport()

    if edge.source_id == edge.target_id:
        report.fail("self-loop")

    if not 0.0 <= edge.confidence <= 1.0:
        report.fail(f"confidence out of range: {edge.confidence}")

    allowed = RELATION_DOMAIN.get(edge.rel)
    if allowed is not None and (source_type, target_type) not in allowed:
        report.fail(
            f"relation '{edge.rel}' may not connect "
            f"{source_type} -> {target_type}"
        )

    return report


def partition_by_domain(
    edges: list[Edge], node_types: dict[int, NodeType]
) -> tuple[list[Edge], list[tuple[Edge, str]]]:
    """Split edges into (domain-valid, rejected-with-reason).

    Pure: takes an already-fetched id -> type map rather than querying, so
    the write-time guard in db.repositories.EdgeRepository can be unit
    tested without a database. A node id missing from `node_types` is
    treated as valid here and left for the foreign-key constraint to
    reject - this function's job is relation-domain checking, not
    existence checking.
    """
    valid: list[Edge] = []
    rejected: list[tuple[Edge, str]] = []
    for edge in edges:
        source_type = node_types.get(edge.source_id)
        target_type = node_types.get(edge.target_id)
        if source_type is None or target_type is None:
            valid.append(edge)
            continue
        report = check_edge(edge, source_type, target_type)
        if report.ok:
            valid.append(edge)
        else:
            rejected.append((edge, "; ".join(report.violations)))
    return valid, rejected


def would_create_cycle(parent_id: int, child_id: int,
                       ancestors: dict[int, int | None]) -> bool:
    """True if making `child_id` a child of `parent_id` closes a loop.

    `ancestors` maps node id to its current parent. Walks upward from the
    proposed parent looking for the child, with a hop cap so a pre-existing
    cycle in the data cannot hang the check.
    """
    seen: set[int] = set()
    current: int | None = parent_id
    hops = 0
    while current is not None and hops < 64:
        if current == child_id:
            return True
        if current in seen:
            return True
        seen.add(current)
        current = ancestors.get(current)
        hops += 1
    return False


def validate_score(value: float, metric: str) -> float:
    """Scores are always 0-1. A value outside that means a formula bug."""
    numeric = float(value)
    if numeric != numeric:  # NaN
        raise OutputRejected(f"metric '{metric}' produced NaN")
    if numeric in (float("inf"), float("-inf")):
        raise OutputRejected(f"metric '{metric}' produced infinity")
    return clamp01(numeric)
