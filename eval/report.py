#!/usr/bin/env python3
"""Evaluation harness.

Two things are measured against hand-labelled samples: alignment precision and
extraction precision. The derived scores are deliberately NOT measured, because
no ground truth exists for them — see RESULTS.md for how that is handled.

Workflow:
  1. python eval/report.py --sample-alignment 50   writes pairs to label
  2. open eval/alignment_labels.csv, fill the `correct` column with y/n
  3. python eval/report.py                          prints precision
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALIGNMENT_CSV = HERE / "alignment_labels.csv"
EXTRACTION_CSV = HERE / "extraction_labels.csv"


def wilson_interval(correct: int, total: int, z: float = 1.96
                    ) -> tuple[float, float]:
    """Wilson score interval — honest about small samples.

    A normal approximation misbehaves badly at n=50 near the extremes, which is
    exactly the regime this harness runs in.
    """
    if total == 0:
        return (0.0, 0.0)
    p = correct / total
    denominator = 1 + z**2 / total
    centre = (p + z**2 / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2))
    margin /= denominator
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def sample_alignment(n: int) -> int:
    """Write a random sample of alignment edges for manual labelling."""
    from pxrs.db.connection import cursor

    with cursor() as cur:
        cur.execute(
            """
            SELECT e.id AS edge_id, src.name AS pcf_activity,
                   tgt.name AS onet_task, e.confidence,
                   e.attributes->>'similarity' AS similarity,
                   e.attributes->>'token_overlap' AS token_overlap,
                   e.attributes->>'verified' AS verified
            FROM edges e
            JOIN nodes src ON src.id = e.source_id
            JOIN nodes tgt ON tgt.id = e.target_id
            WHERE e.rel = 'aligns_with'
            ORDER BY random() LIMIT %s
            """,
            (n,),
        )
        rows = cur.fetchall()

    with ALIGNMENT_CSV.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["edge_id", "pcf_activity", "onet_task", "confidence",
                         "similarity", "token_overlap", "verified", "correct"])
        for row in rows:
            writer.writerow([row["edge_id"], row["pcf_activity"],
                             row["onet_task"], round(row["confidence"], 3),
                             row["similarity"], row["token_overlap"],
                             row["verified"], ""])
    print(f"Wrote {len(rows)} pairs to {ALIGNMENT_CSV}")
    print("Fill the 'correct' column with y or n, then re-run without --sample.")
    return len(rows)


def score_file(path: Path, label: str) -> dict | None:
    if not path.exists():
        print(f"{label}: no label file at {path}")
        return None

    with path.open() as fh:
        rows = [r for r in csv.DictReader(fh)
                if (r.get("correct") or "").strip().lower() in ("y", "n")]

    if not rows:
        print(f"{label}: label file exists but nothing is labelled yet")
        return None

    correct = sum(1 for r in rows if r["correct"].strip().lower() == "y")
    total = len(rows)
    lo, hi = wilson_interval(correct, total)

    print(f"\n{label}")
    print(f"  labelled      {total}")
    print(f"  correct       {correct}")
    print(f"  precision     {correct / total:.1%}")
    print(f"  95% interval  {lo:.1%} to {hi:.1%}")

    # Precision by confidence band tells you whether the threshold is right.
    bands: dict[str, list[bool]] = {}
    for row in rows:
        try:
            confidence = float(row.get("confidence") or 0)
        except ValueError:
            continue
        band = f"{int(confidence * 10) / 10:.1f}"
        bands.setdefault(band, []).append(
            row["correct"].strip().lower() == "y"
        )
    if bands:
        print("  by confidence band:")
        for band in sorted(bands):
            hits = bands[band]
            print(f"    {band}+  n={len(hits):<4} "
                  f"precision={sum(hits) / len(hits):.0%}")

    return {"total": total, "correct": correct,
            "precision": correct / total, "interval": (lo, hi)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-alignment", type=int, default=None)
    args = parser.parse_args()

    if args.sample_alignment:
        sample_alignment(args.sample_alignment)
        return 0

    score_file(ALIGNMENT_CSV, "Alignment precision (PCF activity -> O*NET task)")
    score_file(EXTRACTION_CSV, "Extraction precision")

    print("\nNot measured: derived scores (ai_exposure, automation_potential,")
    print("cascade_severity). No ground truth exists. What is validated instead")
    print("is reproducibility, decomposability, and directional sensitivity —")
    print("see tests/test_scoring.py and SCORING.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
