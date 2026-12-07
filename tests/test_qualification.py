"""Pytest suite for Stage 1: Lead Qualification agent, config, and `/qualify` endpoint."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.agents.qualification import QualificationAgent, qualify_lead
from app.config import Settings
from app.main import app
from app.models.schemas import LeadQualificationRequest

client = TestClient(app)


def test_strong_enterprise_lead_high_score_and_meddic_evidence() -> None:
    """A detailed enterprise lead with pain, fit, scale, and readiness scores High."""
    lead = LeadQualificationRequest(
        lead_name="Priya Nair",
        email="priya.nair@heliosgrid.com",
        company_name="Helios Grid Energy",
        job_title="VP of Grid Operations",
        industry="Energy & Utilities",
        country="United States",
        company_size="1000+ employees",
        fleet_size=12,
        site_count=8,
        use_case="Autonomous substation inspection and perimeter security patrol",
        hardware_platform="DJI Dock 2",
        current_solution="Manual guard patrols and periodic helicopter checks",
        timeline="Q3 pilot within 60 days",
        budget_info="Approved budget allocated for pilot deployment",
        source="demo_request",
        message=(
            "We face high labor cost and delayed response time across 8 substations, "
            "spending 120 hours per month on manual inspections. We want to schedule a demo "
            "and POC for BVLOS remote operations with SOC 2 compliance and API integration "
            "to reduce inspection time by 50%."
        ),
    )

    result = qualify_lead(lead)

    assert result.overall_score == sum(d.points_awarded for d in result.dimension_scores)
    assert result.overall_score >= 70
    assert result.qualification_category == "High"

    scores_by_dim = {d.dimension: d for d in result.dimension_scores}
    assert scores_by_dim["Business pain"].points_awarded == 16
    assert scores_by_dim["Use-case fit"].points_awarded == 20
    assert scores_by_dim["Opportunity scale"].points_awarded == 20
    assert scores_by_dim["Buying readiness"].points_awarded == 20
    assert scores_by_dim["Engagement signals"].points_awarded == 20
    assert result.overall_score == 96

    assert result.meddic.identify_pain.status == "confirmed"
    assert result.meddic.metrics.status == "confirmed"
    # Budget allocation is stated, but Economic Buyer sign-off identity is not confirmed.
    assert result.meddic.economic_buyer.status == "partial"
    assert result.meddic.decision_criteria.status == "confirmed"
    assert result.meddic.decision_process.status == "partial"
    # Contact details alone do not make an inbound lead a confirmed/partial Champion.
    assert result.meddic.champion.status == "unknown"

    assert any("Priya Nair" in fact for fact in result.confirmed_facts)
    assert any("heliosgrid.com" in fact for fact in result.confirmed_facts)
    assert result.recommended_follow_up_questions


def test_very_limited_information_lead_scores_low_and_stays_unconfirmed() -> None:
    """A minimal lead scores Low and marks missing MEDDIC elements as unknown."""
    lead = LeadQualificationRequest(
        lead_name="Alex",
        company_name="Northstar Co",
        message="Interested in learning more.",
    )

    result = qualify_lead(lead)

    assert result.overall_score == sum(d.points_awarded for d in result.dimension_scores)
    assert result.qualification_category == "Low"

    scores_by_dim = {d.dimension: d for d in result.dimension_scores}
    assert scores_by_dim["Business pain"].points_awarded == 0
    assert scores_by_dim["Use-case fit"].points_awarded == 0
    assert scores_by_dim["Opportunity scale"].points_awarded == 0
    assert scores_by_dim["Buying readiness"].points_awarded == 0
    assert scores_by_dim["Engagement signals"].points_awarded == 2
    assert result.overall_score == 2

    for element in (
        result.meddic.metrics,
        result.meddic.economic_buyer,
        result.meddic.decision_criteria,
        result.meddic.decision_process,
        result.meddic.identify_pain,
        result.meddic.champion,
    ):
        assert element.status == "unknown"
        assert element.unknown


def test_missing_optional_and_blank_fields_handled_safely() -> None:
    """Empty payloads and whitespace-only fields normalize to None and score 0."""
    blank_lead = LeadQualificationRequest(
        lead_name="   ",
        email="",
        company_name=" ",
        message="   ",
        fleet_size=0,
    )

    assert blank_lead.lead_name is None
    assert blank_lead.email is None
    assert blank_lead.company_name is None
    assert blank_lead.message is None
    assert blank_lead.fleet_size == 0

    result = qualify_lead(blank_lead)
    assert result.overall_score == 0
    assert result.qualification_category == "Low"
    assert all(d.points_awarded == 0 for d in result.dimension_scores)
    assert "Fleet size: 0" in result.confirmed_facts


def test_deterministic_scoring_and_configurable_thresholds() -> None:
    """Identical input produces identical scores and respects custom category thresholds."""
    medium_lead = LeadQualificationRequest(
        lead_name="Jordan Lee",
        email="jordan@portlogistics.io",
        company_name="Port Logistics Group",
        job_title="Director of Security",
        industry="Logistics & Ports",
        use_case="Autonomous perimeter security patrol",
        site_count=3,
        source="contact_form",
        message=(
            "Our current manual security patrol leaves blind spots across our terminal "
            "and we would like to discuss autonomous drone operations."
        ),
    )

    first = qualify_lead(medium_lead)
    second = qualify_lead(medium_lead)
    assert first == second
    assert first.overall_score == sum(d.points_awarded for d in first.dimension_scores)
    # 10 (pain) + 15 (use-case + industry) + 8 (3 sites) + 0 (title alone) + 17 (engagement) = 50
    assert first.overall_score == 50
    assert first.qualification_category == "Medium"

    strict_settings = Settings(
        qualification_high_threshold=85,
        qualification_medium_threshold=60,
    )
    strict_result = QualificationAgent(settings=strict_settings).qualify(medium_lead)
    assert strict_result.overall_score == 50
    assert strict_result.qualification_category == "Low"


def test_no_unsupported_facts_fabricated_when_details_absent() -> None:
    """Unprovided budget, timeline, metrics, or decision-maker authority are never assumed."""
    lead = LeadQualificationRequest(
        lead_name="Samira Khan",
        email="samira@desertsolar.com",
        company_name="Desert Solar LLC",
        job_title="Operations Manager",
        industry="Solar Energy",
        use_case="Solar panel thermal inspection",
        source="webinar",
        message="Looking at drone software options for thermal inspection.",
    )

    result = qualify_lead(lead)

    assert result.meddic.metrics.status == "unknown"
    assert result.meddic.metrics.known == []
    assert result.meddic.decision_process.status == "unknown"
    assert result.meddic.decision_process.known == []
    assert result.meddic.identify_pain.status == "unknown"
    assert result.meddic.identify_pain.known == []

    # Job title alone must not establish Economic Buyer authority or partial status.
    assert result.meddic.economic_buyer.status == "unknown"
    assert result.meddic.economic_buyer.known == []

    joined_confirmed = " ".join(result.confirmed_facts).lower()
    assert "budget" not in joined_confirmed
    assert "timeline" not in joined_confirmed
    assert "savings" not in joined_confirmed

    joined_unknowns = " ".join(result.unknown_information).lower()
    assert "timeline" in joined_unknowns
    assert "budget" in joined_unknowns


def test_post_qualify_and_health_endpoints() -> None:
    """FastAPI `/qualify` and `/health` endpoints return valid structured JSON."""
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    payload = {
        "lead_name": "Carlos Mendez",
        "email": "cmendez@andessolar.com",
        "company_name": "Andes Solar",
        "job_title": "Head of Asset Management",
        "industry": "Solar",
        "site_count": 6,
        "use_case": "Automated solar farm inspection",
        "hardware_platform": "DJI Dock",
        "timeline": "Next quarter",
        "source": "demo_request",
        "message": (
            "Manual inspections are too slow and expensive across our 6 plants. "
            "Can we schedule a demo to evaluate automated scheduling?"
        ),
    }
    response = client.post("/qualify", json=payload)
    assert response.status_code == 200
    body = response.json()

    assert body["lead_identification"]["company_name"] == "Andes Solar"
    assert body["overall_score"] == sum(
        item["points_awarded"] for item in body["dimension_scores"]
    )
    assert body["qualification_category"] in {"High", "Medium", "Low"}
    assert len(body["dimension_scores"]) == 5
    assert set(body["meddic"].keys()) == {
        "metrics",
        "economic_buyer",
        "decision_criteria",
        "decision_process",
        "identify_pain",
        "champion",
    }


def test_post_qualify_rejects_negative_counts() -> None:
    """Negative fleet_size or site_count fails Pydantic validation with 422."""
    response = client.post("/qualify", json={"fleet_size": -1})
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Targeted MEDDIC, negation, evidence, and threshold-validation tests
# ---------------------------------------------------------------------------


def test_job_title_alone_does_not_establish_economic_buyer() -> None:
    """Even an executive title without budget authority leaves Economic Buyer unknown."""
    lead = LeadQualificationRequest(
        lead_name="Elena Rostova",
        email="elena@apexmining.com",
        company_name="Apex Mining",
        job_title="Chief Operating Officer",
        message="Interested in learning about your software capabilities.",
    )

    result = qualify_lead(lead)
    scores_by_dim = {d.dimension: d for d in result.dimension_scores}

    assert result.meddic.economic_buyer.status == "unknown"
    assert result.meddic.economic_buyer.known == []
    assert scores_by_dim["Buying readiness"].points_awarded == 0


def test_identified_contact_not_automatically_labelled_champion() -> None:
    """An identified contact requires explicit internal advocacy signals to count as partial Champion."""
    plain_contact = LeadQualificationRequest(
        lead_name="Marcus Vance",
        email="marcus@gridops.com",
        job_title="Operations Director",
        message="Please send product information.",
    )
    advocate_contact = LeadQualificationRequest(
        lead_name="Marcus Vance",
        email="marcus@gridops.com",
        job_title="Operations Director",
        message=(
            "I am leading the evaluation and building the internal business case "
            "before presenting to leadership."
        ),
    )

    assert qualify_lead(plain_contact).meddic.champion.status == "unknown"
    assert qualify_lead(advocate_contact).meddic.champion.status == "partial"


def test_use_case_alone_does_not_count_as_decision_criteria() -> None:
    """Stating a use case without evaluation requirements leaves Decision Criteria unknown."""
    lead = LeadQualificationRequest(
        lead_name="Nadia Patel",
        email="nadia@coastalports.com",
        use_case="Autonomous perimeter security patrol",
        message="Exploring options for our port terminals.",
    )

    result = qualify_lead(lead)
    assert result.meddic.decision_criteria.status == "unknown"
    assert result.meddic.decision_criteria.known == []


def test_negated_statements_do_not_trigger_positive_scoring() -> None:
    """Negated pain, automation, budget, or CTA statements must not earn false-positive points."""
    lead = LeadQualificationRequest(
        lead_name="Taylor Brooks",
        email="taylor@examplecorp.com",
        message=(
            "Our current process is not expensive and not manual, and we do not need "
            "automation or autonomous drones. We have no approved budget, no pilot planned, "
            "and do not want a demo."
        ),
    )

    result = qualify_lead(lead)
    scores_by_dim = {d.dimension: d for d in result.dimension_scores}

    assert scores_by_dim["Business pain"].points_awarded == 0
    assert scores_by_dim["Use-case fit"].points_awarded == 0
    assert scores_by_dim["Buying readiness"].points_awarded == 0
    # Only corporate email (4) + detailed message (4); negated "demo" earns 0 CTA pts.
    assert scores_by_dim["Engagement signals"].points_awarded == 8
    assert result.meddic.identify_pain.status == "unknown"
    assert result.meddic.economic_buyer.status == "unknown"
    assert result.meddic.decision_process.status == "unknown"


def test_not_only_affirmative_pain_still_counts() -> None:
    """Phrases like 'not only slow, but expensive' remain affirmative pain evidence."""
    lead = LeadQualificationRequest(
        message="Our manual inspections are not only slow, but expensive."
    )

    result = qualify_lead(lead)
    scores_by_dim = {d.dimension: d for d in result.dimension_scores}

    assert scores_by_dim["Business pain"].points_awarded == 10
    assert result.meddic.identify_pain.status == "confirmed"


def test_every_awarded_dimension_includes_supporting_evidence() -> None:
    """Weak multi-site phrasing scores lower than numeric counts and still includes evidence."""
    lead = LeadQualificationRequest(
        message="We operate across multiple sites and want remote drone inspections."
    )

    result = qualify_lead(lead)
    scores_by_dim = {d.dimension: d for d in result.dimension_scores}

    assert scores_by_dim["Opportunity scale"].points_awarded == 6
    for dim in result.dimension_scores:
        if dim.points_awarded > 0:
            assert dim.evidence


def test_settings_threshold_validation() -> None:
    """Invalid qualification thresholds fail Settings validation."""
    with pytest.raises(ValidationError):
        Settings(qualification_high_threshold=101)

    with pytest.raises(ValidationError):
        Settings(qualification_medium_threshold=-1)

    with pytest.raises(ValidationError):
        Settings(qualification_high_threshold=40, qualification_medium_threshold=60)


def test_sqm_lead_regression_timeline_buyer_process_and_safety_evidence() -> None:
    """Regression test using the exact SQM inbound lead payload."""
    sqm_payload = {
        "lead_name": "Rodrigo Castillo",
        "email": "r.castillo@sqm.cl",
        "company_name": "Sociedad Quimica y Minera de Chile (SQM)",
        "job_title": "Head of Operations, Northern Operations Division",
        "industry": "Mining and lithium extraction",
        "country": "Chile",
        "site_count": 3,
        "use_case": "Autonomous inspection for Atacama lithium extraction sites",
        "source": "referral",
        "message": (
            "We operate three large-scale, 24/7 lithium extraction sites in the Atacama. "
            "We are interested in autonomous inspection for these sites. Our operations "
            "involve drone-based inspections and contracted inspection crews, which are "
            "expensive and expose personnel to hazardous conditions. Anglo American "
            "referred us. An internal budget conversation is scheduled for Q3."
        ),
    }

    response = client.post("/qualify", json=sqm_payload)
    assert response.status_code == 200
    body = response.json()

    scores_by_dim = {d["dimension"]: d for d in body["dimension_scores"]}

    # 1. Q3 budget conversation must NOT earn near-term deployment timeline points (8 pts).
    buying = scores_by_dim["Buying readiness"]
    assert buying["points_awarded"] == 3
    assert "without confirmed budget approval or deployment timeline" in buying["reason"]
    assert buying["evidence"] == [
        'message: "An internal budget conversation is scheduled for Q3."'
    ]

    # 2. Economic Buyer must remain unknown (title + budget discussion != buyer authority).
    eb = body["meddic"]["economic_buyer"]
    assert eb["status"] == "unknown"
    assert eb["known"] == []

    # 3. Budget discussion is captured as a Decision Process milestone (partial),
    # while remaining approval, evaluation, and procurement steps stay unknown.
    dp = body["meddic"]["decision_process"]
    assert dp["status"] == "partial"
    assert any("budget conversation is scheduled for Q3" in item for item in dp["known"])
    assert dp["supporting_evidence"] == [
        'message: "An internal budget conversation is scheduled for Q3."'
    ]
    dp_unknown_joined = " ".join(dp["unknown"]).lower()
    assert "approval" in dp_unknown_joined
    assert "procurement" in dp_unknown_joined
    assert "evaluation" in dp_unknown_joined
    assert any(
        "Known buying signal (not buyer authority or deployment timeline)" in fact
        and "Q3" in fact
        for fact in body["confirmed_facts"]
    )

    # 4. Safety-related pain (hazardous conditions) is recognised with concise snippets.
    pain_dim = scores_by_dim["Business pain"]
    assert pain_dim["points_awarded"] == 14
    assert "hazardous" in pain_dim["reason"].lower()
    assert not any("Anglo American" in ev for ev in pain_dim["evidence"])
    assert not any("budget conversation" in ev for ev in pain_dim["evidence"])

    identify_pain = body["meddic"]["identify_pain"]
    assert identify_pain["status"] == "confirmed"
    assert any(
        "hazardous working conditions" in item.lower() for item in identify_pain["known"]
    )
    assert identify_pain["supporting_evidence"] == [
        'message: "Our operations involve drone-based inspections and contracted inspection crews, which are expensive and expose personnel to hazardous conditions."'
    ]

    # 5. Output must not invent a deployment timeline year or budget approval.
    assert "Timeline was not provided." in body["unknown_information"]
    assert "Budget availability or approval status was not provided." in body["unknown_information"]
    serialized_lower = str(body).lower()
    assert "2025" not in serialized_lower
    assert "2026" not in serialized_lower
    assert "budget approved" not in serialized_lower
    assert "budget is allocated" not in serialized_lower
    assert body["overall_score"] == sum(
        d["points_awarded"] for d in body["dimension_scores"]
    )
    assert body["overall_score"] == 53
    assert body["qualification_category"] == "Medium"

