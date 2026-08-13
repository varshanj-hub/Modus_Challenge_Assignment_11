"""AI opportunity overlay.

The spec requires AI Opportunities as a first-class overlay, not a paragraph.
Each opportunity is a node with structured attributes (intervention type, AI
capability, benefit, risks) linked to the activity it applies to, so it can be
queried, filtered and traversed like anything else in the graph.
"""

from __future__ import annotations

import logging

from pxrs.core.models import Edge, Node, NodeType, Provenance, Relation

log = logging.getLogger(__name__)


class OpportunityGenerator:
    def __init__(self, extractor=None, node_repo=None, edge_repo=None,
                 source_repo=None):
        from pxrs.db.repositories import EdgeRepository, NodeRepository

        self._extractor = extractor
        self._nodes = node_repo or NodeRepository()
        self._edges = edge_repo or EdgeRepository()
        self._sources = source_repo

    def _get_extractor(self):
        if self._extractor is None:
            from pxrs.ai.extractor import Extractor

            self._extractor = Extractor()
        return self._extractor

    def for_activity(self, activity) -> int:
        """Generate and persist opportunities for one activity."""
        sources = []
        if self._sources is not None:
            sources = [
                row["excerpt"] for row in self._sources.for_node(activity.id)
                if row.get("excerpt")
            ]

        result = self._get_extractor().generate_opportunities(
            activity.name, activity.description or "", sources or None
        )

        created = 0
        for opportunity in result.opportunities:
            node_id = self._nodes.upsert(Node(
                type=NodeType.AI_OPPORTUNITY,
                name=opportunity.title,
                description=opportunity.benefit,
                provenance=Provenance.DERIVED,
                external_ref=f"opp:{activity.id}:{_slug(opportunity.title)}",
                attributes={
                    "intervention": str(opportunity.intervention),
                    "capability": opportunity.capability,
                    "benefit": opportunity.benefit,
                    "risks": opportunity.risks,
                    "activity_id": activity.id,
                },
            ))
            if self._edges.upsert(Edge(
                source_id=node_id, target_id=activity.id,
                rel=Relation.ENABLES, provenance=Provenance.DERIVED,
                method="llm_opportunity", confidence=0.7,
            )):
                created += 1
        return created

    def run(self, limit: int | None = None) -> dict:
        """Generate for activities that have an automation score and no
        opportunity yet. Ordered by automation potential so the most relevant
        activities are covered first when a limit is applied."""
        from pxrs.db.connection import cursor

        with cursor() as cur:
            cur.execute(
                """
                SELECT a.id, a.name, a.description
                FROM nodes a
                JOIN scores s ON s.node_id = a.id
                             AND s.metric = 'automation_potential'
                WHERE a.type = 'activity'
                  AND NOT EXISTS (
                    SELECT 1 FROM edges e
                    WHERE e.target_id = a.id AND e.rel = 'enables'
                  )
                ORDER BY s.value DESC
                LIMIT %s
                """,
                (limit or 100,),
            )
            rows = cur.fetchall()

        created = failed = 0
        for row in rows:
            activity = Node(id=row["id"], type=NodeType.ACTIVITY,
                            name=row["name"], description=row["description"])
            try:
                created += self.for_activity(activity)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                log.warning("opportunity generation failed for %s: %s",
                            row["name"], exc)
        return {"activities": len(rows), "opportunities": created,
                "failed": failed}


def _slug(text: str, limit: int = 60) -> str:
    keep = [c.lower() if c.isalnum() else "-" for c in text]
    return "".join(keep).strip("-")[:limit]
