"""Stage 3: Evidence-grounded personalised first-response email generation agent.

Drafts a concise, enterprise-appropriate first-response email strictly grounded in:
1. The inbound lead's supplied inquiry and contact details.
2. Confirmed Stage 1 qualification facts (never exposing internal scores or MEDDIC labels).
3. Reliable, sourced Stage 2 account research (excluding unverified web content and
   explicitly attributing vendor-reported deployments rather than presenting them as
   independent verification).
4. Up to two relevant discovery questions.

All drafts return `requires_human_review=True` and never send emails automatically.
"""

from __future__ import annotations

import re

from app.models.schemas import (
    LeadQualificationRequest,
    LeadQualificationResponse,
    ResearchFinding,
    ResearchResponse,
    ResponseDraftRequest,
    ResponseDraftResponse,
    ResponseTone,
)

MAX_DISCOVERY_QUESTIONS = 2

_NAME_PREFIXES: frozenset[str] = frozenset({"mr", "mrs", "ms", "dr", "prof"})

_GENERIC_INQUIRIES: frozenset[str] = frozenset(
    {
        "interested in learning more",
        "learning more",
        "please contact me",
        "contact me",
        "more info",
        "more information",
        "please send info",
        "please send information",
        "request info",
        "request information",
        "hi",
        "hello",
    }
)

_PROBLEM_SIGNAL_TERMS: tuple[str, ...] = (
    "manual",
    "expensive",
    "cost",
    "labor",
    "hazard",
    "hazardous",
    "safety",
    "delay",
    "slow",
    "blind spot",
    "challenge",
    "problem",
    "bottleneck",
    "inefficient",
    "downtime",
    "contracted",
    "automate",
    "autonomous",
    "inspection",
    "monitoring",
    "patrol",
    "security",
    "bvlos",
    "remote",
    "integration",
    "compliance",
    "reduce",
    "replace",
)

_COMPANY_STOPWORDS: frozenset[str] = frozenset(
    {
        "inc",
        "incorporated",
        "llc",
        "ltd",
        "limited",
        "co",
        "company",
        "corp",
        "corporation",
        "plc",
        "sa",
        "gmbh",
        "de",
        "y",
        "and",
        "of",
        "the",
    }
)


def _append_unique(items: list[str], value: str) -> None:
    """Append a non-empty string if not already present."""
    cleaned = value.strip()
    if cleaned and cleaned not in items:
        items.append(cleaned)


def _collapse_whitespace(text: str) -> str:
    """Normalize internal whitespace to single spaces."""
    return re.sub(r"\s+", " ", text).strip()


def _clean_excerpt(text: str, max_chars: int = 220) -> str:
    """Trim text cleanly on sentence or word boundaries without inventing words."""
    normalized = _collapse_whitespace(text)
    if len(normalized) <= max_chars:
        return normalized

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", normalized) if s.strip()]
    if sentences:
        selected = sentences[0]
        if len(selected) <= max_chars:
            if len(sentences) > 1 and len(selected) + 1 + len(sentences[1]) <= max_chars:
                return f"{selected} {sentences[1]}"
            return selected

    truncated = normalized[:max_chars].rsplit(" ", 1)[0].rstrip(",;:-")
    return f"{truncated}..." if truncated else normalized[:max_chars]


def _extract_first_name(lead_name: str | None) -> str | None:
    """Return a natural first name for greeting without inventing missing names."""
    if not lead_name:
        return None
    tokens = [tok for tok in lead_name.strip().split() if tok]
    if not tokens:
        return None
    if tokens[0].rstrip(".").lower() in _NAME_PREFIXES and len(tokens) > 1:
        return tokens[1]
    return tokens[0]


def _build_greeting(first_name: str | None, tone: ResponseTone) -> str:
    """Build a tone-appropriate greeting."""
    if tone == "warm":
        return f"Hi {first_name}," if first_name else "Hi there,"
    if tone == "concise":
        return f"Hi {first_name}," if first_name else "Hello,"
    return f"Hello {first_name}," if first_name else "Hello,"


def _is_generic_inquiry(message: str | None) -> bool:
    """Return True when the inbound message carries no specific operational detail."""
    if not message:
        return True
    normalized = _collapse_whitespace(message).lower().rstrip(".!?")
    return normalized in _GENERIC_INQUIRIES


