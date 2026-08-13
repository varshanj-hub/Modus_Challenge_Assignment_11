#!/usr/bin/env python3
"""Reverts scripts/prune_hub_alignments.py.

A blind 50-sample precision re-measurement after the hub cap and retroactive
prune came back exactly flat (74.0% before, 74.0% after) - the cap trims by
confidence, not correctness, and at least one pruned edge was a confirmed
true positive ("Manage exposure risk" -> "Perform risk assessments...")
while a similarly-wrong match at the same hub survived because it happened
to have marginally higher confidence. Since it didn't measurably improve
precision, this restores the pruned edges rather than leave the graph in a
state that removed a proven-correct link for no measured benefit. See
VERIFICATION_REPORT.md for the full before/after.
"""

import sys

from psycopg.types.json import Jsonb

from pxrs.db.connection import cursor


def main() -> int:
    with cursor() as cur:
        cur.execute(
            "SELECT id, payload, confidence FROM quarantine "
            "WHERE reason LIKE 'retroactive hub cap prune%%' AND NOT resolved"
        )
        rows = cur.fetchall()

    if not rows:
        print("nothing to restore")
        return 0

    with cursor() as cur:
        for row in rows:
            payload = row["payload"]
            cur.execute(
                """
                INSERT INTO edges (source_id, target_id, rel, weight, confidence,
                                   provenance, method, attributes)
                VALUES (%s, %s, 'aligns_with', %s, %s, 'derived',
                        'llm_verified', %s)
                ON CONFLICT (source_id, target_id, rel) DO NOTHING
                """,
                (
                    payload["source_id"], payload["target_id"],
                    row["confidence"], row["confidence"],
                    Jsonb({
                        "source_name": payload.get("source_name"),
                        "target_name": payload.get("target_name"),
                        "restored_from_prune": True,
                    }),
                ),
            )
            cur.execute(
                "UPDATE quarantine SET resolved = true, "
                "decision = 'restored - precision experiment showed no improvement' "
                "WHERE id = %s",
                (row["id"],),
            )
            print(f"  restored: {payload.get('source_name')!r} -> "
                  f"{payload.get('target_name')!r}")

    print(f"\nrestored {len(rows)} edges")
    return 0


if __name__ == "__main__":
    sys.exit(main())
