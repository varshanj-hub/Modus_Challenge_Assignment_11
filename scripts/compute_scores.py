#!/usr/bin/env python3
"""Recomputes all scores from graph structure. Pure arithmetic, no LLM."""

import argparse
import logging
import sys

from pxrs.scoring.registry import recompute_all

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", default=None)
    args = parser.parse_args()
    for metric, count in recompute_all(only=args.only).items():
        print(f"  {metric:24} {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
