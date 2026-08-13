"""Domain model. Pure data — no database, no network, no model calls.

Every other package may depend on this one; this one depends on nothing
internal. That direction is deliberate and worth preserving: it is what lets
the mapping and scoring logic be unit tested with no infrastructure running.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class NodeType(StrEnum):
    INDUSTRY = "industry"
    VALUE_CHAIN_STAGE = "value_chain_stage"
    PROCESS = "process"
    ACTIVITY = "activity"
    ROLE = "role"
    SKILL = "skill"
    FUTURE_SKILL = "future_skill"
    AI_OPPORTUNITY = "ai_opportunity"


class Relation(StrEnum):
    CONTAINS = "contains"
    PERFORMS = "performs"
    REQUIRES = "requires"
    ENABLES = "enables"
    IMPACTS = "impacts"
    TRANSITIONS_TO = "transitions_to"
    ALIGNS_WITH = "aligns_with"


class Provenance(StrEnum):
    ANCHOR = "anchor"
    DERIVED = "derived"
    USER_SUBMITTED = "user_submitted"


class JobStage(StrEnum):
    QUEUED = "queued"
    RESEARCHING = "researching"
    EXTRACTING = "extracting"
    RESOLVING = "resolving"
    LINKING = "linking"
    SCORING = "scoring"
    COMPLETE = "complete"
    FAILED = "failed"


class AutomationPotential(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class SkillTrajectory(StrEnum):
    EMERGING = "emerging"
    INCREASING = "increasing"
    AI_AUGMENTED = "ai_augmented"
    CHANGING = "changing"
    DECLINING = "declining"
    ENDURING = "enduring_human_capability"


class InterventionType(StrEnum):
    CLASSIFY = "classify"
    GENERATE = "generate"
    PREDICT = "predict"
    EXTRACT = "extract"
    ORCHESTRATE = "orchestrate"
    RECOMMEND = "recommend"


# Which node types a relation may connect. Enforced at write time in
# db.repositories.EdgeRepository, and by guardrails.output_validation.check_edge
# for callers that validate before constructing the edge.
RELATION_DOMAIN: dict[Relation, set[tuple[NodeType, NodeType]]] = {
    Relation.CONTAINS: {
        (NodeType.INDUSTRY, NodeType.VALUE_CHAIN_STAGE),
        (NodeType.VALUE_CHAIN_STAGE, NodeType.PROCESS),
        (NodeType.PROCESS, NodeType.PROCESS),
        (NodeType.PROCESS, NodeType.ACTIVITY),
        (NodeType.VALUE_CHAIN_STAGE, NodeType.ACTIVITY),
        # PCF's 5 hierarchy levels collapse to 3 node types (loaders/pcf.py):
        # a depth-4 "activity" and its depth-5 "task" children both become
        # NodeType.ACTIVITY, so containment between two activities is a real,
        # anchor-grade shape - not a stray edge.
        (NodeType.ACTIVITY, NodeType.ACTIVITY),
    },
    Relation.PERFORMS: {(NodeType.ROLE, NodeType.ACTIVITY)},
    Relation.REQUIRES: {
        (NodeType.ROLE, NodeType.SKILL),
        (NodeType.ACTIVITY, NodeType.SKILL),
        (NodeType.ROLE, NodeType.FUTURE_SKILL),
    },
    Relation.ENABLES: {(NodeType.AI_OPPORTUNITY, NodeType.ACTIVITY)},
    Relation.IMPACTS: {
        (NodeType.AI_OPPORTUNITY, NodeType.ROLE),
        (NodeType.AI_OPPORTUNITY, NodeType.SKILL),
    },
    Relation.TRANSITIONS_TO: {(NodeType.SKILL, NodeType.FUTURE_SKILL)},
    Relation.ALIGNS_WITH: {(NodeType.ACTIVITY, NodeType.ACTIVITY)},
}


class Node(BaseModel):
    id: int | None = None
    type: NodeType
    name: str = Field(min_length=1, max_length=500)
    description: str | None = None
    provenance: Provenance = Provenance.DERIVED
    external_ref: str | None = None
    attributes: dict = Field(default_factory=dict)
    created_at: datetime | None = None


class Edge(BaseModel):
    id: int | None = None
    source_id: int
    target_id: int
    rel: Relation
    weight: float = Field(default=1.0, ge=0.0, le=100.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    provenance: Provenance = Provenance.DERIVED
    method: str | None = None
    attributes: dict = Field(default_factory=dict)


class Source(BaseModel):
    id: int | None = None
    url: str | None = None
    title: str | None = None
    source_type: str = "web"
    excerpt: str | None = None
    retrieved_at: datetime | None = None


class Score(BaseModel):
    """A computed metric plus the inputs that produced it.

    Storing `inputs` and `formula` is what makes explanations retrievable
    rather than regenerated.
    """

    node_id: int
    metric: str
    value: float = Field(ge=0.0, le=1.0)
    inputs: dict = Field(default_factory=dict)
    formula: str | None = None


class AlignmentCandidate(BaseModel):
    """A proposed link between a PCF activity and an O*NET task.

    The two taxonomies share no key, so this link is derived. Both the
    similarity and the token overlap are retained so the blend is inspectable.
    """

    source_id: int
    target_id: int
    source_name: str = ""
    target_name: str = ""
    similarity: float = Field(ge=0.0, le=1.0)
    token_overlap: float = Field(default=0.0, ge=0.0, le=1.0)
    verified: bool | None = None

    @property
    def score(self) -> float:
        base = 0.75 * self.similarity + 0.25 * self.token_overlap
        if self.verified is True:
            return min(1.0, base + 0.15)
        if self.verified is False:
            return round(base * 0.4, 6)
        return round(base, 6)
