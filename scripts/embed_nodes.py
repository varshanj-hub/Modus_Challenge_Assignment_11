#!/usr/bin/env python3
"""Backfills embeddings for nodes that lack them.

Batched — embedding one row at a time is the single biggest avoidable cost.
"""

import logging
import sys

from pxrs.ai.embeddings import get_embedder
from pxrs.db.repositories import NodeRepository

logging.basicConfig(level=logging.INFO, format="%(message)s")
BATCH = 256


def main() -> int:
    repo, embedder = NodeRepository(), get_embedder()
    total = 0
    while True:
        pending = repo.missing_embeddings(limit=BATCH)
        if not pending:
            break
        texts = [f"{n.name}. {n.description or ''}".strip() for n in pending]
        vectors = embedder.encode(texts)
        total += repo.set_embeddings(
            [(node.id, vec) for node, vec in zip(pending, vectors)]
        )
        print(f"  embedded {total}")
    print(f"Done. {total} nodes embedded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
