"""DuckDuckGo web search via the ddgs package. No API key required.

Deliberately the lower-trust source: results are stored with source_type
'web' so the evidence panel can distinguish them from reference material.
"""

from __future__ import annotations

import logging
import time

from pxrs.research.base import Retrieved, SourceClient

log = logging.getLogger(__name__)


class WebSearchClient(SourceClient):
    name = "ddg"
    source_type = "web"

    def __init__(self, min_interval: float = 1.5):
        self._min_interval = min_interval
        self._last_call = 0.0
        self._cache: dict[str, list[Retrieved]] = {}

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_call
        if elapsed < self._min_interval:
            time.sleep(self._min_interval - elapsed)
        self._last_call = time.monotonic()

    def search(self, query: str, limit: int = 3) -> list[Retrieved]:
        cache_key = f"{query}|{limit}"
        if cache_key in self._cache:
            return self._cache[cache_key]
        try:
            from ddgs import DDGS

            self._throttle()
            with DDGS() as ddgs:
                hits = list(ddgs.text(query, max_results=limit))
        except Exception as exc:  # noqa: BLE001
            log.warning("web search failed for %r: %s", query, exc)
            return []

        results = [
            Retrieved(
                url=hit.get("href"),
                title=hit.get("title", ""),
                excerpt=hit.get("body", ""),
                source_type=self.source_type,
            )
            for hit in hits
            if hit.get("body")
        ]
        self._cache[cache_key] = results
        return results
