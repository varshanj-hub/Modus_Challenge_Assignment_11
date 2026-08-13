#!/usr/bin/env python3
"""Generates the future-change overlay.

Runs TransitionClassifier over every role: classifies each current skill's
trajectory and, where it is declining or changing, creates the successor
future_skill node linked by transitions_to. Run after compute_scores.py,
since the automation-profile summary it shows the model reads
automation_potential.
"""

import argparse
import logging
import sys

from pxrs.pipeline.transitions import TransitionClassifier

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=100,
                        help="only classify the first N roles")
    args = parser.parse_args()

    stats = TransitionClassifier().run(limit=args.limit)
    print(stats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
