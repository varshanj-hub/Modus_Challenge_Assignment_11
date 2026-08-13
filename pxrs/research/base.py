"""Research source interface.

Adding a source means writing one class. The pipeline never knows which
source it is talking to, and every retrieval is persisted with its URL and
timestamp so findings remain traceable.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class Retrieved:
    url: str | None
    title: str
    excerpt: str
    source_type: str = "web"
    metadata: dict = field(default_factory=dict)


class SourceClient(ABC):
    name: str
    source_type: str = "web"

    @abstractmethod
    def search(self, query: str, limit: int = 3) -> list[Retrieved]:
        """Return retrieved documents. Must never raise — return [] instead."""


class NullClient(SourceClient):
    """Used when research is disabled. Keeps the pipeline shape identical."""

    name = "null"

    def search(self, query: str, limit: int = 3) -> list[Retrieved]:
        return []


def build_queries(entity_name: str, entity_type: str, industry: str) -> list[str]:
    """Deterministic query planning — no model call needed for this.

    Kept pure and separate so the queries are inspectable and testable.
    """
    base = entity_name.strip()
    if entity_type == "role":
        return [
            f"{base} responsibilities",
            f"{base} {industry} AI impact",
        ]
    if entity_type == "skill":
        return [f"{base} skill definition", f"{base} future of work"]
    return [
        f"{base} business process",
        f"{base} {industry} automation",
    ]
