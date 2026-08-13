"""Configuration. Everything environment- or scope-specific enters here.

No other module reads os.environ or opens scope.yml directly, so rescoping the
application to another industry is a config change with a single point of entry.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCOPE = ROOT / "config" / "scope.yml"

load_dotenv(ROOT / ".env", override=False)


@dataclass(frozen=True)
class PCFScope:
    version: str
    source: str
    categories: frozenset[str]
    max_depth: int


@dataclass(frozen=True)
class ONETScope:
    version: str
    occupations: tuple[str, ...]


@dataclass(frozen=True)
class ResolutionSettings:
    confidence_threshold: float
    embedding_model: str
    top_k_candidates: int
    merge_threshold: float


@dataclass(frozen=True)
class Settings:
    database_url: str
    llm_provider: str
    llm_model: str
    llm_api_key: str | None
    embedding_model: str
    industry: str
    pcf: PCFScope
    onet: ONETScope
    resolution: ResolutionSettings
    embedding_dim: int = 384
    request_timeout: float = 30.0
    tags: dict = field(default_factory=dict)


@lru_cache(maxsize=1)
def get_settings(scope_path: str | None = None) -> Settings:
    path = Path(scope_path) if scope_path else DEFAULT_SCOPE
    raw = yaml.safe_load(path.read_text())

    resolution = raw.get("resolution", {})
    embedding_model = os.environ.get(
        "EMBEDDING_MODEL",
        resolution.get("embedding_model", "sentence-transformers/all-MiniLM-L6-v2"),
    )

    return Settings(
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql://pxrs:pxrs@localhost:5433/pxrs"
        ),
        llm_provider=os.environ.get("LLM_PROVIDER", "gemini"),
        llm_model=os.environ.get("LLM_MODEL", "gemini-2.5-flash"),
        llm_api_key=os.environ.get("LLM_API_KEY"),
        embedding_model=embedding_model,
        industry=raw["industry"],
        pcf=PCFScope(
            version=str(raw["pcf"]["version"]),
            source=raw["pcf"]["source"],
            categories=frozenset(str(c) for c in raw["pcf"]["categories"]),
            max_depth=int(raw["pcf"].get("max_depth", 4)),
        ),
        onet=ONETScope(
            version=str(raw["onet"]["version"]),
            occupations=tuple(raw["onet"]["occupations"]),
        ),
        resolution=ResolutionSettings(
            confidence_threshold=float(
                os.environ.get(
                    "RESOLUTION_THRESHOLD", resolution.get("confidence_threshold", 0.62)
                )
            ),
            embedding_model=embedding_model,
            top_k_candidates=int(resolution.get("top_k_candidates", 8)),
            merge_threshold=float(resolution.get("merge_threshold", 0.92)),
        ),
    )
