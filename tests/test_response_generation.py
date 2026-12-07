"""Pytest suite for Stage 3: Personalised Response Generation and `POST /draft-response`."""

from __future__ import annotations

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from app.agents.qualification import qualify_lead
from app.agents.response_generation import ResponseGenerationAgent, draft_response
from app.main import app
from app.models.schemas import (
    LeadQualificationRequest,
    ResearchFinding,
    ResearchResponse,
    ResponseDraftRequest,
    ResponseDraftResponse,
    SearchExecutionSummary,
    SourceRecord,
)

client = TestClient(app)


def _sample_enterprise_lead() -> LeadQualificationRequest:
    return LeadQualificationRequest(
        lead_name="Rodrigo Castillo",
        email="r.castillo@sqm.cl",
        company_name="Sociedad Quimica y Minera de Chile (SQM)",
        job_title="Head of Operations, Northern Operations Division",
        industry="Mining and lithium extraction",
        country="Chile",
        site_count=3,
        use_case="Autonomous inspection for Atacama lithium extraction sites",
        source="referral",
        message=(
            "We operate three large-scale, 24/7 lithium extraction sites in the Atacama. "
            "We are interested in autonomous inspection for these sites. Our operations "
            "involve drone-based inspections and contracted inspection crews, which are "
            "expensive and expose personnel to hazardous conditions. Anglo American "
            "referred us. An internal budget conversation is scheduled for Q3."
        ),
    )


def _sample_research(
    findings: list[ResearchFinding],
    *,
    company_name: str = "Sociedad Quimica y Minera de Chile (SQM)",
    research_status: str = "completed",
    errors: list[str] | None = None,
) -> ResearchResponse:
    sources = [
        SourceRecord(
            source_id=f"S{idx}",
            category=f.category,
            query=f"query-{idx}",
            title=f.source_title,
            url=f.source_url,
            snippet=f.evidence_snippet,
            published_date=f.published_date,
            date_status=f.date_status,
            source_credibility=f.source_credibility,
        )
        for idx, f in enumerate(findings, start=1)
    ]
    return ResearchResponse(
        company_name=company_name,
        domain="sqm.com",
        industry="Mining and lithium extraction",
        country="Chile",
        use_case="Autonomous inspection",
        research_status=research_status,  # type: ignore[arg-type]
        search_executions=[
            SearchExecutionSummary(
                category="company_profile",
                query="SQM company profile",
                status="success" if findings else "empty",
                result_count=len(findings),
            )
        ],
        sourced_findings=findings,
        sources=sources,
        possible_sales_implications=[],
        unknown_information=[],
        errors=errors or [],
        research_summary="Test research summary.",
    )


def test_personalization_using_actual_lead_details() -> None:
    """Draft addresses the prospect naturally and reflects their actual business problem and parameters."""
    lead = LeadQualificationRequest(
        lead_name="Priya Nair",
        email="priya.nair@heliosgrid.com",
        company_name="Helios Grid Energy",
        job_title="VP of Grid Operations",
        industry="Energy & Utilities",
        country="United States",
        fleet_size=12,
        site_count=8,
        use_case="Autonomous substation inspection and perimeter security patrol",
        hardware_platform="DJI Dock 2",
        current_solution="Manual guard patrols and periodic helicopter checks",
        timeline="Q3 pilot within 60 days",
        message=(
            "We face high labor cost and delayed response time across 8 substations, "
            "spending 120 hours per month on manual inspections."
        ),
    )

    result = draft_response(ResponseDraftRequest(lead=lead))

    assert "Priya" in result.email_body
    assert "Helios Grid Energy" in result.email_subject
    assert "Helios Grid Energy" in result.email_body
    assert "Autonomous substation inspection and perimeter security patrol" in result.email_body
    assert "high labor cost and delayed response time across 8 substations" in result.email_body
    assert "8 sites" in result.email_body
    assert "12 units" in result.email_body
    assert "DJI Dock 2" in result.email_body
    assert result.requires_human_review is True
    assert result.personalization_points
    assert any("Priya Nair" in pt for pt in result.personalization_points)


def test_qualification_evidence_used_without_exposing_scores_or_meddic() -> None:
    """Confirmed qualification facts inform evidence_used while scores and MEDDIC stay hidden."""
    lead = _sample_enterprise_lead()
    qualification = qualify_lead(lead)

    result = draft_response(
        ResponseDraftRequest(lead=lead, qualification=qualification, tone="professional")
    )

    # Confirmed qualification facts are tracked for provenance.
    assert any(item.startswith("[Qualification]") for item in result.evidence_used)

    # Internal qualification scores and MEDDIC assessments must never leak into the email.
    combined_email = f"{result.email_subject}\n{result.email_body}".lower()
    forbidden_internal_terms = (
        "meddic",
        f"{qualification.overall_score}/100",
        "overall_score",
        "qualification_category",
        "economic buyer",
        "decision criteria",
        "decision process",
        "identify pain",
        "champion",
        "medium priority",
        "high priority",
        "low priority",
        "known buying signal",
    )
    for term in forbidden_internal_terms:
        assert term not in combined_email


