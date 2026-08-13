#!/usr/bin/env python3
"""Builds the PCF-to-O*NET activity alignment.

This is the load-bearing step: it is the only inferred link in the chain from
process to role. Run with --no-llm to measure how much the model contributes
over the structural signals alone.
"""

import argparse
import logging
import sys

from pxrs.pipeline.aligner import ActivityAligner

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None,
                        help="only align the first N PCF activities")
    parser.add_argument("--no-llm", action="store_true",
                        help="structural signals only, no verification calls")
    parser.add_argument("--accept", type=float, default=None,
                        help="override the auto-accept threshold")
    parser.add_argument("--reject", type=float, default=None,
                        help="override the auto-reject threshold")
    parser.add_argument("--force", action="store_true",
                        help="re-run every activity, including ones already "
                             "linked or quarantined (default: resume, "
                             "skipping work already done)")
    parser.add_argument("--dry-run", action="store_true",
                        help="report how many activities would be processed "
                             "and exit, without calling the model")
    args = parser.parse_args()

    if args.dry_run:
        # Count only - no candidate scoring, no quarantine writes, no model
        # calls. Calling run() here would not be a dry run: a "verify"
        # bucket candidate with no LLM resolves to "unsure" and is quarantined
        # for real, which is a side effect a dry run must not have.
        n = ActivityAligner(llm=None).pending(args.limit, resume=not args.force)
        print(f"dry run: {n} activities would be processed "
              f"(resume={not args.force})")
        return 0

    llm = None
    if not args.no_llm:
        try:
            from pxrs.ai.llm import get_llm

            llm = get_llm()
        except Exception as exc:  # noqa: BLE001
            print(f"LLM unavailable ({exc}); continuing without verification.")

    kwargs = {"llm": llm}
    if args.accept is not None:
        kwargs["accept_threshold"] = args.accept
    if args.reject is not None:
        kwargs["reject_threshold"] = args.reject

    stats = ActivityAligner(**kwargs).run(limit=args.limit, resume=not args.force)
    print(stats)
    if stats.errors:
        print(f"  {len(stats.errors)} errors, first: {stats.errors[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