def _extract_problem_excerpt(message: str | None, max_chars: int = 230) -> str | None:
    """Select the most relevant business-problem excerpt directly from the lead's message."""
    if not message or _is_generic_inquiry(message):
        return None

    normalized = _collapse_whitespace(message)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", normalized) if s.strip()]
    if not sentences:
        return _clean_excerpt(normalized, max_chars=max_chars)

    # Prefer sentences describing actual pain, operations, or requirements over referral/budget noise.
    scored_sentences: list[tuple[int, int, str]] = []
    for idx, sentence in enumerate(sentences):
        lower = sentence.lower()
        hits = sum(1 for term in _PROBLEM_SIGNAL_TERMS if term in lower)
        # Mildly deprioritize standalone referral or scheduling side-notes when pain sentences exist.
        if hits == 0 and ("referred us" in lower or "budget conversation" in lower):
            hits = -1
        scored_sentences.append((hits, -idx, sentence))

    best_hits, _, best_sentence = max(scored_sentences)
    if best_hits <= 0:
        return _clean_excerpt(normalized, max_chars=max_chars)

    return _clean_excerpt(best_sentence, max_chars=max_chars)


def _company_tokens(company_name: str | None) -> set[str]:
    """Extract normalized non-stopword tokens for company matching."""
    if not company_name:
        return set()
    raw_tokens = re.findall(r"[a-z0-9]+", company_name.lower())
    return {tok for tok in raw_tokens if tok not in _COMPANY_STOPWORDS and len(tok) >= 2}


def _company_names_compatible(lead_company: str | None, research_company: str | None) -> bool:
    """Check whether Stage 2 research matches the inbound lead's company."""
    if not lead_company or not research_company:
        return True
    lead_norm = _collapse_whitespace(lead_company).lower()
    research_norm = _collapse_whitespace(research_company).lower()
    if lead_norm in research_norm or research_norm in lead_norm:
        return True
    return bool(_company_tokens(lead_company) & _company_tokens(research_company))


def _is_vendor_finding(finding: ResearchFinding) -> bool:
    """Identify findings sourced from or classified as vendor-reported case studies."""
    return (
        finding.source_credibility == "vendor_case_study"
        or finding.evidence_classification == "vendor_reported_deployment"
    )


def _is_unverified_finding(finding: ResearchFinding) -> bool:
    """Identify unverified web findings that must never be treated as established fact."""
    return (
        finding.source_credibility == "unverified_web"
        or finding.evidence_classification == "unverified_possibility"
    )


def _finding_priority_key(
    finding: ResearchFinding,
    lead: LeadQualificationRequest,
    index: int,
) -> tuple[int, int, int, int]:
    """Rank eligible findings by source reliability, classification, and lead relevance."""
    is_vendor = _is_vendor_finding(finding)
    cls = finding.evidence_classification
    cred = finding.source_credibility

    if is_vendor:
        tier = 4
    elif cls == "historical_deployment":
        tier = 5
    elif cls == "confirmed_deployment" and cred in ("company_or_ir", "regulator"):
        tier = 0
    elif cls == "confirmed_deployment" and cred == "credible_media_or_tech":
        tier = 1
    elif cred in ("company_or_ir", "regulator"):
        tier = 2
    else:
        tier = 3

    text_lower = f"{finding.source_title} {finding.evidence_snippet}".lower()
    relevance_terms: list[str] = []
    for field in (lead.use_case, lead.industry, lead.country, lead.hardware_platform):
        if field:
            relevance_terms.extend(
                tok for tok in re.findall(r"[a-z0-9]+", field.lower()) if len(tok) >= 4
            )
    relevance_hits = sum(1 for tok in set(relevance_terms) if tok in text_lower)
    category_bonus = 1 if finding.category == "use_case_initiatives" else 0
    return (tier, -relevance_hits, -category_bonus, index)


