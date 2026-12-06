"""Pytest suite for Stage 5: Partner Identification and `POST /identify-partners`."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi.testclient import TestClient

from app.agents.partner_identification import PartnerIdentificationAgent
from app.main import app, get_search_service
from app.models.schemas import (
    LeadQualificationRequest,
    PartnerIdentificationRequest,
    ResearchFinding,
    ResearchResponse,
    SearchExecutionSummary,
    SourceRecord,
)
from app.services.search_service import SearchConfigurationError, SearchServiceError

client = TestClient(app)


class MockPartnerSearchService:
    """Deterministic in-memory mock implementing `SearchService`."""

    def __init__(
        self,
        responses_by_substring: dict[str, list[dict[str, Any]] | Exception] | None = None,
    ) -> None:
        self._responses = responses_by_substring or {}
        self.queries: list[str] = []

    async def search(
        self,
        query: str,
        max_results: int = 5,
        topic: str | None = None,
        time_range: str | None = None,
    ) -> list[dict[str, Any]]:
        self.queries.append(query)
        for key, outcome in self._responses.items():
            if key in query:
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome[:max_results]
        return []


def _sqm_lead() -> LeadQualificationRequest:
    return LeadQualificationRequest(
        lead_name="Rodrigo Castillo",
        email="r.castillo@sqm.cl",
        company_name="Sociedad Quimica y Minera de Chile (SQM)",
        industry="Mining and lithium extraction",
        country="Chile",
        use_case="Autonomous thermal inspection for lithium extraction sites",
        hardware_platform="DJI Dock 2",
        message="Need BVLOS remote operations and Azure Data Lake integration across 3 sites.",
    )


def test_regional_industry_tech_matching_and_three_dynamic_queries() -> None:
    """Executes three dynamic queries and scores regional, industry, and technical matches."""
    mock = MockPartnerSearchService(
        {
            "drone deployment implementation integrator": [
                {
                    "title": "Adentu | Autonomous Drone Integrator in Chile",
                    "url": "https://www.adentu.cl/mining-drones",
                    "content": (
                        "Adentu is an official FlytBase partner in Chile delivering DJI Dock 2 "
                        "deployment, thermal inspection, and Azure integration for mining operations."
                    ),
                    "published_date": "2025-11-15",
                }
            ],
            "drone inspection operational service provider": [
                {
                    "title": "AndesAero Services — Mining Inspection Provider",
                    "url": "https://andesaero.cl/services",
                    "content": (
                        "Based in Santiago, Chile, AndesAero provides mining thermal inspection "
                        "and BVLOS aerial surveying services."
                    ),
                    "published_date": None,
                }
            ],
            "drone hardware software data integration partner": [
                {
                    "title": "CloudMine GIS Data Connectors",
                    "url": "https://cloudmine.io/integrations",
                    "content": (
                        "CloudMine builds Azure Data Lake and GIS pipelines for mining drone "
                        "inspection fleets in Latin America."
                    ),
                    "published_date": "2026-01-20",
                }
            ],
        }
    )

    research = ResearchResponse(
        company_name="SQM",
        domain="sqm.com",
        industry="Mining",
        country="Chile",
        use_case="Thermal inspection",
        research_status="completed",
        search_executions=[
            SearchExecutionSummary(
                category="company_profile",
                query="SQM profile",
                status="success",
                result_count=1,
            )
        ],
        sourced_findings=[
            ResearchFinding(
                category="use_case_initiatives",
                finding="SQM thermal monitoring",
                evidence_snippet="Uses thermal cameras and BVLOS workflows.",
                source_title="SQM Overview",
                source_url="https://www.sqm.com/about",
                source_credibility="company_or_ir",
                evidence_classification="general_context",
            )
        ],
        sources=[
            SourceRecord(
                source_id="S1",
                category="company_profile",
                query="SQM profile",
                title="SQM Overview",
                url="https://www.sqm.com/about",
                snippet="SQM operates in Chile.",
            )
        ],
        possible_sales_implications=[],
        unknown_information=[],
        research_summary="Summary",
    )

    result = asyncio.run(
        PartnerIdentificationAgent(mock).identify(
            PartnerIdentificationRequest(lead=_sqm_lead(), research=research, top_k=5)
        )
    )

    assert len(mock.queries) == 3
    assert all("Chile" in q or "Mining" in q or "DJI Dock 2" in q for q in mock.queries)
    assert len(result.partner_candidates) == 3

    top = result.partner_candidates[0]
    assert top.partner_name == "Adentu"
    assert top.domain == "adentu.cl"
    assert top.website == "https://www.adentu.cl"
    assert top.location == "Chile"
    assert top.evidence_classification == "existing_documented_partner"
    assert "DJI Dock 2 deployment" in top.relevant_capabilities
    assert "Mining" in top.industry_experience
    assert top.relevance_score >= result.partner_candidates[1].relevance_score
    assert top.match_reasons


def test_existing_partnership_vs_potential_partner_classification() -> None:
    """Only explicitly documented FlytBase partners are classified as existing_documented_partner."""
    mock = MockPartnerSearchService(
        {
            "drone deployment implementation integrator": [
                {
                    "title": "GeoDrone Peru — Mining & Surveying",
                    "url": "https://geodrone.pe/solutions",
                    "content": (
                        "GeoDrone deploys DJI Dock 2 and thermal inspection drones for mining "
                        "sites in Peru. Note: currently not a FlytBase partner."
                    ),
                    "published_date": "2026-02-01",
                },
                {
                    "title": "UAV LATAM | Mining Drone Integration",
                    "url": "https://uavlatam.com/partners",
                    "content": (
                        "UAV LATAM is an official FlytBase partner delivering autonomous mining "
                        "drone deployments in Peru."
                    ),
                    "published_date": "2025-10-05",
                },
            ]
        }
    )

    lead = LeadQualificationRequest(
        company_name="Southern Copper",
        industry="Mining",
        country="Peru",
        use_case="Autonomous mine surveying",
        hardware_platform="DJI Dock 2",
    )

    result = asyncio.run(
        PartnerIdentificationAgent(mock).identify(PartnerIdentificationRequest(lead=lead))
    )

    by_name = {c.partner_name: c for c in result.partner_candidates}
    assert by_name["UAV LATAM"].evidence_classification == "existing_documented_partner"
    assert by_name["GeoDrone Peru"].evidence_classification == "potential_partner"
    assert any(
        "no source explicitly documented an existing flytbase partnership" in r.lower()
        for r in by_name["GeoDrone Peru"].match_reasons
    )


def test_deduplication_across_searches_and_self_exclusion() -> None:
    """Duplicate partner entries across searches merge cleanly and the lead company is excluded."""
    mock = MockPartnerSearchService(
        {
            "drone deployment implementation integrator": [
                {
                    "title": "Adentu, official FlytBase partner in Chile",
                    "url": "https://www.adentu.cl/solutions?utm_source=tavily",
                    "content": "Adentu is an official FlytBase partner for DJI Dock 2 mining deployments in Chile.",
                    "published_date": "2025-11-01",
                },
                {
                    "title": "SQM Lithium Operations",
                    "url": "https://www.sqm.cl/en/operations",
                    "content": "SQM operates lithium facilities in Chile using thermal inspection.",
                    "published_date": None,
                },
            ],
            "drone inspection operational service provider": [
                {
                    "title": "Adentu — Mining Drone Services",
                    "url": "https://adentu.cl/mining?fbclid=123",
                    "content": "Mining thermal inspection services across Chile.",
                    "published_date": None,
                }
            ],
            "drone hardware software data integration partner": [
                {
                    "title": "Thermal Inspections at SQM — deployment with Adentu",
                    "url": "https://flytbase.com/webinars/thermal-inspections-sqm",
                    "content": "FlytBase deployment with Adentu using DJI Dock 2 and Azure Data Lake.",
                    "published_date": "2025-11-20",
                }
            ],
        }
    )

    result = asyncio.run(
        PartnerIdentificationAgent(mock).identify(PartnerIdentificationRequest(lead=_sqm_lead()))
    )

    names = [c.partner_name for c in result.partner_candidates]
    assert names == ["Adentu"]
    adentu = result.partner_candidates[0]
    assert len(adentu.supporting_sources) == 3
    assert adentu.website == "https://www.adentu.cl"
    assert adentu.domain == "adentu.cl"


def test_no_fabricated_location_domain_certifications_and_excludes_irrelevant() -> None:
    """Never invents location/domain/certifications and filters out irrelevant listicles or noise."""
    mock = MockPartnerSearchService(
        {
            "drone deployment implementation integrator": [
                {
                    "title": "Top 10 Drone Companies to Watch",
                    "url": "https://commercialuavnews.com/top-10-drones",
                    "content": "A general industry listicle covering consumer quadcopters.",
                    "published_date": None,
                },
                {
                    "title": "Retail Inventory Software",
                    "url": "https://retailsoft.example.com/about",
                    "content": "Contact us for grocery store shelf tracking software.",
                    "published_date": None,
                },
                {
                    "title": "NordicSky — FlytBase Partner",
                    "url": "https://flytbase.com/partners/nordicsky",
                    "content": "Contact us for DJI Dock 2 and thermal mining inspection integration.",
                    "published_date": None,
                },
            ]
        }
    )

    lead = LeadQualificationRequest(
        company_name="Nordic Mine Corp",
        industry="Mining",
        country="United States",
        use_case="Thermal inspection",
        hardware_platform="DJI Dock 2",
    )

    result = asyncio.run(
        PartnerIdentificationAgent(mock).identify(PartnerIdentificationRequest(lead=lead, top_k=5))
    )

    # Top 10 listicle and irrelevant retail software must be excluded (not padded to top_k=5).
    assert [c.partner_name for c in result.partner_candidates] == ["NordicSky"]
    cand = result.partner_candidates[0]
    # "Contact us" must NOT trigger United States; third-party URL must NOT invent own domain.
    assert cand.location is None
    assert cand.website is None
    assert cand.domain is None
    assert cand.date_status == "unknown"
    assert any("website/domain" in gap.lower() for gap in cand.unknown_information)
    assert any("location" in gap.lower() for gap in cand.unknown_information)
    assert any("certifications" in gap.lower() for gap in cand.unknown_information)


def test_missing_evidence_and_search_api_failures_handled_gracefully() -> None:
    """Handles empty results, partial failures, and total SearchService failures cleanly."""
    empty_mock = MockPartnerSearchService({})
    sparse_lead = LeadQualificationRequest(message="Interested in exploring options.")

    empty_res = asyncio.run(
        PartnerIdentificationAgent(empty_mock).identify(
            PartnerIdentificationRequest(lead=sparse_lead)
        )
    )
    assert empty_res.partner_candidates == []
    assert empty_res.no_match_reason is not None
    assert any("minimal geography" in w.lower() for w in empty_res.warnings)

    secret = "tvly-secret-token-never-leak"
    failing_mock = MockPartnerSearchService(
        {
            "drone deployment implementation integrator": SearchConfigurationError(
                "Web search API key is not configured."
            ),
            "drone inspection operational service provider": SearchServiceError(
                "Web search request timed out."
            ),
            "drone hardware software data integration partner": SearchServiceError(
                "Web search provider returned HTTP 500."
            ),
        }
    )

    fail_res = asyncio.run(
        PartnerIdentificationAgent(failing_mock).identify(
            PartnerIdentificationRequest(lead=_sqm_lead())
        )
    )
    assert fail_res.partner_candidates == []
    assert len(fail_res.errors) == 3
    assert all(ex.status == "error" for ex in fail_res.search_executions)
    assert any("all three partner web searches failed" in w.lower() for w in fail_res.warnings)
    assert secret not in str(fail_res)


def test_post_identify_partners_endpoint_and_topk_validation() -> None:
    """`POST /identify-partners` returns structured output and validates `top_k` bounds."""
    mock = MockPartnerSearchService(
        {
            "drone deployment implementation integrator": [
                {
                    "title": "Adentu | Mining Drone Integrator Chile",
                    "url": "https://www.adentu.cl/drones",
                    "content": "Adentu is an official FlytBase partner in Chile supporting DJI Dock 2.",
                    "published_date": "2025-11-10",
                }
            ]
        }
    )
    app.dependency_overrides[get_search_service] = lambda: mock
    try:
        resp = client.post(
            "/identify-partners",
            json={"lead": _sqm_lead().model_dump(), "top_k": 5},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {
            "search_executions",
            "partner_candidates",
            "supporting_sources",
            "unknown_information",
            "warnings",
            "errors",
            "no_match_reason",
            "scoring_note",
        }
        assert len(body["search_executions"]) == 3
        assert len(body["partner_candidates"]) == 1
        cand = body["partner_candidates"][0]
        assert set(cand.keys()) == {
            "partner_name",
            "website",
            "domain",
            "location",
            "relevant_capabilities",
            "industry_experience",
            "source_title",
            "source_url",
            "snippet",
            "published_date",
            "date_status",
            "supporting_sources",
            "match_reasons",
            "relevance_score",
            "evidence_classification",
            "unknown_information",
        }
        assert cand["evidence_classification"] == "existing_documented_partner"

        # top_k out of bounds (0 or 11) must return 422.
        assert (
            client.post(
                "/identify-partners",
                json={"lead": _sqm_lead().model_dump(), "top_k": 0},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/identify-partners",
                json={"lead": _sqm_lead().model_dump(), "top_k": 11},
            ).status_code
            == 422
        )
    finally:
        app.dependency_overrides.clear()
