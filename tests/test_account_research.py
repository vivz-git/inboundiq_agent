"""Unit and API tests for Stage 2: Account Research and TavilySearchService."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agents.account_research import AccountResearchAgent
from app.config import DEFAULT_ENV_FILE, Settings, get_settings
from app.main import app, get_search_service
from app.models.schemas import ResearchRequest
from app.services.search_service import (
    SearchConfigurationError,
    SearchServiceError,
    TavilySearchService,
)

client = TestClient(app)


class MockSearchService:
    """Deterministic in-memory mock implementing the `SearchService` protocol."""

    def __init__(
        self,
        responses_by_substring: dict[str, list[dict[str, Any]] | Exception] | None = None,
    ) -> None:
        self._responses = responses_by_substring or {}
        self.queries: list[str] = []
        self.calls: list[dict[str, Any]] = []

    async def search(
        self,
        query: str,
        max_results: int = 5,
        topic: str | None = None,
        time_range: str | None = None,
    ) -> list[dict[str, Any]]:
        self.queries.append(query)
        self.calls.append(
            {
                "query": query,
                "max_results": max_results,
                "topic": topic,
                "time_range": time_range,
            }
        )
        for key, outcome in self._responses.items():
            if key in query:
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome[:max_results]
        return []


def test_account_research_runs_three_focused_searches_and_preserves_snippets() -> None:
    """Three focused searches execute and preserve exact snippets, URLs, titles, and dates."""
    mock_service = MockSearchService(
        {
            "company profile business operations": [
                {
                    "title": "SQM Operations Overview",
                    "url": "https://www.sqm.com/en/about-sqm/",
                    "content": "SQM operates lithium and specialty plant nutrition facilities in northern Chile.",
                    "published_date": "2025-11-10",
                }
            ],
            "recent news projects expansion announcements": [
                {
                    "title": "SQM Atacama Project Update",
                    "url": "https://news.example.com/sqm-atacama-update",
                    "content": "SQM announced operational efficiency initiatives at Salar de Atacama.",
                    "published_date": "2026-01-15",
                }
            ],
            "teleoperation": [
                {
                    "title": "SQM Remote Monitoring Pilot",
                    "url": "https://tech.example.com/sqm-monitoring",
                    "content": "Mining operators in Chile are evaluating remote monitoring workflows.",
                    "published_date": None,
                }
            ],
        }
    )

    request = ResearchRequest(
        company_name="SQM",
        website="https://www.sqm.com/en",
        industry="Mining and lithium extraction",
        country="Chile",
        use_case="Autonomous inspection",
        lead_context="Three 24/7 lithium extraction sites in Atacama.",
    )

    result = asyncio.run(AccountResearchAgent(mock_service).research(request))

    assert len(mock_service.queries) == 3
    assert result.research_status == "completed"
    assert result.domain == "sqm.com"
    assert len(result.search_executions) == 3
    assert all(ex.status == "success" for ex in result.search_executions)

    assert len(result.sourced_findings) == 3
    assert len(result.sources) == 3

    snippets = [f.evidence_snippet for f in result.sourced_findings]
    assert (
        "SQM operates lithium and specialty plant nutrition facilities in northern Chile."
        in snippets
    )
    assert (
        "SQM announced operational efficiency initiatives at Salar de Atacama."
        in snippets
    )
    assert all(f.source_url and f.source_title for f in result.sourced_findings)
    assert result.sourced_findings[0].published_date == "2025-11-10"
    assert result.sourced_findings[2].published_date is None

    # Sourced findings are clearly separated from discovery hypotheses.
    assert result.possible_sales_implications
    assert all(
        "validate" in imp.possible_implication.lower()
        for imp in result.possible_sales_implications
    )
    assert any(
        "decision-maker" in gap.lower() or "budget" in gap.lower()
        for gap in result.unknown_information
    )


def test_account_research_handles_empty_results_gracefully() -> None:
    """Empty search responses return `no_results` and mark missing areas as unknown."""
    mock_service = MockSearchService({})
    request = ResearchRequest(company_name="Unknown Mining Co")

    result = asyncio.run(AccountResearchAgent(mock_service).research(request))

    assert result.research_status == "no_results"
    assert result.sourced_findings == []
    assert result.sources == []
    assert result.possible_sales_implications == []
    assert all(ex.status == "empty" for ex in result.search_executions)
    assert any("No public search results" in item for item in result.unknown_information)


def test_account_research_handles_partial_search_failure_gracefully() -> None:
    """If one search times out, successful searches are still returned cleanly."""
    mock_service = MockSearchService(
        {
            "company profile business operations": [
                {
                    "title": "Andes Solar Profile",
                    "url": "https://andessolar.com/about",
                    "content": "Andes Solar operates utility-scale PV plants in northern Chile.",
                    "published_date": None,
                }
            ],
            "recent news projects expansion announcements": SearchServiceError(
                "Web search request timed out."
            ),
            "teleoperation": [],
        }
    )

    request = ResearchRequest(company_name="Andes Solar", domain="andessolar.com")
    result = asyncio.run(AccountResearchAgent(mock_service).research(request))

    assert result.research_status == "partial"
    assert len(result.sourced_findings) == 1
    assert result.errors == ["Web search request timed out."]
    statuses = {ex.category: ex.status for ex in result.search_executions}
    assert statuses["company_profile"] == "success"
    assert statuses["recent_developments"] == "error"
    assert statuses["use_case_initiatives"] == "empty"


def test_account_research_handles_missing_api_key_without_leaking_secrets() -> None:
    """Missing API key produces `failed` status and safe error message."""
    secret_value = "tvly-super-secret-do-not-leak"
    tavily_without_key = TavilySearchService(api_key="")
    request = ResearchRequest(company_name="SQM")

    result = asyncio.run(AccountResearchAgent(tavily_without_key).research(request))

    assert result.research_status == "failed"
    assert result.sourced_findings == []
    assert result.errors
    assert secret_value not in " ".join(result.errors)
    assert "SEARCH_API_KEY" in result.errors[0]


def test_tavily_search_service_sends_bearer_header_and_never_leaks_key_on_error() -> None:
    """TavilySearchService uses POST + Bearer auth and sanitizes HTTP/timeout errors."""
    fake_api_key = "tvly-secret-test-key-12345"
    captured_requests: list[httpx.Request] = []

    def success_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["query"] == "SQM lithium"
        assert payload["max_results"] == 3
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "SQM Official",
                        "url": "https://www.sqm.com",
                        "content": "Global lithium producer.",
                        "published_date": "2026-02-01",
                    }
                ]
            },
        )

    async def run_success() -> list[dict[str, Any]]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(success_handler)
        ) as async_client:
            service = TavilySearchService(api_key=fake_api_key, client=async_client)
            return await service.search("SQM lithium", max_results=3)

    results = asyncio.run(run_success())
    assert len(captured_requests) == 1
    assert str(captured_requests[0].url) == "https://api.tavily.com/search"
    assert captured_requests[0].method == "POST"
    assert captured_requests[0].headers["Authorization"] == f"Bearer {fake_api_key}"
    assert results == [
        {
            "title": "SQM Official",
            "url": "https://www.sqm.com",
            "content": "Global lithium producer.",
            "published_date": "2026-02-01",
        }
    ]

    # Verify HTTP 401 and timeout errors never expose the API key.
    def auth_error_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": f"Invalid token {fake_api_key}"})

    async def run_auth_error() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(auth_error_handler)
        ) as async_client:
            service = TavilySearchService(api_key=fake_api_key, client=async_client)
            await service.search("SQM")

    with pytest.raises(SearchServiceError) as exc_info:
        asyncio.run(run_auth_error())
    assert fake_api_key not in str(exc_info.value)
    assert "401" in str(exc_info.value)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Timed out", request=request)

    async def run_timeout() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(timeout_handler)
        ) as async_client:
            service = TavilySearchService(api_key=fake_api_key, client=async_client)
            await service.search("SQM")

    with pytest.raises(SearchServiceError) as timeout_exc:
        asyncio.run(run_timeout())
    assert fake_api_key not in str(timeout_exc.value)
    assert "timed out" in str(timeout_exc.value).lower()

    with pytest.raises(SearchConfigurationError):
        asyncio.run(TavilySearchService(api_key="   ").search("SQM"))


def test_post_research_endpoint_with_mocked_dependency() -> None:
    """`POST /research` returns structured findings using the overridden SearchService."""
    mock_service = MockSearchService(
        {
            "company profile business operations": [
                {
                    "title": "SQM Overview",
                    "url": "https://www.sqm.com/en/",
                    "content": "SQM produces lithium carbonate and lithium hydroxide in Chile.",
                    "published_date": "2026-01-20",
                }
            ]
        }
    )

    app.dependency_overrides[get_search_service] = lambda: mock_service
    try:
        response = client.post(
            "/research",
            json={
                "company_name": "Sociedad Quimica y Minera de Chile (SQM)",
                "domain": "sqm.cl",
                "industry": "Mining and lithium extraction",
                "country": "Chile",
                "use_case": "Autonomous inspection",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["company_name"] == "Sociedad Quimica y Minera de Chile (SQM)"
    assert body["domain"] == "sqm.cl"
    assert body["research_status"] == "completed"
    assert len(body["search_executions"]) == 3
    assert len(body["sourced_findings"]) == 1
    assert body["sourced_findings"][0]["published_date"] == "2026-01-20"
    assert (
        body["sourced_findings"][0]["evidence_snippet"]
        == "SQM produces lithium carbonate and lithium hydroxide in Chile."
    )


def test_post_research_requires_non_blank_company_name() -> None:
    """Blank or missing `company_name` fails request validation with HTTP 422."""
    response = client.post("/research", json={"company_name": "   "})
    assert response.status_code == 422


def test_populated_search_api_key_works_when_tavily_api_key_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`SEARCH_API_KEY` alone flows from Settings -> get_search_service -> POST /research."""
    configured_key = "tvly-canonical-search-key-test"
    captured_auth_headers: list[str] = []

    def mock_tavily_handler(request: httpx.Request) -> httpx.Response:
        captured_auth_headers.append(request.headers.get("Authorization", ""))
        idx = len(captured_auth_headers)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": f"SQM Operations {idx}",
                        "url": f"https://www.sqm.com/en/source-{idx}",
                        "content": f"SQM source snippet {idx} in northern Chile.",
                        "published_date": "2026-02-10",
                    }
                ]
            },
        )

    test_settings = Settings(
        _env_file=None,
        search_provider="tavily",
        search_api_key=SecretStr(configured_key),
        tavily_api_key=SecretStr(""),
    )
    assert test_settings.get_effective_search_api_key() == configured_key

    # Verify `get_search_service(test_settings)` constructs `TavilySearchService` with the key.
    built_service = get_search_service(test_settings)
    assert isinstance(built_service, TavilySearchService)
    assert built_service._api_key == configured_key

    # Also verify `TavilySearchService` accepts `SecretStr` directly without masking to `**********`.
    direct_secret_service = TavilySearchService(api_key=test_settings.search_api_key)
    assert direct_secret_service._api_key == configured_key

    # Verify default `.env` path is absolute so working directory does not drop `SEARCH_API_KEY`.
    assert DEFAULT_ENV_FILE.is_absolute()

    # Let `POST /research` run the real `get_search_service` dependency end-to-end,
    # intercepting only outbound HTTP calls via `httpx.MockTransport`.
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=httpx.MockTransport(mock_tavily_handler),
            **{k: v for k, v in kwargs.items() if k != "transport"},
        ),
    )

    app.dependency_overrides[get_settings] = lambda: test_settings
    try:
        response = client.post(
            "/research",
            json={
                "company_name": "SQM",
                "domain": "sqm.cl",
                "use_case": "Autonomous inspection",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["research_status"] == "completed"
    assert len(body["sourced_findings"]) == 3
    assert len(captured_auth_headers) == 3
    assert all(header == f"Bearer {configured_key}" for header in captured_auth_headers)
    assert configured_key not in str(body)


def test_recent_developments_uses_news_topic_and_year_time_range() -> None:
    """`recent_developments` passes `topic='news'` and `time_range='year'` to Tavily."""
    mock_service = MockSearchService({})
    request = ResearchRequest(company_name="Acme Mining", country="Chile")

    asyncio.run(AccountResearchAgent(mock_service).research(request))

    assert len(mock_service.calls) == 3
    assert mock_service.calls[0]["topic"] is None
    assert mock_service.calls[0]["time_range"] is None
    assert mock_service.calls[1]["topic"] == "news"
    assert mock_service.calls[1]["time_range"] == "year"
    assert mock_service.calls[2]["topic"] is None
    assert mock_service.calls[2]["time_range"] is None

    # Verify TavilySearchService serializes topic and time_range in POST JSON body.
    captured_payloads: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"results": []})

    async def run_tavily_news() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as async_client:
            svc = TavilySearchService(api_key="tvly-test-key", client=async_client)
            await svc.search(
                '"Acme Mining" recent news',
                max_results=5,
                topic="news",
                time_range="year",
            )

    asyncio.run(run_tavily_news())
    assert captured_payloads[0]["topic"] == "news"
    assert captured_payloads[0]["time_range"] == "year"


