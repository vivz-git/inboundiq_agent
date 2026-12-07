"""Structured Pydantic models for API responses and pipeline stages."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HealthCheckResponse(BaseModel):
    """Response model for the `/health` endpoint."""

    status: str
    app_name: str
    environment: str
    version: str


# ---------------------------------------------------------------------------
# Stage 1: Lead Qualification Schemas
# ---------------------------------------------------------------------------


class LeadQualificationRequest(BaseModel):
    """Inbound lead payload accepted by Stage 1 qualification.

    All fields are optional so incomplete or minimal inbound submissions can be
    evaluated gracefully without assuming missing details.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    lead_name: str | None = Field(default=None, description="Full name of the inbound contact.")
    email: str | None = Field(default=None, description="Email address of the inbound contact.")
    company_name: str | None = Field(default=None, description="Account or organization name.")
    job_title: str | None = Field(default=None, description="Role or job title of the contact.")
    industry: str | None = Field(default=None, description="Industry vertical of the company.")
    country: str | None = Field(default=None, description="Country or geographic region.")
    company_size: str | None = Field(default=None, description="Company headcount or tier.")
    fleet_size: int | None = Field(
        default=None,
        ge=0,
        description="Number of drones or autonomous units mentioned by the lead.",
    )
    site_count: int | None = Field(
        default=None,
        ge=0,
        description="Number of operational sites or facilities mentioned by the lead.",
    )
    use_case: str | None = Field(default=None, description="Primary operational use case.")
    message: str | None = Field(
        default=None,
        description="Free-text inquiry, problem description, or inbound message.",
    )
    timeline: str | None = Field(default=None, description="Stated implementation or buying timeline.")
    budget_info: str | None = Field(default=None, description="Explicit budget details shared by the lead.")
    source: str | None = Field(default=None, description="Inbound channel or conversion source.")
    hardware_platform: str | None = Field(
        default=None,
        description="Existing or target drone/dock hardware platform.",
    )
    current_solution: str | None = Field(
        default=None,
        description="Current workflow, vendor, or manual process in use.",
    )

    @field_validator(
        "lead_name",
        "email",
        "company_name",
        "job_title",
        "industry",
        "country",
        "company_size",
        "use_case",
        "message",
        "timeline",
        "budget_info",
        "source",
        "hardware_platform",
        "current_solution",
        mode="before",
    )
    @classmethod
    def _empty_string_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value


class LeadIdentification(BaseModel):
    """Identifying details extracted directly from the inbound request."""

    lead_name: str | None = None
    email: str | None = None
    company_name: str | None = None
    job_title: str | None = None
    industry: str | None = None
    country: str | None = None
    source: str | None = None


class DimensionScore(BaseModel):
    """Transparent score breakdown for a single qualification dimension."""

    dimension: Literal[
        "Business pain",
        "Use-case fit",
        "Opportunity scale",
        "Buying readiness",
        "Engagement signals",
    ]
    points_awarded: int = Field(ge=0, le=20)
    max_points: int = Field(default=20, ge=1)
    reason: str
    evidence: list[str] = Field(default_factory=list)


class MEDDICElement(BaseModel):
    """Structured assessment for a single MEDDIC element."""

    element: Literal[
        "Metrics",
        "Economic Buyer",
        "Decision Criteria",
        "Decision Process",
        "Identify Pain",
        "Champion",
    ]
    status: Literal["confirmed", "partial", "unknown"]
    known: list[str] = Field(default_factory=list)
    supporting_evidence: list[str] = Field(default_factory=list)
    unknown: list[str] = Field(default_factory=list)
    why_it_matters: str


class MEDDICFindings(BaseModel):
    """Complete MEDDIC qualification breakdown."""

    metrics: MEDDICElement
    economic_buyer: MEDDICElement
    decision_criteria: MEDDICElement
    decision_process: MEDDICElement
    identify_pain: MEDDICElement
    champion: MEDDICElement


class LeadQualificationResponse(BaseModel):
    """Structured Stage 1 output returned by the qualification agent and `POST /qualify`."""

    lead_identification: LeadIdentification
    overall_score: int = Field(
        ge=0,
        le=100,
        description=(
            "Rule-based v1 lead-prioritisation score (0-100), not a calibrated win probability."
        ),
    )
    max_score: int = Field(default=100)
    qualification_category: Literal["High", "Medium", "Low"]
    dimension_scores: list[DimensionScore]
    meddic: MEDDICFindings
    confirmed_facts: list[str]
    unknown_information: list[str]
    recommended_follow_up_questions: list[str]
    qualification_summary: str


