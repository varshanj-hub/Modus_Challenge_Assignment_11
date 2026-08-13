"""API request and response models."""

from __future__ import annotations

from pydantic import BaseModel, Field

from pxrs.core.models import NodeType


class SubmitRequest(BaseModel):
    name: str = Field(min_length=3, max_length=300)
    type: NodeType = NodeType.PROCESS


class SubmitResponse(BaseModel):
    job_id: int | None = None
    node_id: int | None = None
    stage: str
    sources_found: int = 0
    entities_extracted: int = 0
    edges_created: int = 0
    quarantined: int = 0
    error: str | None = None
    trace: list[str] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: str
    database: bool
    nodes: dict = Field(default_factory=dict)
