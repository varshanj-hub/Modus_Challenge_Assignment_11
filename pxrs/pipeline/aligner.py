"""PCF-to-O*NET activity alignment.

This module builds the inferred bridge between APQC PCF activities and O*NET
task statements. The expensive parts are kept at the edge; candidate scoring is
plain Python so the thresholds can be tested without a database or a model.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from pxrs.core.models import (
    AlignmentCandidate,
    Edge,
    Node,
    NodeType,
    Provenance,
    Relation,
)

log = logging.getLogger(__name__)

# Calibrated against the actual output of all-MiniLM-L6-v2 on the PCF/O*NET
# corpus, not assumed - and then re-measured against 50 hand-labelled pairs.
# A first pass at 0.38/0.22 fixed "linked=0" but hand-labelling showed
# structural-signal-only links are unreliable at every confidence level
# observed (9% precision in the 0.30-0.39 band, 50% in 0.40-0.49, 33% in
# 0.50+ on n=3 - too small to trust). There is no confidence band where the
# embedding+overlap blend alone is trustworthy without a model check, so
# accept is set out of reach (score is capped at 1.0) to route every
# candidate through LLM verification; reject still discards the clearly
# implausible tail so verification isn't wasted on obvious non-matches.
# See VERIFICATION_REPORT.md for the measured precision this is based on.
DEFAULT_ACCEPT = 1.01
DEFAULT_REJECT = 0.32
DEFAULT_CANDIDATE_LIMIT = 8

# Measured live: a 50-pair blind sample was 74% precise overall, but 4 of 5
# wrong pairs pointed at the same O*NET task ("Perform risk assessments to
# develop response strategies") - one generic sentence over-attracting
# several semantically-distinct PCF governance activities. Checked the real
# in-degree distribution: 12, 11, 9 for the three worst offenders, then a
# clean drop to a cluster at 4 and below - a data-grounded cliff, not a
# guess. 5 permits genuine one-to-many matches (several PCF activities can
# legitimately share one O*NET task) while cutting off the pathological
# cases. See VERIFICATION_REPORT.md.
DEFAULT_MAX_PER_TARGET = 5


def _config_thresholds() -> dict:
    """Alignment thresholds from config/scoring.yml, falling back to the
    calibrated module defaults if the config is missing the section."""
    try:
        from pxrs.scoring.config import get_scoring_config

        cfg = get_scoring_config().get("alignment") or {}
    except Exception:  # noqa: BLE001 - config is optional, defaults stand in
        cfg = {}
    return {
        "accept": float(cfg.get("accept_threshold", DEFAULT_ACCEPT)),
        "reject": float(cfg.get("reject_threshold", DEFAULT_REJECT)),
        "top_k": int(cfg.get("top_k", DEFAULT_CANDIDATE_LIMIT)),
        "max_per_target": int(cfg.get("max_activities_per_target",
                                      DEFAULT_MAX_PER_TARGET)),
    }

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "by",
    "for",
    "from",
    "in",
    "into",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
}


@dataclass
class AlignmentStats:
    considered: int = 0
    candidates: int = 0
    auto_accepted: int = 0
    verified_accepted: int = 0
    verified_rejected: int = 0
    rejected: int = 0
    capped: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def linked(self) -> int:
        return self.auto_accepted + self.verified_accepted

    def as_dict(self) -> dict:
        return {
            "considered": self.considered,
            "candidates": self.candidates,
            "auto_accepted": self.auto_accepted,
            "verified_accepted": self.verified_accepted,
            "verified_rejected": self.verified_rejected,
            "rejected": self.rejected,
            "capped": self.capped,
            "linked": self.linked,
            "errors": list(self.errors),
        }

    def __str__(self) -> str:
        return (
            "AlignmentStats("
            f"considered={self.considered}, candidates={self.candidates}, "
            f"linked={self.linked}, auto_accepted={self.auto_accepted}, "
            f"verified_accepted={self.verified_accepted}, "
            f"verified_rejected={self.verified_rejected}, "
            f"rejected={self.rejected}, capped={self.capped}, "
            f"errors={len(self.errors)})"
        )


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def token_overlap(left: str | None, right: str | None) -> float:
    """Jaccard overlap for meaningful tokens in two activity descriptions."""
    left_tokens = _tokens(left)
    right_tokens = _tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def build_candidate(source_id: int, source_name: str,
                    source_description: str | None,
                    row: dict) -> AlignmentCandidate:
    target_text = _candidate_text(row)
    source_text = " ".join(
        part for part in (source_name, source_description or "") if part
    )
    return AlignmentCandidate(
        source_id=source_id,
        target_id=int(row["id"]),
        source_name=source_name,
        target_name=str(row.get("name") or ""),
        similarity=clamp01(float(row.get("similarity") or 0.0)),
        token_overlap=token_overlap(source_text, target_text),
    )


def classify(candidate: AlignmentCandidate, accept: float = DEFAULT_ACCEPT,
             reject: float = DEFAULT_REJECT) -> str:
    if candidate.score >= accept:
        return "accept"
    if candidate.score >= reject:
        return "verify"
    return "reject"


class ActivityAligner:
    """Align PCF activities to O*NET task activities."""

    def __init__(self, *, embedder=None, llm=None, node_repo=None,
                 edge_repo=None, quarantine_repo=None,
                 accept_threshold: float | None = None,
                 reject_threshold: float | None = None,
                 candidate_limit: int | None = None,
                 max_per_target: int | None = None):
        from pxrs.db.repositories import (
            EdgeRepository,
            NodeRepository,
            QuarantineRepository,
        )

        cfg = _config_thresholds()
        self._embedder = embedder
        self._llm = llm
        self._nodes = node_repo or NodeRepository()
        self._edges = edge_repo or EdgeRepository()
        self._quarantine = quarantine_repo or QuarantineRepository()
        self._accept = accept_threshold if accept_threshold is not None else cfg["accept"]
        self._reject = reject_threshold if reject_threshold is not None else cfg["reject"]
        self._candidate_limit = candidate_limit or cfg["top_k"]
        self._max_per_target = (max_per_target if max_per_target is not None
                                else cfg["max_per_target"])

    def run(self, limit: int | None = None, resume: bool = True) -> AlignmentStats:
        """`resume=True` (the default) skips PCF activities that already
        have an `aligns_with` edge or an open alignment-quarantine entry, so
        re-running after an interruption (e.g. a rate-limited LLM) picks up
        where it left off instead of re-spending quota re-verifying work
        already paid for. Pass `resume=False` to force a full re-run."""
        stats = AlignmentStats()
        activities = self._pcf_activity_vectors(limit, resume)
        # Seeded from the database so the cap holds across resumed runs, not
        # just within one process. See DEFAULT_MAX_PER_TARGET for why this
        # exists: a handful of generic O*NET tasks otherwise absorb many
        # semantically-distinct PCF activities, and the LLM verifier alone
        # doesn't reliably catch it (it verified the wrong ones too).
        target_counts = self._edges.target_counts(Relation.ALIGNS_WITH)

        for activity, vector in activities:
            stats.considered += 1
            try:
                candidates = self.candidates_for(activity, vector)
                stats.candidates += len(candidates)
                if not candidates:
                    continue

                ranked = sorted(candidates, key=lambda c: -c.score)
                best = next(
                    (c for c in ranked
                     if target_counts.get(c.target_id, 0) < self._max_per_target),
                    None,
                )
                if best is None:
                    stats.capped += 1
                    self._quarantine_candidate(
                        ranked[0],
                        f"every candidate target already has "
                        f"{self._max_per_target}+ aligned activities (hub cap)",
                    )
                    continue

                bucket = classify(best, self._accept, self._reject)
                if bucket == "accept":
                    self._persist(best, method="embedding_overlap")
                    stats.auto_accepted += 1
                    target_counts[best.target_id] = target_counts.get(best.target_id, 0) + 1
                elif bucket == "verify":
                    verified = self._verify(best)
                    if verified is True:
                        accepted = best.model_copy(update={"verified": True})
                        self._persist(accepted, method="llm_verified")
                        stats.verified_accepted += 1
                        target_counts[best.target_id] = target_counts.get(best.target_id, 0) + 1
                    elif verified is False:
                        stats.verified_rejected += 1
                        self._quarantine_candidate(best, "llm rejected alignment")
                    else:
                        stats.rejected += 1
                        self._quarantine_candidate(best, "llm unsure on alignment")
                else:
                    stats.rejected += 1
            except Exception as exc:  # noqa: BLE001
                message = f"{activity.id}: {exc}"
                log.exception("alignment failed for %s", activity.id)
                stats.errors.append(message[:500])

        return stats

    def pending(self, limit: int | None = None, resume: bool = True) -> int:
        """How many PCF activities a run() with these arguments would
        process. Zero side effects - no candidate scoring, no model calls,
        no quarantine writes - for --dry-run."""
        return len(self._pcf_activity_vectors(limit, resume))

    def candidates_for(self, activity: Node,
                       embedding: list[float] | None = None
                       ) -> list[AlignmentCandidate]:
        if activity.id is None:
            return []
        vector = embedding
        if vector is None:
            text = _node_text(activity)
            vector = self._get_embedder().encode_one(text)
        rows = self._nodes.nearest(
            vector, NodeType.ACTIVITY, limit=self._candidate_limit, origin="onet"
        )
        return [
            build_candidate(activity.id, activity.name, activity.description, row)
            for row in rows
            if int(row["id"]) != activity.id
        ]

    def _pcf_activities(self, limit: int | None) -> list[Node]:
        requested = limit or 5000
        activities = self._nodes.list_by_type_and_origin(
            NodeType.ACTIVITY, "pcf", limit=requested
        )
        return [node for node in activities if node.id is not None]

    def _pcf_activity_vectors(self, limit: int | None,
                              resume: bool = True) -> list[tuple[Node, list[float]]]:
        requested = limit or 5000
        kwargs = {}
        if resume:
            kwargs = {
                "exclude_processed_rel": Relation.ALIGNS_WITH.value,
                "exclude_processed_quarantine_kind": "alignment",
            }
        return [
            (node, vector)
            for node, vector in self._nodes.list_by_type_and_origin_with_embeddings(
                NodeType.ACTIVITY, "pcf", limit=requested, **kwargs
            )
            if node.id is not None and vector
        ]

    def _get_embedder(self):
        if self._embedder is None:
            from pxrs.ai.embeddings import get_embedder

            self._embedder = get_embedder()
        return self._embedder

    def _verify(self, candidate: AlignmentCandidate) -> bool | None:
        if self._llm is None:
            return None
        question = (
            "Do these two business activities describe substantially the same "
            "work activity?"
        )
        context = (
            f"PCF activity: {candidate.source_name}\n"
            f"O*NET task: {candidate.target_name}\n"
            f"Similarity: {candidate.similarity:.3f}\n"
            f"Token overlap: {candidate.token_overlap:.3f}"
        )
        return self._llm.verify(question, context)

    def _persist(self, candidate: AlignmentCandidate, method: str) -> None:
        self._edges.upsert(Edge(
            source_id=candidate.source_id,
            target_id=candidate.target_id,
            rel=Relation.ALIGNS_WITH,
            weight=candidate.score,
            confidence=candidate.score,
            provenance=Provenance.DERIVED,
            method=method,
            attributes={
                "source_name": candidate.source_name,
                "target_name": candidate.target_name,
                "similarity": candidate.similarity,
                "token_overlap": candidate.token_overlap,
                "verified": candidate.verified,
            },
        ))

    def _quarantine_candidate(self, candidate: AlignmentCandidate,
                              reason: str) -> None:
        self._quarantine.add(
            payload=candidate.model_dump(),
            reason=reason,
            kind="alignment",
            confidence=candidate.score,
        )


def _tokens(text: str | None) -> set[str]:
    return {
        token
        for token in _TOKEN_RE.findall((text or "").lower())
        if len(token) > 2 and token not in _STOPWORDS
    }


def _node_text(node: Node) -> str:
    return " ".join(part for part in (node.name, node.description or "") if part)


def _candidate_text(row: dict) -> str:
    return " ".join(
        str(part)
        for part in (row.get("name"), row.get("description"))
        if part
    )