def test_appropriate_use_of_sourced_account_research_and_exclusion_of_unverified() -> None:
    """Reliable sourced findings are incorporated while unverified web content is excluded."""
    lead = _sample_enterprise_lead()
    findings = [
        ResearchFinding(
            category="use_case_initiatives",
            finding="Unverified forum post: SQM might buy 50 drones soon.",
            evidence_snippet="A forum rumor claims SQM might buy 50 drones next quarter.",
            source_title="Unverified Mining Rumor Blog",
            source_url="https://rumors.example.net/sqm-drones",
            published_date=None,
            date_status="unknown",
            source_credibility="unverified_web",
            evidence_classification="unverified_possibility",
        ),
        ResearchFinding(
            category="company_profile",
            finding="SQM Operations Overview: SQM operates lithium facilities in northern Chile.",
            evidence_snippet="SQM operates lithium and specialty plant nutrition facilities in northern Chile.",
            source_title="SQM Operations Overview",
            source_url="https://www.sqm.com/en/about-sqm/",
            published_date="2025-11-10",
            date_status="dated",
            source_credibility="company_or_ir",
            evidence_classification="general_context",
        ),
    ]
    research = _sample_research(findings)

    result = draft_response(ResponseDraftRequest(lead=lead, research=research))

    assert "SQM Operations Overview" in result.email_body
    assert "lithium and specialty plant nutrition facilities in northern Chile" in result.email_body
    assert "2025-11-10" in result.email_body

    # Unverified web rumor must never appear in the email draft.
    assert "rumor" not in result.email_body.lower()
    assert "50 drones" not in result.email_body.lower()
    assert "Unverified Mining Rumor Blog" not in result.email_body
    assert any("unverified" in w.lower() for w in result.warnings)
    assert any("company_or_ir" in ev for ev in result.evidence_used)


def test_vendor_reported_evidence_is_explicitly_attributed() -> None:
    """Vendor case studies are clearly attributed as vendor-reported and not independent verification."""
    lead = _sample_enterprise_lead()
    findings = [
        ResearchFinding(
            category="use_case_initiatives",
            finding="AeroPartner Case Study: SQM tested automated aerial mapping.",
            evidence_snippet="AeroPartner published a customer story describing automated aerial mapping trials at Salar de Atacama.",
            source_title="AeroPartner SQM Case Study",
            source_url="https://aeropartner.com/case-studies/sqm",
            published_date="2025-09-01",
            date_status="dated",
            source_credibility="vendor_case_study",
            evidence_classification="vendor_reported_deployment",
        )
    ]
    research = _sample_research(findings)

    result = draft_response(ResponseDraftRequest(lead=lead, research=research))
    body_lower = result.email_body.lower()

    assert "vendor-reported" in body_lower
    assert "not" in body_lower and "independent verification" in body_lower
    assert "AeroPartner SQM Case Study" in result.email_body
    assert any("vendor-reported" in w.lower() for w in result.warnings)
    assert any("vendor-reported" in ev.lower() for ev in result.evidence_used)


def test_no_unsupported_factual_claims_and_mismatched_research_guard() -> None:
    """Agent does not invent capabilities, pricing, or commitments and rejects mismatched research."""
    lead = _sample_enterprise_lead()
    wrong_company_research = _sample_research(
        [
            ResearchFinding(
                category="company_profile",
                finding="Globex operates offshore oil rigs.",
                evidence_snippet="Globex operates offshore oil platforms in the North Sea.",
                source_title="Globex Overview",
                source_url="https://globex.example.com/about",
                published_date="2026-01-01",
                date_status="dated",
                source_credibility="company_or_ir",
                evidence_classification="general_context",
            )
        ],
        company_name="Globex Energy",
    )

    result = draft_response(ResponseDraftRequest(lead=lead, research=wrong_company_research))
    body_lower = result.email_body.lower()

    assert "globex" not in body_lower
    assert "north sea" not in body_lower
    assert any("does not match lead company" in w.lower() for w in result.warnings)

    # No fabricated pricing, SLAs, certifications, or delivery promises.
    for fabricated_marker in ("$", "per month", "soc 2 certified", "99.9%", "guaranteed", "discount"):
        assert fabricated_marker not in body_lower