def test_recent_developments_rejects_undated_and_old_articles() -> None:
    """Undated or old (>1 year) news results are not labelled as recent developments."""
    mock_service = MockSearchService(
        {
            "company profile business operations": [
                {
                    "title": "Acme Profile",
                    "url": "https://acmemining.com/about",
                    "content": "Acme Mining operates copper mines.",
                    "published_date": None,
                }
            ],
            "recent news projects expansion announcements": [
                {
                    "title": "Undated Blog Post",
                    "url": "https://blog.example.com/undated",
                    "content": "General mining commentary without a publication date.",
                    "published_date": None,
                },
                {
                    "title": "Old 2020 Press Release",
                    "url": "https://archive.example.com/2020-update",
                    "content": "Acme Mining completed phase 1 in 2020.",
                    "published_date": "2020-05-01",
                },
            ],
        }
    )

    result = asyncio.run(
        AccountResearchAgent(mock_service).research(ResearchRequest(company_name="Acme Mining"))
    )

    assert all(f.category != "recent_developments" for f in result.sourced_findings)
    recent_exec = next(
        ex for ex in result.search_executions if ex.category == "recent_developments"
    )
    assert recent_exec.status == "empty"
    assert any(
        "recent developments could not be verified" in gap.lower()
        for gap in result.unknown_information
    )
    assert not any(
        "recent announcements" in imp.observation.lower()
        for imp in result.possible_sales_implications
    )


