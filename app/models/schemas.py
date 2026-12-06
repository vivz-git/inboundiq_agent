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
