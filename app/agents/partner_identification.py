"""Stage 5: Evidence-grounded ecosystem partner identification agent.

Runs three focused web searches via the injected `SearchService` protocol:
1. Regional drone deployment and implementation integrators.
2. Industry-specific inspection and operational service providers.
3. Relevant technology, hardware, software, and data-integration partners.

Design principles:
- Reuses `SearchService` / `TavilySearchService` with zero extra dependencies.
- Evaluates candidates using transparent weighted scoring (0-100):
  - Geographic suitability (0-25)
  - Relevant technical capabilities (0-30)
  - Industry and use-case experience (0-30)
  - Evidence quality (0-15)
- Strictly distinguishes `existing_documented_partner` (only when a source explicitly
  documents an existing FlytBase partnership) from `potential_partner`.
- Never invents certifications, locations, customer deployments, or integrations.
- Deduplicates companies across search results and excludes irrelevant results rather
  than padding up to `top_k`.
"""

from __future__ import annotations

import asyncio
from datetime import date
from email.utils import parsedate_to_datetime
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.models.schemas import (
    LeadQualificationRequest,
    PartnerCandidate,
    PartnerEvidenceClassification,
    PartnerIdentificationRequest,
    PartnerIdentificationResponse,
    PartnerSearchCategory,
    PartnerSearchExecutionSummary,
    PartnerSourceRecord,
    ResearchResponse,
)
from app.services.search_service import (
    SearchConfigurationError,
    SearchService,
    SearchServiceError,
)

MIN_PARTNER_RELEVANCE_SCORE = 25

SCORING_NOTE = (
    "Relevance scores (0-100) reflect deterministic evidence overlap across geography, "
    "technical capabilities, industry/use-case experience, and source quality; they do not "
    "indicate formal FlytBase certification or guaranteed delivery capability."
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

_THIRD_PARTY_HOSTS: frozenset[str] = frozenset(
    {
        "flytbase.com",
        "linkedin.com",
        "youtube.com",
        "youtu.be",
        "vimeo.com",
        "medium.com",
        "github.com",
        "substack.com",
        "slideshare.net",
        "wikipedia.org",
        "reuters.com",
        "bloomberg.com",
        "businesswire.com",
        "prnewswire.com",
        "globenewswire.com",
        "mining.com",
        "dronelife.com",
        "commercialuavnews.com",
        "uavcoach.com",
    }
)

_LEGAL_SUFFIXES: frozenset[str] = frozenset(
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
        "spa",
        "gmbh",
        "ag",
        "sl",
        "bv",
    }
)

_GENERIC_LISTICLE_PREFIXES: tuple[str, ...] = (
    "top 5 ",
    "top 10 ",
    "top 15 ",
    "top 20 ",
    "best 10 ",
    "what is ",
    "how to ",
    "guide to ",
    "list of ",
)

_COUNTRY_ALIASES: dict[str, tuple[str, ...]] = {
    "chile": ("chile", "santiago", "atacama", "antofagasta"),
    "peru": ("peru", "lima", "arequipa", "quellaveco"),
    "united states": ("united states", "usa", "u.s.", "u.s.a.", "texas", "california", "houston", "north america"),
    "canada": ("canada", "toronto", "vancouver", "calgary", "north america"),
    "germany": ("germany", "deutschland", "berlin", "munich", "frankfurt", "hamburg"),
    "united kingdom": ("united kingdom", "uk", "britain", "london", "england", "scotland"),
    "australia": ("australia", "perth", "sydney", "melbourne", "brisbane"),
    "india": ("india", "bengaluru", "bangalore", "mumbai", "pune", "delhi"),
    "brazil": ("brazil", "brasil", "sao paulo"),
    "mexico": ("mexico", "monterrey", "mexico city"),
}

_REGION_BY_COUNTRY: dict[str, tuple[str, ...]] = {
    "chile": ("latin america", "latam", "south america"),
    "peru": ("latin america", "latam", "south america"),
    "brazil": ("latin america", "latam", "south america"),
    "mexico": ("latin america", "latam"),
    "united states": ("north america",),
    "canada": ("north america",),
    "germany": ("europe", "eu", "emea"),
    "united kingdom": ("europe", "emea"),
}