def test_cross_category_url_deduplication_and_tracking_param_normalization() -> None:
    """Duplicate URLs across categories and tracking params collapse to one source/finding."""
    mock_service = MockSearchService(
        {
            "company profile business operations": [
                {
                    "title": "Company Report",
                    "url": "https://www.example.com/report/?utm_source=tavily&utm_medium=cpc&id=42",
                    "content": "Company operations overview.",
                    "published_date": "2026-03-10",
                }
            ],
            "recent news projects expansion announcements": [
                {
                    "title": "Company Report (Duplicate with fbclid)",
                    "url": "https://example.com/report?id=42&fbclid=xyz123",
                    "content": "Company operations overview.",
                    "published_date": "2026-03-10",
                }
            ],
            "teleoperation": [
                {
                    "title": "Company Report (Duplicate with fragment)",
                    "url": "https://example.com/report?id=42#automation",
                    "content": "Company operations overview.",
                    "published_date": None,
                },
                {
                    "title": "Distinct Report",
                    "url": "https://example.com/report?id=99",
                    "content": "Separate report on remote operations.",
                    "published_date": None,
                },
            ],
        }
    )

    result = asyncio.run(
        AccountResearchAgent(mock_service).research(ResearchRequest(company_name="Example Corp"))
    )

    assert len(result.sources) == 2
    assert len(result.sourced_findings) == 2
    assert result.sources[0].published_date == "2026-03-10"
    assert result.sources[0].snippet == "Company operations overview."
    assert result.sources[1].url == "https://example.com/report?id=99"


