"""Scoring metrics. Pure functions over graph structure — no I/O at all.

Every function returns (value, inputs) so the caller can persist the inputs
alongside the value. That pairing is what makes an explanation retrievable
rather than regenerated: `graph/explain.py` reads the stored inputs back and
shows the arithmetic.

Formulas are documented in SCORING.md. Weights come from config/scoring.yml.
Nothing here is hardcoded except the structure of the arithmetic itself.
"""

from __future__ import annotations

from dataclasses import dataclass

from pxrs.guardrails.output_validation import clamp01

FORMULA_AUTOMATION = (
    "w_prior * structural_prior + w_llm * llm_signal"
)
FORMULA_EXPOSURE = (
    "sum(automation_potential(a) * importance(a)) / sum(importance(a))"
)
FORMULA_CENTRALITY = "distinct_processes / max_distinct_processes"
FORMULA_CASCADE = "sum(decay^(depth-1) * type_weight) normalised"
FORMULA_RESKILLING = "(declining_share + emerging_share) / 2"


@dataclass(frozen=True)
class SkillProfile:
    """Mean O*NET importance ratings for the two skill groups of one role."""

    enduring: float
    routine: float


def structural_prior(profiles: list[SkillProfile],
                     scale_range: float = 4.0) -> float | None:
    """Automation prior from the skill mix of the roles performing an activity.

    Returns None when no role is linked — the caller then falls back to the
    language signal alone and records reduced confidence.
    """
    if not profiles:
        return None
    enduring = sum(p.enduring for p in profiles) / len(profiles)
    routine = sum(p.routine for p in profiles) / len(profiles)
    return clamp01(0.5 + (routine - enduring) / (2 * scale_range))


def automation_potential(prior: float | None, llm_signal: float,
                         weight_prior: float, weight_llm: float
                         ) -> tuple[float, dict]:
    """Blend the structural and language signals.

    With no prior available the language signal stands alone, and `confidence`
    in the returned inputs drops to 0.5 so the UI can show that.
    """
    if prior is None:
        value = clamp01(llm_signal)
        return value, {
            "structural_prior": None,
            "llm_signal": round(llm_signal, 4),
            "weight_prior": 0.0,
            "weight_llm": 1.0,
            "confidence": 0.5,
            "note": "no linked role; language signal used alone",
        }

    total = weight_prior + weight_llm
    value = clamp01((weight_prior * prior + weight_llm * llm_signal) / total)
    return value, {
        "structural_prior": round(prior, 4),
        "llm_signal": round(llm_signal, 4),
        "weight_prior": weight_prior,
        "weight_llm": weight_llm,
        "confidence": 1.0,
    }


def ai_exposure(activity_scores: list[tuple[float, float]]) -> tuple[float, dict]:
    """Importance-weighted mean automation potential across a role's activities.

    `activity_scores` is a list of (automation_potential, importance) pairs.
    Weighted so a role's core work counts more than a peripheral task.
    """
    if not activity_scores:
        return 0.0, {"activity_count": 0, "note": "no activities linked"}

    weighted = sum(potential * weight for potential, weight in activity_scores)
    total_weight = sum(weight for _, weight in activity_scores)
    if total_weight == 0:
        return 0.0, {"activity_count": len(activity_scores),
                     "note": "zero total importance"}

    value = clamp01(weighted / total_weight)
    return value, {
        "activity_count": len(activity_scores),
        "weighted_sum": round(weighted, 4),
        "total_importance": round(total_weight, 4),
        "mean_potential": round(
            sum(p for p, _ in activity_scores) / len(activity_scores), 4
        ),
    }


def centrality(distinct_processes: int, max_processes: int) -> tuple[float, dict]:
    """How much of the enterprise a role touches, normalised across roles."""
    if max_processes <= 0:
        return 0.0, {"distinct_processes": distinct_processes,
                     "max_processes": max_processes}
    value = clamp01(distinct_processes / max_processes)
    return value, {
        "distinct_processes": distinct_processes,
        "max_processes": max_processes,
    }


def cascade_severity(downstream: list[tuple[str, int]], decay: float,
                     type_weights: dict[str, float],
                     normaliser: float | None = None) -> tuple[float, dict]:
    """Weighted, depth-decayed count of everything an activity would disrupt.

    `downstream` is a list of (node_type, depth) pairs. Depth 1 is directly
    adjacent. The decay factor is a modelling choice, not a measurement — it is
    in config precisely so it can be argued with.
    """
    if not downstream:
        return 0.0, {"downstream_count": 0, "decay": decay}

    raw = 0.0
    by_type: dict[str, int] = {}
    by_depth: dict[int, int] = {}
    for node_type, depth in downstream:
        weight = type_weights.get(node_type, 0.5)
        raw += (decay ** max(0, depth - 1)) * weight
        by_type[node_type] = by_type.get(node_type, 0) + 1
        by_depth[depth] = by_depth.get(depth, 0) + 1

    value = clamp01(raw / normaliser) if normaliser else raw
    return value, {
        "downstream_count": len(downstream),
        "raw_severity": round(raw, 4),
        "normaliser": normaliser,
        "decay": decay,
        "by_type": by_type,
        "by_depth": {str(k): v for k, v in sorted(by_depth.items())},
    }


def reskilling_pressure(declining: int, total_skills: int, emerging: int,
                        max_emerging: int) -> tuple[float, dict]:
    """Combines skill decline and new-skill demand into one pressure figure."""
    declining_share = declining / total_skills if total_skills else 0.0
    emerging_share = emerging / max_emerging if max_emerging else 0.0
    value = clamp01((declining_share + emerging_share) / 2)
    return value, {
        "declining_skills": declining,
        "total_skills": total_skills,
        "declining_share": round(declining_share, 4),
        "emerging_skills": emerging,
        "max_emerging": max_emerging,
        "emerging_share": round(emerging_share, 4),
    }


def normalise(values: dict[int, float]) -> dict[int, float]:
    """Min-max normalise a set of raw scores to 0-1.

    Returns all 0.0 when every value is identical, rather than dividing by
    zero — a flat distribution carries no ranking information.
    """
    if not values:
        return {}
    lo, hi = min(values.values()), max(values.values())
    if hi - lo < 1e-12:
        return {k: 0.0 for k in values}
    return {k: clamp01((v - lo) / (hi - lo)) for k, v in values.items()}
