"""APQC PCF 8.0 loader.

The PCF hierarchy has five levels; we collapse to the three the assignment needs:

    X.0        category       -> value_chain_stage
    X.Y        process group  -> process
    X.Y.Z      process        -> process
    X.Y.Z.W    activity       -> activity
    X.Y.Z.W.V  task           -> activity

Parsing is separated from persistence so the mapping functions can be unit
tested without a database.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

from openpyxl import load_workbook

from pxrs.config import get_settings
from pxrs.core.models import Edge, Node, NodeType, Provenance, Relation
from pxrs.loaders.base import AnchorLoader

REF_PREFIX = "pcf:"
INDUSTRY_REF = "industry:root"


@dataclass(frozen=True)
class PCFElement:
    pcf_id: str
    hierarchy_id: str
    name: str
    description: str | None
    change_details: str | None

    @property
    def external_ref(self) -> str:
        return f"{REF_PREFIX}{self.hierarchy_id}"


def clean(text) -> str | None:
    """Strip non-breaking spaces and collapse whitespace.

    Some PCF name cells are prefixed with \\xa0. Left in place they make the
    entity resolver treat identical names as distinct.
    """
    if text is None:
        return None
    return " ".join(str(text).replace("\xa0", " ").split()) or None


def node_type_for(hierarchy_id: str) -> NodeType:
    parts = hierarchy_id.split(".")
    if len(parts) == 2 and parts[1] == "0":
        return NodeType.VALUE_CHAIN_STAGE
    if len(parts) <= 3:
        return NodeType.PROCESS
    return NodeType.ACTIVITY


def parent_of(hierarchy_id: str) -> str | None:
    """Parent hierarchy ID, or None for a category.

    Note the special case: the parent of "8.1" is "8.0", not "8" — categories
    carry a .0 suffix.
    """
    parts = hierarchy_id.split(".")
    if len(parts) == 2:
        return None if parts[1] == "0" else f"{parts[0]}.0"
    return ".".join(parts[:-1])


def depth(hierarchy_id: str) -> int:
    return len(hierarchy_id.split("."))


class PCFLoader(AnchorLoader):
    source_name = "APQC Process Classification Framework"
    licence = "Perpetual royalty-free licence with required attribution"

    def __init__(self, workbook_path: str | Path):
        self._path = Path(workbook_path)
        settings = get_settings()
        self._categories = settings.pcf.categories
        self._max_depth = settings.pcf.max_depth
        self._elements: list[PCFElement] | None = None

    def elements(self) -> list[PCFElement]:
        if self._elements is None:
            self._elements = list(self._parse())
        return self._elements

    def _parse(self) -> Iterator[PCFElement]:
        workbook = load_workbook(self._path, read_only=True, data_only=True)
        try:
            for row in workbook["Combined"].iter_rows(min_row=2, values_only=True):
                if not row or not row[1]:
                    continue
                hierarchy_id = str(row[1]).strip()
                if self._categories and hierarchy_id.split(".")[0] not in self._categories:
                    continue
                if depth(hierarchy_id) > self._max_depth + 1:
                    continue
                name = clean(row[2])
                if not name:
                    continue
                yield PCFElement(
                    pcf_id=str(row[0]).strip(),
                    hierarchy_id=hierarchy_id,
                    name=name,
                    description=clean(row[6]),
                    change_details=clean(row[4]),
                )
        finally:
            workbook.close()

    def metrics(self) -> list[dict]:
        """APQC KPIs keyed to process IDs — grounds the business-benefit layer."""
        workbook = load_workbook(self._path, read_only=True, data_only=True)
        out = []
        try:
            for row in workbook["Metrics"].iter_rows(min_row=2, values_only=True):
                if not row or not row[1]:
                    continue
                hierarchy_id = str(row[1]).strip()
                if self._categories and hierarchy_id.split(".")[0] not in self._categories:
                    continue
                out.append({
                    "hierarchy_id": hierarchy_id,
                    "metric_name": clean(row[5]),
                    "formula": clean(row[6]),
                    "units": clean(row[7]),
                })
        finally:
            workbook.close()
        return out

    def nodes(self) -> Iterable[Node]:
        yield Node(
            type=NodeType.INDUSTRY,
            name=get_settings().industry,
            provenance=Provenance.ANCHOR,
            external_ref=INDUSTRY_REF,
            attributes={"origin": "pcf", "source": self.source_name},
        )
        for element in self.elements():
            yield Node(
                type=node_type_for(element.hierarchy_id),
                name=element.name,
                description=element.description,
                provenance=Provenance.ANCHOR,
                external_ref=element.external_ref,
                attributes={
                    "pcf_id": element.pcf_id,
                    "hierarchy_id": element.hierarchy_id,
                    "change_details": element.change_details,
                    "origin": "pcf",
                    "source": self.source_name,
                },
            )

    def edges(self) -> Iterable[Edge]:
        from pxrs.db.repositories import NodeRepository

        repo = NodeRepository()
        index: dict[str, int] = {}
        for element in self.elements():
            node = repo.by_external_ref(
                node_type_for(element.hierarchy_id), element.external_ref
            )
            if node and node.id:
                index[element.hierarchy_id] = node.id

        industry = repo.by_external_ref(NodeType.INDUSTRY, INDUSTRY_REF)
        if industry and industry.id:
            for element in self.elements():
                if node_type_for(element.hierarchy_id) != NodeType.VALUE_CHAIN_STAGE:
                    continue
                stage_id = index.get(element.hierarchy_id)
                if stage_id is None:
                    continue
                yield Edge(
                    source_id=industry.id,
                    target_id=stage_id,
                    rel=Relation.CONTAINS,
                    provenance=Provenance.ANCHOR,
                    method="pcf_hierarchy",
                    confidence=1.0,
                )

        for element in self.elements():
            parent = parent_of(element.hierarchy_id)
            if parent is None:
                continue
            parent_id = index.get(parent)
            child_id = index.get(element.hierarchy_id)
            if parent_id is None or child_id is None or parent_id == child_id:
                continue
            yield Edge(
                source_id=parent_id,
                target_id=child_id,
                rel=Relation.CONTAINS,
                provenance=Provenance.ANCHOR,
                method="pcf_hierarchy",
                confidence=1.0,
            )