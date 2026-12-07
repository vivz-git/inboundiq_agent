"""FastAPI application entrypoint and routes for all six InboundIQ stages."""

from fastapi import Depends, FastAPI

from app.agents.account_research import research_account
from app.agents.ae_handoff import build_ae_handoff
from app.agents.case_study_matching import match_case_studies
from app.agents.partner_identification import identify_partners
from app.agents.qualification import qualify_lead
from app.agents.response_generation import draft_response
from app.config import Settings, get_settings
from app.models.schemas import (
    AEHandoffRequest,
    AEHandoffResponse,
    CaseStudyMatchRequest,
    CaseStudyMatchResponse,
    HealthCheckResponse,
    LeadQualificationRequest,
    LeadQualificationResponse,
    PartnerIdentificationRequest,
    PartnerIdentificationResponse,
    ResearchRequest,
    ResearchResponse,
    ResponseDraftRequest,
    ResponseDraftResponse,
)
from app.services.search_service import SearchService, TavilySearchService


def get_search_service(
    settings: Settings = Depends(get_settings),
) -> SearchService:
    """Provide the configured Web Search service instance."""
    return TavilySearchService(
        api_key=settings.get_effective_search_api_key(),
        timeout_seconds=settings.search_timeout_seconds,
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

    @application.post(
        "/research",
        response_model=ResearchResponse,
        tags=["Stage 2: Account Research"],
    )
    async def research_inbound_account(
        payload: ResearchRequest,
        search_service: SearchService = Depends(get_search_service),
        runtime_settings: Settings = Depends(get_settings),
    ) -> ResearchResponse:
        """Run three focused web searches for an account using the configured SearchService."""
        return await research_account(
            request=payload,
            search_service=search_service,
            max_results_per_query=runtime_settings.search_max_results,
        )

    @application.post(
        "/draft-response",
        response_model=ResponseDraftResponse,
        tags=["Stage 3: Response Generation"],
    )
    async def draft_inbound_response(
        payload: ResponseDraftRequest,
    ) -> ResponseDraftResponse:
        """Generate an evidence-grounded personalised first-response email draft."""
        return draft_response(payload)

    @application.post(
        "/match-case-studies",
        response_model=CaseStudyMatchResponse,
        tags=["Stage 4: Case-Study Matching"],
    )
    async def match_inbound_case_studies(
        payload: CaseStudyMatchRequest,
    ) -> CaseStudyMatchResponse:
        """Match relevant vendor-reported customer case studies to an inbound lead."""
        return match_case_studies(payload)

    @application.post(
        "/identify-partners",
        response_model=PartnerIdentificationResponse,
        tags=["Stage 5: Partner Identification"],
    )
    async def identify_ecosystem_partners(
        payload: PartnerIdentificationRequest,
        search_service: SearchService = Depends(get_search_service),
        runtime_settings: Settings = Depends(get_settings),
    ) -> PartnerIdentificationResponse:
        """Run three focused partner searches and score relevant ecosystem partner candidates."""
        return await identify_partners(
            request=payload,
            search_service=search_service,
            max_results_per_query=min(10, max(runtime_settings.search_max_results, payload.top_k)),
        )

    @application.post(
        "/ae-handoff",
        response_model=AEHandoffResponse,
        tags=["Stage 6: AE Handoff"],
    )
    async def generate_ae_handoff(
        payload: AEHandoffRequest,
    ) -> AEHandoffResponse:
        """Consolidate Stages 1-5 outputs into an evidence-backed AE handoff brief."""
        return build_ae_handoff(payload)

    return application


app = create_app()
