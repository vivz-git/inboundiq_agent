"""Stage 2: Account research agent using the injected SearchService protocol.

Conducts three focused searches for an account:
1. Company profile, business, and operations.
2. Recent company developments, projects, or announcements (`topic="news"`, `time_range="year"`).
3. Use-case initiatives, customer deployments, case studies, autonomous drone/aerial/thermal
   inspection workflows, technology partners/integrations, and digital transformation.

Design principles:
- Dynamically uses company name, parenthetical acronym, domain, industry, and use case.
- Preserves actual search snippets verbatim as sourced evidence.
- Deduplicates normalized URLs across all three search categories.
- Separates source credibility from publication date status (`dated` vs `unknown`).
- Distinguishes confirmed deployments, historical deployments, vendor-reported case studies,
  adjacent technologies, and unverified possibilities.
- Never states that a company has no drone deployment merely because searches missed it.
- Preserves the distinction between existing deployments and inbound lead requirements.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.models.schemas import (
    EvidenceClassification,
    ResearchCategory,
    ResearchFinding,
    ResearchRequest,
    ResearchResponse,
    SalesImplication,
    SearchExecutionSummary,
    SourceCredibility,
    SourceRecord,
)
from app.services.search_service import (
    SearchConfigurationError,
    SearchService,
    SearchServiceError,
)

TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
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

DRONE_TERMS: tuple[str, ...] = (
    "drone",
    "drones",
    "uav",
    "uas",
    "unmanned aerial",
    "drone-in-a-box",
    "autonomous flight",
)

INSPECTION_TERMS: tuple[str, ...] = (
    "inspection",
    "inspections",
    "aerial inspection",
    "thermal inspection",
    "monitoring",
    "drone monitoring",
    "survey",
    "surveying",
    "patrol",
    "surveillance",
)

DEPLOYMENT_CONFIRMATION_TERMS: tuple[str, ...] = (
    "deployed",
    "deploys",
    "deployment",
    "operates",
    "operating",
    "uses",
    "using",
    "implemented",
    "rolled out",
    "adopted",
    "monitoring program",
    "inspection workflow",
    "autonomous inspection",
    "drone-based inspection",
)

HISTORICAL_MARKERS: tuple[str, ...] = (
    "formerly",
    "previously",
    "past project",
    "completed pilot",
    "historically",
    "in 2018",
    "in 2019",
    "in 2020",
    "in 2021",
    "in 2022",
    "in 2023",
)

ADJACENT_TECH_TERMS: tuple[str, ...] = (
    "teleoperation",
    "remote operations",
    "remote operation",
    "autonomous haulage",
    "autonomous truck",
    "autonomous equipment",
    "mine-site automation",
    "digital transformation",
    "automation",
    "robotics",
    "worker safety",
    "safety monitoring",
    "digital twin",
)

SHARED_PLATFORM_HOSTS: frozenset[str] = frozenset(
    {
        "youtube.com",
        "youtu.be",
        "vimeo.com",
        "linkedin.com",
        "medium.com",
        "github.com",
        "substack.com",
        "slideshare.net",
    }
)

VENDOR_URL_PATH_MARKERS: tuple[str, ...] = (
    "/case-study",
    "/case-studies",
    "/casestudy",
    "/customer-story",
    "/customer-stories",
    "/customers/",
    "/success-story",
    "/success-stories",
    "/webinar",
    "/webinars",
    "/deployment",
    "/deployments",
    "/use-case",
    "/use-cases",
    "/solution-brief",
)

VENDOR_TEXT_MARKERS: tuple[str, ...] = (
    "case study",
    "case studies",
    "customer story",
    "customer stories",
    "success story",
    "success stories",
    "solution brief",
    "customer spotlight",
    "customer showcase",
    "webinar",
    "on-demand webinar",
    "watch the webinar",
    "register for the webinar",
    "powered by",
    "joint solution",
    "partner spotlight",
)


def _resolve_domain(website: str | None, domain: str | None) -> str | None:
    """Extract a clean hostname from optional `domain` or `website` inputs."""
    candidate = domain or website
    if not candidate:
        return None
    normalized = candidate.strip()
    if "://" not in normalized:
        normalized = f"https://{normalized}"
    parsed = urlparse(normalized)
    host = (parsed.netloc or parsed.path).strip().lower()
    if host.startswith("www."):
        host = host[4:]
    return host or None


def _extract_company_query_expression(company_name: str) -> tuple[str, list[str]]:
    """Build a dynamic search expression combining full company name and parenthetical acronym."""
    acronyms = [
        match.strip()
        for match in re.findall(r"\(([^()]{2,20})\)", company_name)
        if match.strip()
    ]
    base_name = re.sub(r"\s*\([^()]*\)\s*", " ", company_name).strip()
    aliases: list[str] = []
    if base_name:
        aliases.append(base_name)
    for acronym in acronyms:
        if acronym not in aliases:
            aliases.append(acronym)

    if len(aliases) > 1:
        joined = " OR ".join(f'"{alias}"' for alias in aliases)
        return f"({joined})", aliases
    return f'"{aliases[0] if aliases else company_name}"', aliases or [company_name]


def _normalize_url(raw_url: str) -> str:
    """Normalize a URL so tracking params, scheme casing, `www.`, or trailing slashes deduplicate."""
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if netloc.endswith(":80") and scheme == "http":
        netloc = netloc[:-3]
    elif netloc.endswith(":443") and scheme == "https":
        netloc = netloc[:-4]

    path = parsed.path.rstrip("/")
    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_QUERY_PARAMS
    ]
    filtered_params.sort(key=lambda pair: (pair[0].lower(), pair[1]))
    query = urlencode(filtered_params)
    return urlunparse((scheme, netloc, path, "", query, ""))


def _parse_published_date(published_date: str | None) -> date | None:
    """Parse common ISO-8601 or RFC-2822 publication date strings into a `date`."""
    if not published_date:
        return None
    raw = published_date.strip()
    if not raw:
        return None

    iso_candidate = raw.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso_candidate).date()
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(raw[:32], fmt).date()
        except ValueError:
            continue

    try:
        return parsedate_to_datetime(raw).date()
    except (TypeError, ValueError):
        return None


def _is_recent_published_date(
    published_date: str | None, reference_date: date | None = None
) -> bool:
    """Return True only when `published_date` parses cleanly and falls within ~1 year."""
    parsed = _parse_published_date(published_date)
    if parsed is None:
        return False
    ref = reference_date or datetime.now(timezone.utc).date()
    age_days = (ref - parsed).days
    return -2 <= age_days <= 366


def _extract_host(raw_url: str) -> str:
    """Return normalized lowercase host without leading `www.`."""
    host = urlparse(raw_url.strip()).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _classify_source_credibility(
    url: str, title: str, snippet: str, effective_domain: str | None
) -> SourceCredibility:
    """Classify source credibility independently of publication date."""
    parsed = urlparse(url.strip())
    host = _extract_host(url)
    path = parsed.path.lower()
    title_and_url = f"{url} {title}".lower()
    all_text = f"{url} {title} {snippet}".lower()

    if effective_domain and (host == effective_domain or host.endswith(f".{effective_domain}")):
        return "company_or_ir"
    if any(
        token in title_and_url
        for token in (
            "investor",
            "sec.gov",
            "annual-report",
            "annual report",
            "20-f",
            "ir.",
        )
    ):
        return "company_or_ir"
    if (
        host.endswith(".gov")
        or ".gov." in host
        or ".gob." in host
        or any(
            token in title_and_url
            for token in (
                "regulator",
                "superintendencia",
                "ministry",
                "commission",
                "environmental authority",
            )
        )
    ):
        return "regulator"
    if (
        any(marker in path for marker in VENDOR_URL_PATH_MARKERS)
        or any(marker in all_text for marker in VENDOR_TEXT_MARKERS)
        or ("partner" in title_and_url and "case" in all_text)
    ):
        return "vendor_case_study"
    if any(
        token in title_and_url
        for token in (
            "reuters",
            "bloomberg",
            "mining.com",
            "businesswire",
            "prnewswire",
            "globenewswire",
            "newsroom",
            "press-release",
            "press release",
            "drone",
            "robotics",
            "automation",
        )
    ):
        return "credible_media_or_tech"
    return "unverified_web"


def _source_priority_score(credibility: SourceCredibility) -> int:
    """Numeric rank prioritizing official, regulatory, and credible tech/case-study sources."""
    ranks: dict[SourceCredibility, int] = {
        "company_or_ir": 4,
        "regulator": 3,
        "vendor_case_study": 2,
        "credible_media_or_tech": 2,
        "unverified_web": 1,
    }
    return ranks[credibility]


def _contains_any_term(text: str, terms: tuple[str, ...]) -> bool:
    """Case-insensitive word-boundary check for any term in `terms`."""
    for term in terms:
        if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.IGNORECASE):
            return True
    return False


def _classify_evidence(
    title: str,
    snippet: str,
    published_date: str | None,
    credibility: SourceCredibility,
) -> EvidenceClassification:
    """Classify retrieved evidence into confirmed, historical, vendor-reported, adjacent, or unverified."""
    text = f"{title} {snippet}"
    has_drone = _contains_any_term(text, DRONE_TERMS)
    has_inspection = _contains_any_term(text, INSPECTION_TERMS)
    has_deployment_language = _contains_any_term(text, DEPLOYMENT_CONFIRMATION_TERMS)

    if credibility == "vendor_case_study":
        if (has_drone and has_inspection) or has_deployment_language or _contains_any_term(
            text, DRONE_TERMS + INSPECTION_TERMS
        ):
            return "vendor_reported_deployment"
        if _contains_any_term(text, ADJACENT_TECH_TERMS):
            return "adjacent_technology"
        return "general_context"

    if has_drone and has_inspection:
        parsed_date = _parse_published_date(published_date)
        is_old_date = bool(
            parsed_date is not None and not _is_recent_published_date(published_date)
        )
        if is_old_date or _contains_any_term(text, HISTORICAL_MARKERS):
            return "historical_deployment"
        if credibility in ("company_or_ir", "regulator") or (
            credibility == "credible_media_or_tech" and has_deployment_language
        ):
            return "confirmed_deployment"
        return "unverified_possibility"

    if _contains_any_term(text, ADJACENT_TECH_TERMS):
        return "adjacent_technology"

    return "general_context"


def _build_search_queries(
    request: ResearchRequest, effective_domain: str | None
) -> list[tuple[ResearchCategory, str, str | None, str | None]]:
    """Build the three focused Stage 2 search queries dynamically from the request."""
    company_expr, _ = _extract_company_query_expression(request.company_name)
    domain_hint = f" {effective_domain}" if effective_domain else ""
    industry_hint = f" {request.industry}" if request.industry else ""
    country_hint = f" {request.country}" if request.country else ""

    profile_query = (
        f"{company_expr}{domain_hint}{industry_hint}{country_hint} company profile business operations"
    ).strip()

    developments_query = (
        f"{company_expr}{country_hint} recent news projects expansion announcements"
    ).strip()

    broadened_terms = (
        '("case study" OR deployment OR "autonomous inspection" OR drones '
        'OR "drone monitoring" OR "aerial inspection" OR "thermal inspection" '
        'OR "remote operations" OR teleoperation OR "mine-site automation" '
        'OR "digital transformation" OR partner OR integration OR "worker safety")'
    )
    use_case_hint = ""
    if request.use_case and request.use_case.lower() not in (
        "autonomous inspection",
        "drones",
        "drone monitoring",
        "aerial inspection",
        "thermal inspection",
        "remote operations",
        "teleoperation",
        "mine-site automation",
        "digital transformation",
        "worker safety",
    ):
        use_case_hint = f" {request.use_case}"

    use_case_query = f"{company_expr}{use_case_hint} {broadened_terms}".strip()

    return [
        ("company_profile", profile_query, None, None),
        ("recent_developments", developments_query, "news", "year"),
        ("use_case_initiatives", use_case_query, None, None),
    ]


def _build_implications(
    request: ResearchRequest, findings: list[ResearchFinding]
) -> list[SalesImplication]:
    """Generate non-factual discovery hypotheses preserving deployment vs. lead-requirement boundaries."""
    implications: list[SalesImplication] = []
    by_category: dict[ResearchCategory, list[ResearchFinding]] = {
        "company_profile": [],
        "recent_developments": [],
        "use_case_initiatives": [],
    }
    for finding in findings:
        by_category[finding.category].append(finding)

    inbound_req_note = (
        f" Keep this separate from the inbound lead's stated requirement ({request.use_case})."
        if request.use_case
        else ""
    )

    if by_category["company_profile"]:
        urls = list(dict.fromkeys(item.source_url for item in by_category["company_profile"]))
        implications.append(
            SalesImplication(
                observation=(
                    f"Public search results describe {request.company_name}'s business profile and operations."
                ),
                possible_implication=(
                    "Possible discovery angle to validate: Confirm which operating sites, asset classes, "
                    f"or divisions match the inbound inquiry scope.{inbound_req_note}"
                ),
                supporting_source_urls=urls,
            )
        )

    if by_category["recent_developments"]:
        urls = list(dict.fromkeys(item.source_url for item in by_category["recent_developments"]))
        implications.append(
            SalesImplication(
                observation=(
                    f"Dated recent announcements or project updates (within the past year) were retrieved for {request.company_name}."
                ),
                possible_implication=(
                    "Possible discovery angle to validate: Ask whether these recent developments create "
                    "near-term operational targets, expansion timelines, or budget windows."
                ),
                supporting_source_urls=urls,
            )
        )

    confirmed = [f for f in findings if f.evidence_classification == "confirmed_deployment"]
    vendor_reported = [
        f for f in findings if f.evidence_classification == "vendor_reported_deployment"
    ]
    historical = [f for f in findings if f.evidence_classification == "historical_deployment"]
    adjacent = [f for f in findings if f.evidence_classification == "adjacent_technology"]
    unverified_possibilities = [
        f for f in findings if f.evidence_classification == "unverified_possibility"
    ]

    if confirmed:
        urls = list(dict.fromkeys(item.source_url for item in confirmed))
        implications.append(
            SalesImplication(
                observation=(
                    f"Retrieved company, regulatory, or corroborated sources indicate an existing drone/aerial "
                    f"inspection deployment at {request.company_name}."
                ),
                possible_implication=(
                    "Possible discovery angle to validate: Clarify how the existing deployment operates today "
                    "and how it differs from—or connects to—the new inbound lead's stated requirements."
                    f"{inbound_req_note}"
                ),
                supporting_source_urls=urls,
            )
        )

    if vendor_reported:
        urls = list(dict.fromkeys(item.source_url for item in vendor_reported))
        vendor_hosts = sorted(
            {
                _extract_host(item.source_url)
                for item in vendor_reported
                if _extract_host(item.source_url)
            }
        )
        if len(vendor_reported) > 1 and len(vendor_hosts) == 1:
            observation = (
                f"Multiple pages from the same vendor ({vendor_hosts[0]}) describe a vendor-reported "
                f"existing deployment at {request.company_name}; multiple pages from one vendor do not "
                "provide independent third-party corroboration."
            )
        else:
            observation = (
                f"A vendor-published webinar, case study, or deployment page describes a vendor-reported "
                f"existing deployment at {request.company_name}; this is not independent third-party verification."
            )
        implications.append(
            SalesImplication(
                observation=observation,
                possible_implication=(
                    f"Possible discovery angle to validate: Verify directly with {request.company_name} whether "
                    "this vendor-reported existing deployment is currently active, which sites it covers, "
                    "and how it relates to the inbound lead's stated requirements."
                ),
                supporting_source_urls=urls,
            )
        )

    if historical:
        urls = list(dict.fromkeys(item.source_url for item in historical))
        implications.append(
            SalesImplication(
                observation=(
                    f"Retrieved source(s) describe a historical or older drone inspection initiative at {request.company_name} "
                    "rather than a confirmed current deployment."
                ),
                possible_implication=(
                    "Possible discovery angle to validate: Ask whether the earlier initiative moved into "
                    "production, was discontinued, or informs the current evaluation."
                ),
                supporting_source_urls=urls,
            )
        )

    if not confirmed and not vendor_reported and not historical:
        if adjacent:
            urls = list(dict.fromkeys(item.source_url for item in adjacent))
            implications.append(
                SalesImplication(
                    observation=(
                        f"Retrieved sources reference adjacent operational or safety technologies (not confirmed "
                        f"drone inspection deployments) at {request.company_name}."
                    ),
                    possible_implication=(
                        f"Possible discovery angle to validate: Do not assume drone inspection is already deployed "
                        f"or absent; ask whether {request.company_name} evaluates autonomous drones alongside its "
                        "teleoperation, automation, or worker-safety initiatives."
                    ),
                    supporting_source_urls=urls,
                )
            )
        elif unverified_possibilities:
            urls = list(dict.fromkeys(item.source_url for item in unverified_possibilities))
            implications.append(
                SalesImplication(
                    observation=(
                        f"Retrieved source(s) mention unverified drone or inspection possibilities at {request.company_name} "
                        "without confirming an active deployment."
                    ),
                    possible_implication=(
                        "Possible discovery angle to validate: Clarify whether these references reflect active "
                        "operations or exploratory discussions."
                    ),
                    supporting_source_urls=urls,
                )
            )
        elif by_category["use_case_initiatives"]:
            urls = list(
                dict.fromkeys(item.source_url for item in by_category["use_case_initiatives"])
            )
            topic = request.use_case or "operational automation"
            implications.append(
                SalesImplication(
                    observation=(
                        f"Retrieved sources mention general operational initiatives potentially related to {topic}, "
                        "without confirming drone inspection deployments."
                    ),
                    possible_implication=(
                        "Possible discovery angle to validate: Check whether existing initiatives involve "
                        "internal teams, hardware standards, or incumbent partners."
                    ),
                    supporting_source_urls=urls,
                )
            )

    return implications


def _collect_unknowns(
    request: ResearchRequest,
    executions: list[SearchExecutionSummary],
    findings: list[ResearchFinding],
    recent_news_verified: bool,
) -> list[str]:
    """Identify unverified areas without making unsupported negative claims."""
    unknowns: list[str] = []

    if not request.website and not request.domain:
        unknowns.append("Company website or domain was not provided.")
    if not request.industry:
        unknowns.append("Company industry was not provided.")
    if not request.country:
        unknowns.append("Company country/region was not provided.")
    if not request.use_case:
        unknowns.append("Specific target use case was not provided.")

    category_labels: dict[ResearchCategory, str] = {
        "company_profile": "Company profile and operations",
        "recent_developments": "Recent developments, projects, or announcements",
        "use_case_initiatives": "Use-case-relevant company initiatives",
    }
    incomplete_coverage = False
    for execution in executions:
        label = category_labels[execution.category]
        if execution.status == "error":
            incomplete_coverage = True
            unknowns.append(f"{label} could not be retrieved due to a search error.")
        elif execution.category == "recent_developments" and not recent_news_verified:
            incomplete_coverage = True
            unknowns.append(
                "Recent developments could not be verified (no dated results within the past year were found)."
            )
        elif execution.status == "empty":
            incomplete_coverage = True
            unknowns.append(f"No public search results were returned for: {label}.")

    has_independent_confirmed_drone = any(
        item.evidence_classification == "confirmed_deployment" for item in findings
    )
    has_vendor_case_study = any(
        item.evidence_classification == "vendor_reported_deployment" for item in findings
    )
    if has_vendor_case_study and not has_independent_confirmed_drone:
        vendor_reported_items = [
            item
            for item in findings
            if item.evidence_classification == "vendor_reported_deployment"
        ]
        vendor_hosts = {
            _extract_host(item.source_url)
            for item in vendor_reported_items
            if _extract_host(item.source_url)
        }
        same_vendor_note = (
            f" Multiple pages from the same vendor ({next(iter(vendor_hosts))}) do not count as independent corroboration."
            if len(vendor_reported_items) > 1 and len(vendor_hosts) == 1
            else ""
        )
        unknowns.append(
            f"Drone inspection references for {request.company_name} currently rely on vendor-reported "
            f"webinar, case-study, or deployment sources without independent third-party verification.{same_vendor_note}"
        )
    elif not has_independent_confirmed_drone:
        coverage_note = (
            "Search coverage was incomplete in this run; "
            if incomplete_coverage
            else ""
        )
        unknowns.append(
            f"{coverage_note}No retrieved public source confirms active drone inspection deployments at "
            f"{request.company_name}; absence of retrieved results does not mean no deployment exists, "
            "and adjacent automation or safety initiatives do not establish drone usage."
        )

    undated_count = sum(1 for item in findings if item.date_status == "unknown")
    if undated_count:
        unknowns.append(
            f"Publication dates were unknown or unavailable for {undated_count} retrieved source(s)."
        )

    unknowns.append(
        "Internal technology stack, approved budgets, strategic priorities, and decision-maker identities "
        "remain unconfirmed without direct customer discovery."
    )
    return unknowns


def _build_summary(
    request: ResearchRequest,
    status: str,
    findings: list[ResearchFinding],
    sources: list[SourceRecord],
    errors: list[str],
    recent_news_verified: bool,
) -> str:
    """Build a concise, factual summary of what was retrieved vs. unconfirmed."""
    if status == "failed":
        reason = errors[0] if errors else "Web search failed."
        return (
            f"Account research for {request.company_name} could not retrieve external sources ({reason}). "
            "No company facts or absence of deployments were inferred."
        )
    if status == "no_results":
        extra = (
            " Recent developments could not be verified."
            if not recent_news_verified
            else ""
        )
        return (
            f"Completed 3 focused searches for {request.company_name}, but no verified results were returned.{extra} "
            "External account details remain unverified (not confirmed absent)."
        )
    prefix = (
        f"Partially completed account research for {request.company_name}"
        if status == "partial"
        else f"Completed account research for {request.company_name}"
    )
    recent_note = (
        ""
        if recent_news_verified
        else " Recent developments could not be verified from dated news sources."
    )
    return (
        f"{prefix}: collected {len(findings)} deduplicated sourced finding(s) across {len(sources)} source record(s)."
        f"{recent_note} Sourced snippets, credibility, date status, and sales implications are kept separate."
    )


def _propagate_vendor_host_credibility(
    sources: list[SourceRecord],
    findings: list[ResearchFinding],
) -> None:
    """Ensure sibling pages from the same vendor host stay `vendor_case_study`."""
    vendor_hosts = {
        _extract_host(source.url)
        for source in sources
        if source.source_credibility == "vendor_case_study"
    } - SHARED_PLATFORM_HOSTS - {""}
    if not vendor_hosts:
        return

    for source in sources:
        if (
            _extract_host(source.url) in vendor_hosts
            and source.source_credibility not in ("company_or_ir", "regulator")
        ):
            source.source_credibility = "vendor_case_study"

    for finding in findings:
        if (
            _extract_host(finding.source_url) in vendor_hosts
            and finding.source_credibility not in ("company_or_ir", "regulator")
        ):
            finding.source_credibility = "vendor_case_study"
            finding.evidence_classification = _classify_evidence(
                finding.source_title,
                finding.evidence_snippet,
                finding.published_date,
                "vendor_case_study",
            )


class AccountResearchAgent:
    """Independently testable Stage 2 account research agent."""

    def __init__(
        self,
        search_service: SearchService,
        max_results_per_query: int = 5,
    ) -> None:
        self._search_service = search_service
        self._max_results_per_query = max_results_per_query

    async def _run_search(
        self,
        category: ResearchCategory,
        query: str,
        topic: str | None = None,
        time_range: str | None = None,
    ) -> tuple[ResearchCategory, str, list[dict[str, Any]], str | None]:
        """Run one search query and capture configuration/runtime errors safely."""
        try:
            results = await self._search_service.search(
                query=query,
                max_results=self._max_results_per_query,
                topic=topic,
                time_range=time_range,
            )
            return category, query, results, None
        except (SearchConfigurationError, SearchServiceError) as exc:
            return category, query, [], str(exc)
        except Exception:
            return category, query, [], "Unexpected error while executing web search."

    async def research(self, request: ResearchRequest) -> ResearchResponse:
        """Execute three focused web searches and return structured, source-backed findings."""
        effective_domain = _resolve_domain(request.website, request.domain)
        planned_queries = _build_search_queries(request, effective_domain)

        raw_outcomes = await asyncio.gather(
            *(
                self._run_search(category, query, topic=topic, time_range=time_range)
                for category, query, topic, time_range in planned_queries
            )
        )

        executions: list[SearchExecutionSummary] = []
        findings: list[ResearchFinding] = []
        sources: list[SourceRecord] = []
        errors: list[str] = []
        seen_normalized_urls: set[str] = set()
        source_counter = 1
        recent_news_verified = False

        for category, query, items, error_message in raw_outcomes:
            if error_message is not None:
                if error_message not in errors:
                    errors.append(error_message)
                executions.append(
                    SearchExecutionSummary(
                        category=category,
                        query=query,
                        status="error",
                        result_count=0,
                        error=error_message,
                    )
                )
                continue

            valid_items = [
                item
                for item in items
                if isinstance(item, dict)
                and str(item.get("url") or "").strip()
                and str(item.get("title") or "").strip()
            ]

            if category == "recent_developments":
                valid_items = [
                    item
                    for item in valid_items
                    if _is_recent_published_date(
                        str(item.get("published_date") or item.get("publishedDate") or "").strip()
                        or None
                    )
                ]
                recent_news_verified = bool(valid_items)

            # Prioritize company, IR, regulator, and credible tech/case-study sources.
            prioritized_items = [
                item
                for _, item in sorted(
                    enumerate(valid_items),
                    key=lambda pair: (
                        -_source_priority_score(
                            _classify_source_credibility(
                                str(pair[1]["url"]),
                                str(pair[1]["title"]),
                                str(pair[1].get("content") or pair[1].get("snippet") or ""),
                                effective_domain,
                            )
                        ),
                        pair[0],
                    ),
                )
            ]

            if not prioritized_items:
                executions.append(
                    SearchExecutionSummary(
                        category=category,
                        query=query,
                        status="empty",
                        result_count=0,
                    )
                )
                continue

            added_in_category = 0
            for item in prioritized_items:
                url = str(item["url"]).strip()
                norm_url = _normalize_url(url)
                if not norm_url or norm_url in seen_normalized_urls:
                    continue
                seen_normalized_urls.add(norm_url)

                title = str(item["title"]).strip()
                snippet = str(item.get("content") or item.get("snippet") or "").strip()
                published_raw = item.get("published_date") or item.get("publishedDate")
                published_date = str(published_raw).strip() if published_raw else None
                date_status = "dated" if _parse_published_date(published_date) else "unknown"
                credibility = _classify_source_credibility(
                    url, title, snippet, effective_domain
                )
                classification = _classify_evidence(
                    title, snippet, published_date, credibility
                )

                sources.append(
                    SourceRecord(
                        source_id=f"S{source_counter}",
                        category=category,
                        query=query,
                        title=title,
                        url=url,
                        snippet=snippet,
                        published_date=published_date,
                        date_status=date_status,
                        source_credibility=credibility,
                    )
                )
                source_counter += 1
                added_in_category += 1

                finding_text = (
                    f"{title}: {snippet}"
                    if snippet
                    else f"{title} (no text snippet returned by search provider)."
                )
                findings.append(
                    ResearchFinding(
                        category=category,
                        finding=finding_text,
                        evidence_snippet=snippet,
                        source_title=title,
                        source_url=url,
                        published_date=published_date,
                        date_status=date_status,
                        source_credibility=credibility,
                        evidence_classification=classification,
                    )
                )

            executions.append(
                SearchExecutionSummary(
                    category=category,
                    query=query,
                    status="success" if added_in_category > 0 else "empty",
                    result_count=added_in_category,
                )
            )

        _propagate_vendor_host_credibility(sources, findings)

        error_count = sum(1 for item in executions if item.status == "error")
        if error_count == len(executions):
            research_status = "failed"
        elif error_count > 0:
            research_status = "partial"
        elif not findings:
            research_status = "no_results"
        else:
            research_status = "completed"

        implications = _build_implications(request, findings)
        unknowns = _collect_unknowns(request, executions, findings, recent_news_verified)
        summary = _build_summary(
            request, research_status, findings, sources, errors, recent_news_verified
        )

        return ResearchResponse(
            company_name=request.company_name,
            website=request.website,
            domain=effective_domain,
            industry=request.industry,
            country=request.country,
            use_case=request.use_case,
            research_status=research_status,
            search_executions=executions,
            sourced_findings=findings,
            sources=sources,
            possible_sales_implications=implications,
            unknown_information=unknowns,
            errors=errors,
            research_summary=summary,
        )


async def research_account(
    request: ResearchRequest,
    search_service: SearchService,
    max_results_per_query: int = 5,
) -> ResearchResponse:
    """Convenience helper to execute Stage 2 account research."""
    return await AccountResearchAgent(
        search_service=search_service,
        max_results_per_query=max_results_per_query,
    ).research(request)