def test_use_case_broadening_source_priority_and_adjacent_tech_distinction() -> None:
    """Query 3 broadens tech terms, prioritizes official sources, and distinguishes adjacent tech."""
    mock_service = MockSearchService(
        {
            "teleoperation": [
                {
                    "title": "Random Blog on Mining",
                    "url": "https://randomblog.example.org/mining-tech",
                    "content": "General mining article mentioning worker safety.",
                    "published_date": None,
                },
                {
                    "title": "Company Annual Report - Mine Automation & Teleoperation",
                    "url": "https://investors.acme-mining.com/annual-report-2026",
                    "content": "We deployed teleoperation and mine-site automation to improve worker safety.",
                    "published_date": "2026-04-01",
                },
            ]
        }
    )

    request = ResearchRequest(
        company_name="Acme Mining",
        domain="acme-mining.com",
        use_case="Autonomous inspection",
    )
    result = asyncio.run(AccountResearchAgent(mock_service).research(request))

    use_case_query = mock_service.calls[2]["query"].lower()
    for term in (
        "autonomous inspection",
        "drones",
        "remote operations",
        "teleoperation",
        "mine-site automation",
        "worker safety",
    ):
        assert term in use_case_query

    # Official investor-relations / company domain source is ranked before generic blog.
    assert (
        result.sourced_findings[0].source_url
        == "https://investors.acme-mining.com/annual-report-2026"
    )

    # Adjacent teleoperation/automation/worker-safety must NOT be inferred as drone inspection.
    assert any(
        "adjacent" in imp.observation.lower()
        and "not confirmed drone inspection" in imp.observation.lower()
        for imp in result.possible_sales_implications
    )
    assert any(
        "no retrieved public source confirms active drone inspection" in gap.lower()
        for gap in result.unknown_information
    )


