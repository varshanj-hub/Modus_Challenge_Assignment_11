#!/usr/bin/env python3
"""Audits every edge in the live database against RELATION_DOMAIN.

The write-time guard in db.repositories.EdgeRepository stops new violations
from being written, but data loaded before the guard existed - or written by
a future caller that bypasses EdgeRepository - would not be caught by it.
Run this any time the graph's structural integrity needs a direct answer,
e.g. right before a demo.
"""

import sys

from pxrs.core.models import RELATION_DOMAIN, NodeType, Relation
from pxrs.db.connection import cursor


def main() -> int:
    with cursor() as cur:
        cur.execute(
            """
            SELECT e.rel, src.type AS source_type, tgt.type AS target_type,
                   count(*) AS n
            FROM edges e
            JOIN nodes src ON src.id = e.source_id
            JOIN nodes tgt ON tgt.id = e.target_id
            GROUP BY 1, 2, 3 ORDER BY 1, 2, 3
            """
        )
        rows = cur.fetchall()

    violations = []
    for row in rows:
        rel = Relation(row["rel"])
        pair = (NodeType(row["source_type"]), NodeType(row["target_type"]))
        allowed = RELATION_DOMAIN.get(rel, set())
        marker = "OK" if pair in allowed else "VIOLATION"
        if marker == "VIOLATION":
            violations.append(row)
        print(f"  {marker:9} {row['rel']:16} {row['source_type']:18} -> "
              f"{row['target_type']:18} {row['n']:6}")

    print()
    if violations:
        print(f"{len(violations)} relation-domain violation(s) found.")
        return 1
    print("No relation-domain violations. Every edge in the graph satisfies "
          "RELATION_DOMAIN.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
