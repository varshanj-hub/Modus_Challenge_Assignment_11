"""Score computation and persistence.

The pure arithmetic lives in metrics.py. This module is the I/O half: it reads
graph structure, calls those functions, and writes the results with their
inputs attached.

Metrics are registered rather than hardcoded into a pipeline, so adding one is
a function plus a registry entry.
"""

from __future__ import annotations

import logging
from collections import defaultdict

from pxrs.core.models import NodeType, Score
from pxrs.db.connection import cursor
from pxrs.scoring import metrics
from pxrs.scoring.config import get_scoring_config

log = logging.getLogger(__name__)


def compute_automation_potential(llm_signals: dict[int, float] | None = None
                                 ) -> list[Score]:
    """Blend the O*NET structural prior with the stored language signal.

    `llm_signals` maps activity id -> 0..1. When absent, signals are read from
    each activity's attributes, where the classifier stored them.
    """
    cfg = get_scoring_config()["automation_potential"]
    enduring = cfg["enduring_skills"]
    routine = cfg["routine_skills"]

    profiles = _skill_profiles(enduring, routine)
    signals = llm_signals or _stored_signals()

    scores: list[Score] = []
    with cursor() as cur:
        cur.execute(
            """
            SELECT a.id AS activity_id, r.id AS role_id
            FROM nodes a
            LEFT JOIN edges e ON e.target_id = a.id AND e.rel = 'performs'
            LEFT JOIN nodes r ON r.id = e.source_id AND r.type = 'role'
            WHERE a.type = 'activity'
            """
        )
        role_map: dict[int, list[int]] = defaultdict(list)
        for row in cur.fetchall():
            if row["role_id"]:
                role_map[row["activity_id"]].append(row["role_id"])
            else:
                role_map.setdefault(row["activity_id"], [])

    for activity_id, role_ids in role_map.items():
        signal = signals.get(activity_id)
        if signal is None:
            continue
        relevant = [profiles[rid] for rid in role_ids if rid in profiles]
        prior = metrics.structural_prior(
            relevant, scale_range=cfg["importance_scale_range"]
        )
        value, inputs = metrics.automation_potential(
            prior, signal, cfg["weight_prior"], cfg["weight_llm"]
        )
        inputs["role_count"] = len(relevant)
        scores.append(Score(
            node_id=activity_id, metric="automation_potential",
            value=value, inputs=inputs, formula=metrics.FORMULA_AUTOMATION,
        ))
    return scores


def _skill_profiles(enduring: list[str],
                    routine: list[str]) -> dict[int, metrics.SkillProfile]:
    """Mean O*NET importance per skill group, per role."""
    with cursor() as cur:
        cur.execute(
            """
            SELECT e.source_id AS role_id, s.name, e.weight
            FROM edges e
            JOIN nodes s ON s.id = e.target_id AND s.type = 'skill'
            WHERE e.rel = 'requires' AND e.weight IS NOT NULL
            """
        )
        rows = cur.fetchall()

    buckets: dict[int, dict[str, list[float]]] = defaultdict(
        lambda: {"enduring": [], "routine": []}
    )
    enduring_set = {s.lower() for s in enduring}
    routine_set = {s.lower() for s in routine}

    for row in rows:
        name = (row["name"] or "").lower()
        weight = float(row["weight"])
        if name in enduring_set:
            buckets[row["role_id"]]["enduring"].append(weight)
        elif name in routine_set:
            buckets[row["role_id"]]["routine"].append(weight)

    return {
        role_id: metrics.SkillProfile(
            enduring=sum(v["enduring"]) / len(v["enduring"]) if v["enduring"] else 0.0,
            routine=sum(v["routine"]) / len(v["routine"]) if v["routine"] else 0.0,
        )
        for role_id, v in buckets.items()
        if v["enduring"] or v["routine"]
    }


def _stored_signals() -> dict[int, float]:
    mapping = get_scoring_config()["automation_potential"]["llm_signal_map"]
    with cursor() as cur:
        cur.execute(
            """
            SELECT id, attributes->>'llm_automation' AS signal
            FROM nodes
            WHERE type = 'activity' AND attributes ? 'llm_automation'
            """
        )
        return {
            row["id"]: float(mapping.get(row["signal"], 0.5))
            for row in cur.fetchall()
        }


def compute_ai_exposure() -> list[Score]:
    with cursor() as cur:
        cur.execute(
            """
            SELECT r.id AS role_id,
                   COALESCE(sc.value, 0.5) AS potential,
                   COALESCE(e.weight, 1.0) AS importance
            FROM nodes r
            JOIN edges e ON e.source_id = r.id AND e.rel = 'performs'
            LEFT JOIN scores sc ON sc.node_id = e.target_id
                               AND sc.metric = 'automation_potential'
            WHERE r.type = 'role'
            """
        )
        grouped: dict[int, list[tuple[float, float]]] = defaultdict(list)
        for row in cur.fetchall():
            grouped[row["role_id"]].append(
                (float(row["potential"]), float(row["importance"]))
            )

    scores = []
    for role_id, pairs in grouped.items():
        value, inputs = metrics.ai_exposure(pairs)
        scores.append(Score(node_id=role_id, metric="ai_exposure",
                            value=value, inputs=inputs,
                            formula=metrics.FORMULA_EXPOSURE))
    return scores


