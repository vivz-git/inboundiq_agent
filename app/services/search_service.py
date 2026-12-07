"""Web search service interface and Tavily search implementation.

Keeping web search calls behind the `SearchService` protocol decouples agents
from a specific search vendor and enables deterministic mocking in unit tests.
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx
from pydantic import SecretStr


class SearchConfigurationError(Exception):
    """Raised when required search provider configuration (e.g., API key) is missing."""


class SearchServiceError(Exception):
    """Raised when a web search request fails, times out, or returns invalid data."""


class SearchService(Protocol):
    """Protocol for executing web search queries."""

    async def search(
        self,
        query: str,
        max_results: int = 5,
        topic: str | None = None,
        time_range: str | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a search query and return normalized result items."""
        ...


class TavilySearchService:
    """Tavily Search API client implemented with `httpx.AsyncClient`."""

    API_URL = "https://api.tavily.com/search"

    def __init__(
        self,
        api_key: str | SecretStr,
        timeout_seconds: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        raw_key = (
            api_key.get_secret_value()
            if isinstance(api_key, SecretStr)
            else api_key
        )
        self._api_key = raw_key.strip()
        self._timeout_seconds = timeout_seconds
        self._client = client

    async def search(
        self,
        query: str,
        max_results: int = 5,
        topic: str | None = None,
        time_range: str | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a Tavily web search and return normalized result records.

        Never exposes the API key in exceptions or error messages.
        """
        if not self._api_key:
            raise SearchConfigurationError(
                "Web search API key is not configured. Set SEARCH_API_KEY in your environment."
            )

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "query": query,
            "max_results": max_results,
            "include_answer": False,
        }
        if topic:
            payload["topic"] = topic
        if time_range:
            payload["time_range"] = time_range

        try:
            if self._client is not None:
                response = await self._client.post(
                    self.API_URL,
                    headers=headers,
                    json=payload,
                    timeout=self._timeout_seconds,
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                    response = await client.post(
                        self.API_URL,
                        headers=headers,
                        json=payload,
                    )
            response.raise_for_status()
            data = response.json()
        except httpx.TimeoutException as exc:
            raise SearchServiceError("Web search request timed out.") from exc
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            if status_code in (401, 403):
                raise SearchServiceError(
                    f"Web search authentication failed (HTTP {status_code}). Check your configured API key."
                ) from exc
            raise SearchServiceError(
                f"Web search provider returned HTTP {status_code}."
            ) from exc
        except httpx.RequestError as exc:
            raise SearchServiceError(
                "Web search request failed due to a network error."
            ) from exc
        except ValueError as exc:
            raise SearchServiceError(
                "Web search provider returned invalid JSON."
            ) from exc

        raw_results = data.get("results")
        if not isinstance(raw_results, list):
            return []

        normalized: list[dict[str, Any]] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            content = str(item.get("content") or item.get("snippet") or "").strip()
            published_date_raw = item.get("published_date") or item.get("publishedDate")
            published_date = (
                str(published_date_raw).strip() if published_date_raw else None
            )
            if not url or not title:
                continue
            normalized.append(
                {
                    "title": title,
                    "url": url,
                    "content": content,
                    "published_date": published_date,
                }
            )
        return normalized
