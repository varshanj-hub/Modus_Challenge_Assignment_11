"""API routes. Thin — all logic lives in the graph, pipeline and scoring layers."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from pxrs.api.schemas import SubmitRequest, SubmitResponse
from pxrs.core.models import NodeType
from pxrs.db.repositories import NodeRepository, QuarantineRepository
from pxrs.graph import explain as explain_mod
from pxrs.graph import queries

router = APIRouter()


@router.get("/health")
def health():
    try:
        stats = queries.graph_stats()
        return {"status": "ok", "database": True, "nodes": stats["nodes"]}
    except Exception as exc:  # noqa: BLE001
        return {"status": "degraded", "database": False, "error": str(exc)}


@router.get("/stats")
def stats():
    return queries.graph_stats()


@router.get("/nodes/{node_id}")
def get_node(node_id: int):
    node = NodeRepository().get(node_id)
    if node is None:
        raise HTTPException(404, "node not found")
    return {
        "node": node.model_dump(mode="json"),
        "neighbours": queries.neighbours(node_id),
    }


@router.get("/search")
def search(q: str, limit: int = 20):
    return [n.model_dump(mode="json")
            for n in NodeRepository().search_by_name(q, limit)]


@router.get("/processes/{process_id}/roles")
def process_roles(process_id: int):
    return queries.roles_for_process(process_id)


@router.get("/roles/{role_id}")
def role_detail(role_id: int):
    return {
        "processes": queries.processes_for_role(role_id),
        "activities": queries.activities_for_role(role_id),
        "skills": queries.skills_for_role(role_id),
    }


@router.get("/skills/{skill_id}/roles")
def skill_roles(skill_id: int):
    return queries.roles_for_skill(skill_id)


@router.get("/cascade/{activity_id}")
def cascade(activity_id: int, max_depth: int = 4,
           min_confidence: float | None = None):
    return queries.cascade(activity_id, max_depth, min_confidence)


@router.get("/explain/edge/{edge_id}")
def explain_edge(edge_id: int):
    result = explain_mod.explain_edge(edge_id)
    if result is None:
        raise HTTPException(404, "edge not found")
    return result


@router.get("/explain/{node_id}/{metric}")
def explain(node_id: int, metric: str):
    result = explain_mod.explain(node_id, metric)
    if result is None:
        raise HTTPException(404, "no score recorded for that node and metric")
    return result.as_dict()


@router.get("/top/{metric}")
def top(metric: str, node_type: NodeType | None = None, limit: int = 10):
    from pxrs.db.repositories import ScoreRepository

    return ScoreRepository().top(metric, node_type, limit)


@router.get("/compare")
def compare(left: int, right: int):
    return queries.compare_roles(left, right)


@router.get("/quarantine")
def quarantine(limit: int = 50):
    repo = QuarantineRepository()
    return {"stats": repo.stats(), "items": repo.pending(limit)}


@router.post("/entities", response_model=SubmitResponse)
def submit(request: SubmitRequest):
    """The surprise-record endpoint. Same path as every other ingestion."""
    from pxrs.pipeline.stages import IngestPipeline

    result = IngestPipeline().run(request.name, request.type)
    return SubmitResponse(**result.as_dict())


@router.get("/jobs/{job_id}")
def job_status(job_id: int):
    from pxrs.pipeline.stages import JobTracker

    status = JobTracker.status(job_id)
    if status is None:
        raise HTTPException(404, "job not found")
    return status
