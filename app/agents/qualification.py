"""Stage 1: Rule-based v1 MEDDIC lead qualification and prioritisation agent.

This is a transparent, deterministic first version designed for BDR lead
prioritisation rather than a scientifically calibrated sales or win-probability
prediction model.

Evaluates inbound enterprise leads using:
1. A conservative MEDDIC framework (Metrics, Economic Buyer, Decision Criteria,
   Decision Process, Identify Pain, Champion).
2. A transparent, deterministic 100-point prioritisation score across five
   20-point dimensions: Business pain, Use-case fit, Opportunity scale,
   Buying readiness, and Engagement signals.

Design principles:
- Missing information is never treated as confirmed and earns 0 points.
- Negated statements (e.g., "not expensive", "not manual", "do not need
  automation") do not trigger positive pain, use-case, or readiness signals.
- Job titles alone do not establish Economic Buyer authority or Champion status.
- Decision Criteria only reflects customer-stated evaluation requirements.
- Every awarded point is backed by explicit evidence from the input.
"""

from __future__ import annotations

import re
from typing import Literal

from app.config import Settings, get_settings
from app.models.schemas import (
    DimensionScore,
    LeadIdentification,
    LeadQualificationRequest,
    LeadQualificationResponse,
    MEDDICElement,
    MEDDICFindings,
)

# ---------------------------------------------------------------------------
# Explicit rule vocabularies for deterministic signal extraction
# ---------------------------------------------------------------------------

FREE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "icloud.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
    }
)

PAIN_KEYWORDS: tuple[str, ...] = (
    "manual",
    "manually",
    "time-consuming",
    "expensive",
    "high cost",
    "labor cost",
    "slow",
    "delay",
    "delayed",
    "downtime",
    "blind spot",
    "blind spots",
    "safety risk",
    "safety risks",
    "personnel safety",
    "worker safety",
    "hazard",
    "hazardous",
    "hazardous conditions",
    "hazardous environment",
    "unsafe",
    "unsafe conditions",
    "incident",
    "breach",
    "intrusion",
    "theft",
    "inefficient",
    "bottleneck",
    "challenge",
    "problem",
    "struggling",
    "pain",
    "gap",
    "shortage",
    "lack of",
    "unable to",
    "hard to",
    "difficult to",
    "outdated",
    "legacy",
    "fragmented",
    "replacing",
    "replace",
)

URGENCY_KEYWORDS: tuple[str, ...] = (
    "daily",
    "24/7",
    "round-the-clock",
    "critical",
    "urgent",
    "immediately",
    "asap",
    "recurring",
    "frequent",
    "audit",
    "regulatory",
    "compliance issue",
    "escalation",
)

USE_CASE_KEYWORDS: tuple[str, ...] = (
    "drone",
    "uav",
    "uas",
    "autonomous",
    "automation",
    "remote operation",
    "remote operations",
    "remote flight",
    "dock",
    "drone-in-a-box",
    "diab",
    "bvlos",
    "perimeter security",
    "security patrol",
    "surveillance",
    "inspection",
    "inspections",
    "asset monitoring",
    "infrastructure monitoring",
    "site monitoring",
    "stockpile",
    "mapping",
    "emergency response",
    "first responder",
    "dfr",
    "fleet management",
    "automated patrol",
)

ALIGNED_INDUSTRIES: tuple[str, ...] = (
    "energy",
    "utility",
    "utilities",
    "power",
    "solar",
    "wind",
    "oil",
    "gas",
    "mining",
    "construction",
    "security",
    "logistics",
    "port",
    "ports",
    "maritime",
    "warehouse",
    "public safety",
    "law enforcement",
    "emergency",
    "infrastructure",
    "telecom",
    "telecommunications",
    "rail",
    "manufacturing",
    "agriculture",
    "defense",
    "industrial",
)

TECHNICAL_CRITERIA_KEYWORDS: tuple[str, ...] = (
    "bvlos",
    "soc 2",
    "soc2",
    "iso 27001",
    "iso",
    "gdpr",
    "faa",
    "easa",
    "dgca",
    "on-prem",
    "on-premise",
    "on premise",
    "cloud",
    "api",
    "sdk",
    "webhook",
    "integration",
    "vms",
    "erp",
    "rtsp",
    "thermal",
    "lidar",
    "payload",
    "encryption",
    "sso",
    "rbac",
    "automated scheduling",
    "dji dock",
    "docking station",
    "dji",
    "skydio",
    "mavlink",
    "sla",
    "latency",
    "compliance",
    "cybersecurity",
    "infosec",
    "data security",
    "security compliance",
)

REQUIREMENT_PHRASES: tuple[str, ...] = (
    "must support",
    "must have",
    "require",
    "required",
    "requirement",
    "requirements",
    "criteria",
    "need compatibility",
    "compatible with",
    "needs to integrate",
    "must integrate",
)

# Phrases confirming actual Economic Buyer / budget sign-off authority.
ECONOMIC_BUYER_AUTHORITY_KEYWORDS: tuple[str, ...] = (
    "i hold the budget",
    "budget owner",
    "budget holder",
    "final sign-off",
    "sign-off authority",
    "signing authority",
    "economic buyer",
    "i approve the budget",
    "cfo approved",
    "executive sponsor approved",
)

# Phrases confirming budget exists, without necessarily naming the Economic Buyer.
BUDGET_ALLOCATED_KEYWORDS: tuple[str, ...] = (
    "approved budget",
    "budget approved",
    "budget allocated",
    "allocated budget",
    "funded",
    "budget is",
    "budget of",
    "capex approved",
    "opex approved",
)

BUDGET_EXPLORATORY_KEYWORDS: tuple[str, ...] = (
    "budget",
    "pricing",
    "quote",
    "proposal",
    "cost",
    "commercial",
    "procurement",
    "rfp",
    "rfq",
)

BUDGET_DISCUSSION_NOUNS: tuple[str, ...] = (
    "conversation",
    "discussion",
    "meeting",
    "review",
    "planning",
    "sync",
    "talk",
    "talks",
)

PROJECT_TIMELINE_CONTEXT_KEYWORDS: tuple[str, ...] = (
    "pilot",
    "poc",
    "proof of concept",
    "trial",
    "deploy",
    "deployment",
    "rollout",
    "go-live",
    "go live",
    "implementation",
    "launch",
    "purchase",
    "purchasing",
    "procurement",
    "decision",
    "evaluate",
    "evaluation",
    "select",
    "selection",
)

