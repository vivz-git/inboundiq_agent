"""Pytest suite for Stage 4: Case-Study Matching and `POST /match-case-studies`."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.agents.case_study_matching import (
    CaseStudyMatchingAgent,
    load_case_studies,
    match_case_studies,
)
from app.main import app
from app.models.schemas import CaseStudyMatchRequest, LeadQualificationRequest

client = TestClient(app)


def _sqm_mining_lead() -> LeadQualificationRequest:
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
            "expensive and expose personnel to hazardous conditions."
        ),
    )


def test_case_study_catalogue_contains_four_vendor_reported_stories() -> None:
    """`data/case_studies.json` validates cleanly with all four vendor-reported stories."""
    records = load_case_studies()
    assert len(records) == 4
    by_id = {record.id: record for record in records}
    assert set(by_id.keys()) == {
        "sqm-mining",
        "anglo-american-mining",
        "enbw-solar",
        "csx-rail",
    }
    assert all(record.evidence_type == "vendor-reported" for record in records)
    assert by_id["sqm-mining"].implementation_partner == "Adentu"
    assert by_id["sqm-mining"].publication_date == "2025-11"
    assert by_id["anglo-american-mining"].country == "Peru"
    assert by_id["anglo-american-mining"].implementation_partner == "UAV LATAM"
    assert by_id["enbw-solar"].reported_outcomes
    assert by_id["csx-rail"].implementation_partner is None


def test_sqm_mining_lead_marks_sqm_same_account_and_anglo_american_peer_reference() -> None:
    """SQM lead marks SQM as same_account_context and ranks Anglo American separately as peer_reference."""
    result = match_case_studies(CaseStudyMatchRequest(lead=_sqm_mining_lead(), top_k=3))

    assert result.no_match_reason is None
    assert "not represent a probability" in result.scoring_note.lower()

    by_id = {item.case_study_id: item for item in result.matched_case_studies}
    assert "sqm-mining" in by_id
    assert "anglo-american-mining" in by_id
    # Unrelated solar and rail stories must not be padded into top_k=3.
    assert "enbw-solar" not in by_id
    assert "csx-rail" not in by_id

    sqm_match = by_id["sqm-mining"]
    assert sqm_match.match_type == "same_account_context"
    assert sqm_match.evidence_type == "vendor-reported"
    assert "do not present as an independent peer customer reference" in sqm_match.evidence_disclaimer.lower()
    assert any(
        "existing deployment or expansion opportunity" in reason.lower()
        for reason in sqm_match.match_reasons
    )

    anglo_match = by_id["anglo-american-mining"]
    assert anglo_match.match_type == "peer_reference"
    assert anglo_match.evidence_type == "vendor-reported"
    assert 25 <= anglo_match.relevance_score <= 100


def test_anglo_american_appears_as_peer_reference_for_different_mining_company() -> None:
    """A different mining company receives Anglo American (and SQM) as peer_reference matches."""
    lead = LeadQualificationRequest(
        company_name="Atacama Copper Corp",
        industry="Mining",
        use_case="Autonomous mine surveying and topographical mapping",
        message="We need remote monitoring and better worker safety at open-pit copper mines.",
    )

    result = CaseStudyMatchingAgent().match(CaseStudyMatchRequest(lead=lead, top_k=3))

    assert len(result.matched_case_studies) == 2
    assert all(item.match_type == "peer_reference" for item in result.matched_case_studies)
    # Anglo American has stronger use-case + challenge overlap here so it ranks first.
    assert result.matched_case_studies[0].case_study_id == "anglo-american-mining"
    assert result.matched_case_studies[1].case_study_id == "sqm-mining"
    assert (
        result.matched_case_studies[0].relevance_score
        >= result.matched_case_studies[1].relevance_score
    )
    assert result.matched_case_studies[0].match_reasons


def test_solar_and_rail_leads_match_domain_stories_accurately() -> None:
    """Solar and rail leads match EnBW and CSX respectively without irrelevant padding."""
    solar_lead = LeadQualificationRequest(
        company_name="Helios Solar Partners",
        industry="Solar energy",
        use_case="Solar-panel inspection and aerial thermography",
        hardware_platform="Autonomous drone docks",
        message="Looking to scale anomaly detection across utility-scale solar plants.",
    )
    solar_res = match_case_studies(CaseStudyMatchRequest(lead=solar_lead, top_k=3))
    assert [m.case_study_id for m in solar_res.matched_case_studies] == ["enbw-solar"]
    assert solar_res.matched_case_studies[0].match_type == "peer_reference"
    assert solar_res.matched_case_studies[0].reported_outcomes

    rail_lead = LeadQualificationRequest(
        company_name="Midwest Freight Rail",
        industry="Rail transportation",
        use_case="Railway infrastructure inspection and defect detection",
        message="Improving worker safety during rail-yard surveying with machine learning.",
    )
    rail_res = match_case_studies(CaseStudyMatchRequest(lead=rail_lead, top_k=3))
    assert [m.case_study_id for m in rail_res.matched_case_studies] == ["csx-rail"]
    assert rail_res.matched_case_studies[0].match_type == "peer_reference"


def test_no_match_on_generic_words_or_unrelated_industry_and_missing_fields() -> None:
    """Generic words or unrelated industries do not match merely to fill top_k."""
    generic_lead = LeadQualificationRequest(
        company_name="Global Retail Co",
        industry="Retail",
        use_case="Company operations monitoring",
        message="Our company operations team is interested in learning more.",
    )
    generic_res = match_case_studies(CaseStudyMatchRequest(lead=generic_lead, top_k=5))
    assert generic_res.matched_case_studies == []
    assert generic_res.no_match_reason is not None
    assert "not represent" in generic_res.scoring_note.lower()

    # Cross-industry generic safety phrase must not recommend Mining/Rail to a Maritime Port lead.
    port_lead = LeadQualificationRequest(
        company_name="Pacific Coast Ports",
        industry="Maritime & Ports",
        use_case="Perimeter security patrol",
        message="Manual patrols expose personnel to hazardous conditions.",
    )
    port_res = match_case_studies(CaseStudyMatchRequest(lead=port_lead, top_k=3))
    assert port_res.matched_case_studies == []
    assert port_res.no_match_reason is not None

    # Minimal empty lead handled gracefully.
    minimal_res = match_case_studies(
        CaseStudyMatchRequest(lead=LeadQualificationRequest(), top_k=3)
    )
    assert minimal_res.matched_case_studies == []
    assert minimal_res.no_match_reason is not None


def test_post_match_case_studies_endpoint_and_validation() -> None:
    """`POST /match-case-studies` returns structured matches and validates `top_k` bounds."""
    lead = _sqm_mining_lead()
    response = client.post(
        "/match-case-studies",
        json={"lead": lead.model_dump(), "top_k": 3},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {
        "matched_case_studies",
        "no_match_reason",
        "scoring_note",
    }
    assert len(body["matched_case_studies"]) == 2
    first = body["matched_case_studies"][0]
    assert set(first.keys()) == {
        "case_study_id",
        "customer_name",
        "industry",
        "relevance_score",
        "match_type",
        "match_reasons",
        "deployment_summary",
        "reported_outcomes",
        "source_title",
        "source_url",
        "evidence_type",
        "evidence_disclaimer",
    }
    assert first["evidence_type"] == "vendor-reported"

    # top_k out of bounds (0 or 6) must return 422.
    assert (
        client.post(
            "/match-case-studies",
            json={"lead": lead.model_dump(), "top_k": 0},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/match-case-studies",
            json={"lead": lead.model_dump(), "top_k": 6},
        ).status_code
        == 422
    )
    # Missing required lead must return 422.
    assert client.post("/match-case-studies", json={"top_k": 3}).status_code == 422