# ---------------------------------------------------------------------------
# Stage 2: Account Research Schemas
# ---------------------------------------------------------------------------

ResearchCategory = Literal[
    "company_profile",
    "recent_developments",
    "use_case_initiatives",
]


class ResearchRequest(BaseModel):
    """Inbound account research request accepted by Stage 2 and `POST /research`."""

    model_config = ConfigDict(str_strip_whitespace=True)

    company_name: str = Field(
        ...,
        min_length=1,
        description="Target company or organization name (required).",
    )
    website: str | None = Field(
        default=None,
        description="Company website URL (optional).",
    )
    domain: str | None = Field(
        default=None,
        description="Company web domain (optional, e.g., sqm.cl).",
    )
    industry: str | None = Field(default=None, description="Industry vertical (optional).")
    country: str | None = Field(default=None, description="Country or region (optional).")
    use_case: str | None = Field(
        default=None,
        description="Target operational use case to research (optional).",
    )
    lead_context: str | None = Field(
        default=None,
        description="Additional inbound lead context to guide relevance (optional).",
    )

    @field_validator(
        "website",
        "domain",
        "industry",
        "country",
        "use_case",
        "lead_context",
        mode="before",
    )
    @classmethod
    def _empty_optional_string_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value


SourceCredibility = Literal[
    "company_or_ir",
    "regulator",
    "vendor_case_study",
    "credible_media_or_tech",
    "unverified_web",
]

EvidenceClassification = Literal[
    "confirmed_deployment",
    "historical_deployment",
    "vendor_reported_deployment",
    "adjacent_technology",
    "unverified_possibility",
    "general_context",
]


class SourceRecord(BaseModel):
    """Preserved source citation and verbatim search snippet."""

    source_id: str
    category: ResearchCategory
    query: str
    title: str
    url: str
    snippet: str
    published_date: str | None = None
    date_status: Literal["dated", "unknown"] = "unknown"
    source_credibility: SourceCredibility = "unverified_web"


class ResearchFinding(BaseModel):
    """A single sourced research finding backed by a preserved search snippet."""

    category: ResearchCategory
    finding: str
    evidence_snippet: str
    source_title: str
    source_url: str
    published_date: str | None = None
    date_status: Literal["dated", "unknown"] = "unknown"
    source_credibility: SourceCredibility = "unverified_web"
    evidence_classification: EvidenceClassification = "general_context"


class SalesImplication(BaseModel):
    """Non-factual discovery angle or hypothesis derived from sourced findings."""

    observation: str
    possible_implication: str
    supporting_source_urls: list[str] = Field(default_factory=list)


class SearchExecutionSummary(BaseModel):
    """Execution status of one of the three focused Stage 2 web searches."""

    category: ResearchCategory
    query: str
    status: Literal["success", "empty", "error"]
    result_count: int = Field(default=0, ge=0)
    error: str | None = None


class ResearchResponse(BaseModel):
    """Structured Stage 2 account research output."""

    company_name: str
    website: str | None = None
    domain: str | None = None
    industry: str | None = None
    country: str | None = None
    use_case: str | None = None
    research_status: Literal["completed", "partial", "no_results", "failed"]
    search_executions: list[SearchExecutionSummary]
    sourced_findings: list[ResearchFinding]
    sources: list[SourceRecord]
    possible_sales_implications: list[SalesImplication]
    unknown_information: list[str]
    errors: list[str] = Field(default_factory=list)
    research_summary: str


# ---------------------------------------------------------------------------
# Stage 3: Personalised Response Generation Schemas
# ---------------------------------------------------------------------------

ResponseTone = Literal["professional", "warm", "concise"]


class ResponseDraftRequest(BaseModel):
    """Inbound response drafting request accepted by Stage 3 and `POST /draft-response`."""

    model_config = ConfigDict(str_strip_whitespace=True)

    lead: LeadQualificationRequest
    qualification: LeadQualificationResponse | None = None
    research: ResearchResponse | None = None
    tone: ResponseTone = "professional"