def _select_research_findings(
    research: ResearchResponse | None,
    lead: LeadQualificationRequest,
    tone: ResponseTone,
) -> tuple[list[ResearchFinding], list[str]]:
    """Filter, rank, and select reliable sourced research findings with explicit warnings."""
    warnings: list[str] = []
    if research is None:
        warnings.append(
            "Stage 2 account research was not provided; draft relies solely on lead-supplied information."
        )
        return [], warnings

    if not _company_names_compatible(lead.company_name, research.company_name):
        warnings.append(
            f"Account research company '{research.company_name}' does not match lead company "
            f"'{lead.company_name}'; excluded mismatched research from email draft."
        )
        return [], warnings

    if research.research_status in ("failed", "no_results"):
        warnings.append(
            f"Account research status is '{research.research_status}'; no external account context was included."
        )
    elif research.research_status == "partial":
        warnings.append(
            "Account research returned partial coverage; review external references before sending."
        )

    for err in research.errors:
        _append_unique(warnings, f"Account research reported an error: {err}")

    if not research.sourced_findings:
        if research.research_status not in ("failed", "no_results"):
            warnings.append(
                "Account research contained no sourced findings; draft relies on lead-supplied details."
            )
        return [], warnings

    excluded_unverified = 0
    excluded_empty_snippet = 0
    eligible: list[tuple[int, ResearchFinding]] = []

    for idx, finding in enumerate(research.sourced_findings):
        if _is_unverified_finding(finding):
            excluded_unverified += 1
            continue
        if not finding.evidence_snippet.strip():
            excluded_empty_snippet += 1
            continue
        eligible.append((idx, finding))

    if excluded_unverified > 0:
        warnings.append(
            f"Excluded {excluded_unverified} unverified web/possibility finding(s) so unverified content is not presented as fact."
        )
    if excluded_empty_snippet > 0 and not eligible:
        warnings.append(
            "Available research findings had empty text snippets and were omitted from the email body."
        )

    if not eligible:
        if research.research_status not in ("failed", "no_results"):
            warnings.append(
                "No reliable, snippet-backed account research findings were eligible for the email draft."
            )
        return [], warnings

    ranked = [
        finding
        for _, finding in sorted(
            eligible,
            key=lambda pair: _finding_priority_key(pair[1], lead, pair[0]),
        )
    ]

    max_findings = 1 if tone == "concise" else 2
    selected: list[ResearchFinding] = []
    seen_urls: set[str] = set()
    seen_categories: set[str] = set()

    # First pass: prefer diverse categories across top-ranked reliable findings.
    for finding in ranked:
        if len(selected) >= max_findings:
            break
        if finding.source_url in seen_urls or finding.category in seen_categories:
            continue
        selected.append(finding)
        seen_urls.add(finding.source_url)
        seen_categories.add(finding.category)

    # Second pass: fill remaining slot if another distinct-URL finding exists.
    if len(selected) < max_findings:
        for finding in ranked:
            if len(selected) >= max_findings:
                break
            if finding.source_url in seen_urls:
                continue
            selected.append(finding)
            seen_urls.add(finding.source_url)

    for finding in selected:
        if _is_vendor_finding(finding):
            warnings.append(
                f"Referenced vendor-reported case study '{finding.source_title}'; attributed explicitly to the vendor and not presented as independent verification."
            )
        elif finding.evidence_classification == "historical_deployment":
            warnings.append(
                f"Referenced historical deployment '{finding.source_title}'; framed as past public reporting rather than confirmed current operations."
            )

    return selected, warnings


def _format_research_sentence(
    finding: ResearchFinding,
    company_name: str | None,
    tone: ResponseTone,
) -> str:
    """Format a single sourced finding into an evidence-accurate, properly attributed sentence."""
    excerpt = _clean_excerpt(finding.evidence_snippet, max_chars=170 if tone == "concise" else 200)
    date_note = (
        f" ({finding.published_date})"
        if finding.date_status == "dated" and finding.published_date
        else ""
    )

    if _is_vendor_finding(finding):
        if tone == "concise":
            return (
                f'We also noted a vendor-reported case study ("{finding.source_title}"{date_note}) '
                f'stating: "{excerpt}" (vendor-reported, not independently verified).'
            )
        return (
            f'In public materials, we also saw a vendor-reported case study ("{finding.source_title}"{date_note}) '
            f'noting: "{excerpt}" — though we treat vendor case studies as vendor-reported rather than '
            f"independent verification and would want to confirm your current setup directly."
        )

    if finding.evidence_classification == "historical_deployment":
        return (
            f'Earlier public reporting{date_note} ("{finding.source_title}") previously noted: "{excerpt}"'
        )

    if finding.source_credibility == "company_or_ir":
        org_ref = f"{company_name}'s" if company_name else "your organization's"
        return (
            f'From {org_ref} public overview ("{finding.source_title}"{date_note}), we noted: "{excerpt}"'
        )

    if finding.source_credibility == "regulator":
        return (
            f'Public regulatory records ("{finding.source_title}"{date_note}) note: "{excerpt}"'
        )

    return f'Recent industry reporting ("{finding.source_title}"{date_note}) also notes: "{excerpt}"'


