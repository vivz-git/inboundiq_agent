"""Stage 4: Deterministic, explainable case-study matching agent.

Matches inbound leads against the vendor-reported customer story catalogue in
`data/case_studies.json` using transparent weighted scoring across:
1. Industry similarity (0-30 points)
2. Use-case similarity (0-35 points)
3. Operational challenge similarity (0-20 points)
4. Technology compatibility (0-15 points)

Design principles:
- No LLM or external API calls.
- Generic terms (e.g., "company", "operations") never trigger matches on their own.
- Unrelated case studies are never returned merely to fill `top_k`.
- Same-account rule: if the target company matches a catalogue customer, that record is
  labelled `same_account_context`, is never presented as an independent peer reference,
  and peer customers are ranked separately as `peer_reference`.
- All catalogue stories are explicitly labelled `vendor-reported` with an evidence
  disclaimer, and relevance scores are explicitly noted not to be success probabilities.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

from app.config import PROJECT_ROOT
from app.models.schemas import (
    CaseStudyMatchItem,
    CaseStudyMatchRequest,
    CaseStudyMatchResponse,
    CaseStudyRecord,
    LeadQualificationRequest,
)

DEFAULT_CASE_STUDIES_PATH: Path = PROJECT_ROOT / "data" / "case_studies.json"
MIN_RELEVANCE_SCORE = 25

SCORING_NOTE = (
    "Relevance scores (0-100) measure deterministic attribute overlap across industry, "
    "use case, operational challenges, and technology compatibility; they do not represent "
    "a probability of sales success or deployment outcome."
)

SAME_ACCOUNT_DISCLAIMER = (
    "Vendor-reported FlytBase customer story for this same account; do not present as an "
    "independent peer customer reference. It may help understand an existing deployment or "
    "expansion opportunity, subject to direct verification."
)

PEER_REFERENCE_DISCLAIMER = (
    "Vendor-reported FlytBase customer story, not independent third-party verification. "
    "Verify current deployment scope and fit during discovery."
)

_COMPANY_LEGAL_SUFFIXES: frozenset[str] = frozenset(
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
        "ag",
        "gmbh",
        "de",
        "y",
        "and",
        "of",
        "the",
    }
)

_INDUSTRY_RULES: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {
    # industry_key -> (direct_terms, sub_vertical_terms, weak_sector_terms)
    "mining": (
        ("mining", "mine", "mines", "quarry"),
        ("lithium", "copper", "mineral", "minerals", "ore", "tailings", "leaching"),
        (),
    ),
    "solar energy": (
        ("solar", "photovoltaic", "pv"),
        ("solar farm", "solar plant", "solar park", "renewable", "renewables"),
        ("energy", "utilities", "power"),
    ),
    "rail transportation": (
        ("rail", "railway", "railways", "railroad", "railyard", "rail-yard"),
        ("freight rail", "locomotive", "rail transit", "railway track"),
        ("transportation", "logistics", "transit"),
    ),
}

_USE_CASE_PATTERNS: dict[str, tuple[str, ...]] = {
    "autonomous thermal inspection": ("thermal inspection", "thermal imaging", "thermal camera", "thermography"),
    "leaching pile monitoring": ("leaching", "leach", "heap leach"),
    "irrigation monitoring": ("irrigation",),
    "autonomous mine surveying": ("mine surveying", "mine survey", "pit survey", "stockpile survey"),
    "topographical mapping": ("topographical", "topographic", "mapping", "photogrammetry", "3d map"),
    "remote monitoring": ("remote monitoring", "remote inspection", "remote operations", "24/7"),
    "worker safety": ("worker safety", "personnel safety", "hazardous conditions", "hazardous environment", "safety risk"),
    "solar-panel inspection": ("solar-panel", "solar panel", "pv inspection", "solar inspection", "solar module"),
    "aerial thermography": ("thermography", "thermal inspection", "thermal imaging", "thermal anomaly"),
    "autonomous drone docks": ("drone dock", "drone docks", "docking station", "docking stations", "dji dock"),
    "anomaly detection": ("anomaly detection", "anomalies", "hotspots", "hotspot"),
    "railway infrastructure inspection": ("railway", "railroad", "rail infrastructure", "rail track", "track inspection"),
    "rail-yard surveying": ("rail-yard", "railyard", "rail yard"),
    "defect detection": ("defect detection", "defects", "fault detection"),
}

_CHALLENGE_PATTERNS: dict[str, tuple[str, ...]] = {
    "detecting leaching inefficiencies": ("leaching", "inefficiencies", "inefficiency"),
    "thermal anomaly inspection": ("thermal", "thermography", "anomaly", "anomalies", "hotspot"),
    "irrigation monitoring": ("irrigation",),
    "worker safety": ("worker safety", "personnel safety", "hazardous", "unsafe", "safety risk", "safety"),
    "hazardous mining conditions": ("hazardous mining", "mine hazard", "mining safety"),
    "remote site monitoring": ("remote", "24/7", "contracted inspection", "large-scale"),
    "mine surveying": ("mine surveying", "mine survey", "topographical", "mapping"),
    "scaling solar inspection operations": ("scaling", "scale", "gw", "mw", "large-scale solar"),
    "solar-panel anomaly detection": ("anomaly", "anomalies", "defect", "solar"),
    "aerial thermography": ("thermography", "thermal"),
    "railway defect detection": ("defect", "defects", "railway", "railroad", "track"),
    "rail-yard surveying": ("rail-yard", "railyard", "rail yard", "surveying"),
    "railway infrastructure inspection": ("railway", "railroad", "rail infrastructure", "track"),
}

_TECH_PATTERNS: dict[str, tuple[str, ...]] = {
    "dji dock 2": ("dji dock 2", "dock 2"),
    "flytbase cloud": ("flytbase cloud", "flytbase"),
    "azure data lake": ("azure data lake", "azure"),
    "thermal inspection": ("thermal", "thermography", "infrared", "ir camera"),
    "autonomous drone docks": ("drone dock", "drone docks", "docking station", "dji dock"),
    "aerial thermography": ("thermography", "thermal"),
    "high-resolution imaging": ("high-resolution", "high resolution", "optical camera", "rgb camera"),
    "machine-learning defect detection": ("machine learning", "machine-learning", "ml", "ai detection", "computer vision"),
}


def _contains_term(text: str, term: str) -> bool:
    """Case-insensitive boundary-aware substring check."""
    return bool(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.IGNORECASE))


def _matching_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    """Return matching terms from `terms` in `text`."""
    return [term for term in terms if _contains_term(text, term)]


def _company_match_tokens(name: str | None) -> set[str]:
    """Extract normalized non-suffix company tokens for same-account detection."""
    if not name:
        return set()
    raw = re.findall(r"[a-z0-9]+", name.lower())
    return {tok for tok in raw if tok not in _COMPANY_LEGAL_SUFFIXES and len(tok) >= 2}


def _is_same_account(lead_company: str | None, customer_name: str) -> bool:
    """Detect whether the inbound lead belongs to the customer named in the case study."""
    if not lead_company:
        return False
    lead_norm = re.sub(r"\s+", " ", lead_company).strip().lower()
    cust_norm = re.sub(r"\s+", " ", customer_name).strip().lower()
    if lead_norm == cust_norm:
        return True

    lead_tokens = _company_match_tokens(lead_company)
    cust_tokens = _company_match_tokens(customer_name)
    if not lead_tokens or not cust_tokens:
        return False

    # Require every token of the shorter company name to appear in the longer name
    # so e.g. "SQM" matches "Sociedad Quimica y Minera de Chile (SQM)" while
    # "Acme Transportation" does not match "CSX Transportation".
    smaller, larger = (
        (cust_tokens, lead_tokens)
        if len(cust_tokens) <= len(lead_tokens)
        else (lead_tokens, cust_tokens)
    )
    return smaller.issubset(larger)


def _score_industry(
    lead: LeadQualificationRequest, record: CaseStudyRecord
) -> tuple[int, str | None]:
    """Score industry similarity (0-30 points) without generic-word false positives."""
    industry_key = record.industry.strip().lower()
    rules = _INDUSTRY_RULES.get(industry_key)
    if not rules:
        if lead.industry and industry_key in lead.industry.lower():
            return 30, f"Industry match: '{lead.industry}' aligns with {record.industry}."
        return 0, None

    direct_terms, sub_terms, weak_terms = rules
    explicit_industry = lead.industry or ""
    context_text = " ".join(part for part in (lead.use_case, lead.message) if part)

    direct_in_industry = _matching_terms(explicit_industry, direct_terms)
    if direct_in_industry:
        return (
            30,
            f"Industry match: lead industry '{explicit_industry}' aligns directly with {record.industry} ({direct_in_industry[0]}).",
        )

    sub_in_industry = _matching_terms(explicit_industry, sub_terms)
    if sub_in_industry:
        return (
            25,
            f"Industry alignment: lead industry '{explicit_industry}' maps to {record.industry} ({sub_in_industry[0]}).",
        )

    # Fallback to explicit domain terms in use_case/message only if industry was missing or consistent.
    if not explicit_industry:
        direct_in_ctx = _matching_terms(context_text, direct_terms)
        if direct_in_ctx:
            return (
                25,
                f"Industry signal from inquiry: '{direct_in_ctx[0]}' aligns with {record.industry}.",
            )
        sub_in_ctx = _matching_terms(context_text, sub_terms)
        if sub_in_ctx:
            return (
                20,
                f"Industry signal from inquiry: '{sub_in_ctx[0]}' aligns with {record.industry}.",
            )

    weak_in_industry = _matching_terms(explicit_industry, weak_terms)
    if weak_in_industry:
        return (
            5,
            f"Broad sector overlap ('{weak_in_industry[0]}' vs. {record.industry}; insufficient on its own).",
        )

    return 0, None


def _score_use_cases(
    lead: LeadQualificationRequest,
    record: CaseStudyRecord,
    industry_points: int,
) -> tuple[int, list[str]]:
    """Score use-case similarity (0-35 points) using specific domain tags."""
    text = " ".join(part for part in (lead.use_case, lead.message) if part)
    if not text:
        return 0, []

    matched_tags: list[str] = []
    for tag in record.use_case_tags:
        tag_key = tag.strip().lower()
        if tag_key == "mining operations":
            # Avoid matching generic "operations" or double-counting mining industry alone.
            continue
        patterns = _USE_CASE_PATTERNS.get(tag_key, ())
        if patterns and _matching_terms(text, patterns):
            matched_tags.append(tag)
        elif _contains_term(text, tag_key):
            matched_tags.append(tag)

    if matched_tags:
        # 1st match = 15, 2nd = +11 (26), 3rd+ = +9 (35 max)
        tier_points = (15, 11, 9)
        points = min(35, sum(tier_points[min(i, 2)] for i in range(len(matched_tags))))
        return points, [f"Use-case overlap: {', '.join(matched_tags)}."]

    # Small contextual boost only when industry already matched and autonomous/inspection phrasing is present.
    if industry_points >= 20 and _matching_terms(
        text, ("autonomous inspection", "drone-based inspections", "drone inspection", "autonomous")
    ):
        return 6, [
            f"General autonomous inspection alignment within matched {record.industry} vertical."
        ]

    return 0, []


def _score_challenges(
    lead: LeadQualificationRequest, record: CaseStudyRecord
) -> tuple[int, list[str]]:
    """Score operational challenge similarity (0-20 points)."""
    text = " ".join(
        part for part in (lead.message, lead.current_solution, lead.use_case) if part
    )
    if not text:
        return 0, []

    matched_challenges: list[str] = []
    for tag in record.operational_challenge_tags:
        tag_key = tag.strip().lower()
        patterns = _CHALLENGE_PATTERNS.get(tag_key, ())
        if patterns and _matching_terms(text, patterns):
            matched_challenges.append(tag)

    if not matched_challenges:
        return 0, []

    points = min(20, len(matched_challenges) * 10)
    return points, [f"Operational challenge overlap: {', '.join(matched_challenges)}."]


def _score_technology(
    lead: LeadQualificationRequest, record: CaseStudyRecord
) -> tuple[int, list[str]]:
    """Score technology compatibility (0-15 points) only when supported by record tags."""
    if not record.technology_tags:
        return 0, []

    text = " ".join(
        part for part in (lead.hardware_platform, lead.use_case, lead.message) if part
    )
    if not text:
        return 0, []

    matched_tech: list[str] = []
    exact_match = False
    for tag in record.technology_tags:
        tag_key = tag.strip().lower()
        if _contains_term(text, tag_key):
            matched_tech.append(tag)
            exact_match = True
            continue
        patterns = _TECH_PATTERNS.get(tag_key, ())
        if patterns and _matching_terms(text, patterns):
            matched_tech.append(tag)

    if not matched_tech:
        return 0, []

    points = 15 if exact_match or len(matched_tech) >= 2 else 10
    return points, [f"Technology compatibility: {', '.join(matched_tech)}."]


def load_case_studies(catalogue_path: Path | None = None) -> list[CaseStudyRecord]:
    """Load and validate the JSON case-study catalogue."""
    path = catalogue_path or DEFAULT_CASE_STUDIES_PATH
    raw_items = json.loads(path.read_text(encoding="utf-8"))
    return [CaseStudyRecord.model_validate(item) for item in raw_items]


class CaseStudyMatchingAgent:
    """Independently testable Stage 4 deterministic case-study matching agent."""

    def __init__(self, catalogue_path: Path | None = None) -> None:
        self._catalogue_path = catalogue_path or DEFAULT_CASE_STUDIES_PATH

    def match(self, request: CaseStudyMatchRequest) -> CaseStudyMatchResponse:
        """Score and rank relevant vendor-reported case studies for an inbound lead."""
        catalogue = load_case_studies(self._catalogue_path)
        if not catalogue:
            return CaseStudyMatchResponse(
                matched_case_studies=[],
                no_match_reason="Case-study catalogue contains no records.",
                scoring_note=SCORING_NOTE,
            )

        lead = request.lead
        same_account_matches: list[CaseStudyMatchItem] = []
        peer_matches: list[CaseStudyMatchItem] = []

        for record in catalogue:
            is_same_account = _is_same_account(lead.company_name, record.customer_name)

            industry_pts, industry_reason = _score_industry(lead, record)
            use_case_pts, use_case_reasons = _score_use_cases(lead, record, industry_pts)
            challenge_pts, challenge_reasons = _score_challenges(lead, record)
            tech_pts, tech_reasons = _score_technology(lead, record)

            # When lead.industry is explicitly provided but does not match this record's industry,
            # require strong multi-tag domain overlap (>= 40) to prevent cross-industry false positives.
            if lead.industry and industry_pts < 20:
                has_concrete_signal = use_case_pts >= 20 and total_score >= 40
            else:
                has_concrete_signal = (
                    industry_pts >= 20
                    or use_case_pts >= 10
                    or challenge_pts >= 20
                    or tech_pts >= 15
                    or (challenge_pts >= 10 and use_case_pts >= 10)
                )
            total_score = min(100, industry_pts + use_case_pts + challenge_pts + tech_pts)

            reasons: list[str] = []
            if is_same_account:
                reasons.append(
                    "Same-account context: target company matches this customer record; "
                    "useful for understanding an existing deployment or expansion opportunity "
                    "rather than serving as an independent peer reference."
                )
            if industry_reason and industry_pts >= 20:
                reasons.append(industry_reason)
            reasons.extend(use_case_reasons)
            reasons.extend(challenge_reasons)
            reasons.extend(tech_reasons)

            if is_same_account:
                if not (industry_pts >= 20 or use_case_pts > 0 or challenge_pts > 0 or tech_pts > 0):
                    reasons.append(
                        "Matched strictly by company identity; additional lead use-case or technology signals were limited."
                    )
                same_account_matches.append(
                    CaseStudyMatchItem(
                        case_study_id=record.id,
                        customer_name=record.customer_name,
                        industry=record.industry,
                        relevance_score=total_score,
                        match_type="same_account_context",
                        match_reasons=reasons,
                        deployment_summary=record.deployment_summary,
                        reported_outcomes=record.reported_outcomes,
                        source_title=record.source_title,
                        source_url=record.source_url,
                        evidence_type=record.evidence_type,
                        evidence_disclaimer=SAME_ACCOUNT_DISCLAIMER,
                    )
                )
                continue

            if not has_concrete_signal or total_score < MIN_RELEVANCE_SCORE:
                continue

            peer_matches.append(
                CaseStudyMatchItem(
                    case_study_id=record.id,
                    customer_name=record.customer_name,
                    industry=record.industry,
                    relevance_score=total_score,
                    match_type="peer_reference",
                    match_reasons=reasons,
                    deployment_summary=record.deployment_summary,
                    reported_outcomes=record.reported_outcomes,
                    source_title=record.source_title,
                    source_url=record.source_url,
                    evidence_type=record.evidence_type,
                    evidence_disclaimer=PEER_REFERENCE_DISCLAIMER,
                )
            )

        # Rank peer references independently by relevance_score descending, then ID for determinism.
        same_account_matches.sort(key=lambda item: (-item.relevance_score, item.case_study_id))
        peer_matches.sort(key=lambda item: (-item.relevance_score, item.case_study_id))

        combined = (same_account_matches + peer_matches)[: request.top_k]

        no_match_reason: str | None = None
        if not combined:
            no_match_reason = (
                f"No catalogue case studies met the minimum relevance threshold ({MIN_RELEVANCE_SCORE}/100) "
                "across industry, use-case, operational challenge, or technology signals."
            )

        return CaseStudyMatchResponse(
            matched_case_studies=combined,
            no_match_reason=no_match_reason,
            scoring_note=SCORING_NOTE,
        )


def match_case_studies(
    request: CaseStudyMatchRequest,
    catalogue_path: Path | None = None,
) -> CaseStudyMatchResponse:
    """Convenience helper to execute Stage 4 case-study matching."""
    return CaseStudyMatchingAgent(catalogue_path=catalogue_path).match(request)
