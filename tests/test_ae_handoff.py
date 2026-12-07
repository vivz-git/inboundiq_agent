"""Pytest suite for Stage 6: Account Executive (AE) Handoff and `POST /ae-handoff`."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.agents.ae_handoff import AEHandoffAgent, build_ae_handoff
from app.agents.case_study_matching import match_case_studies
from app.agents.qualification import qualify_lead
from app.agents.response_generation import draft_response
from app.main import app
from app.models.schemas import (
    AEHandoffRequest,
    CaseStudyMatchRequest,
    LeadQualificationRequest,
    PartnerCandidate,
    PartnerIdentificationResponse,
    PartnerSearchExecutionSummary,
    PartnerSourceRecord,
    ResearchFinding,
    ResearchResponse,
    ResponseDraftRequest,
    SearchExecutionSummary,
    SourceRecord,
)

client = TestClient(app)


def _sqm_lead() -> LeadQualificationRequest:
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
            "Our operations involve drone-based inspections and contracted inspection crews, "
            "which are expensive and expose personnel to hazardous conditions. An internal "
            "budget conversation is scheduled for Q3."
        ),
    )


def _mock_research_with_shared_url() -> ResearchResponse:
    # Includes an official company source, an unverified source, and the SQM FlytBase webinar URL
    # (with tracking params) to test cross-stage URL deduplication and evidence warnings.
    findings = [
        ResearchFinding(
            category="company_profile",
            finding="SQM operates lithium facilities in northern Chile.",
            evidence_snippet="SQM operates lithium and specialty plant nutrition facilities in northern Chile.",
            source_title="SQM Operations Overview",
            source_url="https://www.sqm.com/en/about-sqm/",
            published_date="2025-11-10",
            date_status="dated",
            source_credibility="company_or_ir",
            evidence_classification="general_context",
        ),
        ResearchFinding(
            category="use_case_initiatives",
            finding="FlytBase Webinar: Thermal Inspections at SQM.",
            evidence_snippet="FlytBase's November 2025 webinar describes an SQM deployment with Adentu.",
            source_title="Thermal Inspections at SQM: Detecting Leaching Inefficiencies",
            source_url="https://flytbase.com/webinars/thermal-inspections-sqm-detecting-leaching-inefficiencies?utm_source=tavily",
            published_date="2025-11-20",
            date_status="dated",
            source_credibility="vendor_case_study",
            evidence_classification="vendor_reported_deployment",
        ),
        ResearchFinding(
            category="use_case_initiatives",
            finding="Unverified forum post mentions drone expansion.",
            evidence_snippet="Forum rumor suggests expanding drone fleet next year.",
            source_title="Mining Rumors Forum",
            source_url="https://rumors.example.net/sqm",
            published_date=None,
            date_status="unknown",
            source_credibility="unverified_web",
            evidence_classification="unverified_possibility",
        ),
    ]
    return ResearchResponse(
        company_name="SQM",
        domain="sqm.com",
        industry="Mining",
        country="Chile",
        use_case="Autonomous inspection",
        research_status="completed",
        search_executions=[
            SearchExecutionSummary(
                category="company_profile",
                query="SQM profile",
                status="success",
                result_count=1,
            )
        ],
        sourced_findings=findings,
        sources=[
            SourceRecord(
                source_id=f"S{idx}",
                category=f.category,
                query="q",
                title=f.source_title,
                url=f.source_url,
                snippet=f.evidence_snippet,
                published_date=f.published_date,
                date_status=f.date_status,
                source_credibility=f.source_credibility,
            )
            for idx, f in enumerate(findings, start=1)
        ],
        possible_sales_implications=[],
        unknown_information=["Deployment timeline and approved budget are not publicly disclosed."],
        errors=[],
        research_summary="3 findings retrieved.",
    )


def _mock_partner_identification() -> PartnerIdentificationResponse:
    webinar_source = PartnerSourceRecord(
        source_id="P1",
        category="regional_integrators",
        query="Chile drone integrator",
        title="Thermal Inspections at SQM: Detecting Leaching Inefficiencies",
        url="https://www.flytbase.com/webinars/thermal-inspections-sqm-detecting-leaching-inefficiencies/",
        snippet="FlytBase deployment with Adentu using DJI Dock 2 and Azure Data Lake.",
        published_date="2025-11-20",
        date_status="dated",
    )
    potential_source = PartnerSourceRecord(
        source_id="P2",
        category="industry_service_providers",
        query="Mining Chile drone service provider",
        title="AndesAero Mining Inspection Services",
        url="https://andesaero.cl/mining",
        snippet="AndesAero provides thermal drone inspections for mining sites in Chile.",
        published_date=None,
        date_status="unknown",
    )
    return PartnerIdentificationResponse(
        search_executions=[
            PartnerSearchExecutionSummary(
                category="regional_integrators",
                query="Chile drone integrator",
                status="success",
                result_count=1,
            ),
            PartnerSearchExecutionSummary(
                category="industry_service_providers",
                query="Mining Chile drone service provider",
                status="success",
                result_count=1,
            ),
            PartnerSearchExecutionSummary(
                category="technology_partners",
                query="DJI Dock 2 mining integration",
                status="empty",
                result_count=0,
            ),
        ],
        partner_candidates=[
            PartnerCandidate(
                partner_name="Adentu",
                website=None,
                domain=None,
                location="Chile",
                relevant_capabilities=["DJI Dock 2 deployment", "Thermal imaging / thermography"],
                industry_experience=["Mining"],
                source_title=webinar_source.title,
                source_url=webinar_source.url,
                snippet=webinar_source.snippet,
                published_date=webinar_source.published_date,
                date_status="dated",
                supporting_sources=[webinar_source],
                match_reasons=["Existing partnership documented in FlytBase webinar."],
                relevance_score=85,
                evidence_classification="existing_documented_partner",
                unknown_information=["Commercial capacity not verified."],
            ),
            PartnerCandidate(
                partner_name="AndesAero",
                website="https://andesaero.cl",
                domain="andesaero.cl",
                location="Chile",
                relevant_capabilities=["Aerial inspection & monitoring"],
                industry_experience=["Mining"],
                source_title=potential_source.title,
                source_url=potential_source.url,
                snippet=potential_source.snippet,
                published_date=None,
                date_status="unknown",
                supporting_sources=[potential_source],
                match_reasons=["Regional mining inspection experience in Chile."],
                relevance_score=65,
                evidence_classification="potential_partner",
                unknown_information=["Existing FlytBase partnership status is unverified."],
            ),
        ],
        supporting_sources=[webinar_source, potential_source],
        unknown_information=["Formal partner certifications are not verified."],
        warnings=[],
        errors=[],
        no_match_reason=None,
        scoring_note="Deterministic relevance score.",
    )


def test_complete_handoff_consolidates_all_five_stages() -> None:
    """Full pipeline handoff consolidates Stages 1-5 with provenance and safeguards intact."""
    lead = _sqm_lead()
    qual = qualify_lead(lead)
    research = _mock_research_with_shared_url()
    draft = draft_response(ResponseDraftRequest(lead=lead, qualification=qual, research=research))
    case_studies = match_case_studies(CaseStudyMatchRequest(lead=lead, top_k=3))
    partners = _mock_partner_identification()

    handoff = build_ae_handoff(
        AEHandoffRequest(
            lead=lead,
            qualification=qual,
            research=research,
            response_draft=draft,
            case_study_matches=case_studies,
            partner_identification=partners,
        )
    )

    # Lead snapshot
    assert handoff.lead_snapshot.lead_name == "Rodrigo Castillo"
    assert handoff.lead_snapshot.company_name == "Sociedad Quimica y Minera de Chile (SQM)"
    assert handoff.lead_snapshot.site_count == 3

    # Qualification summary (never presented as win probability)
    assert handoff.qualification_summary is not None
    assert handoff.qualification_summary.overall_score == qual.overall_score
    assert "not a win probability" in handoff.qualification_summary.scoring_note.lower()
    assert handoff.qualification_summary.meddic_gaps

    # Stage 2 insights retain source credibility and classification
    assert len(handoff.account_insights) == 3
    assert any(ins.source_credibility == "unverified_web" for ins in handoff.account_insights)
    assert any("unverified_web" in w for w in handoff.warnings)

    # Stage 3 draft flagged as unsent and requiring human review
    assert handoff.response_draft is not None
    assert handoff.response_draft.requires_human_review is True
    assert "not been sent" in handoff.response_draft.status_note.lower()
    assert any("requires human review" in w.lower() for w in handoff.warnings)

    # Stage 4 case studies preserve same_account_context vs peer_reference & disclaimers
    by_cs_id = {c.case_study_id: c for c in handoff.case_study_recommendations}
    assert by_cs_id["sqm-mining"].match_type == "same_account_context"
    assert by_cs_id["anglo-american-mining"].match_type == "peer_reference"
    assert all(c.evidence_type == "vendor-reported" for c in handoff.case_study_recommendations)
    assert all(c.evidence_disclaimer for c in handoff.case_study_recommendations)
    assert any("same_account_context" in w for w in handoff.warnings)

    # Stage 5 partners preserve documented vs potential distinction
    by_partner = {p.partner_name: p for p in handoff.partner_recommendations}
    assert by_partner["Adentu"].evidence_classification == "existing_documented_partner"
    assert "documented flytbase partnership" in by_partner["Adentu"].relationship_note.lower()
    assert by_partner["AndesAero"].evidence_classification == "potential_partner"
    assert "no existing flytbase partnership" in by_partner["AndesAero"].relationship_note.lower()

    # Known facts preserve origin and exclude unverified rumor
    assert any(fact.startswith("[Lead]") for fact in handoff.known_facts)
    assert any(fact.startswith("[Stage 2: Account Research") for fact in handoff.known_facts)
    assert not any("forum rumor" in fact.lower() for fact in handoff.known_facts)

    assert handoff.open_questions
    assert handoff.recommended_next_steps


def test_source_deduplication_across_stages_preserves_urls_and_dates() -> None:
    """Identical URLs differing only by www/trailing-slash/tracking params collapse into one source."""
    lead = _sqm_lead()
    handoff = build_ae_handoff(
        AEHandoffRequest(
            lead=lead,
            research=_mock_research_with_shared_url(),
            case_study_matches=match_case_studies(CaseStudyMatchRequest(lead=lead, top_k=3)),
            partner_identification=_mock_partner_identification(),
        )
    )

    webinar_sources = [
        s for s in handoff.sources if "thermal-inspections-sqm-detecting-leaching-inefficiencies" in s.url
    ]
    assert len(webinar_sources) == 1
    merged = webinar_sources[0]
    assert "Stage 2: Account Research" in merged.evidence_context
    assert "Stage 4: Case-Study Match" in merged.evidence_context
    assert "Stage 5: Partner Identification" in merged.evidence_context
    assert merged.date_status == "dated"
    assert merged.published_date == "2025-11-20"


def test_partial_lead_only_handoff_and_no_fabrication() -> None:
    """Partial handoff with only a sparse lead adds stage warnings and never fabricates gaps."""
    sparse_lead = LeadQualificationRequest(
        lead_name="Alex Morgan",
        company_name="Northstar Co",
        message="Exploring drone options for our facilities.",
    )

    handoff = AEHandoffAgent().build_handoff(AEHandoffRequest(lead=sparse_lead))

    assert handoff.lead_snapshot.lead_name == "Alex Morgan"
    assert handoff.lead_snapshot.company_name == "Northstar Co"
    assert handoff.lead_snapshot.timeline is None
    assert handoff.lead_snapshot.budget_info is None
    assert handoff.qualification_summary is None
    assert handoff.account_insights == []
    assert handoff.response_draft is None
    assert handoff.case_study_recommendations == []
    assert handoff.partner_recommendations == []
    assert handoff.sources == []

    # Warnings explicitly note all 5 missing upstream stages.
    warnings_joined = " ".join(handoff.warnings).lower()
    for stage_label in ("stage 1", "stage 2", "stage 3", "stage 4", "stage 5"):
        assert stage_label in warnings_joined

    # Open questions and next steps reflect actual missing budget, authority, timeline, hardware, and scale.
    questions_joined = " ".join(handoff.open_questions).lower()
    assert "budget" in questions_joined
    assert "timeline" in questions_joined
    assert "hardware" in questions_joined
    assert "sites" in questions_joined or "drones" in questions_joined
    assert handoff.recommended_next_steps

    # Never fabricates budget amounts, buyer names, or deployment years.
    serialized_lower = str(handoff.model_dump()).lower()
    assert "$" not in serialized_lower
    assert "approved budget" not in serialized_lower
    assert "2025" not in serialized_lower
    assert "2026" not in serialized_lower


def test_meddic_gaps_reflected_in_open_questions_when_only_qual_supplied() -> None:
    """MEDDIC gaps (including Champion and Economic Buyer) surface in meddic_gaps and open_questions."""
    lead = _sqm_lead()
    qual = qualify_lead(lead)

    handoff = build_ae_handoff(AEHandoffRequest(lead=lead, qualification=qual))

    assert handoff.qualification_summary is not None
    gaps_joined = " ".join(handoff.qualification_summary.meddic_gaps).lower()
    assert "economic buyer (unknown)" in gaps_joined
    assert "champion (unknown)" in gaps_joined

    questions_joined = " ".join(handoff.open_questions).lower()
    assert "champion" in questions_joined
    assert "budget" in questions_joined or "sign-off" in questions_joined

    # Only Stage 2-5 missing warnings should appear (Stage 1 was provided).
    assert not any("stage 1" in w.lower() for w in handoff.warnings)
    assert any("stage 2" in w.lower() for w in handoff.warnings)


def test_post_ae_handoff_endpoint_and_validation() -> None:
    """`POST /ae-handoff` returns structured brief and validates missing required `lead`."""
    lead = _sqm_lead()
    qual = qualify_lead(lead)
    draft = draft_response(ResponseDraftRequest(lead=lead, qualification=qual))
    matches = match_case_studies(CaseStudyMatchRequest(lead=lead, top_k=3))

    response = client.post(
        "/ae-handoff",
        json={
            "lead": lead.model_dump(),
            "qualification": qual.model_dump(),
            "response_draft": draft.model_dump(),
            "case_study_matches": matches.model_dump(),
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {
        "lead_snapshot",
        "qualification_summary",
        "account_insights",
        "response_draft",
        "case_study_recommendations",
        "partner_recommendations",
        "known_facts",
        "open_questions",
        "recommended_next_steps",
        "sources",
        "warnings",
    }
    assert body["response_draft"]["requires_human_review"] is True
    assert len(body["case_study_recommendations"]) == 2
    assert any("stage 2" in w.lower() for w in body["warnings"])
    assert any("stage 5" in w.lower() for w in body["warnings"])

    # Missing required `lead` field must return 422.
    invalid = client.post("/ae-handoff", json={"qualification": qual.model_dump()})
    assert invalid.status_code == 422