_CCTLD_COUNTRIES: dict[str, str] = {
    ".cl": "Chile",
    ".pe": "Peru",
    ".de": "Germany",
    ".uk": "United Kingdom",
    ".au": "Australia",
    ".ca": "Canada",
    ".br": "Brazil",
    ".mx": "Mexico",
    ".in": "India",
}

_CAPABILITY_LABELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("DJI Dock 2 deployment", ("dji dock 2", "dock 2")),
    ("Autonomous drone-in-a-box / docking systems", ("drone dock", "drone docks", "docking station", "drone-in-a-box", "dji dock")),
    ("Thermal imaging / thermography", ("thermal", "thermography", "infrared", "ir inspection")),
    ("Autonomous drone deployment & integration", ("autonomous drone", "autonomous flight", "system integration", "systems integrator", "integrator", "deployment")),
    ("Aerial inspection & monitoring", ("aerial inspection", "drone inspection", "remote monitoring", "monitoring")),
    ("Surveying & topographical mapping", ("surveying", "mapping", "topographical", "photogrammetry", "lidar")),
    ("BVLOS operations & regulatory support", ("bvlos", "beyond visual line of sight")),
    ("Cloud, API & data platform integration", ("azure", "data lake", "api integration", "cloud", "gis", "erp", "scada")),
    ("AI / machine-learning defect analytics", ("machine learning", "machine-learning", "defect detection", "anomaly detection", "computer vision")),
)

_INDUSTRY_LABELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Mining", ("mining", "mine", "mines", "lithium", "copper", "quarry", "ore", "leaching")),
    ("Energy & Utilities", ("energy", "utilities", "utility", "substation", "grid", "power line", "powerline")),
    ("Solar Energy", ("solar", "photovoltaic", "pv")),
    ("Rail Transportation", ("rail", "railway", "railroad", "rail-yard", "railyard")),
    ("Oil & Gas", ("oil", "gas", "refinery", "pipeline", "offshore")),
    ("Security & Perimeter Operations", ("perimeter", "security patrol", "surveillance")),
    ("Maritime & Ports", ("port", "ports", "maritime", "terminal")),
)

_TECH_QUERY_KEYWORDS: tuple[str, ...] = (
    "thermal",
    "thermography",
    "bvlos",
    "azure",
    "aws",
    "api",
    "gis",
    "lidar",
    "photogrammetry",
    "rtsp",
    "soc 2",
    "dji dock",
    "docking",
)

_PARTNERSHIP_POSITIVE_MARKERS: tuple[str, ...] = (
    "flytbase partner",
    "flytbase ecosystem partner",
    "official flytbase partner",
    "certified flytbase partner",
    "flytbase reseller",
    "flytbase integrator",
    "partnered with flytbase",
    "partnership with flytbase",
    "implementation partner",
    "deployment with",
    "flytbase deployment",
)

_PARTNERSHIP_NEGATION_MARKERS: tuple[str, ...] = (
    "not a flytbase partner",
    "not partnered with flytbase",
    "no flytbase partnership",
    "unverified partnership",
)


def _append_unique(items: list[str], value: str) -> None:
    cleaned = value.strip()
    if cleaned and cleaned not in items:
        items.append(cleaned)


def _contains_term(text: str, term: str) -> bool:
    return bool(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.IGNORECASE))


def _matching_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if _contains_term(text, term)]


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


def _extract_host(raw_url: str) -> str:
    host = urlparse(raw_url.strip()).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _is_third_party_host(host: str) -> bool:
    if not host:
        return True
    return any(host == tp or host.endswith(f".{tp}") for tp in _THIRD_PARTY_HOSTS)


def _parse_date(published_date: str | None) -> date | None:
    if not published_date:
        return None
    raw = published_date.strip()
    if not raw:
        return None
    iso_candidate = raw[:10]
    try:
        return date.fromisoformat(iso_candidate)
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(raw).date()
    except (TypeError, ValueError):
        return None


