"""O*NET 30.3 loader.

O*NET already carries the relationships this application needs, natively and
with real importance ratings:

    occupation          -> role
    task_statement      -> activity        (role performs activity)
    essential_skills    -> skill           (role requires skill, IM rating)
    job_titles          -> role aliases    (entity resolution input)

That is why the derived link in this system is activity-to-activity alignment
between PCF and O*NET, not activity-to-role. Both halves of the chain stay
anchor-grade; only the join in the middle is inferred.

Reads from the onet_raw staging schema populated by scripts/load_onet.sh.
"""

from __future__ import annotations

from typing import Iterable, Iterator

from pxrs.config import get_settings
from pxrs.core.models import Edge, Node, NodeType, Provenance, Relation
from pxrs.loaders.base import AnchorLoader

ROLE_PREFIX = "onet:soc:"
TASK_PREFIX = "onet:task:"
SKILL_PREFIX = "onet:skill:"

IMPORTANCE_SCALE = "IM"


class ONETLoader(AnchorLoader):
    source_name = "O*NET 30.3 Database, U.S. Department of Labor/ETA"
    licence = "CC BY 4.0"

    def __init__(self, occupations: Iterable[str] | None = None):
        settings = get_settings()
        self._occupations = tuple(occupations or settings.onet.occupations)
        self._version = settings.onet.version

    # ------------------------------------------------------------------ reads

    def _fetch(self, sql: str, params: tuple) -> list[dict]:
        from pxrs.db.connection import cursor

        with cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def occupations(self) -> list[dict]:
        return self._fetch(
            """
            SELECT onetsoc_code, title, description
            FROM onet_raw.occupation_data
            WHERE onetsoc_code = ANY(%s)
            ORDER BY onetsoc_code
            """,
            (list(self._occupations),),
        )

    def tasks(self) -> list[dict]:
        return self._fetch(
            """
            SELECT t.task_id, t.onetsoc_code, t.task, t.task_type
            FROM onet_raw.task_statements t
            WHERE t.onetsoc_code = ANY(%s)
            ORDER BY t.task_id
            """,
            (list(self._occupations),),
        )

    def skills(self) -> list[dict]:
        """Distinct skills with their per-occupation importance rating."""
        return self._fetch(
            """
            SELECT s.onetsoc_code,
                   s.element_id,
                   c.element_name,
                   c.description,
                   s.data_value AS importance
            FROM onet_raw.essential_skills s
            JOIN onet_raw.content_model_reference c
              ON c.element_id = s.element_id
            WHERE s.onetsoc_code = ANY(%s)
              AND s.scale_id = %s
              AND COALESCE(s.not_relevant, 'N') <> 'Y'
            ORDER BY s.onetsoc_code, s.data_value DESC
            """,
            (list(self._occupations), IMPORTANCE_SCALE),
        )

    def aliases(self) -> dict[str, list[str]]:
        """Alternate job titles, keyed by SOC code.

        57k of these ship with O*NET. They are the cheapest possible win for
        entity resolution: a user typing "Fleet Coordinator" matches a real
        occupation without any embedding involved.
        """
        rows = self._fetch(
            """
            SELECT onetsoc_code, job_title
            FROM onet_raw.job_titles
            WHERE onetsoc_code = ANY(%s)
            """,
            (list(self._occupations),),
        )
        out: dict[str, list[str]] = {}
        for row in rows:
            out.setdefault(row["onetsoc_code"], []).append(row["job_title"])
        return out

    # ------------------------------------------------------------ projections

    def nodes(self) -> Iterator[Node]:
        aliases = self.aliases()

        for occ in self.occupations():
            code = occ["onetsoc_code"]
            yield Node(
                type=NodeType.ROLE,
                name=occ["title"],
                description=occ["description"],
                provenance=Provenance.ANCHOR,
                external_ref=f"{ROLE_PREFIX}{code}",
                attributes={
                    "onetsoc_code": code,
                    "aliases": aliases.get(code, [])[:40],
                    "source": self.source_name,
                    "version": self._version,
                },
            )

        for task in self.tasks():
            yield Node(
                type=NodeType.ACTIVITY,
                name=_shorten(task["task"]),
                description=task["task"],
                provenance=Provenance.ANCHOR,
                external_ref=f"{TASK_PREFIX}{int(task['task_id'])}",
                attributes={
                    "task_id": int(task["task_id"]),
                    "onetsoc_code": task["onetsoc_code"],
                    "task_type": task["task_type"],
                    "origin": "onet",
                    "source": self.source_name,
                },
            )

        seen_skills: set[str] = set()
        for skill in self.skills():
            element_id = skill["element_id"]
            if element_id in seen_skills:
                continue
            seen_skills.add(element_id)
            yield Node(
                type=NodeType.SKILL,
                name=skill["element_name"],
                description=skill["description"],
                provenance=Provenance.ANCHOR,
                external_ref=f"{SKILL_PREFIX}{element_id}",
                attributes={
                    "element_id": element_id,
                    "source": self.source_name,
                },
            )

    def edges(self) -> Iterator[Edge]:
        from pxrs.db.repositories import NodeRepository

        repo = NodeRepository()
        role_ids = _index(repo, NodeType.ROLE, ROLE_PREFIX,
                          [o["onetsoc_code"] for o in self.occupations()])

        tasks = self.tasks()
        task_ids = _index(repo, NodeType.ACTIVITY, TASK_PREFIX,
                          [str(int(t["task_id"])) for t in tasks])

        # role performs activity
        for task in tasks:
            role_id = role_ids.get(task["onetsoc_code"])
            activity_id = task_ids.get(str(int(task["task_id"])))
            if role_id and activity_id:
                yield Edge(
                    source_id=role_id,
                    target_id=activity_id,
                    rel=Relation.PERFORMS,
                    provenance=Provenance.ANCHOR,
                    method="onet_task_statement",
                    confidence=1.0,
                )

        # role requires skill, weighted by O*NET importance
        skills = self.skills()
        skill_ids = _index(repo, NodeType.SKILL, SKILL_PREFIX,
                           [s["element_id"] for s in skills])
        for skill in skills:
            role_id = role_ids.get(skill["onetsoc_code"])
            skill_id = skill_ids.get(skill["element_id"])
            if not (role_id and skill_id):
                continue
            importance = float(skill["importance"])
            yield Edge(
                source_id=role_id,
                target_id=skill_id,
                rel=Relation.REQUIRES,
                weight=importance,
                provenance=Provenance.ANCHOR,
                method="onet_essential_skills",
                confidence=1.0,
                attributes={"importance": importance, "scale": IMPORTANCE_SCALE},
            )


def _shorten(text: str, limit: int = 140) -> str:
    """Task statements run to 1000 chars; the graph needs a readable label."""
    collapsed = " ".join((text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[:limit].rsplit(" ", 1)[0]
    return f"{cut}..."


def _index(repo, node_type: NodeType, prefix: str,
           keys: Iterable[str]) -> dict[str, int]:
    """Map external key -> node id for one node type.

    One bulk query regardless of input size — this ran ~1500 individual
    round trips for O*NET tasks before, because `by_external_ref` was being
    called per key in a loop instead of using the bulk lookup that already
    exists for exactly this purpose.
    """
    keys = list(dict.fromkeys(keys))
    refs = [f"{prefix}{key}" for key in keys]
    by_ref = repo.ids_by_external_refs(node_type, refs)
    return {
        key: by_ref[ref]
        for key, ref in zip(keys, refs)
        if ref in by_ref
    }
