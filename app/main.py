"""FastAPI application entrypoint and Stage 1 qualification route."""

from fastapi import FastAPI

from app.agents.qualification import qualify_lead
from app.config import get_settings
from app.models.schemas import (
    HealthCheckResponse,
    LeadQualificationRequest,
    LeadQualificationResponse,
)


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    settings = get_settings()

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
    )

    @application.get("/health", response_model=HealthCheckResponse, tags=["Health"])
    async def health_check() -> HealthCheckResponse:
        """Verify that the InboundIQ service is up and running."""
        return HealthCheckResponse(
            status="ok",
            app_name=settings.app_name,
            environment=settings.app_env,
            version=settings.app_version,
        )

    @application.post(
        "/qualify",
        response_model=LeadQualificationResponse,
        tags=["Stage 1: Qualification"],
    )
    async def qualify_inbound_lead(
        lead: LeadQualificationRequest,
    ) -> LeadQualificationResponse:
        """Qualify an inbound enterprise lead using MEDDIC and 5-dimension scoring."""
        return qualify_lead(lead, settings=settings)

    return application


app = create_app()
