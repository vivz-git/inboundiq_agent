"""Abstract LLM service interface.

Keeping LLM calls behind a small service interface lets us swap providers
later and pass mock implementations into agents during unit testing.
"""

from typing import Protocol, Type, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMService(Protocol):
    """Protocol for structured and unstructured LLM completions."""

    async def generate_structured(self, prompt: str, response_model: Type[T]) -> T:
        """Generate a response validated against a Pydantic model."""
        ...
