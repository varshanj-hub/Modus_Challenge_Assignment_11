"""Loader interface.

Anchor sources are pluggable: a loader parses an external taxonomy and yields
domain Nodes and Edges. Swapping O*NET for ESCO, or adding an industry-specific
PCF, means writing one class — the pipeline and repositories do not change.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterable

from pxrs.core.models import Edge, Node


@dataclass
class LoadResult:
    nodes: int = 0
    edges: int = 0
    skipped: int = 0

    def __str__(self) -> str:
        return f"{self.nodes} nodes, {self.edges} edges, {self.skipped} skipped"


class AnchorLoader(ABC):
    """Parses an external taxonomy into graph primitives."""

    source_name: str
    licence: str

    @abstractmethod
    def nodes(self) -> Iterable[Node]:
        """Yield nodes with a stable external_ref for idempotent upsert."""

    @abstractmethod
    def edges(self) -> Iterable[Edge]:
        """Yield edges. Called after nodes are persisted, so ids resolve."""

    def load(self) -> LoadResult:
        from pxrs.db.repositories import EdgeRepository, NodeRepository

        node_repo, edge_repo = NodeRepository(), EdgeRepository()
        result = LoadResult()
        result.nodes = node_repo.bulk_upsert(self.nodes())
        result.edges = edge_repo.bulk_upsert(self.edges())
        return result