class ResponseDraftResponse(BaseModel):
    """Structured Stage 3 personalized first-response email draft."""

    email_subject: str
    email_body: str
    personalization_points: list[str] = Field(default_factory=list)
    discovery_questions: list[str] = Field(default_factory=list)
    evidence_used: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    requires_human_review: Literal[True] = True


# ---------------------------------------------------------------------------
# Stage 4: Case-Study Matching Schemas
# ---------------------------------------------------------------------------

CaseStudyMatchType = Literal["same_account_context", "peer_reference"]


class CaseStudyRecord(BaseModel):
    """Structured vendor-reported customer story stored in `data/case_studies.json`."""

    id: str
    customer_name: str
    industry: str
    country: str | None = None
    use_case_tags: list[str] = Field(default_factory=list)
    operational_challenge_tags: list[str] = Field(default_factory=list)
    technology_tags: list[str] = Field(default_factory=list)
    deployment_summary: str
    reported_outcomes: list[str] = Field(default_factory=list)
    implementation_partner: str | None = None
    source_title: str
    source_url: str
    publication_date: str | None = None
    evidence_type: Literal["vendor-reported"] = "vendor-reported"


class CaseStudyMatchRequest(BaseModel):
    """Inbound case-study matching request accepted by Stage 4 and `POST /match-case-studies`."""

    lead: LeadQualificationRequest
    top_k: int = Field(default=3, ge=1, le=5)


class CaseStudyMatchItem(BaseModel):
    """A single relevant customer story matched to the inbound lead."""

    case_study_id: str
    customer_name: str
    industry: str
    relevance_score: int = Field(ge=0, le=100)
    match_type: CaseStudyMatchType
    match_reasons: list[str] = Field(default_factory=list)
    deployment_summary: str
    reported_outcomes: list[str] = Field(default_factory=list)
    source_title: str
    source_url: str
    evidence_type: Literal["vendor-reported"] = "vendor-reported"
    evidence_disclaimer: str


class CaseStudyMatchResponse(BaseModel):
    """Structured Stage 4 case-study matching output."""

    matched_case_studies: list[CaseStudyMatchItem] = Field(default_factory=list)
    no_match_reason: str | None = None
    scoring_note: str


# ---------------------------------------------------------------------------
# Stage 5: Partner Identification Schemas
# ---------------------------------------------------------------------------

PartnerSearchCategory = Literal[
    "regional_integrators",
    "industry_service_providers",
    "technology_partners",
]

PartnerEvidenceClassification = Literal[
    "existing_documented_partner",
    "potential_partner",
]


class PartnerIdentificationRequest(BaseModel):
    """Inbound partner identification request accepted by Stage 5 and `POST /identify-partners`."""

    lead: LeadQualificationRequest
    research: ResearchResponse | None = None
    top_k: int = Field(default=5, ge=1, le=10)


class PartnerSourceRecord(BaseModel):
    """Preserved source citation and verbatim snippet for a partner search result."""

    source_id: str
    category: PartnerSearchCategory
    query: str
    title: str
    url: str
    snippet: str
    published_date: str | None = None
    date_status: Literal["dated", "unknown"] = "unknown"


class PartnerSearchExecutionSummary(BaseModel):
    """Execution status of one of the three focused Stage 5 partner searches."""

    category: PartnerSearchCategory
    query: str
    status: Literal["success", "empty", "error"]
    result_count: int = Field(default=0, ge=0)
    error: str | None = None


class PartnerCandidate(BaseModel):
    """Structured ecosystem partner candidate grounded in sourced web search results."""

    partner_name: str
    website: str | None = None
    domain: str | None = None
    location: str | None = None
    relevant_capabilities: list[str] = Field(default_factory=list)
    industry_experience: list[str] = Field(default_factory=list)
    source_title: str
    source_url: str
    snippet: str
    published_date: str | None = None
    date_status: Literal["dated", "unknown"] = "unknown"
    supporting_sources: list[PartnerSourceRecord] = Field(default_factory=list)
    match_reasons: list[str] = Field(default_factory=list)
    relevance_score: int = Field(ge=0, le=100)
    evidence_classification: PartnerEvidenceClassification
    unknown_information: list[str] = Field(default_factory=list)