def _normalize_company_key(name: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", name.lower())
    filtered = [tok for tok in tokens if tok not in _LEGAL_SUFFIXES]
    return "".join(filtered) or "".join(tokens)


def _lead_self_tokens(
    lead: LeadQualificationRequest, research: ResearchResponse | None
) -> tuple[set[str], set[str]]:
    """Collect lead company names and domains so the prospect itself is excluded as a partner."""
    name_keys: set[str] = set()
    domains: set[str] = set()
    for name in (lead.company_name, research.company_name if research else None):
        if name:
            name_keys.add(_normalize_company_key(name))
            # Handle parenthetical acronyms such as "(SQM)"
            for acro in re.findall(r"\(([A-Za-z0-9]{2,10})\)", name):
                name_keys.add(acro.lower())
    if lead.email and "@" in lead.email:
        domains.add(lead.email.split("@", 1)[1].strip().lower())
    if research and research.domain:
        domains.add(research.domain.strip().lower())
    return {k for k in name_keys if k}, {d for d in domains if d}


def _extract_partner_name(title: str, snippet: str, url: str) -> str | None:
    """Extract a clean partner organization name from a search result without inventing names."""
    lower_title = title.strip().lower()
    if any(lower_title.startswith(prefix) for prefix in _GENERIC_LISTICLE_PREFIXES):
        return None

    host = _extract_host(url)
    is_third_party = _is_third_party_host(host)
    if is_third_party:
        # On vendor/news/shared pages, look for explicitly named partner entities.
        explicit_patterns = (
            r"(?:implementation|deployment|ecosystem|official|certified|flytbase)\s+partner\s+([A-Z][A-Za-z0-9&-]+(?:\s+(?!and\b|for\b|in\b|with\b|using\b|FlytBase\b)[A-Z0-9][A-Za-z0-9&-]*){0,3})",
            r"(?:partnered with|deployment with|in partnership with|webinar with)\s+([A-Z][A-Za-z0-9&-]+(?:\s+(?!and\b|for\b|in\b|with\b|using\b|FlytBase\b)[A-Z0-9][A-Za-z0-9&-]*){0,3})",
            r"^([A-Z][A-Za-z0-9&-]+(?:\s+[A-Z0-9][A-Za-z0-9&-]*){0,3})\s*[-–—|:]\s*(?:FlytBase|Partner)",
        )
        for source_text in (title, snippet):
            for pattern in explicit_patterns:
                match = re.search(pattern, source_text)
                if match:
                    candidate = match.group(1).strip(" .,:;-|")
                    if candidate and candidate.lower() not in {"flytbase", "drone", "drones"}:
                        return candidate

        parsed_path = urlparse(url).path.strip("/").lower()
        if host == "flytbase.com" and parsed_path.startswith("partners/"):
            slug = parsed_path.split("/", 1)[1].split("/")[0]
            if slug:
                return " ".join(part.capitalize() for part in slug.split("-") if part)

        return None

    # Own-domain result: extract organization name from title prefix before separator.
    cleaned_title = re.split(r"\s*[|—–:]\s*|\s+-\s+|,\s+", title.strip(), maxsplit=1)[0].strip()
    generic_titles = {"home", "about", "about us", "services", "solutions", "contact", "blog"}
    if cleaned_title and cleaned_title.lower() not in generic_titles and len(cleaned_title) <= 60:
        return cleaned_title

    domain_root = host.split(".")[0]
    if domain_root and len(domain_root) >= 2:
        return domain_root.capitalize()
    return None


def _extract_location(text: str, host: str) -> str | None:
    """Extract location only when supported by explicit text or ccTLD."""
    lower = text.lower()
    for canonical, aliases in (
        ("Chile", _COUNTRY_ALIASES["chile"]),
        ("Peru", _COUNTRY_ALIASES["peru"]),
        ("United States", _COUNTRY_ALIASES["united states"]),
        ("Canada", _COUNTRY_ALIASES["canada"]),
        ("Germany", _COUNTRY_ALIASES["germany"]),
        ("United Kingdom", _COUNTRY_ALIASES["united kingdom"]),
        ("Australia", _COUNTRY_ALIASES["australia"]),
        ("India", _COUNTRY_ALIASES["india"]),
        ("Brazil", _COUNTRY_ALIASES["brazil"]),
        ("Mexico", _COUNTRY_ALIASES["mexico"]),
    ):
        if any(_contains_term(lower, alias.strip()) for alias in aliases):
            return canonical

    for region_label in ("Latin America", "LATAM", "South America", "North America", "Europe", "EMEA"):
        if _contains_term(lower, region_label.lower()):
            return region_label

    for tld, country in _CCTLD_COUNTRIES.items():
        if host.endswith(tld):
            return f"{country} (domain {tld})"
    return None


def _extract_capabilities(text: str) -> list[str]:
    found: list[str] = []
    for label, terms in _CAPABILITY_LABELS:
        if _matching_terms(text, terms):
            _append_unique(found, label)
    return found


def _extract_industries(text: str) -> list[str]:
    found: list[str] = []
    for label, terms in _INDUSTRY_LABELS:
        if _matching_terms(text, terms):
            _append_unique(found, label)
    return found


def _is_existing_flytbase_partner(text: str, urls: list[str]) -> bool:
    """Return True ONLY when a source explicitly documents an existing FlytBase partnership."""
    lower = text.lower()
    if any(neg in lower for neg in _PARTNERSHIP_NEGATION_MARKERS):
        return False

    has_flytbase_url_partner = any(
        "flytbase.com/partners/" in url.lower() for url in urls
    )
    if has_flytbase_url_partner:
        return True

    if "flytbase" not in lower:
        return False

    return any(marker in lower for marker in _PARTNERSHIP_POSITIVE_MARKERS)


def _build_partner_queries(
    lead: LeadQualificationRequest,
    research: ResearchResponse | None,
) -> list[tuple[PartnerSearchCategory, str]]:
    """Build three dynamic partner-discovery queries from lead and research context."""
    country = lead.country or (research.country if research else None)
    industry = lead.industry or (research.industry if research else None)
    use_case = lead.use_case or (research.use_case if research else None)
    hardware = lead.hardware_platform

    context_blob = " ".join(
        part
        for part in [
            lead.message or "",
            use_case or "",
            hardware or "",
            *(f.evidence_snippet for f in (research.sourced_findings if research else [])),
        ]
        if part
    )
    tech_hints = [
        kw for kw in _TECH_QUERY_KEYWORDS if _contains_term(context_blob, kw)
    ][:3]

    # 1. Regional drone deployment and implementation integrators
    q1_parts = [
        country or "",
        f'"{hardware}"' if hardware else "",
        use_case or "",
        "drone deployment implementation integrator FlytBase partner",
    ]
    q1 = " ".join(part for part in q1_parts if part).strip()

    # 2. Industry-specific inspection and operational service providers
    q2_parts = [
        industry or "",
        country or "",
        use_case or "",
        "drone inspection operational service provider",
    ]
    q2 = " ".join(part for part in q2_parts if part).strip()

    # 3. Technology, hardware, software, and data-integration partners
    q3_parts = [
        f'"{hardware}"' if hardware else "",
        " ".join(tech_hints),
        use_case or "",
        industry or "",
        "drone hardware software data integration partner",
    ]
    q3 = " ".join(part for part in q3_parts if part).strip()

    return [
        ("regional_integrators", q1),
        ("industry_service_providers", q2),
        ("technology_partners", q3),
    ]


def _score_candidate(
    *,
    lead: LeadQualificationRequest,
    research: ResearchResponse | None,
    combined_text: str,
    own_host: str,
    location: str | None,
    capabilities: list[str],
    industries: list[str],
    has_own_domain: bool,
    has_dated_source: bool,
    classification: PartnerEvidenceClassification,
) -> tuple[int, list[str], bool]:
    """Compute transparent 0-100 weighted relevance score across 4 dimensions."""
    reasons: list[str] = []
    target_country = (lead.country or (research.country if research else None) or "").strip()
    target_industry = (lead.industry or (research.industry if research else None) or "").strip()
    target_use_case = (lead.use_case or (research.use_case if research else None) or "").strip()
    target_tech_text = " ".join(
        part
        for part in (lead.hardware_platform, lead.use_case, lead.message)
        if part
    )

    # 1. Geographic suitability (0-25)
    geo_pts = 0
    if target_country:
        country_key = target_country.lower()
        country_aliases = _COUNTRY_ALIASES.get(country_key, (country_key,))
        region_aliases = _REGION_BY_COUNTRY.get(country_key, ())
        matched_country_cctld = any(
            own_host.endswith(tld) and country_name.lower() == country_key
            for tld, country_name in _CCTLD_COUNTRIES.items()
        )
        if _matching_terms(combined_text, country_aliases) or matched_country_cctld:
            geo_pts = 25
            reasons.append(f"Geographic match: evidence supports presence in {location or target_country}.")
        elif region_aliases and _matching_terms(combined_text, region_aliases):
            geo_pts = 15
            reasons.append(f"Regional match: evidence supports regional coverage relevant to {target_country}.")

    # 2. Relevant technical capabilities (0-30)
    tech_pts = 0
    if lead.hardware_platform and _contains_term(combined_text, lead.hardware_platform):
        tech_pts += 15
        reasons.append(f"Hardware compatibility: explicitly references {lead.hardware_platform}.")
    elif _matching_terms(target_tech_text, ("dock", "dji dock", "docking")) and _matching_terms(
        combined_text, ("dock", "dji dock", "docking", "drone-in-a-box")
    ):
        tech_pts += 10
        reasons.append("Hardware compatibility: supports autonomous drone docking systems.")

    lead_tech_terms = [
        kw for kw in _TECH_QUERY_KEYWORDS if _contains_term(target_tech_text, kw)
    ]
    matched_tech_terms = [kw for kw in lead_tech_terms if _contains_term(combined_text, kw)]
    if matched_tech_terms:
        tech_pts += min(15, 7 * len(matched_tech_terms))
        reasons.append(f"Technical capability match: {', '.join(matched_tech_terms)}.")
    elif capabilities and not target_tech_text:
        tech_pts += 5
    tech_pts = min(30, tech_pts)

    # 3. Industry and use-case experience (0-30)
    ind_pts = 0
    if target_industry:
        target_ind_tokens = [
            tok for tok in re.findall(r"[a-z0-9]+", target_industry.lower())
            if len(tok) >= 4 and tok not in {"services", "industry", "operations"}
        ]
        matched_ind_tokens = [tok for tok in target_ind_tokens if _contains_term(combined_text, tok)]
        if matched_ind_tokens:
            ind_pts += 15
            reasons.append(
                f"Industry experience: aligns with {target_industry} ({', '.join(matched_ind_tokens)})."
            )

    if target_use_case:
        uc_tokens = [
            tok for tok in re.findall(r"[a-z0-9]+", target_use_case.lower())
            if len(tok) >= 4 and tok not in {"for", "with", "and", "sites", "site", "operations"}
        ]
        matched_uc = [tok for tok in set(uc_tokens) if _contains_term(combined_text, tok)]
        if matched_uc:
            uc_award = min(15, 6 * len(matched_uc))
            ind_pts += uc_award
            reasons.append(f"Use-case overlap: {', '.join(sorted(matched_uc)[:4])}.")
    elif industries:
        ind_pts += 5
    ind_pts = min(30, ind_pts)

    # 4. Evidence quality (0-15)
    if classification == "existing_documented_partner":
        ev_pts = 15
        reasons.append("Existing partnership: source explicitly documents a FlytBase partnership.")
    elif has_own_domain and has_dated_source:
        ev_pts = 12
    elif has_own_domain:
        ev_pts = 10
    elif combined_text.strip():
        ev_pts = 8
    else:
        ev_pts = 4

    has_domain_or_partner_signal = (
        geo_pts > 0 or tech_pts >= 7 or ind_pts >= 10 or classification == "existing_documented_partner"
    )
    total_score = min(100, geo_pts + tech_pts + ind_pts + ev_pts)
    return total_score, reasons, has_domain_or_partner_signal


class PartnerIdentificationAgent:
    """Independently testable Stage 5 ecosystem partner identification agent."""

    def __init__(
        self,
        search_service: SearchService,
        max_results_per_query: int = 5,
    ) -> None:
        self._search_service = search_service
        self._max_results_per_query = max(1, min(10, max_results_per_query))

    async def _run_search(
        self, category: PartnerSearchCategory, query: str
    ) -> tuple[PartnerSearchCategory, str, list[dict[str, Any]], str | None]:
        """Run one search query safely without exposing secrets in errors."""
        try:
            results = await self._search_service.search(
                query=query,
                max_results=self._max_results_per_query,
            )
            return category, query, results, None
        except (SearchConfigurationError, SearchServiceError) as exc:
            return category, query, [], str(exc)
        except Exception:
            return category, query, [], "Unexpected error while executing partner web search."

    async def identify(
        self, request: PartnerIdentificationRequest
    ) -> PartnerIdentificationResponse:
        """Run three focused searches and return deduplicated, evidence-grounded candidates."""
        lead = request.lead
        research = request.research
        warnings: list[str] = []
        errors: list[str] = []

        if not any((lead.country, lead.industry, lead.use_case, lead.hardware_platform)):
            warnings.append(
                "Lead payload provided minimal geography, industry, use-case, or hardware context; partner search specificity is limited."
            )

        planned_queries = _build_partner_queries(lead, research)
        raw_outcomes = await asyncio.gather(
            *(self._run_search(category, query) for category, query in planned_queries)
        )

        executions: list[PartnerSearchExecutionSummary] = []
        grouped: dict[str, dict[str, Any]] = {}
        seen_urls: set[str] = set()
        source_counter = 1
        self_name_keys, self_domains = _lead_self_tokens(lead, research)

        for category, query, items, err in raw_outcomes:
            if err is not None:
                _append_unique(errors, err)
                executions.append(
                    PartnerSearchExecutionSummary(
                        category=category,
                        query=query,
                        status="error",
                        result_count=0,
                        error=err,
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
            if not valid_items:
                executions.append(
                    PartnerSearchExecutionSummary(
                        category=category,
                        query=query,
                        status="empty",
                        result_count=0,
                    )
                )
                continue

            added_in_cat = 0
            for item in valid_items:
                url = str(item["url"]).strip()
                norm_url = _normalize_url(url)
                if not norm_url or norm_url in seen_urls:
                    continue

                title = str(item["title"]).strip()
                snippet = str(item.get("content") or item.get("snippet") or "").strip()
                published_raw = item.get("published_date") or item.get("publishedDate")
                published_date = str(published_raw).strip() if published_raw else None
                date_status = "dated" if _parse_date(published_date) else "unknown"

                host = _extract_host(url)
                if host in self_domains:
                    continue

                partner_name = _extract_partner_name(title, snippet, url)
                if not partner_name:
                    continue

                name_key = _normalize_company_key(partner_name)
                if name_key in self_name_keys or name_key == "flytbase":
                    continue

                seen_urls.add(norm_url)
                added_in_cat += 1
                is_own_site = not _is_third_party_host(host)

                # Deduplicate by matching existing normalized name or own domain.
                group_key = name_key
                if is_own_site:
                    existing_by_domain = next(
                        (k for k, v in grouped.items() if v.get("domain") == host),
                        None,
                    )
                    if existing_by_domain:
                        group_key = existing_by_domain

                source_rec = PartnerSourceRecord(
                    source_id=f"P{source_counter}",
                    category=category,
                    query=query,
                    title=title,
                    url=url,
                    snippet=snippet,
                    published_date=published_date,
                    date_status=date_status,
                )
                source_counter += 1

                if group_key not in grouped:
                    parsed_u = urlparse(url)
                    grouped[group_key] = {
                        "partner_name": partner_name,
                        "website": f"{parsed_u.scheme}://{parsed_u.netloc}" if is_own_site else None,
                        "domain": host if is_own_site else None,
                        "sources": [source_rec],
                    }
                else:
                    entry = grouped[group_key]
                    if is_own_site and not entry["domain"]:
                        parsed_u = urlparse(url)
                        entry["domain"] = host
                        entry["website"] = f"{parsed_u.scheme}://{parsed_u.netloc}"
                        entry["partner_name"] = partner_name
                    entry["sources"].append(source_rec)

            executions.append(
                PartnerSearchExecutionSummary(
                    category=category,
                    query=query,
                    status="success" if added_in_cat > 0 else "empty",
                    result_count=added_in_cat,
                )
            )

        error_count = sum(1 for ex in executions if ex.status == "error")
        if error_count == len(executions):
            warnings.append("All three partner web searches failed; no candidates could be retrieved.")
        elif error_count > 0:
            warnings.append("One or more partner searches failed; partner coverage is partial.")

        candidates: list[PartnerCandidate] = []
        for entry in grouped.values():
            sources: list[PartnerSourceRecord] = entry["sources"]
            combined_text = " ".join(f"{s.title} {s.snippet}" for s in sources)
            urls = [s.url for s in sources]
            own_host = entry["domain"] or ""
            has_own_domain = bool(own_host)
            has_dated_source = any(s.date_status == "dated" for s in sources)

            classification: PartnerEvidenceClassification = (
                "existing_documented_partner"
                if _is_existing_flytbase_partner(combined_text, urls)
                else "potential_partner"
            )
            location = _extract_location(combined_text, own_host)
            capabilities = _extract_capabilities(combined_text)
            industries = _extract_industries(combined_text)

            score, match_reasons, has_signal = _score_candidate(
                lead=lead,
                research=research,
                combined_text=combined_text,
                own_host=own_host,
                location=location,
                capabilities=capabilities,
                industries=industries,
                has_own_domain=has_own_domain,
                has_dated_source=has_dated_source,
                classification=classification,
            )

            if not has_signal or score < MIN_PARTNER_RELEVANCE_SCORE:
                continue

            if classification == "potential_partner":
                _append_unique(
                    match_reasons,
                    "Potential partner: no source explicitly documented an existing FlytBase partnership.",
                )

            # Pick primary source (prefer own domain, then dated, then first).
            primary = sorted(
                sources,
                key=lambda s: (
                    0 if not _is_third_party_host(_extract_host(s.url)) else 1,
                    0 if s.date_status == "dated" else 1,
                ),
            )[0]

            cand_unknowns: list[str] = []
            if not entry["website"] or not entry["domain"]:
                cand_unknowns.append("Partner official website/domain was not directly observed in retrieved results.")
            if not location:
                cand_unknowns.append("Geographic location or regional service coverage was not confirmed in retrieved snippets.")
            if not any(s.date_status == "dated" for s in sources):
                cand_unknowns.append("Publication date was not provided by the search source(s).")
            if classification == "potential_partner":
                cand_unknowns.append("Existing FlytBase partnership status is unverified and requires manual confirmation.")
            cand_unknowns.append("Formal certifications, SLAs, and commercial capacity are not verified from search snippets.")

            candidates.append(
                PartnerCandidate(
                    partner_name=entry["partner_name"],
                    website=entry["website"],
                    domain=entry["domain"],
                    location=location,
                    relevant_capabilities=capabilities,
                    industry_experience=industries,
                    source_title=primary.title,
                    source_url=primary.url,
                    snippet=primary.snippet,
                    published_date=primary.published_date,
                    date_status=primary.date_status,
                    supporting_sources=sources,
                    match_reasons=match_reasons,
                    relevance_score=score,
                    evidence_classification=classification,
                    unknown_information=cand_unknowns,
                )
            )

        candidates.sort(
            key=lambda c: (
                -c.relevance_score,
                0 if c.evidence_classification == "existing_documented_partner" else 1,
                c.partner_name.lower(),
            )
        )
        selected_candidates = candidates[: request.top_k]

        supporting_sources: list[PartnerSourceRecord] = []
        seen_support_urls: set[str] = set()
        for cand in selected_candidates:
            for src in cand.supporting_sources:
                norm = _normalize_url(src.url)
                if norm not in seen_support_urls:
                    seen_support_urls.add(norm)
                    supporting_sources.append(src)

        global_unknowns: list[str] = [
            "Partner certifications, pricing, and delivery capacity are not verified by web search snippets alone."
        ]
        if not lead.country:
            global_unknowns.append("Lead country was not supplied; regional suitability could not be scored.")
        if not lead.hardware_platform:
            global_unknowns.append("Lead hardware platform was not supplied; hardware-specific compatibility could not be verified.")
        if not selected_candidates:
            global_unknowns.append("No verified or potential ecosystem partner candidates met the relevance threshold.")

        no_match_reason: str | None = None
        if not selected_candidates:
            if error_count == len(executions):
                no_match_reason = "All partner searches failed; unable to evaluate ecosystem partner candidates."
            else:
                no_match_reason = (
                    f"No retrieved partner candidates met the minimum relevance threshold ({MIN_PARTNER_RELEVANCE_SCORE}/100) "
                    "across geography, technical capabilities, and industry/use-case fit."
                )

        return PartnerIdentificationResponse(
            search_executions=executions,
            partner_candidates=selected_candidates,
            supporting_sources=supporting_sources,
            unknown_information=global_unknowns,
            warnings=warnings,
            errors=errors,
            no_match_reason=no_match_reason,
            scoring_note=SCORING_NOTE,
        )


async def identify_partners(
    request: PartnerIdentificationRequest,
    search_service: SearchService,
    max_results_per_query: int = 5,
) -> PartnerIdentificationResponse:
    """Convenience helper to execute Stage 5 partner identification."""
    return await PartnerIdentificationAgent(
        search_service=search_service,
        max_results_per_query=max_results_per_query,
    ).identify(request)
