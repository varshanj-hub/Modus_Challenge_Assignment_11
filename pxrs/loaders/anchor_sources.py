"""Registers the anchor datasets themselves as sources.

Without this, PCF and O*NET nodes would have no evidence rows and the
"show me the research" panel would be empty for the majority of the graph.
Every node in the system should trace to something.
"""

from __future__ import annotations

from pxrs.core.models import NodeType, Source

APQC = Source(
    url="https://www.apqc.org/process-frameworks",
    title="APQC Process Classification Framework 8.0, Cross Industry",
    source_type="framework",
    excerpt=(
        "Cross-industry taxonomy of business processes maintained by APQC. "
        "Supplies the value chain stage, process and activity hierarchy used "
        "in this graph. Licensed for derivative use with attribution."
    ),
)

ONET = Source(
    url="https://www.onetcenter.org/database.html",
    title="O*NET 30.3 Database, U.S. Department of Labor/ETA",
    source_type="dataset",
    excerpt=(
        "Occupational database supplying roles, task statements and skill "
        "importance ratings. Used here under CC BY 4.0; content modified by "
        "selection and projection into a graph model."
    ),
)


def register(source_repo=None, node_repo=None) -> dict[str, int]:
    """Create source rows and link every anchor node to the right one."""
    from pxrs.db.connection import cursor
    from pxrs.db.repositories import NodeRepository, SourceRepository

    source_repo = source_repo or SourceRepository()
    node_repo = node_repo or NodeRepository()

    apqc_id = source_repo.upsert(APQC)
    onet_id = source_repo.upsert(ONET)

    linked = {"apqc": 0, "onet": 0}
    with cursor() as cur:
        for prefix, source_id, key in (
            ("pcf:%", apqc_id, "apqc"),
            ("onet:%", onet_id, "onet"),
        ):
            cur.execute(
                """
                INSERT INTO evidence (node_id, source_id, note)
                SELECT n.id, %s, 'anchor dataset'
                FROM nodes n
                WHERE n.external_ref LIKE %s
                  AND NOT EXISTS (
                    SELECT 1 FROM evidence e
                    WHERE e.node_id = n.id AND e.source_id = %s
                  )
                """,
                (source_id, prefix, source_id),
            )
            linked[key] = cur.rowcount
    return linked
