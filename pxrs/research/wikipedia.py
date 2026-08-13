"""Wikipedia REST client. No API key, no rate ceiling worth worrying about.

Unusually good for process and role definitions, which is exactly the layer
this application needs grounded.
"""

from __future__ import annotations

import logging

from pxrs.research.base import Retrieved, SourceClient

log = logging.getLogger(__name__)

SEARCH_URL = "https://en.wikipedia.org/w/rest.php/v1/search/page"
PAGE_URL = "https://en.wikipedia.org/wiki/"


class WikipediaClient(SourceClient):
    name = "wikipedia"
    source_type = "reference"

    def __init__(self, timeout: float = 15.0):
        self._timeout = timeout
        self._client = None
        self._cache: dict[str, list[Retrieved]] = {}

    def _http(self):
        if self._client is None:
            import httpx

            self._client = httpx.Client(
                timeout=self._timeout,
                headers={"User-Agent": "pxrs-intelligence-graph/1.0"},
            )
        return self._client

    def search(self, query: str, limit: int = 3) -> list[Retrieved]:
        cache_key = f"{query}|{limit}"
        if cache_key in self._cache:
            return self._cache[cache_key]
        try:
            response = self._http().get(
                SEARCH_URL, params={"q": query, "limit": limit}
            )
            response.raise_for_status()
            pages = response.json().get("pages", [])
        except Exception as exc:  # noqa: BLE001 - research must never break ingest
            log.warning("wikipedia search failed for %r: %s", query, exc)
            return []

        results = [
            Retrieved(
                url=f"{PAGE_URL}{page.get('key', '')}",
                title=page.get("title", ""),
                excerpt=(page.get("excerpt") or page.get("description") or "")
                .replace('<span class="searchmatch">', "")
                .replace("</span>", ""),
                source_type=self.source_type,
                metadata={"id": page.get("id")},
            )
            for page in pages
            if page.get("title")
        ]
        self._cache[cache_key] = results
        return results