class PartnerIdentificationResponse(BaseModel):
    """Structured Stage 5 partner identification output."""

    search_executions: list[PartnerSearchExecutionSummary] = Field(default_factory=list)
    partner_candidates: list[PartnerCandidate] = Field(default_factory=list)
    supporting_sources: list[PartnerSourceRecord] = Field(default_factory=list)
    unknown_information: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    no_match_reason: str | None = None
    scoring_note: str


# ---------------------------------------------------------------------------
# Stage 6: Account Executive (AE) Handoff Schemas
# ---------------------------------------------------------------------------


class AEHandoffRequest(BaseModel):
    """Consolidated Stage 6 AE handoff request accepting Stages 1-5 outputs."""

    lead: LeadQualificationRequest
    qualification: LeadQualificationResponse | None = None
    research: ResearchResponse | None = None
    response_draft: ResponseDraftResponse | None = None
    case_study_matches: CaseStudyMatchResponse | None = None
    partner_identification: PartnerIdentificationResponse | None = None


class AEHandoffLeadSnapshot(BaseModel):
    """Lead profile and operational context supplied directly by the inbound prospect."""

    lead_name: str | None = None
    email: str | None = None
    company_name: str | None = None
    job_title: str | None = None
    industry: str | None = None
    country: str | None = None
    company_size: str | None = None
    fleet_size: int | None = None
    site_count: int | None = None
    use_case: str | None = None
    hardware_platform: str | None = None
    current_solution: str | None = None
    timeline: str | None = None
    budget_info: str | None = None
    source: str | None = None
    inquiry_summary: str | None = None


class AEHandoffQualificationSummary(BaseModel):
    """Concise Stage 1 qualification overview without treating scores as win probabilities."""

    overall_score: int = Field(ge=0, le=100)
    max_score: int = Field(default=100)
    qualification_category: Literal["High", "Medium", "Low"]
    scoring_note: str
    key_scoring_observations: list[str] = Field(default_factory=list)
    meddic_gaps: list[str] = Field(default_factory=list)
    summary: str


class AEHandoffAccountInsight(BaseModel):
    """Preserved Stage 2 finding with full source attribution and classification."""

    category: ResearchCategory
    finding: str
    source_title: str
    source_url: str
    published_date: str | None = None
    date_status: Literal["dated", "unknown"] = "unknown"
    source_credibility: SourceCredibility
    evidence_classification: EvidenceClassification


class AEHandoffResponseDraft(BaseModel):
    """Proposed Stage 3 email draft flagged for mandatory human review."""

    email_subject: str
    email_body: str
    discovery_questions: list[str] = Field(default_factory=list)
    status_note: str
    requires_human_review: Literal[True] = True


class AEHandoffPartnerRecommendation(BaseModel):
    """Concise Stage 5 partner recommendation preserving classification and source provenance."""

    partner_name: str
    website: str | None = None
    domain: str | None = None
    location: str | None = None
    relevant_capabilities: list[str] = Field(default_factory=list)
    industry_experience: list[str] = Field(default_factory=list)
    relevance_score: int = Field(ge=0, le=100)
    evidence_classification: PartnerEvidenceClassification
    relationship_note: str
    match_reasons: list[str] = Field(default_factory=list)
    source_title: str
    source_url: str
    published_date: str | None = None
    date_status: Literal["dated", "unknown"] = "unknown"
    unknown_information: list[str] = Field(default_factory=list)


class AEHandoffSource(BaseModel):
    """Deduplicated source reference consolidated across upstream stages."""

    title: str
    url: str
    published_date: str | None = None
    date_status: Literal["dated", "unknown"] = "unknown"
    evidence_context: str


class AEHandoffResponse(BaseModel):
    """Structured Stage 6 Account Executive handoff brief."""

    lead_snapshot: AEHandoffLeadSnapshot
    qualification_summary: AEHandoffQualificationSummary | None = None
    account_insights: list[AEHandoffAccountInsight] = Field(default_factory=list)
    response_draft: AEHandoffResponseDraft | None = None
    case_study_recommendations: list[CaseStudyMatchItem] = Field(default_factory=list)
    partner_recommendations: list[AEHandoffPartnerRecommendation] = Field(default_factory=list)
    known_facts: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    sources: list[AEHandoffSource] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