CHAMPION_ADVOCACY_KEYWORDS: tuple[str, ...] = (
    "champion",
    "championing",
    "sponsoring",
    "leading the evaluation",
    "building the business case",
    "internal business case",
    "presenting to leadership",
    "getting buy-in",
    "internal alignment",
    "recommended we evaluate",
    "pushing for",
    "advocating",
)

EXECUTIVE_SPONSOR_ACCESS_KEYWORDS: tuple[str, ...] = (
    "cfo",
    "coo",
    "ceo",
    "cto",
    "vp",
    "executive team",
    "leadership team",
    "board",
    "steering committee",
)

NEAR_TERM_TIMELINE_KEYWORDS: tuple[str, ...] = (
    "immediate",
    "immediately",
    "asap",
    "this month",
    "next month",
    "this quarter",
    "next quarter",
    "q1",
    "q2",
    "q3",
    "q4",
    "30 days",
    "60 days",
    "90 days",
    "weeks",
    "within a month",
    "within 3 months",
)

LONG_TERM_TIMELINE_KEYWORDS: tuple[str, ...] = (
    "this year",
    "next year",
    "6 months",
    "12 months",
    "half year",
    "h1",
    "h2",
    "exploratory",
    "future",
)

PROCESS_KEYWORDS: tuple[str, ...] = (
    "pilot",
    "poc",
    "proof of concept",
    "trial",
    "procurement",
    "security review",
    "legal review",
    "rfp",
    "rfq",
    "vendor evaluation",
    "shortlist",
    "evaluation",
    "committee",
    "rollout",
    "deployment",
)

HIGH_INTENT_SOURCES: tuple[str, ...] = (
    "demo",
    "demo_request",
    "request_demo",
    "pricing",
    "pricing_inquiry",
    "pilot",
    "pilot_request",
    "contact_sales",
    "sales_inquiry",
    "rfp",
)

MEDIUM_INTENT_SOURCES: tuple[str, ...] = (
    "contact_form",
    "contact",
    "inbound_email",
    "email",
    "referral",
    "partner_referral",
    "website",
)

LOW_INTENT_SOURCES: tuple[str, ...] = (
    "webinar",
    "newsletter",
    "whitepaper",
    "ebook",
    "download",
    "event",
)

CALL_TO_ACTION_KEYWORDS: tuple[str, ...] = (
    "demo",
    "call",
    "meeting",
    "schedule",
    "pilot",
    "poc",
    "quote",
    "pricing",
    "proposal",
    "architecture",
    "discuss",
    "speak with",
    "connect",
)

METRIC_KEYWORDS: tuple[str, ...] = (
    "roi",
    "sla",
    "kpi",
    "cost savings",
    "save",
    "savings",
    "reduce",
    "reduction",
    "decrease",
    "increase",
    "improve",
    "response time",
    "inspection time",
    "downtime",
    "uptime",
    "coverage",
    "headcount",
    "hours per",
    "hrs per",
    "man-hours",
    "man hours",
)

QUANTIFIED_METRIC_PATTERN = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:%|hours?|hrs?|minutes?|mins?|days?|weeks?|months?)\b"
    r"|\$\s*\d+(?:,\d{3})*(?:\.\d+)?\s*[kmb]?\b",
    re.IGNORECASE,
)

CLAUSE_BOUNDARY_PATTERN = re.compile(
    r"[.,;:!?\n]|\b(?:but|however|although|yet|though)\b",
    re.IGNORECASE,
)

NEGATION_MARKER_PATTERN = re.compile(
    r"\b(?:not(?!\s+only\b)|no|never|neither|nor|none|cannot|\w+n't)\b",
    re.IGNORECASE,
)


def _is_negated_match(text: str, match_start: int) -> bool:
    """Return True if a clause-local negation marker precedes the matched span."""
    prefix = text[max(0, match_start - 48) : match_start]
    boundaries = list(CLAUSE_BOUNDARY_PATTERN.finditer(prefix))
    clause_prefix = prefix[boundaries[-1].end() :] if boundaries else prefix
    # Limit to the nearest ~6 words so unrelated earlier negations do not leak.
    recent_words = clause_prefix.strip().split()[-6:]
    window = " ".join(recent_words)
    return bool(NEGATION_MARKER_PATTERN.search(window))


def _match_keywords(text: str | None, keywords: tuple[str, ...]) -> list[str]:
    """Return non-negated keywords found using case-insensitive word boundaries."""
    if not text:
        return []
    matches: list[str] = []
    for kw in keywords:
        pattern = r"(?<!\w)" + re.escape(kw) + r"(?!\w)"
        for match in re.finditer(pattern, text, re.IGNORECASE):
            if not _is_negated_match(text, match.start()):
                matches.append(kw)
                break
    return matches


def _combined_text(*parts: str | None) -> str:
    """Join non-empty text parts into a single searchable string."""
    return " ".join(part for part in parts if part)


def _append_unique(target: list[str], item: str) -> None:
    """Append an item to a list only if it is not already present."""
    if item not in target:
        target.append(item)


def _split_sentences(text: str | None) -> list[str]:
    """Split text into trimmed sentence-level snippets."""
    if not text:
        return []
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text.strip()) if part.strip()]


def _matching_message_snippets(
    message: str | None,
    keywords: tuple[str, ...] | None = None,
    pattern: re.Pattern[str] | None = None,
) -> list[str]:
    """Return concise `message: "..."` snippets for sentences matching a signal."""
    if not message:
        return []
    snippets: list[str] = []
    for sentence in _split_sentences(message):
        matched = False
        if keywords and _match_keywords(sentence, keywords):
            matched = True
        if not matched and pattern:
            for m in pattern.finditer(sentence):
                if not _is_negated_match(sentence, m.start()):
                    matched = True
                    break
        if matched:
            snippets.append(f'message: "{sentence}"')
    return snippets


def _is_budget_discussion_sentence(sentence: str) -> bool:
    """Return True if a sentence describes an internal budget conversation/discussion."""
    has_budget = bool(_match_keywords(sentence, ("budget", "capex", "opex", "funding")))
    has_discussion = bool(_match_keywords(sentence, BUDGET_DISCUSSION_NOUNS))
    has_allocated = bool(
        _match_keywords(sentence, BUDGET_ALLOCATED_KEYWORDS + ECONOMIC_BUYER_AUTHORITY_KEYWORDS)
    )
    has_project_action = bool(_match_keywords(sentence, PROJECT_TIMELINE_CONTEXT_KEYWORDS))
    return has_budget and has_discussion and not has_allocated and not has_project_action


def _extract_budget_discussion_milestones(message: str | None) -> list[str]:
    """Return sentences describing scheduled or planned internal budget discussions."""
    if not message:
        return []
    return [s for s in _split_sentences(message) if _is_budget_discussion_sentence(s)]


