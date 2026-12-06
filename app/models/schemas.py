"""Structured Pydantic models for API responses and future agent stages.

Stage-specific input/output models will be added here as each of the six
pipeline agents is designed and implemented.
"""

from pydantic import BaseModel


class HealthCheckResponse(BaseModel):
    """Response model for the `/health` endpoint."""

    status: str
    app_name: str
    environment: str
    version: str