def compute_centrality() -> list[Score]:
    with cursor() as cur:
        cur.execute(
            """
            SELECT r.id AS role_id, count(DISTINCT p.id) AS processes
            FROM nodes r
            JOIN edges performs ON performs.source_id = r.id
                                AND performs.rel = 'performs'
            JOIN edges align    ON align.target_id = performs.target_id
                                AND align.rel = 'aligns_with'
            JOIN edges contains ON contains.target_id = align.source_id
                                AND contains.rel = 'contains'
            JOIN nodes p        ON p.id = contains.source_id
                                AND p.type = 'process'
            WHERE r.type = 'role'
            GROUP BY r.id
            """
        )
        rows = cur.fetchall()

    if not rows:
        return []
    peak = max(int(r["processes"]) for r in rows) or 1
    scores = []
    for row in rows:
        value, inputs = metrics.centrality(int(row["processes"]), peak)
        scores.append(Score(node_id=row["role_id"], metric="centrality",
                            value=value, inputs=inputs,
                            formula=metrics.FORMULA_CENTRALITY))
    return scores


def compute_cascade_severity(max_activities: int | None = None) -> list[Score]:
    """Severity per activity, normalised across all activities."""
    from pxrs.graph.queries import cascade

    cfg = get_scoring_config()["cascade"]
    decay = float(cfg["decay"])
    weights = {k: float(v) for k, v in cfg["type_weights"].items()}
    depth = int(cfg["max_depth"])
    min_confidence = float(cfg["min_confidence"])

    with cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT a.id
            FROM nodes a
            JOIN edges e ON e.source_id = a.id AND e.rel = 'aligns_with'
            WHERE a.type = 'activity'
            ORDER BY a.id
            """
        )
        activity_ids = [r["id"] for r in cur.fetchall()]

    if max_activities:
        activity_ids = activity_ids[:max_activities]

    raw: dict[int, float] = {}
    detail: dict[int, dict] = {}
    for activity_id in activity_ids:
        downstream = [(r["type"], int(r["depth"]))
                      for r in cascade(activity_id, max_depth=depth,
                                       min_confidence=min_confidence)]
        value, inputs = metrics.cascade_severity(downstream, decay, weights)
        raw[activity_id] = value
        detail[activity_id] = inputs

    normalised = metrics.normalise(raw)
    return [
        Score(node_id=node_id, metric="cascade_severity", value=value,
              inputs={**detail[node_id], "raw": round(raw[node_id], 4)},
              formula=metrics.FORMULA_CASCADE)
        for node_id, value in normalised.items()
    ]


def compute_reskilling_pressure() -> list[Score]:
    with cursor() as cur:
        cur.execute(
            """
            SELECT r.id AS role_id,
                   count(*) FILTER (WHERE s.type = 'skill') AS total_skills,
                   count(*) FILTER (
                     WHERE t.attributes->>'trajectory' IN ('declining', 'changing')
                   ) AS declining,
                   count(*) FILTER (WHERE fs.id IS NOT NULL) AS emerging
            FROM nodes r
            JOIN edges e  ON e.source_id = r.id AND e.rel = 'requires'
            JOIN nodes s  ON s.id = e.target_id
            LEFT JOIN edges t  ON t.source_id = s.id AND t.rel = 'transitions_to'
            LEFT JOIN nodes fs ON fs.id = t.target_id
            WHERE r.type = 'role'
            GROUP BY r.id
            """
        )
        rows = cur.fetchall()

    if not rows:
        return []
    max_emerging = max(int(r["emerging"]) for r in rows) or 1
    scores = []
    for row in rows:
        value, inputs = metrics.reskilling_pressure(
            int(row["declining"]), int(row["total_skills"]),
            int(row["emerging"]), max_emerging,
        )
        scores.append(Score(node_id=row["role_id"], metric="reskilling_pressure",
                            value=value, inputs=inputs,
                            formula=metrics.FORMULA_RESKILLING))
    return scores


# Order matters: exposure reads automation_potential, reskilling reads
# transitions. Registered rather than hardcoded so adding a metric is one entry.
REGISTRY = [
    ("automation_potential", compute_automation_potential),
    ("ai_exposure", compute_ai_exposure),
    ("centrality", compute_centrality),
    ("cascade_severity", compute_cascade_severity),
    ("reskilling_pressure", compute_reskilling_pressure),
]


def recompute_all(only: list[str] | None = None) -> dict[str, int]:
    from pxrs.db.repositories import ScoreRepository

    repo = ScoreRepository()
    written: dict[str, int] = {}
    for name, fn in REGISTRY:
        if only and name not in only:
            continue
        try:
            scores = fn()
            written[name] = repo.bulk_upsert(scores)
            log.info("%s: %d scores", name, written[name])
        except Exception as exc:  # noqa: BLE001
            log.error("scoring %s failed: %s", name, exc)
            written[name] = 0
    return written
