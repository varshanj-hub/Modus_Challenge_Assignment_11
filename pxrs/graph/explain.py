"""Explanations.

Nothing here generates text. An explanation is assembled from stored data:
the formula as written in SCORING.md, the inputs recorded when the score was
computed, and the evidence rows linked to the node.

That is the whole difference between this and a chatbot. Ask the same question
twice and you get byte-identical output, because there is no model in the path.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pxrs.db.connection import cursor


@dataclass
class Explanation:
    node_id: int
    node_name: str
    node_type: str
    metric: str
    value: float
    formula: str | None
    inputs: dict = field(default_factory=dict)
    contributors: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    computed_at: str | None = None

    def as_dict(self) -> dict:
        return {
            "node": {"id": self.node_id, "name": self.node_name,
                     "type": self.node_type},
            "metric": self.metric,
            "value": self.value,
            "formula": self.formula,
            "inputs": self.inputs,
            "contributors": self.contributors,
            "evidence": self.evidence,
            "computed_at": self.computed_at,
        }


def explain(node_id: int, metric: str) -> Explanation | None:
    """Retrieve a stored score together with everything behind it."""
    with cursor() as cur:
        cur.execute(
            """
            SELECT n.id, n.name, n.type, s.metric, s.value, s.inputs,
                   s.formula, s.computed_at
            FROM scores s
            JOIN nodes n ON n.id = s.node_id
            WHERE s.node_id = %s AND s.metric = %s
            """,
            (node_id, metric),
        )
        row = cur.fetchone()
        if row is None:
            return None

    return Explanation(
        node_id=row["id"],
        node_name=row["name"],
        node_type=row["type"],
        metric=row["metric"],
        value=float(row["value"]),
        formula=row["formula"],
        inputs=row["inputs"] or {},
        contributors=_contributors(node_id, metric),
        evidence=_evidence(node_id),
        computed_at=str(row["computed_at"]),
    )


def _contributors(node_id: int, metric: str) -> list[dict]:
    """The specific nodes that fed this metric, with their own values.

    Answers the follow-up question — not just "what is the number" but
    "which activities made it that number".
    """
    if metric == "ai_exposure":
        sql = """
            SELECT a.id, a.name, e.weight AS importance,
                   sc.value AS automation_potential
            FROM edges e
            JOIN nodes a ON a.id = e.target_id AND a.type = 'activity'
            LEFT JOIN scores sc ON sc.node_id = a.id
                               AND sc.metric = 'automation_potential'
            WHERE e.source_id = %s AND e.rel = 'performs'
            ORDER BY sc.value DESC NULLS LAST
            LIMIT 15
        """
    elif metric == "automation_potential":
        sql = """
            SELECT r.id, r.name, e.confidence AS link_confidence,
                   NULL::real AS importance
            FROM edges e
            JOIN nodes r ON r.id = e.source_id AND r.type = 'role'
            WHERE e.target_id = %s AND e.rel = 'performs'
            LIMIT 15
        """
    elif metric == "cascade_severity":
        sql = """
            SELECT n.id, n.name, e.confidence AS link_confidence,
                   NULL::real AS importance
            FROM edges e
            JOIN nodes n ON n.id = e.target_id
            WHERE e.source_id = %s AND e.rel = 'aligns_with'
            ORDER BY e.confidence DESC
            LIMIT 15
        """
    else:
        return []

    with cursor() as cur:
        cur.execute(sql, (node_id,))
        return cur.fetchall()


def _evidence(node_id: int) -> list[dict]:
    with cursor() as cur:
        cur.execute(
            """
            SELECT s.id, s.url, s.title, s.source_type, s.excerpt, s.retrieved_at
            FROM evidence ev
            JOIN sources s ON s.id = ev.source_id
            WHERE ev.node_id = %s
            ORDER BY s.retrieved_at DESC
            LIMIT 10
            """,
            (node_id,),
        )
        return cur.fetchall()


def explain_edge(edge_id: int) -> dict | None:
    """Why does this link exist, and how confident is it?

    Most useful for derived alignment edges, where the answer is the
    similarity, the token overlap, and whether the model verified it.
    """
    with cursor() as cur:
        cur.execute(
            """
            SELECT e.id, e.rel, e.confidence, e.method, e.provenance,
                   e.attributes,
                   src.id AS source_node_id, src.name AS source_name,
                   src.type AS source_type,
                   tgt.id AS target_node_id, tgt.name AS target_name,
                   tgt.type AS target_type
            FROM edges e
            JOIN nodes src ON src.id = e.source_id
            JOIN nodes tgt ON tgt.id = e.target_id
            WHERE e.id = %s
            """,
            (edge_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None

        cur.execute(
            """
            SELECT s.url, s.title, s.excerpt, s.source_type
            FROM evidence ev JOIN sources s ON s.id = ev.source_id
            WHERE ev.edge_id = %s
            """,
            (edge_id,),
        )
        row["evidence"] = cur.fetchall()

    row["interpretation"] = _interpret(row)
    return row


def _interpret(row: dict) -> str:
    """A fixed-template sentence — chosen from stored values, not generated."""
    attributes = row.get("attributes") or {}
    if row["provenance"] == "anchor":
        return (
            f"Stated directly by the source dataset "
            f"({row.get('method') or 'anchor'}). Not inferred."
        )
    verified = attributes.get("verified")
    verdict = {
        True: "confirmed by model verification",
        False: "contradicted by model verification",
        None: "not verified by the model",
    }[verified if verified in (True, False) else None]
    return (
        f"Derived link. Embedding similarity "
        f"{attributes.get('similarity', 'n/a')}, token overlap "
        f"{attributes.get('token_overlap', 'n/a')}, {verdict}."
    )
