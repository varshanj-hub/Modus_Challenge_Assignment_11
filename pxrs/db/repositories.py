"""Repositories. All SQL against application tables lives here.

Callers work in domain models; nothing above this layer sees a cursor.
Writes are idempotent so the pipeline can be re-run safely.

Bulk paths matter: the O*NET projection touches ~1500 tasks, and one round
trip per row is the difference between two seconds and two minutes.
"""

from __future__ import annotations

import logging
from typing import Iterable, Sequence

from psycopg.types.json import Jsonb

from pxrs.core.models import (
    AlignmentCandidate,
    Edge,
    Node,
    NodeType,
    Relation,
    Score,
    Source,
)
from pxrs.db.connection import cursor

log = logging.getLogger(__name__)

_NODE_FIELDS = ("id", "type", "name", "description", "provenance",
                "external_ref", "attributes", "created_at")

BATCH = 500


def _to_node(row: dict) -> Node:
    return Node(**{k: row[k] for k in _NODE_FIELDS})


def _parse_vector(value) -> list[float]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if raw.startswith("[") and raw.endswith("]"):
            raw = raw[1:-1]
        return [float(part) for part in raw.split(",") if part]
    return [float(part) for part in value]


class NodeRepository:
    def upsert(self, node: Node, embedding: Sequence[float] | None = None) -> int:
        with cursor() as cur:
            if node.external_ref:
                cur.execute(
                    """
                    INSERT INTO nodes (type, name, description, provenance,
                                       external_ref, attributes, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (type, external_ref) WHERE external_ref IS NOT NULL
                    DO UPDATE SET name        = EXCLUDED.name,
                                  description = EXCLUDED.description,
                                  attributes  = EXCLUDED.attributes,
                                  embedding   = COALESCE(EXCLUDED.embedding,
                                                         nodes.embedding)
                    RETURNING id
                    """,
                    (node.type, node.name, node.description, node.provenance,
                     node.external_ref, Jsonb(node.attributes), embedding),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO nodes (type, name, description, provenance,
                                       attributes, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (node.type, node.name, node.description, node.provenance,
                     Jsonb(node.attributes), embedding),
                )
            return cur.fetchone()["id"]

    def bulk_upsert(self, nodes: Iterable[Node]) -> int:
        """Batched insert for anchor loading. Nodes must carry external_ref."""
        batch: list[tuple] = []
        total = 0
        with cursor() as cur:
            for node in nodes:
                if not node.external_ref:
                    self.upsert(node)
                    total += 1
                    continue
                batch.append((node.type, node.name, node.description,
                              node.provenance, node.external_ref,
                              Jsonb(node.attributes)))
                if len(batch) >= BATCH:
                    total += _flush_nodes(cur, batch)
                    batch = []
            if batch:
                total += _flush_nodes(cur, batch)
        return total

    def get(self, node_id: int) -> Node | None:
        with cursor() as cur:
            cur.execute("SELECT * FROM nodes WHERE id = %s", (node_id,))
            row = cur.fetchone()
            return _to_node(row) if row else None

    def by_external_ref(self, node_type: NodeType, ref: str) -> Node | None:
        with cursor() as cur:
            cur.execute(
                "SELECT * FROM nodes WHERE type = %s AND external_ref = %s",
                (node_type, ref),
            )
            row = cur.fetchone()
            return _to_node(row) if row else None

    def ids_by_external_refs(self, node_type: NodeType,
                             refs: Sequence[str]) -> dict[str, int]:
        """Bulk external_ref -> id lookup. One query regardless of input size."""
        if not refs:
            return {}
        with cursor() as cur:
            cur.execute(
                "SELECT external_ref, id FROM nodes "
                "WHERE type = %s AND external_ref = ANY(%s)",
                (node_type, list(refs)),
            )
            return {r["external_ref"]: r["id"] for r in cur.fetchall()}

    def list_by_type(self, node_type: NodeType, limit: int = 5000) -> list[Node]:
        with cursor() as cur:
            cur.execute(
                "SELECT * FROM nodes WHERE type = %s ORDER BY id LIMIT %s",
                (node_type, limit),
            )
            return [_to_node(r) for r in cur.fetchall()]

    def list_by_type_and_origin(self, node_type: NodeType, origin: str,
                                limit: int = 5000) -> list[Node]:
        with cursor() as cur:
            cur.execute(
                "SELECT * FROM nodes WHERE type = %s "
                "AND attributes->>'origin' = %s ORDER BY id LIMIT %s",
                (node_type, origin, limit),
            )
            return [_to_node(r) for r in cur.fetchall()]

    def list_by_type_and_origin_with_embeddings(
        self, node_type: NodeType, origin: str, limit: int = 5000,
        exclude_processed_rel: str | None = None,
        exclude_processed_quarantine_kind: str | None = None,
    ) -> list[tuple[Node, list[float]]]:
        """`exclude_processed_*` make a bulk run resumable: a node with an
        outgoing edge of `exclude_processed_rel`, or an open quarantine entry
        of `exclude_processed_kind` naming it as `source_id`, already
        represents a decision that was paid for (a model call, a persisted
        edge, or a quarantine record) and should not be redone."""
        clauses = ["type = %s", "attributes->>'origin' = %s", "embedding IS NOT NULL"]
        params: list = [node_type, origin]
        if exclude_processed_rel:
            clauses.append(
                "NOT EXISTS (SELECT 1 FROM edges e WHERE e.source_id = nodes.id "
                "AND e.rel = %s)"
            )
            params.append(exclude_processed_rel)
        if exclude_processed_quarantine_kind:
            clauses.append(
                "NOT EXISTS (SELECT 1 FROM quarantine q WHERE NOT q.resolved "
                "AND q.kind = %s AND q.payload->>'source_id' = nodes.id::text)"
            )
            params.append(exclude_processed_quarantine_kind)
        params.append(limit)

        with cursor() as cur:
            cur.execute(
                f"SELECT {', '.join(_NODE_FIELDS)}, embedding::text AS embedding "
                f"FROM nodes WHERE {' AND '.join(clauses)} ORDER BY id LIMIT %s",
                tuple(params),
            )
            return [(_to_node(r), _parse_vector(r["embedding"]))
                    for r in cur.fetchall()]

    def search_by_name(self, query: str, limit: int = 20) -> list[Node]:
        with cursor() as cur:
            cur.execute(
                "SELECT * FROM nodes WHERE name ILIKE %s ORDER BY length(name) "
                "LIMIT %s",
                (f"%{query}%", limit),
            )
            return [_to_node(r) for r in cur.fetchall()]

    def missing_embeddings(self, node_type: NodeType | None = None,
                           limit: int = 500) -> list[Node]:
        with cursor() as cur:
            if node_type:
                cur.execute(
                    "SELECT * FROM nodes WHERE embedding IS NULL AND type = %s "
                    "ORDER BY id LIMIT %s",
                    (node_type, limit),
                )
            else:
                cur.execute(
                    "SELECT * FROM nodes WHERE embedding IS NULL "
                    "ORDER BY id LIMIT %s",
                    (limit,),
                )
            return [_to_node(r) for r in cur.fetchall()]

    def set_embeddings(self, pairs: Sequence[tuple[int, Sequence[float]]]) -> int:
        """Batched embedding write."""
        if not pairs:
            return 0
        with cursor() as cur:
            cur.executemany(
                "UPDATE nodes SET embedding = %s WHERE id = %s",
                [(list(vec), node_id) for node_id, vec in pairs],
            )
            return len(pairs)

    def nearest(self, embedding: Sequence[float], node_type: NodeType,
                limit: int = 8,
                origin: str | None = None) -> list[dict]:
        """Vector similarity within one node type.

        Cosine distance is converted to a 0-1 similarity so callers never need
        to know which operator was used.

        `origin` restricts the search to one taxonomy. This is a positive
        filter rather than an exclusion: a negative filter silently passes
        every row whose attribute is absent, which is how PCF activities once
        crowded O*NET tasks out of the aligner's candidate list.
        """
        vector = list(embedding)
        clause = ""
        params: list = [vector, node_type]
        if origin:
            clause = "AND attributes->>'origin' = %s"
            params.append(origin)
        params.extend([vector, limit])

        with cursor() as cur:
            cur.execute(
                f"""
                SELECT id, name, description, attributes,
                       1 - (embedding <=> %s::vector) AS similarity
                FROM nodes
                WHERE type = %s AND embedding IS NOT NULL {clause}
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                tuple(params),
            )
            return cur.fetchall()

    def count_by_type(self) -> dict[str, int]:
        with cursor() as cur:
            cur.execute("SELECT type, count(*) AS n FROM nodes GROUP BY type")
            return {r["type"]: r["n"] for r in cur.fetchall()}


def _flush_nodes(cur, batch: list[tuple]) -> int:
    cur.executemany(
        """
        INSERT INTO nodes (type, name, description, provenance,
                           external_ref, attributes)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (type, external_ref) WHERE external_ref IS NOT NULL
        DO UPDATE SET name        = EXCLUDED.name,
                      description = EXCLUDED.description,
                      attributes  = EXCLUDED.attributes
        """,
        batch,
    )
    return len(batch)


class EdgeRepository:
    """The single choke point every edge write goes through - which is why
    the relation-domain guard lives here rather than in each caller. A bug
    in the ingestion pipeline once wrote role--performs-->process edges
    (RELATION_DOMAIN only permits role->activity) because nothing on the
    write path checked; this guard makes that class of bug structurally
    impossible to write, not just something a caller has to remember to
    validate. See guardrails.output_validation.partition_by_domain for the
    pure check this delegates to.
    """

    def upsert(self, edge: Edge) -> int | None:
        _, rejected = self._partition([edge])
        if rejected:
            _, reason = rejected[0]
            log.warning("edge rejected, relation domain violation: %s", reason)
            return None

        with cursor() as cur:
            cur.execute(
                """
                INSERT INTO edges (source_id, target_id, rel, weight, confidence,
                                   provenance, method, attributes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (source_id, target_id, rel)
                DO UPDATE SET confidence = GREATEST(edges.confidence,
                                                    EXCLUDED.confidence),
                              weight     = EXCLUDED.weight,
                              attributes = EXCLUDED.attributes
                RETURNING id
                """,
                (edge.source_id, edge.target_id, edge.rel, edge.weight,
                 edge.confidence, edge.provenance, edge.method,
                 Jsonb(edge.attributes)),
            )
            row = cur.fetchone()
            return row["id"] if row else None

    def bulk_upsert(self, edges: Iterable[Edge]) -> int:
        valid, rejected = self._partition(list(edges))
        if rejected:
            log.warning(
                "bulk_upsert dropped %d edge(s) for relation domain "
                "violations, first: %s", len(rejected), rejected[0][1],
            )

        batch: list[tuple] = []
        total = 0
        with cursor() as cur:
            for edge in valid:
                if edge.source_id == edge.target_id:
                    continue
                batch.append((edge.source_id, edge.target_id, edge.rel,
                              edge.weight, edge.confidence, edge.provenance,
                              edge.method, Jsonb(edge.attributes)))
                if len(batch) >= BATCH:
                    total += _flush_edges(cur, batch)
                    batch = []
            if batch:
                total += _flush_edges(cur, batch)
        return total

    def _partition(self, edges: list[Edge]
                   ) -> tuple[list[Edge], list[tuple[Edge, str]]]:
        from pxrs.guardrails.output_validation import partition_by_domain

        node_ids = {e.source_id for e in edges} | {e.target_id for e in edges}
        if not node_ids:
            return edges, []
        with cursor() as cur:
            cur.execute("SELECT id, type FROM nodes WHERE id = ANY(%s)",
                       (list(node_ids),))
            node_types = {r["id"]: r["type"] for r in cur.fetchall()}
        return partition_by_domain(edges, node_types)

    def neighbours(self, node_id: int, rel: Relation | None = None) -> list[dict]:
        """Adjacent nodes in both directions, with the relation and direction."""
        with cursor() as cur:
            if rel:
                cur.execute(_NEIGHBOUR_SQL + " AND e.rel = %s",
                            (node_id, node_id, node_id, node_id, rel))
            else:
                cur.execute(_NEIGHBOUR_SQL,
                            (node_id, node_id, node_id, node_id))
            return cur.fetchall()

    def target_counts(self, rel: Relation) -> dict[int, int]:
        """How many edges of this relation currently point at each target.
        Used to cap how many PCF activities may align to one O*NET task -
        a small number of generic O*NET tasks otherwise absorb many
        semantically-distinct PCF activities (see VERIFICATION_REPORT.md)."""
        with cursor() as cur:
            cur.execute(
                "SELECT target_id, count(*) AS n FROM edges "
                "WHERE rel = %s GROUP BY target_id",
                (rel,),
            )
            return {r["target_id"]: r["n"] for r in cur.fetchall()}

    def for_nodes(self, node_ids: Sequence[int]) -> list[dict]:
        if not node_ids:
            return []
        with cursor() as cur:
            cur.execute(
                "SELECT * FROM edges WHERE source_id = ANY(%s) "
                "OR target_id = ANY(%s)",
                (list(node_ids), list(node_ids)),
            )
            return cur.fetchall()


_NEIGHBOUR_SQL = """
SELECT e.id AS edge_id, e.rel, e.confidence, e.weight, e.method, e.provenance,
       n.id AS node_id, n.type, n.name, n.description,
       CASE WHEN e.source_id = %s THEN 'out' ELSE 'in' END AS direction
FROM edges e
JOIN nodes n
  ON n.id = CASE WHEN e.source_id = %s THEN e.target_id ELSE e.source_id END
WHERE (e.source_id = %s OR e.target_id = %s)
"""


def _flush_edges(cur, batch: list[tuple]) -> int:
    cur.executemany(
        """
        INSERT INTO edges (source_id, target_id, rel, weight, confidence,
                           provenance, method, attributes)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (source_id, target_id, rel)
        DO UPDATE SET confidence = GREATEST(edges.confidence,
                                            EXCLUDED.confidence),
                      weight     = EXCLUDED.weight,
                      attributes = EXCLUDED.attributes
        """,
        batch,
    )
    return len(batch)


class SourceRepository:
    def upsert(self, source: Source,
               embedding: Sequence[float] | None = None) -> int:
        with cursor() as cur:
            cur.execute(
                """
                INSERT INTO sources (url, title, source_type, excerpt, embedding)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (source.url, source.title, source.source_type,
                 source.excerpt, embedding),
            )
            return cur.fetchone()["id"]

    def link(self, source_id: int, *, node_id: int | None = None,
             edge_id: int | None = None, note: str | None = None) -> None:
        with cursor() as cur:
            cur.execute(
                "INSERT INTO evidence (node_id, edge_id, source_id, note) "
                "VALUES (%s, %s, %s, %s)",
                (node_id, edge_id, source_id, note),
            )

    def link_many(self, source_id: int, node_ids: Sequence[int],
                  note: str | None = None) -> int:
        if not node_ids:
            return 0
        with cursor() as cur:
            cur.executemany(
                "INSERT INTO evidence (node_id, source_id, note) "
                "VALUES (%s, %s, %s)",
                [(nid, source_id, note) for nid in node_ids],
            )
            return len(node_ids)

    def for_node(self, node_id: int) -> list[dict]:
        with cursor() as cur:
            cur.execute(
                """
                SELECT s.id, s.url, s.title, s.source_type, s.excerpt,
                       s.retrieved_at, ev.note
                FROM evidence ev
                JOIN sources s ON s.id = ev.source_id
                WHERE ev.node_id = %s
                ORDER BY s.retrieved_at DESC
                """,
                (node_id,),
            )
            return cur.fetchall()

    def export_all(self) -> list[dict]:
        """Research-sources deliverable."""
        with cursor() as cur:
            cur.execute(
                "SELECT id, url, title, source_type, retrieved_at, excerpt "
                "FROM sources ORDER BY id"
            )
            return cur.fetchall()


class ScoreRepository:
    def upsert(self, score: Score) -> None:
        with cursor() as cur:
            cur.execute(
                """
                INSERT INTO scores (node_id, metric, value, inputs, formula)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (node_id, metric)
                DO UPDATE SET value       = EXCLUDED.value,
                              inputs      = EXCLUDED.inputs,
                              formula     = EXCLUDED.formula,
                              computed_at = now()
                """,
                (score.node_id, score.metric, score.value,
                 Jsonb(score.inputs), score.formula),
            )

    def bulk_upsert(self, scores: Iterable[Score]) -> int:
        rows = [(s.node_id, s.metric, s.value, Jsonb(s.inputs), s.formula)
                for s in scores]
        if not rows:
            return 0
        with cursor() as cur:
            cur.executemany(
                """
                INSERT INTO scores (node_id, metric, value, inputs, formula)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (node_id, metric)
                DO UPDATE SET value       = EXCLUDED.value,
                              inputs      = EXCLUDED.inputs,
                              formula     = EXCLUDED.formula,
                              computed_at = now()
                """,
                rows,
            )
        return len(rows)

    def get(self, node_id: int, metric: str) -> dict | None:
        with cursor() as cur:
            cur.execute(
                "SELECT * FROM scores WHERE node_id = %s AND metric = %s",
                (node_id, metric),
            )
            return cur.fetchone()

    def for_node(self, node_id: int) -> list[dict]:
        with cursor() as cur:
            cur.execute("SELECT * FROM scores WHERE node_id = %s "
                        "ORDER BY metric", (node_id,))
            return cur.fetchall()

    def top(self, metric: str, node_type: NodeType | None = None,
            limit: int = 10) -> list[dict]:
        with cursor() as cur:
            if node_type:
                cur.execute(
                    """
                    SELECT n.id, n.name, n.type, s.value, s.inputs, s.formula
                    FROM scores s JOIN nodes n ON n.id = s.node_id
                    WHERE s.metric = %s AND n.type = %s
                    ORDER BY s.value DESC LIMIT %s
                    """,
                    (metric, node_type, limit),
                )
            else:
                cur.execute(
                    """
                    SELECT n.id, n.name, n.type, s.value, s.inputs, s.formula
                    FROM scores s JOIN nodes n ON n.id = s.node_id
                    WHERE s.metric = %s ORDER BY s.value DESC LIMIT %s
                    """,
                    (metric, limit),
                )
            return cur.fetchall()


class QuarantineRepository:
    def add(self, payload: dict, reason: str, kind: str = "resolution",
            confidence: float | None = None, job_id: int | None = None) -> None:
        with cursor() as cur:
            cur.execute(
                "INSERT INTO quarantine (job_id, kind, payload, reason, confidence) "
                "VALUES (%s, %s, %s, %s, %s)",
                (job_id, kind, Jsonb(payload), reason, confidence),
            )

    def pending(self, limit: int = 100) -> list[dict]:
        with cursor() as cur:
            cur.execute(
                "SELECT * FROM quarantine WHERE NOT resolved "
                "ORDER BY created_at DESC LIMIT %s",
                (limit,),
            )
            return cur.fetchall()

    def resolve(self, quarantine_id: int, decision: str) -> None:
        with cursor() as cur:
            cur.execute(
                "UPDATE quarantine SET resolved = true, decision = %s WHERE id = %s",
                (decision, quarantine_id),
            )

    def stats(self) -> dict:
        with cursor() as cur:
            cur.execute(
                "SELECT resolved, count(*) AS n FROM quarantine GROUP BY resolved"
            )
            rows = {r["resolved"]: r["n"] for r in cur.fetchall()}
            return {"open": rows.get(False, 0), "resolved": rows.get(True, 0)}


class AuditRepository:
    def record(self, event: str, detail: dict | None = None) -> None:
        with cursor() as cur:
            cur.execute(
                "INSERT INTO audit_log (event, detail) VALUES (%s, %s)",
                (event, Jsonb(detail or {})),
            )

    def recent(self, limit: int = 50) -> list[dict]:
        with cursor() as cur:
            cur.execute(
                "SELECT * FROM audit_log ORDER BY created_at DESC LIMIT %s",
                (limit,),
            )
            return cur.fetchall()


class LLMCallRepository:
    def record(self, component: str, usage: dict, job_id: int | None = None,
               ok: bool = True) -> None:
        with cursor() as cur:
            cur.execute(
                """
                INSERT INTO llm_calls (job_id, component, model, prompt_tokens,
                                       output_tokens, latency_ms, ok)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (job_id, component, usage.get("model"),
                 usage.get("promptTokenCount"), usage.get("candidatesTokenCount"),
                 usage.get("latency_ms"), ok),
            )

    def summary(self) -> list[dict]:
        with cursor() as cur:
            cur.execute(
                """
                SELECT component,
                       count(*) AS calls,
                       sum(COALESCE(prompt_tokens, 0)
                           + COALESCE(output_tokens, 0)) AS tokens,
                       round(avg(latency_ms)) AS avg_latency_ms,
                       count(*) FILTER (WHERE NOT ok) AS failures
                FROM llm_calls GROUP BY component ORDER BY calls DESC
                """
            )
            return cur.fetchall()
