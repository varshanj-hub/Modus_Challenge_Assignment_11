#!/usr/bin/env python3
"""Generates the AI-opportunity overlay.

Runs OpportunityGenerator over activities that already have an
automation_potential score and no opportunity node yet, ordered by score so
the most relevant activities are covered first when a limit is applied. Run
after compute_scores.py, since it reads that score to pick candidates.
"""

import argparse
import logging
import sys

from pxrs.pipeline.opportunities import OpportunityGenerator

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=100,
                        help="only generate for the first N activities")
    args = parser.parse_args()

    stats = OpportunityGenerator().run(limit=args.limit)
    print(stats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