def _extract_project_timeline_from_message(
    message: str | None, timeline_keywords: tuple[str, ...]
) -> tuple[list[str], list[str]]:
    """Extract timeline keywords and matching sentences tied to evaluation/purchasing/deployment."""
    if not message:
        return [], []
    hits: list[str] = []
    snippets: list[str] = []
    for sentence in _split_sentences(message):
        if _is_budget_discussion_sentence(sentence):
            continue
        if not _match_keywords(sentence, PROJECT_TIMELINE_CONTEXT_KEYWORDS):
            continue
        matched = _match_keywords(sentence, timeline_keywords)
        if matched:
            for kw in matched:
                _append_unique(hits, kw)
            _append_unique(snippets, f'message: "{sentence}"')
    return hits, snippets


def _extract_email_domain(email: str | None) -> str | None:
    """Extract lowercase email domain if a basic `@` address is provided."""
    if not email or "@" not in email:
        return None
    domain = email.rsplit("@", 1)[-1].strip().lower()
    return domain or None


def _parse_company_size_tier(
    company_size: str | None,
) -> Literal["enterprise", "mid", "small", "unknown"]:
    """Classify explicitly provided company size into a scale tier."""
    if not company_size:
        return "unknown"
    lowered = company_size.lower()
    if any(token in lowered for token in ("enterprise", "global", "fortune", "1000+", "500+")):
        return "enterprise"
    if any(token in lowered for token in ("mid-market", "mid market", "medium")):
        return "mid"
    if any(token in lowered for token in ("startup", "small", "micro")):
        return "small"

    numbers = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", company_size)]
    if not numbers:
        return "unknown"
    max_headcount = max(numbers)
    if max_headcount >= 250:
        return "enterprise"
    if max_headcount >= 50:
        return "mid"
    return "small"