def test_graceful_operation_when_research_or_qualification_missing() -> None:
    """Draft succeeds cleanly when qualification, research, or lead details are missing."""
    minimal_lead = LeadQualificationRequest(
        company_name="Northstar Logistics",
        use_case="Perimeter security monitoring",
    )

    result = ResponseGenerationAgent().draft(
        ResponseDraftRequest(lead=minimal_lead, qualification=None, research=None)
    )

    assert result.requires_human_review is True
    assert "Northstar Logistics" in result.email_subject
    assert "Perimeter security monitoring" in result.email_body
    assert result.email_body.startswith("Hello,")
    assert len(result.discovery_questions) == 2
    assert any("Stage 1 qualification output was not provided" in w for w in result.warnings)
    assert any("Stage 2 account research was not provided" in w for w in result.warnings)
    assert any("Lead name was not provided" in w for w in result.warnings)

    # Also handle failed / empty Stage 2 research gracefully without inventing context.
    failed_research = _sample_research(
        [],
        company_name="Northstar Logistics",
        research_status="failed",
        errors=["Search provider timed out."],
    )
    failed_result = draft_response(
        ResponseDraftRequest(lead=minimal_lead, qualification=None, research=failed_research)
    )
    assert failed_result.requires_human_review is True
    assert any("failed" in w.lower() for w in failed_result.warnings)
    assert any("timed out" in w.lower() for w in failed_result.warnings)


def test_tone_selection_and_discovery_question_limits() -> None:
    """Supports professional, warm, and concise tones and caps discovery questions at two."""
    lead = LeadQualificationRequest(
        lead_name="Elena Rostova",
        company_name="Apex Mining",
        message="Interested in exploring autonomous drone workflows.",
    )
    qualification = qualify_lead(lead)
    # Stage 1 generates >2 follow-up questions for a sparse lead.
    assert len(qualification.recommended_follow_up_questions) > 2

    prof = draft_response(
        ResponseDraftRequest(lead=lead, qualification=qualification, tone="professional")
    )
    warm = draft_response(
        ResponseDraftRequest(lead=lead, qualification=qualification, tone="warm")
    )
    concise = draft_response(
        ResponseDraftRequest(lead=lead, qualification=qualification, tone="concise")
    )

    for res in (prof, warm, concise):
        assert len(res.discovery_questions) <= 2
        assert len(res.discovery_questions) == 2
        # Operational discovery questions are prioritized ahead of budget/sign-off interrogation.
        assert all("who owns the budget" not in q.lower() for q in res.discovery_questions)

    assert prof.email_body.startswith("Hello Elena,")
    assert "Best regards," in prof.email_body

    assert warm.email_body.startswith("Hi Elena,")
    assert "Warm regards," in warm.email_body

    assert concise.email_body.startswith("Hi Elena,")
    assert "Regards," in concise.email_body
    assert len(concise.email_body) < len(warm.email_body)


def test_post_draft_response_endpoint_and_validation() -> None:
    """`POST /draft-response` returns structured output and validates invalid inputs."""
    lead = _sample_enterprise_lead()
    qualification = qualify_lead(lead)
    research = _sample_research(
        [
            ResearchFinding(
                category="recent_developments",
                finding="SQM Atacama Project Update: SQM announced operational efficiency initiatives.",
                evidence_snippet="SQM announced operational efficiency initiatives at Salar de Atacama.",
                source_title="SQM Atacama Project Update",
                source_url="https://news.example.com/sqm-atacama-update",
                published_date="2026-01-15",
                date_status="dated",
                source_credibility="credible_media_or_tech",
                evidence_classification="general_context",
            )
        ]
    )

    response = client.post(
        "/draft-response",
        json={
            "lead": lead.model_dump(),
            "qualification": qualification.model_dump(),
            "research": research.model_dump(),
            "tone": "warm",
        },
    )

    assert response.status_code == 200
    body = response.json()
    expected_keys = {
        "email_subject",
        "email_body",
        "personalization_points",
        "discovery_questions",
        "evidence_used",
        "warnings",
        "requires_human_review",
    }
    assert set(body.keys()) == expected_keys
    assert body["requires_human_review"] is True
    assert len(body["discovery_questions"]) <= 2
    assert "Rodrigo" in body["email_body"]
    assert "SQM Atacama Project Update" in body["email_body"]

    # Invalid tone must return 422.
    invalid_tone_resp = client.post(
        "/draft-response",
        json={"lead": lead.model_dump(), "tone": "casual"},
    )
    assert invalid_tone_resp.status_code == 422

    # Missing required lead field must return 422.
    missing_lead_resp = client.post("/draft-response", json={"tone": "professional"})
    assert missing_lead_resp.status_code == 422

    # Schema enforces requires_human_review=True.
    with pytest.raises(ValidationError):
        ResponseDraftResponse(
            email_subject="Subject",
            email_body="Body",
            requires_human_review=False,  # type: ignore[arg-type]
        )
