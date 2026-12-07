"""Stage 6: Deterministic Account Executive (AE) handoff consolidation agent.

Aggregates supplied outputs from Stages 1-5 into one structured, evidence-backed
handoff brief without performing new web searches, calling an LLM, sending emails,
updating a CRM, or rerunning earlier stages.

Design principles:
- Missing upstream stages are handled gracefully with explicit warnings.
- Qualification scores are framed strictly as BDR prioritisation heuristics, never
  as win probabilities.
- Stage 2 source attribution and evidence classifications are preserved verbatim.
- Stage 3 email drafts are flagged as unsent proposals requiring human review.
- Stage 4 `same_account_context` vs `peer_reference` and vendor-reported disclaimers
  are preserved intact.
- Stage 5 `existing_documented_partner` vs `potential_partner` distinctions are
  preserved without implying unverified FlytBase partnerships.
- Facts, open questions, and source URLs are consolidated and deduplicated with
  clear provenance.
"""

from __future__ import annotations

from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.models.schemas import (
    AEHandoffAccountInsight,
    AEHandoffLeadSnapshot,
    AEHandoffPartnerRecommendation,
    AEHandoffQualificationSummary,
    AEHandoffRequest,
    AEHandoffResponse,
    AEHandoffResponseDraft,
    AEHandoffSource,
    LeadQualificationRequest,
    LeadQualificationResponse,
    PartnerIdentificationResponse,
    ResearchResponse,
    ResponseDraftResponse,
    SourceCredibility,
)

QUALIFICATION_SCORING_NOTE = (
    "The 0-100 qualification score is a deterministic BDR prioritisation heuristic "
    "based on supplied lead inputs, not a win probability or revenue forecast."
)

RESPONSE_DRAFT_STATUS_NOTE = (
    "Proposed Stage 3 first-response draft only; it has not been sent automatically "
    "and requires human review before sending."
)

DOCUMENTED_PARTNER_NOTE = (
    "Publicly documented FlytBase partnership found in retrieved sources."
)

POTENTIAL_PARTNER_NOTE = (
    "Potential ecosystem partner worth evaluating; no existing FlytBase partnership "
    "was verified in retrieved sources."
)

_TRACKING_PARAMS: frozenset[str] = frozenset(
    {
        "fbclid",
        "gclid",
        "igshid",
        "mc_cid",
        "mc_eid",
        "mkt_tok",
        "msclkid",
        "ref",
        "ref_src",
        "si",
        "source",
        "spm",
        "usg",
        "ved",
        "yclid",
        "_hsenc",
        "_hsmi",
    }
)

_CREDIBILITY_ORDER: dict[SourceCredibility, int] = {
    "company_or_ir": 0,
    "regulator": 1,
    "credible_media_or_tech": 2,
    "vendor_case_study": 3,
    "unverified_web": 4,
}


def _append_unique(items: list[str], value: str) -> None:
    cleaned = value.strip()
    if cleaned and cleaned not in items:
        items.append(cleaned)


