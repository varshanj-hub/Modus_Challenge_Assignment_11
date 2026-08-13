"""Extraction schemas.

These are the primary output guardrail. Because every judgement field is an
enum and every list is length-bounded, a compromised or hallucinating model can
produce a *wrong* value but not an *arbitrary* one. That is a structural
guarantee, unlike a prompt instruction.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from pxrs.core.models import AutomationPotential, InterventionType, SkillTrajectory

MAX_ITEMS = 12
MAX_TEXT = 400


def _trim(value: str) -> str:
    return " ".join(str(value).split())[:MAX_TEXT]


class ExtractedActivity(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=MAX_TEXT)

    @field_validator("name", "description")
    @classmethod
    def clean(cls, v: str) -> str:
        return _trim(v)


class ExtractedEntity(BaseModel):
    """What the extractor returns for a newly submitted process or role."""

    name: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=MAX_TEXT)
    activities: list[ExtractedActivity] = Field(default_factory=list, max_length=MAX_ITEMS)
    roles: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    skills: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    value_chain_stage: str | None = Field(default=None, max_length=200)

    @field_validator("name", "description")
    @classmethod
    def clean_text(cls, v: str) -> str:
        return _trim(v)

    @field_validator("roles", "skills")
    @classmethod
    def clean_list(cls, v: list[str]) -> list[str]:
        seen, out = set(), []
        for item in v:
            cleaned = _trim(item)
            key = cleaned.lower()
            if cleaned and key not in seen:
                seen.add(key)
                out.append(cleaned)
        return out


class AutomationJudgement(BaseModel):
    """The language half of automation potential. Enum-bounded by construction."""

    potential: AutomationPotential
    rationale: str = Field(default="", max_length=MAX_TEXT)

    @field_validator("rationale")
    @classmethod
    def clean(cls, v: str) -> str:
        return _trim(v)


class ExtractedOpportunity(BaseModel):
    """One AI opportunity attached to an activity."""

    title: str = Field(min_length=3, max_length=200)
    intervention: InterventionType
    capability: str = Field(default="", max_length=200)
    benefit: str = Field(default="", max_length=MAX_TEXT)
    risks: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("title", "capability", "benefit")
    @classmethod
    def clean(cls, v: str) -> str:
        return _trim(v)


class OpportunitySet(BaseModel):
    opportunities: list[ExtractedOpportunity] = Field(default_factory=list, max_length=5)


class SkillTransition(BaseModel):
    """How one existing skill is projected to change for a role."""

    skill: str = Field(min_length=2, max_length=200)
    trajectory: SkillTrajectory
    future_skill: str | None = Field(default=None, max_length=200)
    rationale: str = Field(default="", max_length=MAX_TEXT)

    @field_validator("skill", "rationale")
    @classmethod
    def clean(cls, v: str) -> str:
        return _trim(v)


class TransitionSet(BaseModel):
    transitions: list[SkillTransition] = Field(default_factory=list, max_length=MAX_ITEMS)