def test_dynamic_acronym_query_construction_and_discovery_terms() -> None:
    """Queries dynamically include parenthetical acronyms and broadened discovery terms."""
    mock_service = MockSearchService({})
    request = ResearchRequest(
        company_name="Andes Lithium Mining Corp (ALM)",
        domain="andeslithium.example",
        industry="Mining and lithium extraction",
        country="Chile",
        use_case="Thermal inspection",
    )

    asyncio.run(AccountResearchAgent(mock_service).research(request))

    assert len(mock_service.calls) == 3
    for call in mock_service.calls:
        assert '"Andes Lithium Mining Corp" OR "ALM"' in call["query"]

    assert "andeslithium.example" in mock_service.calls[0]["query"]
    assert mock_service.calls[1]["topic"] == "news"
    assert mock_service.calls[1]["time_range"] == "year"

    q3 = mock_service.calls[2]["query"].lower()
    for term in (
        "case study",
        "deployment",
        "autonomous inspection",
        "drones",
        "drone monitoring",
        "aerial inspection",
        "thermal inspection",
        "remote operations",
        "teleoperation",
        "mine-site automation",
        "digital transformation",
        "partner",
        "integration",
        "worker safety",
    ):
        assert term in q3


def test_incomplete_search_coverage_prevents_unsupported_negative_claims() -> None:
    """Incomplete or empty search coverage must never claim the company has no drone deployment."""
    mock_service = MockSearchService(
        {
            "company profile business operations": [
                {
                    "title": "ALM Profile",
                    "url": "https://andeslithium.example/about",
                    "content": "ALM operates evaporation ponds and extraction facilities.",
                    "published_date": None,
                }
            ],
            "recent news projects expansion announcements": SearchServiceError(
                "Web search request timed out."
            ),
            "teleoperation": [],
        }
    )

    result = asyncio.run(
        AccountResearchAgent(mock_service).research(
            ResearchRequest(
                company_name="Andes Lithium Mining Corp (ALM)",
                domain="andeslithium.example",
                use_case="Autonomous inspection",
            )
        )
    )

    assert result.research_status == "partial"
    unknowns_text = " ".join(result.unknown_information).lower()
    assert "search coverage was incomplete" in unknowns_text
    assert "absence of retrieved results does not mean no deployment exists" in unknowns_text
    assert "has no drone" not in result.research_summary.lower()
    assert "does not use drone" not in unknowns_text


