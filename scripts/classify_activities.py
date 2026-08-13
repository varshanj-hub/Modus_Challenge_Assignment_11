#!/usr/bin/env python3
"""Stores the LLM automation signal on each activity.

Kept separate from scoring so the expensive model pass runs once and the
deterministic blend can be recomputed freely afterwards.
"""

import argparse
import logging
import sys

from psycopg.types.json import Jsonb

from pxrs.ai.extractor import Extractor
from pxrs.db.connection import cursor

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()

    with cursor() as cur:
        cur.execute(
            """
            SELECT n.id, n.name, n.description
            FROM nodes n
            WHERE n.type = 'activity'
              AND n.attributes->>'origin' = 'pcf'
              AND NOT (n.attributes ? 'llm_automation')
              AND EXISTS (
                SELECT 1 FROM edges e
                WHERE e.source_id = n.id AND e.rel = 'aligns_with'
              )
            ORDER BY n.id LIMIT %s
            """,
            (args.limit,),
        )
        rows = cur.fetchall()

    extractor = Extractor()
    done = failed = 0
    for row in rows:
        try:
            judgement = extractor.classify_automation(
                row["name"], row["description"] or ""
            )
            with cursor() as cur:
                cur.execute(
                    "UPDATE nodes SET attributes = attributes || %s WHERE id = %s",
                    (Jsonb({"llm_automation": str(judgement.potential),
                            "llm_rationale": judgement.rationale}), row["id"]),
                )
            done += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            logging.warning("classify failed for %s: %s", row["name"], exc)
    print(f"classified {done}, failed {failed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
