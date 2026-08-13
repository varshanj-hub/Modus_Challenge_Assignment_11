"""Future-change overlay.

The spec asks for two overlays: AI Opportunities and Future Change. This is
the second. For each role, existing skills are classified by trajectory and,
where a skill is declining or changing, the successor skill is created as a
future_skill node linked by transitions_to.

That makes "which roles require the greatest reskilling" answerable from the
graph rather than from an opinion.
"""

from __future__ import annotations

import logging

from pxrs.core.models import Edge, Node, NodeType, Provenance, Relation

log = logging.getLogger(__name__)


class TransitionClassifier:
    def __init__(self, extractor=None, node_repo=None, edge_repo=None):
        from pxrs.db.repositories import EdgeRepository, NodeRepository

        self._extractor = extractor
        self._nodes = node_repo or NodeRepository()
        self._edges = edge_repo or EdgeRepository()

    def _get_extractor(self):
        if self._extractor is None:
            from pxrs.ai.extractor import Extractor

            self._extractor = Extractor()
        return self._extractor

    def for_role(self, role_id: int, role_name: str) -> dict:
        from pxrs.db.connection import cursor

        with cursor() as cur:
            cur.execute(
                """
                SELECT s.id, s.name FROM edges e
                JOIN nodes s ON s.id = e.target_id AND s.type = 'skill'
                WHERE e.source_id = %s AND e.rel = 'requires'
                ORDER BY e.weight DESC NULLS LAST LIMIT 12
                """,
                (role_id,),
            )
            skills = cur.fetchall()

            cur.execute(
                """
                SELECT round(avg(sc.value)::numeric, 2) AS mean_potential,
                       count(*) AS activities
                FROM edges e
                JOIN scores sc ON sc.node_id = e.target_id
                             AND sc.metric = 'automation_potential'
                WHERE e.source_id = %s AND e.rel = 'performs'
                """,
                (role_id,),
            )
            profile = cur.fetchone() or {}

        if not skills:
            return {"classified": 0, "future_skills": 0}

        summary = (
            f"mean automation potential "
            f"{profile.get('mean_potential', 'unknown')} across "
            f"{profile.get('activities', 0)} activities"
        )
        result = self._get_extractor().classify_transitions(
            role_name, [s["name"] for s in skills], summary
        )

        by_name = {s["name"].lower(): s["id"] for s in skills}
        classified = future_created = 0

        for transition in result.transitions:
            skill_id = by_name.get(transition.skill.lower())
            if skill_id is None:
                continue
            classified += 1

            if not transition.future_skill:
                continue

            future_id = self._nodes.upsert(Node(
                type=NodeType.FUTURE_SKILL,
                name=transition.future_skill,
                description=transition.rationale,
                provenance=Provenance.DERIVED,
                external_ref=f"future:{transition.future_skill.lower()[:80]}",
                attributes={"origin_skill": transition.skill},
            ))
            if self._edges.upsert(Edge(
                source_id=skill_id, target_id=future_id,
                rel=Relation.TRANSITIONS_TO, provenance=Provenance.DERIVED,
                method="llm_transition", confidence=0.7,
                attributes={"trajectory": str(transition.trajectory),
                            "rationale": transition.rationale},
            )):
                future_created += 1
            self._edges.upsert(Edge(
                source_id=role_id, target_id=future_id,
                rel=Relation.REQUIRES, provenance=Provenance.DERIVED,
                method="llm_transition", confidence=0.7,
            ))

        return {"classified": classified, "future_skills": future_created}

    def run(self, limit: int | None = None) -> dict:
        roles = self._nodes.list_by_type(NodeType.ROLE, limit=limit or 100)
        totals = {"roles": 0, "classified": 0, "future_skills": 0, "failed": 0}
        for role in roles:
            try:
                outcome = self.for_role(role.id, role.name)
                totals["roles"] += 1
                totals["classified"] += outcome["classified"]
                totals["future_skills"] += outcome["future_skills"]
            except Exception as exc:  # noqa: BLE001
                totals["failed"] += 1
                log.warning("transition classification failed for %s: %s",
                            role.name, exc)
        return totals
