#!/usr/bin/env python3
"""Exports the research-sources deliverable as CSV."""

import csv
import sys
from pathlib import Path

from pxrs.db.repositories import SourceRepository

OUT = Path("docs/research_sources.csv")


def main() -> int:
    rows = SourceRepository().export_all()
    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "url", "title", "source_type",
                         "retrieved_at", "excerpt"])
        for row in rows:
            writer.writerow([row["id"], row["url"], row["title"],
                             row["source_type"], row["retrieved_at"],
                             (row["excerpt"] or "")[:300]])
    print(f"wrote {len(rows)} sources to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