def _is_budget_authority_question(question: str) -> bool:
    """Identify sensitive budget/authority interrogation questions to deprioritize in initial outreach."""
    lower = question.lower()
    return any(
        marker in lower
        for marker in ("who owns the budget", "final sign-off", "budget been allocated")
    )


def _select_discovery_questions(
    lead: LeadQualificationRequest,
    qualification: LeadQualificationResponse | None,
) -> tuple[list[str], list[str]]:
    """Select up to two relevant discovery questions without exposing internal MEDDIC labels."""
    warnings: list[str] = []

    if qualification is not None:
        cleaned_questions: list[str] = []
        for question in qualification.recommended_follow_up_questions:
            _append_unique(cleaned_questions, question)

        operational_first = [
            q for q in cleaned_questions if not _is_budget_authority_question(q)
        ]
        budget_later = [q for q in cleaned_questions if _is_budget_authority_question(q)]
        ordered = operational_first + budget_later
        return ordered[:MAX_DISCOVERY_QUESTIONS], warnings

    warnings.append(
        "Stage 1 qualification output was not provided; discovery questions were derived from missing lead fields."
    )
    fallback_questions: list[str] = []
    if not lead.use_case:
        fallback_questions.append(
            "What primary operational use case or workflow are you looking to support?"
        )
    if lead.site_count is None and lead.fleet_size is None:
        fallback_questions.append(
            "How many sites, drones, or docking stations are in scope for an initial rollout?"
        )
    if not lead.hardware_platform:
        fallback_questions.append(
            "Which drone or dock hardware platforms are you currently operating or evaluating?"
        )
    if not lead.timeline:
        fallback_questions.append(
            "What timeline are you targeting for an evaluation or initial pilot?"
        )

    return fallback_questions[:MAX_DISCOVERY_QUESTIONS], warnings


def _build_subject(
    company_name: str | None,
    use_case: str | None,
    tone: ResponseTone,
) -> str:
    """Create a grounded, personalized email subject line."""
    topic = _clean_excerpt(use_case, max_chars=70).rstrip(".") if use_case else None

    if tone == "concise":
        if company_name and topic:
            return f"{company_name}: {topic}"
        if company_name:
            return f"{company_name} — Following up on your inquiry"
        if topic:
            return f"Your {topic} inquiry"
        return "Following up on your FlytBase inquiry"

    if tone == "warm":
        if company_name and topic:
            return f"Thank you for reaching out from {company_name} regarding {topic}"
        if company_name:
            return f"Thank you for reaching out from {company_name}"
        if topic:
            return f"Thank you for reaching out regarding {topic}"
        return "Thank you for reaching out to FlytBase"

    # professional (default)
    if company_name and topic:
        return f"Following up on your {topic} inquiry — {company_name}"
    if company_name:
        return f"Following up on your inquiry — {company_name}"
    if topic:
        return f"Following up on your {topic} inquiry"
    return "Following up on your FlytBase inquiry"


def _pluralize(count: int, singular: str, plural: str) -> str:
    """Format a singular/plural noun phrase naturally."""
    return f"{count} {singular if count == 1 else plural}"


def _build_operational_details_clause(lead: LeadQualificationRequest) -> str | None:
    """Assemble a natural phrase summarizing confirmed operational scale, hardware, and timeline."""
    details: list[str] = []
    if lead.site_count is not None and lead.fleet_size is not None:
        details.append(
            f"across {_pluralize(lead.site_count, 'site', 'sites')} and "
            f"{_pluralize(lead.fleet_size, 'unit', 'units')}"
        )
    elif lead.site_count is not None:
        details.append(f"across {_pluralize(lead.site_count, 'site', 'sites')}")
    elif lead.fleet_size is not None:
        details.append(f"with {_pluralize(lead.fleet_size, 'unit', 'units')}")

    if lead.hardware_platform:
        details.append(f"using {lead.hardware_platform}")
    if lead.current_solution:
        details.append(f"as you evaluate alternatives to {lead.current_solution}")
    if lead.timeline:
        details.append(f"with a stated timeline of {lead.timeline}")

    if not details:
        return None
    return ", ".join(details)