def _has_multi_site_phrase(text: str | None) -> bool:
    """Detect explicit, non-negated multi-site or nationwide/global fleet language."""
    if not text:
        return False
    pattern = re.compile(
        r"\b(multi-site|multiple sites|several sites|across sites|nationwide|global|regional hubs)\b",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        if not _is_negated_match(text, match.start()):
            return True
    return False


def _score_business_pain(lead: LeadQualificationRequest) -> DimensionScore:
    """Score Business pain (0-20) strictly from non-negated problems and impact."""
    msg_pain = _match_keywords(lead.message, PAIN_KEYWORDS)
    use_case_pain = _match_keywords(lead.use_case, PAIN_KEYWORDS)
    pain_hits = list(dict.fromkeys(msg_pain + use_case_pain))

    pain_text = _combined_text(lead.message, lead.use_case)
    urgency_hits = _match_keywords(pain_text, URGENCY_KEYWORDS)
    quant_hits = QUANTIFIED_METRIC_PATTERN.findall(pain_text)

    points = 0
    reasons: list[str] = []
    evidence: list[str] = []

    if pain_hits:
        points += 10
        reasons.append(
            f"Explicit operational pain indicators found ({', '.join(pain_hits[:4])}) (+10 pts)."
        )
        for snippet in _matching_message_snippets(lead.message, keywords=PAIN_KEYWORDS):
            _append_unique(evidence, snippet)
        if use_case_pain and lead.use_case:
            _append_unique(evidence, f"use_case: {lead.use_case}")

        if quant_hits or lead.current_solution:
            points += 6
            if quant_hits:
                reasons.append(
                    f"Quantified operational impact referenced ({', '.join(quant_hits[:3])})."
                )
                for snippet in _matching_message_snippets(
                    lead.message, pattern=QUANTIFIED_METRIC_PATTERN
                ):
                    _append_unique(evidence, snippet)
            if lead.current_solution:
                reasons.append(
                    f"Existing workflow/solution noted alongside stated pain ({lead.current_solution})."
                )
                _append_unique(evidence, f"current_solution: {lead.current_solution}")
            reasons[-1] = f"{reasons[-1]} (+6 pts)."

        if urgency_hits:
            points += 4
            reasons.append(
                f"Operational urgency/frequency noted ({', '.join(urgency_hits[:3])}) (+4 pts)."
            )
            for snippet in _matching_message_snippets(lead.message, keywords=URGENCY_KEYWORDS):
                _append_unique(evidence, snippet)
            if lead.use_case and _match_keywords(lead.use_case, URGENCY_KEYWORDS):
                _append_unique(evidence, f"use_case: {lead.use_case}")
    elif lead.current_solution:
        reasons.append(
            "Current solution is named, but no explicit operational pain is stated (0 pts)."
        )
        _append_unique(evidence, f"current_solution: {lead.current_solution}")

    points = min(points, 20)
    if not reasons:
        reasons.append("No business pain or operational challenge provided in the lead input.")

    return DimensionScore(
        dimension="Business pain",
        points_awarded=points,
        max_points=20,
        reason=" ".join(reasons),
        evidence=evidence,
    )


def _score_use_case_fit(lead: LeadQualificationRequest) -> DimensionScore:
    """Score Use-case fit (0-20) for autonomous drone/dock enterprise operations."""
    uc_field_hits = _match_keywords(lead.use_case, USE_CASE_KEYWORDS)
    msg_uc_hits = _match_keywords(lead.message, USE_CASE_KEYWORDS)
    use_case_hits = list(dict.fromkeys(uc_field_hits + msg_uc_hits))

    industry_hits = _match_keywords(lead.industry, ALIGNED_INDUSTRIES)
    msg_tech_hits = _match_keywords(lead.message, TECHNICAL_CRITERIA_KEYWORDS)
    uc_tech_hits = _match_keywords(lead.use_case, TECHNICAL_CRITERIA_KEYWORDS)
    tech_hits = list(dict.fromkeys(msg_tech_hits + uc_tech_hits))

    points = 0
    reasons: list[str] = []
    evidence: list[str] = []

    if use_case_hits:
        points += 10
        reasons.append(
            f"Use case aligns with remote/autonomous drone operations ({', '.join(use_case_hits[:4])}) (+10 pts)."
        )
        if uc_field_hits and lead.use_case:
            _append_unique(evidence, f"use_case: {lead.use_case}")
        for snippet in _matching_message_snippets(lead.message, keywords=USE_CASE_KEYWORDS):
            _append_unique(evidence, snippet)
    elif lead.use_case:
        reasons.append(
            "A use case is stated, but autonomous/remote drone-operation alignment is not established (0 pts)."
        )
        _append_unique(evidence, f"use_case: {lead.use_case}")

    if industry_hits:
        points += 5
        reasons.append(
            f"Target industry aligns with enterprise drone deployments ({lead.industry}) (+5 pts)."
        )
        _append_unique(evidence, f"industry: {lead.industry}")

    if lead.hardware_platform or tech_hits:
        points += 5
        if lead.hardware_platform:
            reasons.append(f"Hardware/dock platform specified ({lead.hardware_platform}) (+5 pts).")
            _append_unique(evidence, f"hardware_platform: {lead.hardware_platform}")
        else:
            reasons.append(
                f"Technical integration/platform fit noted ({', '.join(tech_hits[:3])}) (+5 pts)."
            )
            for snippet in _matching_message_snippets(
                lead.message, keywords=TECHNICAL_CRITERIA_KEYWORDS
            ):
                _append_unique(evidence, snippet)
            if uc_tech_hits and lead.use_case:
                _append_unique(evidence, f"use_case: {lead.use_case}")

    points = min(points, 20)
    if not reasons:
        reasons.append("No use case, industry, or hardware platform details provided.")

    return DimensionScore(
        dimension="Use-case fit",
        points_awarded=points,
        max_points=20,
        reason=" ".join(reasons),
        evidence=evidence,
    )


def _score_opportunity_scale(lead: LeadQualificationRequest) -> DimensionScore:
    """Score Opportunity scale (0-20) distinguishing numeric counts from weak phrases."""
    points = 0
    reasons: list[str] = []
    evidence: list[str] = []

    numeric_counts = [c for c in (lead.site_count, lead.fleet_size) if c is not None]
    max_units = max(numeric_counts) if numeric_counts else None
    msg_multi_site = _has_multi_site_phrase(lead.message)
    uc_multi_site = _has_multi_site_phrase(lead.use_case)

    if lead.site_count is not None:
        _append_unique(evidence, f"site_count: {lead.site_count}")
    if lead.fleet_size is not None:
        _append_unique(evidence, f"fleet_size: {lead.fleet_size}")

    if max_units is not None:
        if max_units >= 5:
            points += 12
            reasons.append(
                f"Explicit multi-unit/multi-site count provided (count={max_units}) (+12 pts)."
            )
        elif 2 <= max_units <= 4:
            points += 8
            reasons.append(
                f"Explicit small multi-site/fleet count provided (count={max_units}) (+8 pts)."
            )
        elif max_units == 1:
            points += 4
            reasons.append("Single-site or single-unit count provided (count=1) (+4 pts).")
        else:
            reasons.append("Provided unit/site count is 0 (0 pts).")
    elif msg_multi_site or uc_multi_site:
        # Unquantified multi-site wording is a weaker indicator than an explicit count.
        points += 6
        reasons.append(
            "Unquantified multi-site scope mentioned without an explicit site or fleet count (+6 pts)."
        )
        multi_site_pattern = re.compile(
            r"\b(multi-site|multiple sites|several sites|across sites|nationwide|global|regional hubs)\b",
            re.IGNORECASE,
        )
        for snippet in _matching_message_snippets(lead.message, pattern=multi_site_pattern):
            _append_unique(evidence, snippet)
        if uc_multi_site and lead.use_case:
            _append_unique(evidence, f"use_case: {lead.use_case}")

    size_tier = _parse_company_size_tier(lead.company_size)
    if size_tier != "unknown" and lead.company_size:
        _append_unique(evidence, f"company_size: {lead.company_size}")
        if size_tier == "enterprise":
            points += 8
            reasons.append(
                f"Enterprise organization size provided ({lead.company_size}) (+8 pts)."
            )
        elif size_tier == "mid":
            points += 5
            reasons.append(
                f"Mid-market organization size provided ({lead.company_size}) (+5 pts)."
            )
        else:
            points += 2
            reasons.append(
                f"Small organization size provided ({lead.company_size}) (+2 pts)."
            )

    points = min(points, 20)
    if not reasons:
        reasons.append("No site count, fleet size, or company size provided.")

    return DimensionScore(
        dimension="Opportunity scale",
        points_awarded=points,
        max_points=20,
        reason=" ".join(reasons),
        evidence=evidence,
    )


def _score_buying_readiness(lead: LeadQualificationRequest) -> DimensionScore:
    """Score Buying readiness (0-20) strictly from timeline, budget, and process signals.

    - A job title alone awards 0 points.
    - An internal budget discussion (e.g., "budget conversation scheduled for Q3")
      does not earn deployment/project timeline points; it counts only as an
      exploratory/scheduled budget signal (+3 pts).
    """
    timeline_is_budget_only = bool(
        lead.timeline and _is_budget_discussion_sentence(lead.timeline)
    )
    timeline_hits_near = (
        []
        if timeline_is_budget_only
        else _match_keywords(lead.timeline, NEAR_TERM_TIMELINE_KEYWORDS)
    )
    msg_timeline_near, msg_near_snippets = _extract_project_timeline_from_message(
        lead.message, NEAR_TERM_TIMELINE_KEYWORDS
    )
    near_timeline = list(dict.fromkeys(timeline_hits_near + msg_timeline_near))

    timeline_hits_long = (
        []
        if timeline_is_budget_only
        else _match_keywords(lead.timeline, LONG_TERM_TIMELINE_KEYWORDS)
    )
    msg_timeline_long, msg_long_snippets = _extract_project_timeline_from_message(
        lead.message, LONG_TERM_TIMELINE_KEYWORDS
    )
    long_timeline = list(dict.fromkeys(timeline_hits_long + msg_timeline_long))

    budget_text = _combined_text(lead.budget_info, lead.message)
    budget_allocated = _match_keywords(budget_text, BUDGET_ALLOCATED_KEYWORDS)
    budget_authority = _match_keywords(budget_text, ECONOMIC_BUYER_AUTHORITY_KEYWORDS)
    budget_exploratory = _match_keywords(budget_text, BUDGET_EXPLORATORY_KEYWORDS)
    budget_milestones = _extract_budget_discussion_milestones(lead.message)

    process_hits = _match_keywords(lead.message, PROCESS_KEYWORDS)

    points = 0
    reasons: list[str] = []
    evidence: list[str] = []

    if near_timeline:
        points += 8
        reasons.append(
            f"Near-term project/evaluation timeline explicitly stated ({lead.timeline or ', '.join(near_timeline[:2])}) (+8 pts)."
        )
        if timeline_hits_near and lead.timeline:
            _append_unique(evidence, f"timeline: {lead.timeline}")
        for snippet in msg_near_snippets:
            _append_unique(evidence, snippet)
    elif long_timeline or (lead.timeline and not timeline_is_budget_only):
        points += 4
        reasons.append(
            f"Longer-term or general project timeline stated ({lead.timeline or ', '.join(long_timeline[:2])}) (+4 pts)."
        )
        if lead.timeline and not timeline_is_budget_only:
            _append_unique(evidence, f"timeline: {lead.timeline}")
        for snippet in msg_long_snippets:
            _append_unique(evidence, snippet)

    if budget_allocated or budget_authority:
        points += 7
        reasons.append("Explicit budget allocation or sign-off authority stated (+7 pts).")
        if lead.budget_info:
            _append_unique(evidence, f"budget_info: {lead.budget_info}")
        for snippet in _matching_message_snippets(
            lead.message,
            keywords=BUDGET_ALLOCATED_KEYWORDS + ECONOMIC_BUYER_AUTHORITY_KEYWORDS,
        ):
            _append_unique(evidence, snippet)
    elif budget_milestones:
        points += 3
        reasons.append(
            "Scheduled internal budget discussion noted as an early buying signal, without confirmed budget approval or deployment timeline (+3 pts)."
        )
        for milestone in budget_milestones:
            _append_unique(evidence, f'message: "{milestone}"')
    elif budget_exploratory or lead.budget_info or timeline_is_budget_only:
        points += 3
        reasons.append(
            "Exploratory budget or commercial pricing mention without confirmed allocation (+3 pts)."
        )
        if lead.budget_info:
            _append_unique(evidence, f"budget_info: {lead.budget_info}")
        if timeline_is_budget_only and lead.timeline:
            _append_unique(evidence, f"timeline: {lead.timeline}")
        for snippet in _matching_message_snippets(lead.message, keywords=BUDGET_EXPLORATORY_KEYWORDS):
            _append_unique(evidence, snippet)

    if process_hits:
        points += 5
        reasons.append(
            f"Explicit evaluation or deployment steps mentioned ({', '.join(process_hits[:3])}) (+5 pts)."
        )
        for snippet in _matching_message_snippets(lead.message, keywords=PROCESS_KEYWORDS):
            _append_unique(evidence, snippet)

    points = min(points, 20)
    if not reasons:
        reasons.append(
            "No explicit project timeline, budget context, or evaluation process provided (job title alone earns 0 pts)."
        )

    return DimensionScore(
        dimension="Buying readiness",
        points_awarded=points,
        max_points=20,
        reason=" ".join(reasons),
        evidence=evidence,
    )


def _score_engagement_signals(lead: LeadQualificationRequest) -> DimensionScore:
    """Score Engagement signals (0-20) from inbound channel, email domain, and message specificity."""
    points = 0
    reasons: list[str] = []
    evidence: list[str] = []

    source_lower = (lead.source or "").lower()
    if lead.source:
        _append_unique(evidence, f"source: {lead.source}")
        if any(token in source_lower for token in HIGH_INTENT_SOURCES):
            points += 8
            reasons.append(f"High-intent inbound conversion source ({lead.source}) (+8 pts).")
        elif any(token in source_lower for token in MEDIUM_INTENT_SOURCES):
            points += 5
            reasons.append(f"Direct inbound contact source ({lead.source}) (+5 pts).")
        elif any(token in source_lower for token in LOW_INTENT_SOURCES):
            points += 2
            reasons.append(f"Early-stage content/event source ({lead.source}) (+2 pts).")
        else:
            points += 3
            reasons.append(f"Inbound source recorded ({lead.source}) (+3 pts).")

    domain = _extract_email_domain(lead.email)
    if domain:
        _append_unique(evidence, f"email_domain: {domain}")
        if domain in FREE_EMAIL_DOMAINS:
            points += 1
            reasons.append(f"Personal/free email domain provided ({domain}) (+1 pt).")
        else:
            points += 4
            reasons.append(f"Corporate email domain provided ({domain}) (+4 pts).")

    if lead.message:
        word_count = len(lead.message.split())
        if len(lead.message) <= 120:
            _append_unique(evidence, f'message: "{lead.message}"')
        else:
            excerpt = f"{lead.message[:117].rstrip()}..."
            _append_unique(evidence, f'message_detail ({word_count} words): "{excerpt}"')
        if word_count >= 15:
            points += 4
            reasons.append(f"Detailed inbound message provided ({word_count} words) (+4 pts).")
        else:
            points += 2
            reasons.append(f"Brief inbound message provided ({word_count} words) (+2 pts).")

        cta_hits = _match_keywords(lead.message, CALL_TO_ACTION_KEYWORDS)
        if cta_hits:
            points += 4
            reasons.append(f"Explicit next-step ask in message ({', '.join(cta_hits[:3])}) (+4 pts).")
            for snippet in _matching_message_snippets(
                lead.message, keywords=CALL_TO_ACTION_KEYWORDS
            ):
                _append_unique(evidence, snippet)

    points = min(points, 20)
    if not reasons:
        reasons.append("No inbound source, email address, or message provided.")

    return DimensionScore(
        dimension="Engagement signals",
        points_awarded=points,
        max_points=20,
        reason=" ".join(reasons),
        evidence=evidence,
    )


def _build_meddic(lead: LeadQualificationRequest) -> MEDDICFindings:
    """Build conservative, strictly evidence-backed MEDDIC findings."""
    message = lead.message or ""
    use_case_and_msg = _combined_text(lead.use_case, lead.message)

    # 1. Metrics
    metric_hits = _match_keywords(use_case_and_msg, METRIC_KEYWORDS)
    quant_hits = QUANTIFIED_METRIC_PATTERN.findall(use_case_and_msg)
    metrics_known: list[str] = []
    metrics_evidence: list[str] = []
    if quant_hits or metric_hits:
        if quant_hits:
            metrics_known.append(f"Quantitative impact figures referenced: {', '.join(quant_hits)}.")
        if metric_hits:
            metrics_known.append(f"Operational metric themes mentioned: {', '.join(metric_hits[:5])}.")
        for snippet in _matching_message_snippets(
            lead.message, keywords=METRIC_KEYWORDS, pattern=QUANTIFIED_METRIC_PATTERN
        ):
            _append_unique(metrics_evidence, snippet)
        if lead.use_case and (
            _match_keywords(lead.use_case, METRIC_KEYWORDS)
            or QUANTIFIED_METRIC_PATTERN.search(lead.use_case)
        ):
            _append_unique(metrics_evidence, f"use_case: {lead.use_case}")
        metrics_status: Literal["confirmed", "partial", "unknown"] = (
            "confirmed" if quant_hits and metric_hits else "partial"
        )
        metrics_unknown = [
            "Baseline KPIs and target success thresholds agreed upon for a pilot or ROI case."
        ]
    else:
        metrics_status = "unknown"
        metrics_unknown = [
            "Quantified baseline operational costs, hours saved, or target KPIs/ROI metrics."
        ]

    metrics = MEDDICElement(
        element="Metrics",
        status=metrics_status,
        known=metrics_known,
        supporting_evidence=metrics_evidence,
        unknown=metrics_unknown,
        why_it_matters="Measurable KPIs anchor ROI justification and pilot success criteria.",
    )

    # 2. Economic Buyer (conservative: job title or budget discussion never establishes EB)
    budget_text = _combined_text(lead.budget_info, lead.message)
    authority_hits = _match_keywords(budget_text, ECONOMIC_BUYER_AUTHORITY_KEYWORDS)
    allocated_hits = _match_keywords(budget_text, BUDGET_ALLOCATED_KEYWORDS)

    eb_known: list[str] = []
    eb_evidence: list[str] = []
    eb_unknown: list[str] = []

    if authority_hits:
        eb_status: Literal["confirmed", "partial", "unknown"] = "confirmed"
        eb_known.append(
            f"Explicit Economic Buyer / budget sign-off authority stated ({', '.join(authority_hits[:3])})."
        )
        if lead.budget_info:
            _append_unique(eb_evidence, f"budget_info: {lead.budget_info}")
        for snippet in _matching_message_snippets(
            lead.message, keywords=ECONOMIC_BUYER_AUTHORITY_KEYWORDS
        ):
            _append_unique(eb_evidence, snippet)
        if lead.job_title:
            _append_unique(eb_evidence, f"job_title: {lead.job_title}")
        eb_unknown.append("Secondary procurement/executive approvers if applicable.")
    elif allocated_hits:
        eb_status = "partial"
        if lead.budget_info:
            eb_known.append(f"Budget allocation context shared: {lead.budget_info}.")
            _append_unique(eb_evidence, f"budget_info: {lead.budget_info}")
        for snippet in _matching_message_snippets(lead.message, keywords=BUDGET_ALLOCATED_KEYWORDS):
            _append_unique(eb_known, "Budget allocation referenced without naming the final approver.")
            _append_unique(eb_evidence, snippet)
        eb_unknown.append(
            "Confirmed Economic Buyer identity and final budget sign-off authority."
        )
    else:
        eb_status = "unknown"
        eb_unknown.append(
            "Identity, role, and final budget sign-off authority of the Economic Buyer."
        )

    economic_buyer = MEDDICElement(
        element="Economic Buyer",
        status=eb_status,
        known=eb_known,
        supporting_evidence=eb_evidence,
        unknown=eb_unknown,
        why_it_matters="Deals stall without direct alignment with the person holding final budget authority.",
    )

    # 3. Decision Criteria (only customer-stated evaluation requirements, never use_case alone)
    msg_tech_hits = _match_keywords(lead.message, TECHNICAL_CRITERIA_KEYWORDS)
    msg_req_hits = _match_keywords(lead.message, REQUIREMENT_PHRASES)

    dc_known: list[str] = []
    dc_evidence: list[str] = []

    if msg_tech_hits:
        dc_known.append(
            f"Customer-stated technical/compliance criteria in message: {', '.join(msg_tech_hits[:6])}."
        )
        for snippet in _matching_message_snippets(lead.message, keywords=TECHNICAL_CRITERIA_KEYWORDS):
            _append_unique(dc_evidence, snippet)
    if msg_req_hits and lead.message:
        dc_known.append(
            f"Explicit requirement phrasing stated ({', '.join(msg_req_hits[:3])})."
        )
        for snippet in _matching_message_snippets(lead.message, keywords=REQUIREMENT_PHRASES):
            _append_unique(dc_evidence, snippet)
    if lead.hardware_platform:
        dc_known.append(
            f"Hardware/dock platform context stated ({lead.hardware_platform}); compatibility may be an evaluation requirement."
        )
        _append_unique(dc_evidence, f"hardware_platform: {lead.hardware_platform}")

    if len(msg_tech_hits) >= 2 or (msg_tech_hits and (msg_req_hits or lead.hardware_platform)):
        dc_status: Literal["confirmed", "partial", "unknown"] = "confirmed"
        dc_unknown = [
            "Weighting of technical vs. commercial criteria and formal InfoSec/IT checklist items."
        ]
    elif dc_known:
        dc_status = "partial"
        dc_unknown = [
            "Full technical, regulatory, security, and commercial evaluation criteria."
        ]
    else:
        dc_status = "unknown"
        dc_unknown = [
            "Customer-stated technical, regulatory (e.g., BVLOS), security, and commercial evaluation criteria."
        ]

    decision_criteria = MEDDICElement(
        element="Decision Criteria",
        status=dc_status,
        known=dc_known,
        supporting_evidence=dc_evidence,
        unknown=dc_unknown,
        why_it_matters="Understanding evaluation criteria prevents late-stage technical or compliance surprises.",
    )

    # 4. Decision Process
    process_hits = _match_keywords(message, PROCESS_KEYWORDS)
    budget_milestones = _extract_budget_discussion_milestones(lead.message)
    project_near_hits, project_near_snippets = _extract_project_timeline_from_message(
        lead.message, NEAR_TERM_TIMELINE_KEYWORDS
    )
    project_long_hits, project_long_snippets = _extract_project_timeline_from_message(
        lead.message, LONG_TERM_TIMELINE_KEYWORDS
    )
    timeline_is_budget_only = bool(
        lead.timeline and _is_budget_discussion_sentence(lead.timeline)
    )
    has_project_timeline = bool(
        (lead.timeline and not timeline_is_budget_only)
        or project_near_hits
        or project_long_hits
    )

    dp_known: list[str] = []
    dp_evidence: list[str] = []
    if lead.timeline and not timeline_is_budget_only:
        dp_known.append(f"Stated project timeline: {lead.timeline}.")
        _append_unique(dp_evidence, f"timeline: {lead.timeline}")
    elif project_near_hits or project_long_hits:
        combined_tl = list(dict.fromkeys(project_near_hits + project_long_hits))
        dp_known.append(f"Project evaluation/deployment timing referenced: {', '.join(combined_tl[:3])}.")
        for snippet in project_near_snippets + project_long_snippets:
            _append_unique(dp_evidence, snippet)

    for milestone in budget_milestones:
        dp_known.append(
            f'Scheduled buying-process milestone: "{milestone}" (year and deployment timeline not specified).'
        )
        _append_unique(dp_evidence, f'message: "{milestone}"')
    if timeline_is_budget_only and lead.timeline:
        dp_known.append(f'Scheduled budget milestone: "{lead.timeline}".')
        _append_unique(dp_evidence, f"timeline: {lead.timeline}")

    if process_hits:
        dp_known.append(f"Evaluation steps referenced: {', '.join(process_hits[:5])}.")
        for snippet in _matching_message_snippets(lead.message, keywords=PROCESS_KEYWORDS):
            _append_unique(dp_evidence, snippet)

    if has_project_timeline and len(process_hits) >= 2:
        dp_status: Literal["confirmed", "partial", "unknown"] = "confirmed"
        dp_unknown = ["Exact procurement, legal, and InfoSec sign-off dates."]
    elif dp_known:
        dp_status = "partial"
        dp_unknown = [
            "Remaining evaluation stages, formal approval workflow, procurement steps, and confirmed deployment/purchasing timeline (including calendar year if omitted)."
        ]
    else:
        dp_status = "unknown"
        dp_unknown = ["Buying stages, pilot/POC process, approval chain, and target timeline."]

    decision_process = MEDDICElement(
        element="Decision Process",
        status=dp_status,
        known=dp_known,
        supporting_evidence=dp_evidence,
        unknown=dp_unknown,
        why_it_matters="Mapping steps from POC to procurement reveals realistic close timelines and blockers.",
    )

    # 5. Identify Pain (only non-negated pain in message/use_case counts as confirmed)
    msg_pain = _match_keywords(lead.message, PAIN_KEYWORDS)
    uc_pain = _match_keywords(lead.use_case, PAIN_KEYWORDS)
    pain_hits = list(dict.fromkeys(msg_pain + uc_pain))

    ip_known: list[str] = []
    ip_evidence: list[str] = []
    if pain_hits:
        ip_status: Literal["confirmed", "partial", "unknown"] = "confirmed"
        ip_known.append(f"Stated operational pain indicators: {', '.join(pain_hits[:5])}.")
        safety_terms = {
            "safety risk",
            "safety risks",
            "personnel safety",
            "worker safety",
            "hazard",
            "hazardous",
            "hazardous conditions",
            "hazardous environment",
            "unsafe",
            "unsafe conditions",
        }
        if any(hit in safety_terms for hit in pain_hits):
            ip_known.append(
                "Personnel safety risk / hazardous working conditions explicitly stated."
            )
        for snippet in _matching_message_snippets(lead.message, keywords=PAIN_KEYWORDS):
            _append_unique(ip_evidence, snippet)
        if uc_pain and lead.use_case:
            _append_unique(ip_evidence, f"use_case: {lead.use_case}")
        if lead.current_solution:
            ip_known.append(f"Current workflow/solution in place: {lead.current_solution}.")
            _append_unique(ip_evidence, f"current_solution: {lead.current_solution}")
        ip_unknown = ["Root-cause operational bottleneck and financial cost of inaction."]
    elif lead.current_solution:
        ip_status = "partial"
        ip_known.append(
            f"Current solution/workflow noted ({lead.current_solution}), but specific operational pain is unstated."
        )
        _append_unique(ip_evidence, f"current_solution: {lead.current_solution}")
        ip_unknown = ["Specific operational challenges or limitations with the current solution."]
    else:
        ip_status = "unknown"
        ip_unknown = [
            "Core operational problem, safety/cost pressure, and consequences of doing nothing."
        ]

    identify_pain = MEDDICElement(
        element="Identify Pain",
        status=ip_status,
        known=ip_known,
        supporting_evidence=ip_evidence,
        unknown=ip_unknown,
        why_it_matters="Clear business pain creates urgency and differentiates active projects from casual research.",
    )

    # 6. Champion (conservative: an identified inbound contact is NOT automatically a Champion)
    advocacy_hits = _match_keywords(message, CHAMPION_ADVOCACY_KEYWORDS)
    exec_access_hits = _match_keywords(message, EXECUTIVE_SPONSOR_ACCESS_KEYWORDS)

    ch_known: list[str] = []
    ch_evidence: list[str] = []
    if advocacy_hits and exec_access_hits and lead.lead_name:
        ch_status: Literal["confirmed", "partial", "unknown"] = "confirmed"
        ch_known.append(
            f"Contact {lead.lead_name} expresses internal advocacy ({', '.join(advocacy_hits[:2])}) "
            f"and executive alignment ({', '.join(exec_access_hits[:2])})."
        )
        _append_unique(ch_evidence, f"lead_name: {lead.lead_name}")
        for snippet in _matching_message_snippets(
            lead.message, keywords=CHAMPION_ADVOCACY_KEYWORDS + EXECUTIVE_SPONSOR_ACCESS_KEYWORDS
        ):
            _append_unique(ch_evidence, snippet)
        ch_unknown = ["Sustained internal sponsorship through pilot and procurement."]
    elif advocacy_hits:
        ch_status = "partial"
        contact_desc = lead.lead_name or "Inbound contact"
        ch_known.append(
            f"{contact_desc} shows initial internal advocacy ({', '.join(advocacy_hits[:3])}), "
            "though executive influence is not yet confirmed."
        )
        if lead.lead_name:
            _append_unique(ch_evidence, f"lead_name: {lead.lead_name}")
        for snippet in _matching_message_snippets(lead.message, keywords=CHAMPION_ADVOCACY_KEYWORDS):
            _append_unique(ch_evidence, snippet)
        ch_unknown = [
            "Confirmed internal influence, personal win, and direct access to the Economic Buyer."
        ]
    else:
        ch_status = "unknown"
        ch_unknown = [
            "Whether an active internal Champion exists with influence and access to the Economic Buyer."
        ]

    champion = MEDDICElement(
        element="Champion",
        status=ch_status,
        known=ch_known,
        supporting_evidence=ch_evidence,
        unknown=ch_unknown,
        why_it_matters="An internal Champion sells the solution internally when the vendor is not in the room.",
    )

    return MEDDICFindings(
        metrics=metrics,
        economic_buyer=economic_buyer,
        decision_criteria=decision_criteria,
        decision_process=decision_process,
        identify_pain=identify_pain,
        champion=champion,
    )


def _extract_confirmed_facts(lead: LeadQualificationRequest) -> list[str]:
    """List only explicitly provided attributes from the lead input."""
    field_labels: tuple[tuple[str, object], ...] = (
        ("Lead name", lead.lead_name),
        ("Email", lead.email),
        ("Company name", lead.company_name),
        ("Job title", lead.job_title),
        ("Industry", lead.industry),
        ("Country/region", lead.country),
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
    facts = [f"{label}: {value}" for label, value in field_labels if value is not None]
    for milestone in _extract_budget_discussion_milestones(lead.message):
        facts.append(
            f'Known buying signal (not buyer authority or deployment timeline): "{milestone}"'
        )
    if lead.message:
        facts.append(f'Inbound message provided: "{lead.message}"')
    return facts


def _collect_unknown_information(
    lead: LeadQualificationRequest, meddic: MEDDICFindings
) -> list[str]:
    """Compile explicit missing input fields and unconfirmed MEDDIC gaps."""
    unknowns: list[str] = []
    missing_fields: tuple[tuple[str, object], ...] = (
        ("Lead name", lead.lead_name),
        ("Email address", lead.email),
        ("Company name", lead.company_name),
        ("Job title / role", lead.job_title),
        ("Industry", lead.industry),
        ("Country / region", lead.country),
        (
            "Fleet size or site count",
            lead.fleet_size if lead.fleet_size is not None else lead.site_count,
        ),
        ("Use case", lead.use_case),
        ("Hardware / dock platform", lead.hardware_platform),
        ("Timeline", lead.timeline),
        ("Budget availability or approval status", lead.budget_info),
    )
    for label, value in missing_fields:
        if value is None:
            unknowns.append(f"{label} was not provided.")

    for element in (
        meddic.identify_pain,
        meddic.metrics,
        meddic.economic_buyer,
        meddic.decision_criteria,
        meddic.decision_process,
        meddic.champion,
    ):
        for gap in element.unknown:
            entry = f"[{element.element}] {gap}"
            _append_unique(unknowns, entry)

    return unknowns


def _generate_follow_up_questions(
    lead: LeadQualificationRequest, meddic: MEDDICFindings
) -> list[str]:
    """Generate targeted discovery questions strictly tied to actual information gaps."""
    questions: list[str] = []

    if meddic.identify_pain.status != "confirmed":
        questions.append(
            "What specific operational challenges or bottlenecks in your current workflow are prompting this evaluation?"
        )
    if meddic.metrics.status != "confirmed":
        questions.append(
            "Which measurable KPIs (such as inspection turnaround time, response SLA, or labor hours) would define a successful deployment?"
        )
    if lead.site_count is None and lead.fleet_size is None:
        questions.append(
            "How many sites, drones, or docking stations are in scope for an initial rollout versus full deployment?"
        )
    if not lead.hardware_platform:
        questions.append(
            "Which drone or dock hardware platforms are you currently operating or evaluating?"
        )
    if meddic.decision_criteria.status != "confirmed":
        questions.append(
            "What technical, regulatory (e.g., BVLOS), or security/IT requirements must the software platform satisfy?"
        )
    if meddic.decision_process.status != "confirmed":
        questions.append(
            "What does your evaluation process look like from initial demo or pilot through procurement, and what timeline are you targeting?"
        )
    if meddic.economic_buyer.status != "confirmed":
        questions.append(
            "Who owns the budget and final sign-off for this initiative, and has budget been allocated for this cycle?"
        )

    return questions


def _assign_category(
    overall_score: int, settings: Settings
) -> Literal["High", "Medium", "Low"]:
    """Assign prioritisation category using centralized configurable thresholds."""
    if overall_score >= settings.qualification_high_threshold:
        return "High"
    if overall_score >= settings.qualification_medium_threshold:
        return "Medium"
    return "Low"


def _build_summary(
    lead: LeadQualificationRequest,
    overall_score: int,
    category: Literal["High", "Medium", "Low"],
    meddic: MEDDICFindings,
) -> str:
    """Create a concise, factual prioritisation summary without unsupported claims."""
    identity_parts = [part for part in (lead.lead_name, lead.job_title, lead.company_name) if part]
    lead_label = ", ".join(identity_parts) if identity_parts else "Unidentified inbound lead"

    elements = (
        meddic.metrics,
        meddic.economic_buyer,
        meddic.decision_criteria,
        meddic.decision_process,
        meddic.identify_pain,
        meddic.champion,
    )
    confirmed_elements = [el.element for el in elements if el.status == "confirmed"]
    partial_elements = [el.element for el in elements if el.status == "partial"]
    unknown_elements = [el.element for el in elements if el.status == "unknown"]

    summary_parts = [
        f"{lead_label} scored {overall_score}/100 ({category} priority)."
    ]
    if confirmed_elements:
        summary_parts.append(f"Confirmed MEDDIC areas: {', '.join(confirmed_elements)}.")
    if partial_elements:
        summary_parts.append(f"Partially known MEDDIC areas: {', '.join(partial_elements)}.")
    if unknown_elements:
        summary_parts.append(f"Unconfirmed/unknown MEDDIC areas: {', '.join(unknown_elements)}.")

    return " ".join(summary_parts)


class QualificationAgent:
    """Independently testable Stage 1 rule-based lead qualification agent."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def qualify(self, lead: LeadQualificationRequest) -> LeadQualificationResponse:
        """Evaluate an inbound lead deterministically and return structured MEDDIC output."""
        dimension_scores = [
            _score_business_pain(lead),
            _score_use_case_fit(lead),
            _score_opportunity_scale(lead),
            _score_buying_readiness(lead),
            _score_engagement_signals(lead),
        ]
        overall_score = sum(item.points_awarded for item in dimension_scores)
        category = _assign_category(overall_score, self._settings)
        meddic = _build_meddic(lead)
        confirmed_facts = _extract_confirmed_facts(lead)
        unknown_information = _collect_unknown_information(lead, meddic)
        follow_up_questions = _generate_follow_up_questions(lead, meddic)
        summary = _build_summary(lead, overall_score, category, meddic)

        return LeadQualificationResponse(
            lead_identification=LeadIdentification(
                lead_name=lead.lead_name,
                email=lead.email,
                company_name=lead.company_name,
                job_title=lead.job_title,
                industry=lead.industry,
                country=lead.country,
                source=lead.source,
            ),
            overall_score=overall_score,
            max_score=100,
            qualification_category=category,
            dimension_scores=dimension_scores,
            meddic=meddic,
            confirmed_facts=confirmed_facts,
            unknown_information=unknown_information,
            recommended_follow_up_questions=follow_up_questions,
            qualification_summary=summary,
        )


def qualify_lead(
    lead: LeadQualificationRequest, settings: Settings | None = None
) -> LeadQualificationResponse:
    """Convenience function to run Stage 1 qualification."""
    return QualificationAgent(settings=settings).qualify(lead)
