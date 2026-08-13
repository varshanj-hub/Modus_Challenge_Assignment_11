"""Graph traversal. All navigation and cascade SQL lives here.

No LLM runs in this module. Every answer is computed from stored data, which is
why the same question returns the same answer with the same explanation each
time it is asked.
"""

from __future__ import annotations

from pxrs.core.models import NodeType, Relation
from pxrs.db.connection import cursor

# Traversal is depth-capped and cycle-guarded. The path array both prevents
# revisiting a node and gives the UI something to show: "this role is affected
# because activity X aligns with task Y which this role performs."
CASCADE_SQL = """
WITH RECURSIVE walk (node_id, depth, path, min_confidence) AS (
    SELECT %(start)s::bigint, 0, ARRAY[%(start)s::bigint], 1.0::real

    UNION ALL

    SELECT nxt.id,
           w.depth + 1,
           w.path || nxt.id,
           LEAST(w.min_confidence, e.confidence)
    FROM walk w
    JOIN edges e
      ON (e.source_id = w.node_id OR e.target_id = w.node_id)
    JOIN nodes nxt
      ON nxt.id = CASE WHEN e.source_id = w.node_id
                       THEN e.target_id ELSE e.source_id END
    WHERE w.depth < %(max_depth)s
      AND NOT nxt.id = ANY(w.path)
      AND e.rel = ANY(%(relations)s::relation[])
      AND e.confidence >= %(min_confidence)s
),
-- ARRAY_AGG(w.path) makes a 2-D array (array of arrays); Postgres subscript
-- [1] on that returns NULL, not "the first row" as it would on a Python
-- list of lists. Pick the shallowest path per node explicitly instead.
agg AS (
    SELECT node_id, MIN(depth) AS depth, MAX(min_confidence) AS confidence
    FROM walk
    WHERE depth > 0
    GROUP BY node_id
),
shallowest AS (
    SELECT DISTINCT ON (w.node_id) w.node_id, w.path
    FROM walk w
    JOIN agg a ON a.node_id = w.node_id AND w.depth = a.depth
    ORDER BY w.node_id, w.path
)
SELECT a.node_id, n.type, n.name, n.description,
       a.depth, a.confidence, s.path
FROM agg a
JOIN nodes n ON n.id = a.node_id
JOIN shallowest s ON s.node_id = a.node_id
ORDER BY a.depth, n.type, n.name
"""

# Relations a cascade may travel. Deliberately excludes `contains`, which would
# pull in every sibling activity in a process and drown the result.
CASCADE_RELATIONS = [
    Relation.ALIGNS_WITH,
    Relation.PERFORMS,
    Relation.REQUIRES,
    Relation.TRANSITIONS_TO,
    Relation.IMPACTS,
]


def default_min_confidence() -> float:
    """The cascade confidence floor, from config/scoring.yml.

    Aliased there to alignment.reject_threshold rather than a second
    literal: an edge the aligner considered good enough to keep must never
    be invisible to a traversal reading the same graph. A hardcoded 0.5 here
    (independently duplicated in api/routes.py and the Streamlit slider)
    previously drifted from the aligner's actual 0.32, silently excluding
    legitimate low-but-accepted-confidence edges from every cascade and
    giving the activities behind them a false zero severity score. See
    VERIFICATION_REPORT.md.
    """
    from pxrs.scoring.config import get_scoring_config

    return float(get_scoring_config()["cascade"]["min_confidence"])


def cascade(activity_id: int, max_depth: int = 4,
            min_confidence: float | None = None) -> list[dict]:
    """Everything downstream of automating this activity, with the path.

    Returns one row per affected node at its shallowest depth, so a node
    reachable by several routes is reported once at its strongest connection.
    """
    if min_confidence is None:
        min_confidence = default_min_confidence()
    with cursor() as cur:
        cur.execute(
            CASCADE_SQL,
            {
                "start": activity_id,
                "max_depth": max_depth,
                "relations": [r.value for r in CASCADE_RELATIONS],
                "min_confidence": min_confidence,
            },
        )
        return cur.fetchall()


def neighbours(node_id: int) -> list[dict]:
    """Directly adjacent nodes in both directions."""
    with cursor() as cur:
        cur.execute(
            """
            SELECT e.id AS edge_id, e.rel, e.confidence, e.weight, e.method,
                   e.provenance, n.id AS node_id, n.type, n.name, n.description,
                   CASE WHEN e.source_id = %(id)s THEN 'out' ELSE 'in' END
                     AS direction
            FROM edges e
            JOIN nodes n
              ON n.id = CASE WHEN e.source_id = %(id)s
                             THEN e.target_id ELSE e.source_id END
            WHERE e.source_id = %(id)s OR e.target_id = %(id)s
            ORDER BY e.confidence DESC, n.name
            """,
            {"id": node_id},
        )
        return cur.fetchall()


def roles_for_process(process_id: int) -> list[dict]:
    """Select a process, see affected roles.

    Traverses process -> activity -> aligned task -> role. The alignment hop is
    the derived one, so its confidence is carried through to the result and
    shown in the UI.
    """
    with cursor() as cur:
        cur.execute(
            """
            SELECT r.id, r.name, r.description,
                   count(DISTINCT pcf.id) AS via_activities,
                   round(avg(align.confidence)::numeric, 3) AS mean_confidence
            FROM edges contains
            JOIN nodes pcf        ON pcf.id = contains.target_id
                                  AND pcf.type = 'activity'
            JOIN edges align      ON align.source_id = pcf.id
                                  AND align.rel = 'aligns_with'
            JOIN edges performs   ON performs.target_id = align.target_id
                                  AND performs.rel = 'performs'
            JOIN nodes r          ON r.id = performs.source_id AND r.type = 'role'
            WHERE contains.source_id = %s AND contains.rel = 'contains'
            GROUP BY r.id, r.name, r.description
            ORDER BY via_activities DESC, r.name
            """,
            (process_id,),
        )
        return cur.fetchall()


