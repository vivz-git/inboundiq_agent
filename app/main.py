"""FastAPI application entrypoint and health-check endpoint."""

from fastapi import FastAPI

from app.config import get_settings
from app.models.schemas import HealthCheckResponse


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

    return application


app = create_app()