def _normalize_url(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    if not parsed.scheme or not parsed.netloc:
        return raw_url.strip()
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/") or "/"
    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    return urlunparse((parsed.scheme.lower(), host, path, "", urlencode(filtered_query), ""))


def _add_source(
    registry: dict[str, dict[str, object]],
    *,
    title: str,
    url: str,
    published_date: str | None,
    date_status: Literal["dated", "unknown"],
    context: str,
) -> None:
    """Register a source reference and merge context/dates for duplicate URLs."""
    norm_url = _normalize_url(url)
    if not norm_url:
        return
    if norm_url not in registry:
        registry[norm_url] = {
            "title": title,
            "url": url.strip(),
            "published_date": published_date,
            "date_status": date_status,
            "contexts": [context],
        }
        return

    entry = registry[norm_url]
    contexts: list[str] = entry["contexts"]  # type: ignore[assignment]
    if context not in contexts:
        contexts.append(context)
    if entry["date_status"] == "unknown" and date_status == "dated" and published_date:
        entry["published_date"] = published_date
        entry["date_status"] = "dated"


def _build_lead_snapshot(lead: LeadQualificationRequest) -> AEHandoffLeadSnapshot:
    """Construct the lead snapshot strictly from fields supplied on the inbound lead."""
    return AEHandoffLeadSnapshot(
        lead_name=lead.lead_name,
        email=lead.email,
        company_name=lead.company_name,
        job_title=lead.job_title,
        industry=lead.industry,
        country=lead.country,
        company_size=lead.company_size,
        fleet_size=lead.fleet_size,
        site_count=lead.site_count,
        use_case=lead.use_case,
        hardware_platform=lead.hardware_platform,
        current_solution=lead.current_solution,
        timeline=lead.timeline,
        budget_info=lead.budget_info,
        source=lead.source,
        inquiry_summary=lead.message,
    )


def _extract_lead_facts(lead: LeadQualificationRequest) -> list[str]:
    """Extract concise, origin-tagged facts directly from the supplied lead payload."""
    pairs: tuple[tuple[str, object], ...] = (
        ("Lead name", lead.lead_name),
        ("Email", lead.email),
        ("Company name", lead.company_name),
        ("Job title", lead.job_title),
        ("Industry", lead.industry),
        ("Country", lead.country),
        ("Company size", lead.company_size),
        ("Fleet size", lead.fleet_size),
        ("Site count", lead.site_count),
        ("Use case", lead.use_case),
        ("Hardware platform", lead.hardware_platform),
        ("Current solution", lead.current_solution),
        ("Timeline", lead.timeline),
        ("Budget info", lead.budget_info),
        ("Inbound source", lead.source),
    )
    facts = [f"[Lead] {label}: {value}" for label, value in pairs if value is not None]
    if lead.message:
        facts.append(f'[Lead] Inbound inquiry: "{lead.message}"')
    return facts


def _summarize_qualification(
    qualification: LeadQualificationResponse,
) -> AEHandoffQualificationSummary:
    """Build concise qualification summary preserving MEDDIC gaps without score inflation."""
    observations = [
        f"{dim.dimension} ({dim.points_awarded}/{dim.max_points}): {dim.reason}"
        for dim in qualification.dimension_scores
        if dim.points_awarded > 0
    ]
    if not observations:
        observations.append("No positive scoring signals were confirmed from the supplied lead payload.")

    meddic_gaps: list[str] = []
    for el in (
        qualification.meddic.identify_pain,
        qualification.meddic.metrics,
        qualification.meddic.economic_buyer,
        qualification.meddic.decision_criteria,
        qualification.meddic.decision_process,
        qualification.meddic.champion,
    ):
        if el.status != "confirmed":
            gap_detail = "; ".join(el.unknown) if el.unknown else "Details unconfirmed."
            meddic_gaps.append(f"{el.element} ({el.status}): {gap_detail}")

    return AEHandoffQualificationSummary(
        overall_score=qualification.overall_score,
        max_score=qualification.max_score,
        qualification_category=qualification.qualification_category,
        scoring_note=QUALIFICATION_SCORING_NOTE,
        key_scoring_observations=observations,
        meddic_gaps=meddic_gaps,
        summary=qualification.qualification_summary,
    )


def _collect_open_questions(
    lead: LeadQualificationRequest,
    qualification: LeadQualificationResponse | None,
    research: ResearchResponse | None,
    partner_identification: PartnerIdentificationResponse | None,
) -> list[str]:
    """Derive practical AE validation questions strictly from actual gaps."""
    questions: list[str] = []

    if qualification is not None:
        for question in qualification.recommended_follow_up_questions:
            _append_unique(questions, question)

        meddic = qualification.meddic
        if meddic.champion.status != "confirmed":
            _append_unique(
                questions,
                "Is the inbound contact or another internal stakeholder willing to champion this evaluation internally?",
            )
        if meddic.economic_buyer.status != "confirmed" and not any(
            "budget" in q.lower() or "sign-off" in q.lower() for q in questions
        ):
            _append_unique(
                questions,
                "Who owns the budget and final sign-off authority for this initiative?",
            )
    else:
        if not lead.use_case:
            _append_unique(
                questions,
                "What primary operational use case and site workflows are in scope?",
            )
        if lead.site_count is None and lead.fleet_size is None:
            _append_unique(
                questions,
                "How many sites, drones, or docking stations are planned for an initial rollout versus full scale?",
            )
        if not lead.hardware_platform:
            _append_unique(
                questions,
                "Which drone or dock hardware platforms are currently operated or under evaluation?",
            )
        if not lead.current_solution:
            _append_unique(
                questions,
                "What current workflow, vendor, or manual process would this initiative replace or augment?",
            )
        if not lead.timeline:
            _append_unique(
                questions,
                "What target timeline and evaluation milestones (demo, pilot, procurement) are you working toward?",
            )
        if not lead.budget_info:
            _append_unique(
                questions,
                "Who holds budget and final sign-off authority, and has funding been allocated for this cycle?",
            )
        _append_unique(
            questions,
            "Which measurable KPIs (e.g., inspection turnaround, labor hours, response SLA) will define pilot success?",
        )

    if research is not None:
        for gap in research.unknown_information[:2]:
            _append_unique(questions, f"[Account research gap] {gap}")

    if partner_identification is not None and partner_identification.partner_candidates:
        if any(
            c.evidence_classification == "potential_partner"
            for c in partner_identification.partner_candidates
        ):
            _append_unique(
                questions,
                "Does the prospect already work with a preferred regional drone integrator or system partner?",
            )

    return questions


def _build_recommended_next_steps(
    request: AEHandoffRequest,
    response_draft: AEHandoffResponseDraft | None,
) -> list[str]:
    """Generate practical AE next steps grounded in supplied stages and verified gaps."""
    steps: list[str] = []
    lead = request.lead
    qual = request.qualification

    if response_draft is not None:
        _append_unique(
            steps,
            "Review and approve the proposed Stage 3 first-response email draft before sending (it has not been sent).",
        )
    else:
        _append_unique(
            steps,
            "Draft and send a tailored first-response email acknowledging the lead's inquiry and priority discovery questions.",
        )

    if qual is None:
        _append_unique(
            steps,
            "Capture baseline MEDDIC qualification details (pain, success metrics, decision criteria, decision process, and economic buyer) during discovery.",
        )
    else:
        if qual.meddic.economic_buyer.status != "confirmed" or not lead.budget_info:
            _append_unique(
                steps,
                "Validate budget availability and identify the Economic Buyer with final sign-off authority.",
            )
        if qual.meddic.decision_criteria.status != "confirmed":
            _append_unique(
                steps,
                "Confirm technical, IT/security, and regulatory (e.g., BVLOS) decision criteria.",
            )
        if qual.meddic.decision_process.status != "confirmed" or not lead.timeline:
            _append_unique(
                steps,
                "Clarify pilot evaluation steps, procurement process, and target deployment timeline.",
            )
        if qual.meddic.champion.status != "confirmed":
            _append_unique(
                steps,
                "Assess whether the inbound contact or an operations stakeholder can act as an internal Champion.",
            )

    if request.research is None or request.research.research_status in ("failed", "no_results"):
        _append_unique(
            steps,
            "Conduct or supplement account research to verify operational footprint before the discovery call.",
        )

    if request.case_study_matches and request.case_study_matches.matched_case_studies:
        has_same_account = any(
            item.match_type == "same_account_context"
            for item in request.case_study_matches.matched_case_studies
        )
        has_peer = any(
            item.match_type == "peer_reference"
            for item in request.case_study_matches.matched_case_studies
        )
        if has_same_account:
            _append_unique(
                steps,
                "Review the same-account vendor customer story internally to check for prior deployment or expansion context (do not cite as an independent peer reference).",
            )
        if has_peer:
            _append_unique(
                steps,
                "Select relevant peer case studies as discussion context while framing outcomes accurately as vendor-reported.",
            )

    if request.partner_identification and request.partner_identification.partner_candidates:
        _append_unique(
            steps,
            "Confirm whether regional or technical ecosystem partners are needed and verify unconfirmed partner certifications/relationships before making introductions.",
        )

    return steps


class AEHandoffAgent:
    """Independently testable Stage 6 deterministic AE handoff brief builder."""

    def build_handoff(self, request: AEHandoffRequest) -> AEHandoffResponse:
        """Consolidate lead details and optional Stage 1-5 outputs into an AE handoff brief."""
        lead = request.lead
        warnings: list[str] = []
        known_facts = _extract_lead_facts(lead)
        source_registry: dict[str, dict[str, object]] = {}

        # Stage 1: Qualification
        qualification_summary: AEHandoffQualificationSummary | None = None
        if request.qualification is None:
            warnings.append(
                "Stage 1 qualification output was not provided; prioritisation score and MEDDIC gaps are unavailable."
            )
        else:
            qualification_summary = _summarize_qualification(request.qualification)
            for fact in request.qualification.confirmed_facts:
                lower = fact.lower()
                if lower.startswith("known buying signal"):
                    _append_unique(known_facts, f"[Stage 1: Qualification] {fact}")

        # Stage 2: Account Research
        account_insights: list[AEHandoffAccountInsight] = []
        if request.research is None:
            warnings.append(
                "Stage 2 account research was not provided; external account context is unavailable."
            )
        else:
            research = request.research
            if research.research_status in ("failed", "no_results", "partial"):
                warnings.append(
                    f"Stage 2 account research status is '{research.research_status}'; external context may be incomplete."
                )
            for err in research.errors:
                _append_unique(warnings, f"Stage 2 research error: {err}")

            sorted_findings = sorted(
                enumerate(research.sourced_findings),
                key=lambda pair: (_CREDIBILITY_ORDER[pair[1].source_credibility], pair[0]),
            )
            has_unverified = False
            has_vendor_study = False

            for _, finding in sorted_findings:
                account_insights.append(
                    AEHandoffAccountInsight(
                        category=finding.category,
                        finding=finding.finding,
                        source_title=finding.source_title,
                        source_url=finding.source_url,
                        published_date=finding.published_date,
                        date_status=finding.date_status,
                        source_credibility=finding.source_credibility,
                        evidence_classification=finding.evidence_classification,
                    )
                )
                _add_source(
                    source_registry,
                    title=finding.source_title,
                    url=finding.source_url,
                    published_date=finding.published_date,
                    date_status=finding.date_status,
                    context=f"Stage 2: Account Research ({finding.source_credibility}, {finding.evidence_classification})",
                )
                if (
                    finding.source_credibility == "unverified_web"
                    or finding.evidence_classification == "unverified_possibility"
                ):
                    has_unverified = True
                elif (
                    finding.source_credibility == "vendor_case_study"
                    or finding.evidence_classification == "vendor_reported_deployment"
                ):
                    has_vendor_study = True
                else:
                    _append_unique(
                        known_facts,
                        f"[Stage 2: Account Research | {finding.source_credibility}] {finding.finding}",
                    )

            if has_unverified:
                warnings.append(
                    "Stage 2 includes unverified_web/unverified_possibility findings; do not treat them as established fact."
                )
            if has_vendor_study:
                warnings.append(
                    "Stage 2 includes vendor-reported case-study findings; treat them as vendor claims rather than independent verification."
                )

        # Stage 3: Response Draft
        handoff_draft: AEHandoffResponseDraft | None = None
        if request.response_draft is None:
            warnings.append(
                "Stage 3 response draft was not provided; no first-response email has been drafted."
            )
        else:
            draft: ResponseDraftResponse = request.response_draft
            handoff_draft = AEHandoffResponseDraft(
                email_subject=draft.email_subject,
                email_body=draft.email_body,
                discovery_questions=list(draft.discovery_questions),
                status_note=RESPONSE_DRAFT_STATUS_NOTE,
                requires_human_review=True,
            )
            warnings.append(
                "Stage 3 email draft has not been sent automatically and requires human review before sending."
            )
            for warn in draft.warnings:
                _append_unique(warnings, f"Stage 3 draft caveat: {warn}")

        # Stage 4: Case-Study Matches
        case_study_recommendations = []
        if request.case_study_matches is None:
            warnings.append("Stage 4 case-study matches were not provided.")
        else:
            matches = request.case_study_matches.matched_case_studies
            case_study_recommendations = list(matches)
            if not matches and request.case_study_matches.no_match_reason:
                warnings.append(
                    f"Stage 4 case-study matching found no matches: {request.case_study_matches.no_match_reason}"
                )
            if any(item.match_type == "same_account_context" for item in matches):
                warnings.append(
                    "Stage 4 includes a same_account_context record; do not present it as an independent peer customer reference."
                )
            if matches:
                warnings.append(
                    "Stage 4 case-study matches are vendor-reported stories rather than independent third-party verification."
                )
            for item in matches:
                _add_source(
                    source_registry,
                    title=item.source_title,
                    url=item.source_url,
                    published_date=None,
                    date_status="unknown",
                    context=f"Stage 4: Case-Study Match ({item.match_type}, {item.evidence_type})",
                )

        # Stage 5: Partner Identification
        partner_recommendations: list[AEHandoffPartnerRecommendation] = []
        if request.partner_identification is None:
            warnings.append("Stage 5 partner identification output was not provided.")
        else:
            partner_resp = request.partner_identification
            for err in partner_resp.errors:
                _append_unique(warnings, f"Stage 5 partner search error: {err}")
            for warn in partner_resp.warnings:
                _append_unique(warnings, f"Stage 5 caveat: {warn}")
            if not partner_resp.partner_candidates and partner_resp.no_match_reason:
                warnings.append(
                    f"Stage 5 partner identification returned no candidates: {partner_resp.no_match_reason}"
                )

            has_potential_partner = False
            for cand in partner_resp.partner_candidates:
                is_documented = cand.evidence_classification == "existing_documented_partner"
                if not is_documented:
                    has_potential_partner = True
                else:
                    _append_unique(
                        known_facts,
                        f"[Stage 5: Partner Identification | existing_documented_partner] "
                        f"{cand.partner_name} documented in '{cand.source_title}'.",
                    )

                partner_recommendations.append(
                    AEHandoffPartnerRecommendation(
                        partner_name=cand.partner_name,
                        website=cand.website,
                        domain=cand.domain,
                        location=cand.location,
                        relevant_capabilities=list(cand.relevant_capabilities),
                        industry_experience=list(cand.industry_experience),
                        relevance_score=cand.relevance_score,
                        evidence_classification=cand.evidence_classification,
                        relationship_note=(
                            DOCUMENTED_PARTNER_NOTE if is_documented else POTENTIAL_PARTNER_NOTE
                        ),
                        match_reasons=list(cand.match_reasons),
                        source_title=cand.source_title,
                        source_url=cand.source_url,
                        published_date=cand.published_date,
                        date_status=cand.date_status,
                        unknown_information=list(cand.unknown_information),
                    )
                )

                if cand.supporting_sources:
                    for src in cand.supporting_sources:
                        _add_source(
                            source_registry,
                            title=src.title,
                            url=src.url,
                            published_date=src.published_date,
                            date_status=src.date_status,
                            context=f"Stage 5: Partner Identification ({cand.partner_name}, {cand.evidence_classification})",
                        )
                else:
                    _add_source(
                        source_registry,
                        title=cand.source_title,
                        url=cand.source_url,
                        published_date=cand.published_date,
                        date_status=cand.date_status,
                        context=f"Stage 5: Partner Identification ({cand.partner_name}, {cand.evidence_classification})",
                    )

            if has_potential_partner:
                warnings.append(
                    "Stage 5 includes potential_partner candidates without verified FlytBase partnerships; confirm relationship and capabilities before introducing."
                )

        open_questions = _collect_open_questions(
            lead=lead,
            qualification=request.qualification,
            research=request.research,
            partner_identification=request.partner_identification,
        )
        recommended_next_steps = _build_recommended_next_steps(request, handoff_draft)

        sources = [
            AEHandoffSource(
                title=str(entry["title"]),
                url=str(entry["url"]),
                published_date=entry["published_date"],  # type: ignore[arg-type]
                date_status=entry["date_status"],  # type: ignore[arg-type]
                evidence_context="; ".join(entry["contexts"]),  # type: ignore[arg-type]
            )
            for entry in source_registry.values()
        ]

        return AEHandoffResponse(
            lead_snapshot=_build_lead_snapshot(lead),
            qualification_summary=qualification_summary,
            account_insights=account_insights,
            response_draft=handoff_draft,
            case_study_recommendations=case_study_recommendations,
            partner_recommendations=partner_recommendations,
            known_facts=known_facts,
            open_questions=open_questions,
            recommended_next_steps=recommended_next_steps,
            sources=sources,
            warnings=warnings,
        )


def build_ae_handoff(request: AEHandoffRequest) -> AEHandoffResponse:
    """Convenience helper to execute Stage 6 AE handoff consolidation."""
    return AEHandoffAgent().build_handoff(request)
