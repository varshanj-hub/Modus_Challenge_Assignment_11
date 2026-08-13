"""Embeddings. Local model, so retrieval and resolution survive any API outage.

Batched by default — embedding per row is the single biggest avoidable cost at
volume.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from functools import lru_cache
from typing import Sequence

from pxrs.config import get_settings

BATCH_SIZE = 64


class Embedder(ABC):
    dim: int

    @abstractmethod
    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        ...

    def encode_one(self, text: str) -> list[float]:
        return self.encode([text])[0]


class SentenceTransformerEmbedder(Embedder):
    def __init__(self, model_name: str, dim: int = 384):
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model_name)
        self.dim = dim

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._model.encode(
            list(texts),
            batch_size=BATCH_SIZE,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return [v.tolist() for v in vectors]


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    settings = get_settings()
    return SentenceTransformerEmbedder(
        settings.embedding_model, dim=settings.embedding_dim
    )
