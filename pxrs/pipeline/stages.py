"""Ingestion pipeline.

The same path handles seed data, bulk imports, and the record an evaluator
types in live. There is no separate code path for demo data — which is exactly
why a surprise input behaves identically to everything already in the graph.

Stages are discrete functions sharing a job record. Each writes its status, so
the UI can display the pipeline operating rather than a spinner. Adding a stage
means adding a function to the sequence.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from pxrs.core.models import (
    Edge,
    JobStage,
    Node,
    NodeType,
    Provenance,
    Relation,
)
from pxrs.db.connection import cursor
from pxrs.guardrails.input_validation import ValidationError, validate_submission

log = logging.getLogger(__name__)


@dataclass
class IngestResult:
    job_id: int | None = None
    node_id: int | None = None
    stage: JobStage = JobStage.QUEUED
    sources_found: int = 0
    entities_extracted: int = 0
    edges_created: int = 0
    quarantined: int = 0
    error: str | None = None
    trace: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "node_id": self.node_id,
            "stage": str(self.stage),
            "sources_found": self.sources_found,
            "entities_extracted": self.entities_extracted,
            "edges_created": self.edges_created,
            "quarantined": self.quarantined,
            "error": self.error,
            "trace": self.trace,
        }


class JobTracker:
    """Persists stage transitions so the pipeline is observable."""

    def __init__(self, input_type: NodeType, input_name: str):
        with cursor() as cur:
            cur.execute(
                "INSERT INTO jobs (input_type, input_name, stage) "
                "VALUES (%s, %s, 'queued') RETURNING id",
                (input_type, input_name),
            )
            self.id = cur.fetchone()["id"]

    def advance(self, stage: JobStage, error: str | None = None) -> None:
        with cursor() as cur:
            cur.execute(
                "UPDATE jobs SET stage = %s, error = %s, updated_at = now() "
                "WHERE id = %s",
                (stage, error, self.id),
            )

    def finish(self, result: dict) -> None:
        from psycopg.types.json import Jsonb

        with cursor() as cur:
            cur.execute(
                "UPDATE jobs SET stage = 'complete', result = %s, "
                "updated_at = now() WHERE id = %s",
                (Jsonb(result), self.id),
            )

    @staticmethod
    def status(job_id: int) -> dict | None:
        with cursor() as cur:
            cur.execute("SELECT * FROM jobs WHERE id = %s", (job_id,))
            return cur.fetchone()


class IngestPipeline:
    """Runs an entity through research, extraction, resolution and linking.

    Synchronous by design for the demo. The stages are already discrete and
    the job record already tracks position, so moving to a queue-backed worker
    is a substitution rather than a restructure.
    """

    def __init__(self, research=None, extractor=None, embedder=None,
                 node_repo=None, edge_repo=None, source_repo=None,
                 quarantine_repo=None, audit_repo=None,
                 threshold: float | None = None,
                 merge_threshold: float | None = None):
        from pxrs.db.repositories import (
            AuditRepository,
            EdgeRepository,
            NodeRepository,
            QuarantineRepository,
            SourceRepository,
        )

        # Both fall back to config/scope.yml's `resolution` section rather
        # than a hardcoded literal here - a hardcoded 0.62 default sat next
        # to Settings.resolution.confidence_threshold (itself correctly
        # sourced from RESOLUTION_THRESHOLD/scope.yml) without ever reading
        # it, and 0.92 was independently duplicated in two methods below.
        # Same class of bug as the cascade min_confidence fix, found by the
        # same grep. See VERIFICATION_REPORT.md.
        if threshold is None or merge_threshold is None:
            from pxrs.config import get_settings

            resolution = get_settings().resolution
            if threshold is None:
                threshold = resolution.confidence_threshold
            if merge_threshold is None:
                merge_threshold = resolution.merge_threshold

        self._research = research
        self._extractor = extractor
        self._embedder = embedder
        self._nodes = node_repo or NodeRepository()
        self._edges = edge_repo or EdgeRepository()
        self._sources = source_repo or SourceRepository()
        self._quarantine = quarantine_repo or QuarantineRepository()
        self._audit = audit_repo or AuditRepository()
        self._threshold = threshold
        self._merge_threshold = merge_threshold

    # ------------------------------------------------------------- components

    def _get_research(self):
        if self._research is None:
            from pxrs.research.web import WebSearchClient
            from pxrs.research.wikipedia import WikipediaClient

            # Wikipedia first (higher-quality definitions), DuckDuckGo as a
            # fallback - each source degrades to [] independently on failure
            # (research/base.py's contract), so losing one never blocks
            # ingestion. Observed live during verification: Wikipedia's edge
            # bot-detection blocks httpx's TLS fingerprint in this
            # environment even with a compliant User-Agent (curl to the
            # identical URL succeeds), which silently zeroed research
            # coverage until DuckDuckGo was added here.
            self._research = [WikipediaClient(), WebSearchClient()]
        return self._research

    def _get_extractor(self):
        if self._extractor is None:
            from pxrs.ai.extractor import Extractor

            self._extractor = Extractor()
        return self._extractor

    def _get_embedder(self):
        if self._embedder is None:
            from pxrs.ai.embeddings import get_embedder

            self._embedder = get_embedder()
        return self._embedder

    # ------------------------------------------------------------------ stages

    def run(self, name: str, node_type: NodeType) -> IngestResult:
        result = IngestResult()

        try:
            clean_name = validate_submission(name)
        except ValidationError as exc:
            self._audit.record("input_rejected",
                               {"input": str(name)[:200], "reason": str(exc)})
            result.error = str(exc)
            result.stage = JobStage.FAILED
            return result

        tracker = JobTracker(node_type, clean_name)
        result.job_id = tracker.id

        try:
            tracker.advance(JobStage.RESEARCHING)
            retrieved = self._research_stage(clean_name, node_type)
            result.sources_found = len(retrieved)
            result.trace.append(f"retrieved {len(retrieved)} sources")

            tracker.advance(JobStage.EXTRACTING)
            extracted = self._extract_stage(clean_name, node_type, retrieved)
            result.entities_extracted = (
                len(extracted.activities) + len(extracted.roles)
                + len(extracted.skills)
            )
            result.trace.append(
                f"extracted {result.entities_extracted} related entities"
            )

            tracker.advance(JobStage.RESOLVING)
            node_id, matched = self._resolve_stage(clean_name, node_type,
                                                   extracted.description)
            result.node_id = node_id
            result.trace.append(
                f"resolved to existing node {node_id}" if matched
                else f"created new node {node_id}"
            )

            tracker.advance(JobStage.LINKING)
            created, quarantined = self._link_stage(node_id, node_type, extracted)
            result.edges_created = created
            result.quarantined = quarantined
            result.trace.append(
                f"linked {created} edges, quarantined {quarantined}"
            )

            self._persist_sources(node_id, retrieved)

            tracker.advance(JobStage.SCORING)
            self._score_stage()
            result.trace.append("scores recomputed")

            tracker.finish(result.as_dict())
            result.stage = JobStage.COMPLETE

        except Exception as exc:  # noqa: BLE001
            log.exception("ingest failed for %r", clean_name)
            tracker.advance(JobStage.FAILED, str(exc)[:500])
            result.error = str(exc)
            result.stage = JobStage.FAILED

        return result

    def _research_stage(self, name: str, node_type: NodeType) -> list:
        from pxrs.config import get_settings
        from pxrs.research.base import build_queries

        queries = build_queries(name, str(node_type), get_settings().industry)
        found = []
        for client in self._get_research():
            for query in queries:
                found.extend(client.search(query, limit=2))
        return found

    def _extract_stage(self, name: str, node_type: NodeType, retrieved: list):
        excerpts = [r.excerpt for r in retrieved if r.excerpt]
        return self._get_extractor().extract_entity(
            name, str(node_type), excerpts
        )

    def _resolve_stage(self, name: str, node_type: NodeType,
                       description: str) -> tuple[int, bool]:
        """Link to an existing node if one is close enough, else create.

        This is what stops a submitted entity arriving as an orphan. An
        unconnected node cannot participate in a cascade, so resolution is the
        difference between storing input and analysing it.
        """
        embedder = self._get_embedder()
        vector = embedder.encode_one(f"{name}. {description or ''}")
        candidates = self._nodes.nearest(vector, node_type, limit=3)

        if candidates and float(candidates[0]["similarity"]) >= self._merge_threshold:
            return candidates[0]["id"], True

        node_id = self._nodes.upsert(
            Node(type=node_type, name=name, description=description,
                 provenance=Provenance.USER_SUBMITTED,
                 attributes={"origin": "user"}),
            embedding=vector,
        )

        if candidates and float(candidates[0]["similarity"]) >= self._threshold:
            self._quarantine.add(
                payload={"new_node": node_id,
                         "possible_duplicate": candidates[0]["id"],
                         "name": name,
                         "candidate_name": candidates[0]["name"]},
                reason="possible duplicate below auto-merge threshold",
                kind="duplicate",
                confidence=float(candidates[0]["similarity"]),
            )
        return node_id, False

    def _link_stage(self, node_id: int, node_type: NodeType,
                    extracted) -> tuple[int, int]:
        """Attach extracted activities, roles and skills.

        Every edge created here must satisfy RELATION_DOMAIN (core/models.py):
        PERFORMS only connects role->activity, REQUIRES only connects
        role/activity->skill. A submitted process is not itself an activity,
        so roles cannot performs it directly - they perform the activities
        it contains. That is why extracted activities are resolved first:
        without them there is no domain-valid target for a role edge on a
        process submission.
        """
        embedder = self._get_embedder()
        created = quarantined = 0

        activity_ids: list[int] = []
        if node_type == NodeType.PROCESS:
            for activity in extracted.activities:
                activity_id, existed = self._resolve_child(
                    embedder, activity.name, activity.description,
                    NodeType.ACTIVITY,
                )
                activity_ids.append(activity_id)
                if not existed and self._edges.upsert(Edge(
                    source_id=node_id, target_id=activity_id,
                    rel=Relation.CONTAINS, confidence=1.0,
                    method="pipeline_link",
                )):
                    created += 1
        elif node_type == NodeType.ACTIVITY:
            activity_ids = [node_id]

        role_targets = activity_ids
        for role_name in extracted.roles:
            matched, confidence = self._match(embedder, role_name, NodeType.ROLE)
            if matched is None:
                continue
            if confidence < self._threshold:
                quarantined += 1
                self._quarantine.add(
                    payload={"node_id": node_id, "candidate": matched,
                             "text": role_name},
                    reason="role link below threshold", kind="link",
                    confidence=confidence,
                )
                continue
            for target_id in role_targets:
                if self._edges.upsert(Edge(
                    source_id=matched, target_id=target_id,
                    rel=Relation.PERFORMS, confidence=confidence,
                    method="pipeline_link",
                )):
                    created += 1

        skill_sources = (
            activity_ids if activity_ids
            else [node_id] if node_type == NodeType.ROLE
            else []
        )
        for skill_name in extracted.skills:
            matched, confidence = self._match(embedder, skill_name, NodeType.SKILL)
            if matched is None or confidence < self._threshold:
                continue
            for source_id in skill_sources:
                if self._edges.upsert(Edge(
                    source_id=source_id, target_id=matched,
                    rel=Relation.REQUIRES, confidence=confidence,
                    method="pipeline_link",
                )):
                    created += 1

        return created, quarantined

    def _match(self, embedder, text: str,
               node_type: NodeType) -> tuple[int | None, float]:
        candidates = self._nodes.nearest(
            embedder.encode_one(text), node_type, limit=1
        )
        if not candidates:
            return None, 0.0
        return candidates[0]["id"], float(candidates[0]["similarity"])

    def _resolve_child(self, embedder, name: str, description: str,
                       node_type: NodeType) -> tuple[int, bool]:
        """Match an existing child node (e.g. an activity within a process)
        or create one. Same merge threshold as _resolve_stage: this is about
        recognising the same real-world entity, not link confidence."""
        vector = embedder.encode_one(f"{name}. {description or ''}")
        candidates = self._nodes.nearest(vector, node_type, limit=1)
        if candidates and float(candidates[0]["similarity"]) >= self._merge_threshold:
            return candidates[0]["id"], True

        node_id = self._nodes.upsert(
            Node(type=node_type, name=name, description=description,
                 provenance=Provenance.USER_SUBMITTED,
                 attributes={"origin": "user"}),
            embedding=vector,
        )
        return node_id, False

    def _persist_sources(self, node_id: int, retrieved: list) -> None:
        from pxrs.core.models import Source

        for item in retrieved:
            source_id = self._sources.upsert(Source(
                url=item.url, title=item.title,
                source_type=item.source_type, excerpt=item.excerpt[:2000],
            ))
            self._sources.link(source_id, node_id=node_id, note="ingestion")

    def _score_stage(self) -> None:
        from pxrs.scoring.registry import recompute_all

        recompute_all(only=["ai_exposure", "centrality"])