class ResponseGenerationAgent:
    """Independently testable Stage 3 personalised response drafting agent."""

    def draft(self, request: ResponseDraftRequest) -> ResponseDraftResponse:
        """Draft a personalized, evidence-grounded first-response email."""
        lead = request.lead
        qualification = request.qualification
        research = request.research
        tone = request.tone

        # Resolve identity strictly from lead first, then qualification.lead_identification if missing.
        ident = qualification.lead_identification if qualification else None
        lead_name = lead.lead_name or (ident.lead_name if ident else None)
        company_name = lead.company_name or (ident.company_name if ident else None)
        job_title = lead.job_title or (ident.job_title if ident else None)
        industry = lead.industry or (ident.industry if ident else None)
        country = lead.country or (ident.country if ident else None)

        first_name = _extract_first_name(lead_name)
        warnings: list[str] = []
        personalization_points: list[str] = []
        evidence_used: list[str] = []

        if not lead_name:
            warnings.append("Lead name was not provided; used a generic greeting.")
        else:
            role_suffix = f", {job_title}" if job_title else ""
            role_note = f" ({job_title})" if job_title else ""
            _append_unique(
                personalization_points,
                f"Addressed contact by name ({lead_name}{role_suffix}).",
            )
            _append_unique(evidence_used, f"[Lead] Contact: {lead_name}{role_note}")

        if not company_name:
            warnings.append(
                "Company name was not provided; drafted without organization-specific references."
            )
        else:
            geo_industry = ", ".join(part for part in (industry, country) if part)
            company_suffix = f", {geo_industry}" if geo_industry else ""
            evidence_suffix = f" ({geo_industry})" if geo_industry else ""
            _append_unique(
                personalization_points,
                f"Referenced company ({company_name}{company_suffix}).",
            )
            _append_unique(evidence_used, f"[Lead] Company: {company_name}{evidence_suffix}")

        if not lead.use_case and not lead.message:
            warnings.append(
                "Neither use case nor inquiry message was provided; used a general discovery framing."
            )

        # Record confirmed qualification facts used (never exposing scores or MEDDIC assessments).
        if qualification is not None:
            for fact in qualification.confirmed_facts:
                lower = fact.lower()
                if lower.startswith("inbound message provided:") or lower.startswith(
                    "known buying signal"
                ):
                    continue
                _append_unique(evidence_used, f"[Qualification] {fact}")

        # 1. Subject & Greeting
        email_subject = _build_subject(company_name, lead.use_case, tone)
        greeting = _build_greeting(first_name, tone)

        # 2. Opening & Business Problem Acknowledgment
        company_phrase = f" at {company_name}" if company_name else ""
        if lead.use_case:
            use_case_text = lead.use_case.rstrip(".")
            _append_unique(
                personalization_points,
                f"Acknowledged stated use case: {use_case_text}.",
            )
            _append_unique(evidence_used, f"[Lead] Use case: {use_case_text}")
            if tone == "warm":
                opener = f"Thank you for reaching out from {company_name} regarding {use_case_text}." if company_name else f"Thank you for reaching out regarding {use_case_text}."
            elif tone == "concise":
                opener = f"Thanks for reaching out{company_phrase} about {use_case_text}."
            else:
                opener = f"Thank you for contacting us{company_phrase} regarding {use_case_text}."
        else:
            if tone == "warm":
                opener = f"Thank you for getting in touch from {company_name}." if company_name else "Thank you for getting in touch with us."
            elif tone == "concise":
                opener = f"Thanks for reaching out{company_phrase}."
            else:
                opener = f"Thank you for reaching out to us{company_phrase}."

        problem_excerpt = _extract_problem_excerpt(
            lead.message, max_chars=180 if tone == "concise" else 230
        )
        details_clause = _build_operational_details_clause(lead)

        acknowledgment_parts: list[str] = [opener]
        if problem_excerpt:
            _append_unique(
                personalization_points,
                "Acknowledged the operational challenge described in the lead's inquiry.",
            )
            _append_unique(evidence_used, f'[Lead] Inquiry excerpt: "{problem_excerpt}"')
            if tone == "concise":
                acknowledgment_parts.append(f'You noted: "{problem_excerpt}"')
            elif tone == "warm":
                acknowledgment_parts.append(
                    f'I appreciated the context you shared in your note: "{problem_excerpt}"'
                )
            else:
                acknowledgment_parts.append(
                    f'From your inquiry, we noted your focus on: "{problem_excerpt}"'
                )

        if details_clause:
            _append_unique(
                personalization_points,
                f"Incorporated confirmed operational parameters ({details_clause}).",
            )
            _append_unique(evidence_used, f"[Lead] Operational parameters: {details_clause}")
            acknowledgment_parts.append(
                f"We also noted your context {details_clause}."
            )

        opening_paragraph = " ".join(acknowledgment_parts)

        # 3. Reliable Account Research Context
        selected_findings, research_warnings = _select_research_findings(
            research=research,
            lead=lead,
            tone=tone,
        )
        for warning in research_warnings:
            _append_unique(warnings, warning)

        research_paragraph: str | None = None
        if selected_findings:
            research_sentences: list[str] = []
            for finding in selected_findings:
                research_sentences.append(
                    _format_research_sentence(finding, company_name=company_name, tone=tone)
                )
                date_label = (
                    f"dated: {finding.published_date}"
                    if finding.date_status == "dated" and finding.published_date
                    else "date: unknown"
                )
                vendor_note = " (attributed as vendor-reported)" if _is_vendor_finding(finding) else ""
                _append_unique(
                    personalization_points,
                    f"Included sourced account context from '{finding.source_title}' ({finding.source_credibility}).",
                )
                _append_unique(
                    evidence_used,
                    f"[Research | {finding.source_credibility} | {finding.evidence_classification} | "
                    f"{date_label}] {finding.source_title} ({finding.source_url}){vendor_note}",
                )
            research_paragraph = " ".join(research_sentences)

        # 4. Discovery Questions (max 2)
        discovery_questions, question_warnings = _select_discovery_questions(
            lead=lead,
            qualification=qualification,
        )
        for warning in question_warnings:
            _append_unique(warnings, warning)

        questions_block: str | None = None
        if discovery_questions:
            _append_unique(
                personalization_points,
                f"Included {len(discovery_questions)} targeted discovery question(s) in '{tone}' tone.",
            )
            if tone == "concise":
                intro = "To help us prepare relevant context, could you share:"
            elif tone == "warm":
                intro = "Before we connect, two quick questions would help me tailor our conversation:"
                if len(discovery_questions) == 1:
                    intro = "Before we connect, one quick question would help me tailor our conversation:"
            else:
                intro = "To make sure our initial conversation is relevant to your priorities, could you briefly clarify:"

            numbered = "\n".join(
                f"{idx}. {question}" for idx, question in enumerate(discovery_questions, start=1)
            )
            questions_block = f"{intro}\n{numbered}"
        else:
            _append_unique(
                personalization_points,
                f"Tailored email tone to '{tone}' with no additional discovery questions needed.",
            )

        # 5. Low-pressure Call to Action & Sign-off
        if tone == "concise":
            cta = "Would you be open to a brief 15-minute introductory call next week to discuss your priorities?"
            sign_off = "Regards,\n[Your Name]"
        elif tone == "warm":
            cta = (
                "If it would be helpful, I would be glad to arrange a brief, low-pressure introductory "
                "call at a time that works for you to learn more about your goals."
            )
            sign_off = "Warm regards,\n[Your Name]"
        else:
            cta = (
                "Would you be open to a brief 15–20 minute introductory conversation next week to "
                "discuss your operational requirements and determine whether there is a fit?"
            )
            sign_off = "Best regards,\n[Your Name]"

        paragraphs = [greeting, opening_paragraph]
        if research_paragraph:
            paragraphs.append(research_paragraph)
        if questions_block:
            paragraphs.append(questions_block)
        paragraphs.append(cta)
        paragraphs.append(sign_off)

        email_body = "\n\n".join(paragraphs)

        return ResponseDraftResponse(
            email_subject=email_subject,
            email_body=email_body,
            personalization_points=personalization_points,
            discovery_questions=discovery_questions,
            evidence_used=evidence_used,
            warnings=warnings,
            requires_human_review=True,
        )


def draft_response(request: ResponseDraftRequest) -> ResponseDraftResponse:
    """Convenience helper to execute Stage 3 personalised response generation."""
    return ResponseGenerationAgent().draft(request)