def processes_for_role(role_id: int) -> list[dict]:
    """Select a role, see the processes it participates in."""
    with cursor() as cur:
        cur.execute(
            """
            SELECT p.id, p.name,
                   count(DISTINCT pcf.id) AS activity_count,
                   round(avg(align.confidence)::numeric, 3) AS mean_confidence
            FROM edges performs
            JOIN edges align    ON align.target_id = performs.target_id
                                AND align.rel = 'aligns_with'
            JOIN nodes pcf      ON pcf.id = align.source_id
            JOIN edges contains ON contains.target_id = pcf.id
                                AND contains.rel = 'contains'
            JOIN nodes p        ON p.id = contains.source_id AND p.type = 'process'
            WHERE performs.source_id = %s AND performs.rel = 'performs'
            GROUP BY p.id, p.name
            ORDER BY activity_count DESC, p.name
            """,
            (role_id,),
        )
        return cur.fetchall()


def skills_for_role(role_id: int) -> list[dict]:
    """Current skills with their O*NET importance and projected trajectory."""
    with cursor() as cur:
        cur.execute(
            """
            SELECT s.id, s.name, s.description,
                   e.weight AS importance,
                   t.attributes->>'trajectory' AS trajectory,
                   fs.name AS future_skill
            FROM edges e
            JOIN nodes s ON s.id = e.target_id AND s.type = 'skill'
            LEFT JOIN edges t  ON t.source_id = s.id AND t.rel = 'transitions_to'
            LEFT JOIN nodes fs ON fs.id = t.target_id
            WHERE e.source_id = %s AND e.rel = 'requires'
            ORDER BY e.weight DESC NULLS LAST, s.name
            """,
            (role_id,),
        )
        return cur.fetchall()


def roles_for_skill(skill_id: int) -> list[dict]:
    """Select a skill, see every role requiring it."""
    with cursor() as cur:
        cur.execute(
            """
            SELECT r.id, r.name, e.weight AS importance,
                   sc.value AS ai_exposure
            FROM edges e
            JOIN nodes r ON r.id = e.source_id AND r.type = 'role'
            LEFT JOIN scores sc ON sc.node_id = r.id AND sc.metric = 'ai_exposure'
            WHERE e.target_id = %s AND e.rel = 'requires'
            ORDER BY e.weight DESC NULLS LAST, r.name
            """,
            (skill_id,),
        )
        return cur.fetchall()


def activities_for_role(role_id: int) -> list[dict]:
    with cursor() as cur:
        cur.execute(
            """
            SELECT a.id, a.name, a.description,
                   sc.value AS automation_potential
            FROM edges e
            JOIN nodes a ON a.id = e.target_id AND a.type = 'activity'
            LEFT JOIN scores sc ON sc.node_id = a.id
                               AND sc.metric = 'automation_potential'
            WHERE e.source_id = %s AND e.rel = 'performs'
            ORDER BY sc.value DESC NULLS LAST, a.name
            """,
            (role_id,),
        )
        return cur.fetchall()


def opportunities_for_activity(activity_id: int) -> list[dict]:
    with cursor() as cur:
        cur.execute(
            """
            SELECT o.id, o.name, o.description, o.attributes
            FROM edges e
            JOIN nodes o ON o.id = e.source_id AND o.type = 'ai_opportunity'
            WHERE e.target_id = %s AND e.rel = 'enables'
            ORDER BY o.name
            """,
            (activity_id,),
        )
        return cur.fetchall()


def compare_roles(left_id: int, right_id: int) -> dict:
    """Side-by-side metric comparison for two roles."""
    with cursor() as cur:
        cur.execute(
            """
            SELECT n.id, n.name, s.metric, s.value, s.inputs
            FROM nodes n
            LEFT JOIN scores s ON s.node_id = n.id
            WHERE n.id = ANY(%s)
            ORDER BY n.id, s.metric
            """,
            ([left_id, right_id],),
        )
        rows = cur.fetchall()

    out: dict[int, dict] = {}
    for row in rows:
        entry = out.setdefault(row["id"], {"name": row["name"], "metrics": {}})
        if row["metric"]:
            entry["metrics"][row["metric"]] = {
                "value": row["value"],
                "inputs": row["inputs"],
            }
    return out


def graph_stats() -> dict:
    with cursor() as cur:
        cur.execute("SELECT type, count(*) AS n FROM nodes GROUP BY type")
        nodes = {r["type"]: r["n"] for r in cur.fetchall()}
        cur.execute("SELECT rel, count(*) AS n FROM edges GROUP BY rel")
        edges = {r["rel"]: r["n"] for r in cur.fetchall()}
        cur.execute(
            "SELECT provenance, count(*) AS n FROM nodes GROUP BY provenance"
        )
        provenance = {r["provenance"]: r["n"] for r in cur.fetchall()}
    return {"nodes": nodes, "edges": edges, "provenance": provenance}


def subgraph(node_ids: list[int]) -> dict:
    """Nodes and the edges between them, for rendering."""
    if not node_ids:
        return {"nodes": [], "edges": []}
    with cursor() as cur:
        cur.execute(
            "SELECT id, type, name, provenance FROM nodes WHERE id = ANY(%s)",
            (node_ids,),
        )
        nodes = cur.fetchall()
        cur.execute(
            """
            SELECT source_id, target_id, rel, confidence
            FROM edges
            WHERE source_id = ANY(%s) AND target_id = ANY(%s)
            """,
            (node_ids, node_ids),
        )
        edges = cur.fetchall()
    return {"nodes": nodes, "edges": edges}