def test_distinguishes_vendor_case_study_historical_and_date_status() -> None:
    """Vendor case studies, historical deployments, and undated credibility stay separated."""
    mock_service = MockSearchService(
        {
            "teleoperation": [
                {
                    "title": "Partner Case Study: Autonomous Drone Monitoring at ALM",
                    "url": "https://dronevendor.example.com/case-study/alm",
                    "content": "Vendor case study describing aerial inspection and drone monitoring.",
                    "published_date": None,
                },
                {
                    "title": "ALM 2020 Drone Inspection Pilot",
                    "url": "https://andeslithium.example/archive/2020-pilot",
                    "content": "In 2020 ALM ran an aerial drone inspection pilot.",
                    "published_date": "2020-08-15",
                },
            ]
        }
    )

    result = asyncio.run(
        AccountResearchAgent(mock_service).research(
            ResearchRequest(
                company_name="ALM",
                domain="andeslithium.example",
                use_case="Autonomous inspection",
            )
        )
    )

    by_url = {f.source_url: f for f in result.sourced_findings}
    historical = by_url["https://andeslithium.example/archive/2020-pilot"]
    vendor_cs = by_url["https://dronevendor.example.com/case-study/alm"]

    # Date status is tracked separately from source credibility.
    assert historical.source_credibility == "company_or_ir"
    assert historical.date_status == "dated"
    assert historical.evidence_classification == "historical_deployment"

    assert vendor_cs.source_credibility == "vendor_case_study"
    assert vendor_cs.date_status == "unknown"
    assert vendor_cs.evidence_classification == "vendor_reported_deployment"

    # Vendor case study must not be treated as independent third-party verification.
    assert any(
        "not independent third-party verification" in imp.observation.lower()
        for imp in result.possible_sales_implications
    )
    assert any(
        "without independent third-party verification" in gap.lower()
        for gap in result.unknown_information
    )


def test_vendor_webinar_and_multiple_pages_from_same_vendor_not_independent() -> None:
    """Vendor webinars, case studies, and sibling vendor pages stay vendor-reported."""
    mock_service = MockSearchService(
        {
            "teleoperation": [
                {
                    "title": "Customer Webinar: Autonomous Site Inspections at ALM",
                    "url": "https://dronevendor.example.com/webinars/alm-site-inspections",
                    "content": "Watch our on-demand webinar on how ALM deployed autonomous drone operations.",
                    "published_date": None,
                },
                {
                    "title": "ALM Customer Story and Deployment Overview",
                    "url": "https://dronevendor.example.com/customers/alm-story",
                    "content": "ALM operates drone-based aerial inspections across remote sites.",
                    "published_date": "2026-04-12",
                },
                {
                    "title": "Remote Inspection Workflows in Mining",
                    "url": "https://dronevendor.example.com/blog/remote-mining-workflows",
                    "content": "ALM implemented autonomous drone monitoring at high-altitude sites.",
                    "published_date": None,
                },
            ]
        }
    )

    result = asyncio.run(
        AccountResearchAgent(mock_service).research(
            ResearchRequest(
                company_name="ALM",
                domain="andeslithium.example",
                use_case="Autonomous inspection",
            )
        )
    )

    assert len(result.sourced_findings) == 3
    for finding in result.sourced_findings:
        assert finding.source_credibility == "vendor_case_study"
        assert finding.evidence_classification == "vendor_reported_deployment"
        assert finding.source_url.startswith("https://dronevendor.example.com/")
        assert finding.source_title
        assert finding.evidence_snippet

    by_url = {f.source_url: f for f in result.sourced_findings}
    assert (
        by_url["https://dronevendor.example.com/customers/alm-story"].date_status
        == "dated"
    )
    assert (
        by_url["https://dronevendor.example.com/customers/alm-story"].published_date
        == "2026-04-12"
    )
    assert (
        by_url["https://dronevendor.example.com/webinars/alm-site-inspections"].date_status
        == "unknown"
    )

    assert any(
        "vendor-reported existing deployment" in imp.observation.lower()
        and "multiple pages from one vendor do not provide independent third-party corroboration"
        in imp.observation.lower()
        for imp in result.possible_sales_implications
    )
    assert any(
        "multiple pages from the same vendor (dronevendor.example.com) do not count as independent corroboration"
        in gap.lower()
        for gap in result.unknown_information
    )
