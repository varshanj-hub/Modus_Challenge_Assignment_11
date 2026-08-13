#!/usr/bin/env python3
"""Retroactively enforces the alignment hub cap on existing aligns_with edges.

ActivityAligner's hub cap (config/scoring.yml: alignment.max_activities_per_target)
only stops NEW over-capping as the aligner runs - edges linked before the cap
existed can still exceed it, and did: 3 O*NET tasks had 12, 11 and 9 aligned
PCF activities before this ran. This brings the graph in line with the same
rule the aligner now enforces going forward: for each O*NET task with more
than the cap allows, keep the top N by confidence and quarantine the rest for
review rather than silently deleting them - consistent with how the aligner
itself handles every other rejection.
"""

import sys

from psycopg.types.json import Jsonb

from pxrs.db.connection import cursor
from pxrs.pipeline.aligner import _config_thresholds


def main() -> int:
    max_per_target = _config_thresholds()["max_per_target"]

    with cursor() as cur:
        cur.execute(
            """
            SELECT e.id, e.source_id, e.target_id, e.confidence, e.attributes,
                   src.name AS source_name, tgt.name AS target_name
            FROM edges e
            JOIN nodes src ON src.id = e.source_id
            JOIN nodes tgt ON tgt.id = e.target_id
            WHERE e.rel = 'aligns_with'
            ORDER BY e.target_id, e.confidence DESC
            """
        )
        rows = cur.fetchall()

    by_target: dict[int, list[dict]] = {}
    for row in rows:
        by_target.setdefault(row["target_id"], []).append(row)

    to_prune = [
        row
        for edges in by_target.values() if len(edges) > max_per_target
        for row in edges[max_per_target:]
    ]

    if not to_prune:
        print(f"no target exceeds the cap of {max_per_target}; nothing to prune")
        return 0

    with cursor() as cur:
        for row in to_prune:
            cur.execute("DELETE FROM edges WHERE id = %s", (row["id"],))
            cur.execute(
                """
                INSERT INTO quarantine (kind, payload, reason, confidence)
                VALUES ('alignment', %s, %s, %s)
                """,
                (
                    Jsonb({
                        "source_id": row["source_id"],
                        "target_id": row["target_id"],
                        "source_name": row["source_name"],
                        "target_name": row["target_name"],
                    }),
                    f"retroactive hub cap prune: target already had "
                    f"{max_per_target}+ higher-confidence aligned activities",
                    row["confidence"],
                ),
            )
            print(f"  pruned edge {row['id']}: {row['source_name']!r} -> "
                  f"{row['target_name']!r} (confidence {row['confidence']:.3f})")

    print(f"\npruned {len(to_prune)} edges exceeding the {max_per_target}-per-target cap")
    return 0


if __name__ == "__main__":
    sys.exit(main())
