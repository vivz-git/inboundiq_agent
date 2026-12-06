"""Abstract Web Search service interface.

Keeping web search calls behind a service interface decouples agents from a
specific search vendor and enables deterministic mocking in unit tests.
"""

from typing import Any, Protocol


class SearchService(Protocol):
    """Protocol for executing web search queries."""

    async def search(self, query: str, max_results: int = 5) -> list[dict[str, Any]]:
        """Execute a search query and return normalized result items."""
        ...
