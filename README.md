# InboundIQ

InboundIQ is a modular FastAPI + Pydantic backend scaffold built for the **FlytBase Business Development Representative – Inbound** assignment. It organizes inbound lead processing into six independently testable stages supported by clean service abstractions.

> **Current Status:** All six stages are implemented and unit-tested: Stage 1 (**Lead Qualification**, `POST /qualify`), Stage 2 (**Account Research**, `POST /research`), Stage 3 (**Personalised Response Generation**, `POST /draft-response`), Stage 4 (**Case-Study Matching**, `POST /match-case-studies`), Stage 5 (**Partner Identification**, `POST /identify-partners`), and Stage 6 (**Account Executive Handoff**, `POST /ae-handoff`).

---

## Architecture Overview

InboundIQ separates **API routing**, **configuration**, **data contracts**, **external services**, and **agent logic**:

1. **API Layer (`app/main.py`)**
   - Creates the FastAPI application and exposes HTTP endpoints (`GET /health`, `POST /qualify`, `POST /research`, `POST /draft-response`, `POST /match-case-studies`, `POST /identify-partners`, and `POST /ae-handoff`).
2. **Configuration (`app/config.py`)**
   - Uses `pydantic-settings` to load environment variables from `.env`.
   - API keys and provider settings are never hardcoded in source files.
3. **Structured Data Models (`app/models/schemas.py`)**
   - Defines Pydantic models so every API response and future agent stage has validated, predictable inputs and outputs.
4. **Service Interfaces (`app/services/`)**
   - `llm_service.py` and `search_service.py` define Python `Protocol` interfaces for LLM and Web Search providers.
   - Because agents depend on these interfaces rather than a concrete vendor SDK, providers can be chosen later and mocked easily in unit tests.
5. **Six-Stage Agent Pipeline (`app/agents/`)**
   - Each stage lives in its own module so it can be developed, reasoned about, and unit-tested independently:
     1. `qualification.py` — Lead qualification
     2. `account_research.py` — Factual account and industry research
     3. `response_generation.py` — Personalized outreach/follow-up drafting
     4. `case_study_matching.py` — Dynamic case-study matching
     5. `partner_identification.py` — Dynamic ecosystem/partner identification
     6. `ae_handoff.py` — Structured Account Executive handoff brief

---

## Project Structure

```text
InboundIQ/
    app/
        __init__.py
        main.py
        config.py
        models/
            __init__.py
            schemas.py
        agents/
            __init__.py
            qualification.py
            account_research.py
            response_generation.py
            case_study_matching.py
            partner_identification.py
            ae_handoff.py
        services/
            __init__.py
            llm_service.py
            search_service.py
        utils/
            __init__.py
    data/
        case_studies.json
    outputs/
    tests/
    .env.example
    .gitignore
    requirements.txt
    README.md
```

---

## Local Setup

### 1. Create and activate a virtual environment

```bash
cd InboundIQ
python -m venv .venv
```

- **Windows (PowerShell):**
  ```powershell
  .venv\Scripts\Activate.ps1
  ```
- **macOS / Linux:**
  ```bash
  source .venv/bin/activate
  ```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

Copy `.env.example` to `.env` and fill in values once providers are selected:

```bash
cp .env.example .env
```

*(On Windows PowerShell: `Copy-Item .env.example .env`)*

### 4. Run the FastAPI server

```bash
uvicorn app.main:app --reload
```

### 5. Test the health-check endpoint

Open http://127.0.0.1:8000/health or run:

```bash
curl http://127.0.0.1:8000/health
```

Expected response:

```json
{
  "status": "ok",
  "app_name": "InboundIQ",
  "environment": "development",
  "version": "0.1.0"
}
```

Interactive API docs are available at http://127.0.0.1:8000/docs.

---

## Stage 1: Lead Qualification (`POST /qualify`)

Stage 1 (`app/agents/qualification.py`) is a **transparent, rule-based first version (v1)** designed to help Business Development Representatives triage inbound leads consistently without inventing unconfirmed facts.

### Key Design Notes
- **Prioritisation, not prediction:** The `0–100` score is a deterministic **lead-prioritisation heuristic** for BDR triage—it is **not** a scientifically calibrated sales forecast or win-probability model.
- **Conservative MEDDIC evaluation:** Each MEDDIC element (`Metrics`, `Economic Buyer`, `Decision Criteria`, `Decision Process`, `Identify Pain`, `Champion`) is marked `confirmed`, `partial`, or `unknown` strictly from input evidence:
  - A job title alone never establishes Economic Buyer authority.
  - An identified contact is not automatically labelled a Champion without internal advocacy signals.
  - Decision Criteria reflects only customer-stated evaluation requirements (not use case alone).
  - Negated statements (e.g., `"not expensive"`, `"not manual"`, `"do not need automation"`) do not earn positive points.
- **Five 20-point scoring dimensions (100 max):** `Business pain`, `Use-case fit`, `Opportunity scale`, `Buying readiness`, and `Engagement signals`. Every awarded point includes an explanation and direct input evidence.
- **Configurable thresholds (`app/config.py`):** `qualification_high_threshold` (default `70`) and `qualification_medium_threshold` (default `40`) are validated to stay within `0–100` with `medium <= high`.

### Run Tests

```bash
pytest -v
```

---

## Stage 2: Account Research (`POST /research`)

Stage 2 (`app/agents/account_research.py`) gathers factual external context for a target account via the `SearchService` protocol (`app/services/search_service.py`) and a `TavilySearchService` client built on `httpx`.

### Setup

1. Obtain a Tavily API key and set it in `.env` (never commit `.env` or hardcode keys):
   ```dotenv
   SEARCH_PROVIDER=tavily
   SEARCH_API_KEY=your_tavily_api_key
   SEARCH_TIMEOUT_SECONDS=15.0
   SEARCH_MAX_RESULTS=5
   ```
2. Start the server (`uvicorn app.main:app --reload`) and send `POST /research` with a JSON body (`company_name` required; `website`, `domain`, `industry`, `country`, `use_case`, and `lead_context` optional).

### How It Works
- Executes **three focused searches** per request:
  1. Company profile, business, and operations
  2. Recent company developments, projects, or announcements
  3. Company initiatives relevant to the supplied use case
- Preserves raw search snippets verbatim with `source_title`, `source_url`, and `published_date` (when available).
- Separates `sourced_findings` from `possible_sales_implications` (discovery hypotheses to validate) and explicitly lists unverified details in `unknown_information`.
- Degrades gracefully on missing API keys, timeouts, failed queries, or empty results without leaking secrets in error messages.
- Unit tests in `tests/test_account_research.py` mock `SearchService` and HTTP transport so no live Tavily key or network access is required.

---

## Stage 3: Personalised Response Generation (`POST /draft-response`)

Stage 3 (`app/agents/response_generation.py`) drafts an evidence-grounded, enterprise-ready first-response email from the inbound lead payload and optional Stage 1 (`qualification`) and Stage 2 (`research`) outputs. It returns a structured draft for human review (`requires_human_review: true`) and never sends emails automatically.

### Setup

1. No additional dependencies or external API keys are required—Stage 3 runs deterministically on the structured inputs passed to `POST /draft-response`.
2. Start the FastAPI server:
   ```bash
   uvicorn app.main:app --reload
   ```
3. Send a `POST /draft-response` request containing:
   - `lead` (`LeadQualificationRequest`, required)
   - `qualification` (`LeadQualificationResponse`, optional)
   - `research` (`ResearchResponse`, optional)
   - `tone` (`"professional"`, `"warm"`, or `"concise"`; default `"professional"`)

### Evidence & Accuracy Safeguards

- Uses only verified lead details, confirmed qualification facts, and reliable sourced research (`company_or_ir`, `regulator`, `credible_media_or_tech`, or explicitly attributed `vendor_case_study`).
- Excludes `unverified_web` and `unverified_possibility` findings from the email body and logs warnings when unverified content or mismatched company research is filtered out.
- Explicitly attributes vendor-reported case studies as vendor-reported rather than independent verification.
- Never exposes internal qualification scores, priority tiers, or MEDDIC assessments in the email subject or body.
- Caps discovery questions at **up to 2** relevant questions and operates gracefully when `qualification` or `research` is omitted.

### Example Request (`POST /draft-response`)

```json
{
  "lead": {
    "lead_name": "Priya Nair",
    "email": "priya.nair@heliosgrid.com",
    "company_name": "Helios Grid Energy",
    "job_title": "VP of Grid Operations",
    "industry": "Energy & Utilities",
    "country": "United States",
    "fleet_size": 12,
    "site_count": 8,
    "use_case": "Autonomous substation inspection and perimeter security patrol",
    "current_solution": "Manual guard patrols and periodic helicopter checks",
    "message": "We face high labor cost and delayed response time across 8 substations, spending 120 hours per month on manual inspections."
  },
  "tone": "professional"
}
```

### Example Response (`200 OK`)

```json
{
  "email_subject": "Following up on your Autonomous substation inspection and perimeter security patrol inquiry — Helios Grid Energy",
  "email_body": "Hello Priya,\n\nThank you for contacting us at Helios Grid Energy regarding Autonomous substation inspection and perimeter security patrol. From your inquiry, we noted your focus on: \"We face high labor cost and delayed response time across 8 substations, spending 120 hours per month on manual inspections.\" We also noted your context across 8 sites and 12 units, as you evaluate alternatives to Manual guard patrols and periodic helicopter checks.\n\nTo make sure our initial conversation is relevant to your priorities, could you briefly clarify:\n1. Which drone or dock hardware platforms are you currently operating or evaluating?\n2. What timeline are you targeting for an evaluation or initial pilot?\n\nWould you be open to a brief 15–20 minute introductory conversation next week to discuss your operational requirements and determine whether there is a fit?\n\nBest regards,\n[Your Name]",
  "personalization_points": [
    "Addressed contact by name (Priya Nair, VP of Grid Operations).",
    "Referenced company (Helios Grid Energy, Energy & Utilities, United States).",
    "Acknowledged stated use case: Autonomous substation inspection and perimeter security patrol.",
    "Acknowledged the operational challenge described in the lead's inquiry.",
    "Incorporated confirmed operational parameters (across 8 sites and 12 units, as you evaluate alternatives to Manual guard patrols and periodic helicopter checks).",
    "Included 2 targeted discovery question(s) in 'professional' tone."
  ],
  "discovery_questions": [
    "Which drone or dock hardware platforms are you currently operating or evaluating?",
    "What timeline are you targeting for an evaluation or initial pilot?"
  ],
  "evidence_used": [
    "[Lead] Contact: Priya Nair (VP of Grid Operations)",
    "[Lead] Company: Helios Grid Energy (Energy & Utilities, United States)",
    "[Lead] Use case: Autonomous substation inspection and perimeter security patrol",
    "[Lead] Inquiry excerpt: \"We face high labor cost and delayed response time across 8 substations, spending 120 hours per month on manual inspections.\"",
    "[Lead] Operational parameters: across 8 sites and 12 units, as you evaluate alternatives to Manual guard patrols and periodic helicopter checks"
  ],
  "warnings": [
    "Stage 2 account research was not provided; draft relies solely on lead-supplied information.",
    "Stage 1 qualification output was not provided; discovery questions were derived from missing lead fields."
  ],
  "requires_human_review": true
}
```

---

## Stage 4: Case-Study Matching (`POST /match-case-studies`)

Stage 4 (`app/agents/case_study_matching.py`) matches an inbound lead against the seeded vendor-reported customer story catalogue in `data/case_studies.json` (SQM, Anglo American, EnBW, and CSX Transportation) using deterministic, explainable weighted scoring with no LLM or external API calls.

### Setup & Catalogue

- Catalogue file: `data/case_studies.json` (4 vendor-reported FlytBase customer stories with source URLs, use-case tags, challenge tags, and supported technology/partner/outcome metadata).
- Endpoint: `POST /match-case-studies` accepting `CaseStudyMatchRequest` (`lead: LeadQualificationRequest`, `top_k: int` between `1` and `5`, default `3`).

### Matching Rules & Safeguards

- **Deterministic weighted scoring (0–100):** Industry similarity (`0–30`), Use-case similarity (`0–35`), Operational challenge similarity (`0–20`), and Technology compatibility (`0–15`).
- **Relevance & generic-word guard:** Generic terms (such as `"company"` or `"operations"`) do not trigger matches, and unrelated case studies are never returned merely to fill `top_k` (`no_match_reason` is returned when nothing clears the threshold).
- **Same-account rule:** When the lead's company matches a customer in the catalogue, that record is marked `same_account_context` with an explicit disclaimer that it is not an independent peer reference (useful for understanding an existing deployment or expansion opportunity), while other relevant customers are ranked separately as `peer_reference`.
- **Vendor-reported attribution & score meaning:** Every matched item is labelled `evidence_type: "vendor-reported"` with an `evidence_disclaimer`, and `scoring_note` clarifies that relevance scores are not probabilities of sales success.

### Example Request (`POST /match-case-studies`)

```json
{
  "lead": {
    "company_name": "Atacama Copper Corp",
    "industry": "Mining",
    "use_case": "Autonomous mine surveying and topographical mapping",
    "message": "We need remote monitoring and better worker safety at open-pit copper mines."
  },
  "top_k": 3
}
```

### Example Response (`200 OK`)

```json
{
  "matched_case_studies": [
    {
      "case_study_id": "anglo-american-mining",
      "customer_name": "Anglo American",
      "industry": "Mining",
      "relevance_score": 85,
      "match_type": "peer_reference",
      "match_reasons": [
        "Industry match: lead industry 'Mining' aligns directly with Mining (mining).",
        "Use-case overlap: autonomous mine surveying, topographical mapping, remote monitoring, worker safety.",
        "Operational challenge overlap: worker safety, remote site monitoring, mine surveying."
      ],
      "deployment_summary": "Vendor-reported deployment at the Quellaveco copper mine in Peru with implementation partner UAV LATAM for autonomous mine surveying, topographical mapping, remote monitoring, and worker safety.",
      "reported_outcomes": [],
      "source_title": "Anglo American Autonomous Mining Drones Case Study (Peru)",
      "source_url": "https://flytbase.com/case-studies/anglo-american-autonomous-mining-drones-peru-case-study",
      "evidence_type": "vendor-reported",
      "evidence_disclaimer": "Vendor-reported FlytBase customer story, not independent third-party verification. Verify current deployment scope and fit during discovery."
    },
    {
      "case_study_id": "sqm-mining",
      "customer_name": "SQM",
      "industry": "Mining",
      "relevance_score": 36,
      "match_type": "peer_reference",
      "match_reasons": [
        "Industry match: lead industry 'Mining' aligns directly with Mining (mining).",
        "General autonomous inspection alignment within matched Mining vertical."
      ],
      "deployment_summary": "FlytBase's November 2025 webinar describes an SQM mining deployment with implementation partner Adentu using DJI Dock 2, FlytBase Cloud, and Azure Data Lake for autonomous thermal inspection, leaching pile monitoring, and irrigation monitoring.",
      "reported_outcomes": [],
      "source_title": "Thermal Inspections at SQM: Detecting Leaching Inefficiencies",
      "source_url": "https://flytbase.com/webinars/thermal-inspections-sqm-detecting-leaching-inefficiencies",
      "evidence_type": "vendor-reported",
      "evidence_disclaimer": "Vendor-reported FlytBase customer story, not independent third-party verification. Verify current deployment scope and fit during discovery."
    }
  ],
  "no_match_reason": null,
  "scoring_note": "Relevance scores (0-100) measure deterministic attribute overlap across industry, use case, operational challenges, and technology compatibility; they do not represent a probability of sales success or deployment outcome."
}
```

---

## Stage 5: Partner Identification (`POST /identify-partners`)

Stage 5 (`app/agents/partner_identification.py`) dynamically identifies potential ecosystem partners for an inbound lead by reusing the existing `SearchService` protocol and `TavilySearchService` client (no extra search providers or dependencies).

### Architecture & Search Strategy

- Runs **three focused searches** concurrently from the lead's `country`, `industry`, `use_case`, `hardware_platform`, and optional Stage 2 `research` context:
  1. **Regional integrators** (`regional_integrators`) — drone deployment and implementation integrators.
  2. **Industry service providers** (`industry_service_providers`) — industry-specific inspection and operational service providers.
  3. **Technology partners** (`technology_partners`) — hardware, software, and data-integration partners.
- **Weighted relevance scoring (0–100):** Geographic suitability (`0–25`), Relevant technical capabilities (`0–30`), Industry and use-case experience (`0–30`), and Evidence quality (`0–15`).
- **Evidence & deduplication safeguards:**
  - Deduplicates companies across search results by normalized URL, domain, and organization name while preserving all supporting sources.
  - Excludes the target lead company itself and drops low-relevance/unrelated entries rather than padding up to `top_k`.
  - Distinguishes `existing_documented_partner` (only when a source explicitly documents a FlytBase partnership) from `potential_partner`.
  - Never fabricates certifications, locations, domains, or integrations, and explicitly lists unverified details in `unknown_information`.
  - Degrades gracefully on missing `SEARCH_API_KEY`, timeouts, or partial search failures without leaking secrets.

### Example Request (`POST /identify-partners`)

```json
{
  "lead": {
    "company_name": "Sociedad Quimica y Minera de Chile (SQM)",
    "industry": "Mining and lithium extraction",
    "country": "Chile",
    "use_case": "Autonomous thermal inspection",
    "hardware_platform": "DJI Dock 2"
  },
  "top_k": 5
}
```

### Example Response (`200 OK`)

```json
{
  "search_executions": [
    {
      "category": "regional_integrators",
      "query": "Chile \"DJI Dock 2\" Autonomous thermal inspection drone deployment implementation integrator FlytBase partner",
      "status": "success",
      "result_count": 1,
      "error": null
    },
    {
      "category": "industry_service_providers",
      "query": "Mining and lithium extraction Chile Autonomous thermal inspection drone inspection operational service provider",
      "status": "empty",
      "result_count": 0,
      "error": null
    },
    {
      "category": "technology_partners",
      "query": "\"DJI Dock 2\" thermal dji dock Autonomous thermal inspection Mining and lithium extraction drone hardware software data integration partner",
      "status": "empty",
      "result_count": 0,
      "error": null
    }
  ],
  "partner_candidates": [
    {
      "partner_name": "Adentu",
      "website": "https://www.adentu.cl",
      "domain": "adentu.cl",
      "location": "Chile",
      "relevant_capabilities": [
        "DJI Dock 2 deployment",
        "Autonomous drone-in-a-box / docking systems",
        "Thermal imaging / thermography",
        "Autonomous drone deployment & integration",
        "Cloud, API & data platform integration"
      ],
      "industry_experience": [
        "Mining"
      ],
      "source_title": "Adentu | Autonomous Drone Integrator in Chile",
      "source_url": "https://www.adentu.cl/mining-drones",
      "snippet": "Adentu is an official FlytBase partner in Chile delivering DJI Dock 2 deployment, thermal inspection, and Azure integration for mining operations.",
      "published_date": "2025-11-15",
      "date_status": "dated",
      "supporting_sources": [
        {
          "source_id": "P1",
          "category": "regional_integrators",
          "query": "Chile \"DJI Dock 2\" Autonomous thermal inspection drone deployment implementation integrator FlytBase partner",
          "title": "Adentu | Autonomous Drone Integrator in Chile",
          "url": "https://www.adentu.cl/mining-drones",
          "snippet": "Adentu is an official FlytBase partner in Chile delivering DJI Dock 2 deployment, thermal inspection, and Azure integration for mining operations.",
          "published_date": "2025-11-15",
          "date_status": "dated"
        }
      ],
      "match_reasons": [
        "Geographic match: evidence supports presence in Chile.",
        "Hardware compatibility: explicitly references DJI Dock 2.",
        "Technical capability match: thermal, dji dock.",
        "Industry experience: aligns with Mining and lithium extraction (mining).",
        "Use-case overlap: autonomous, inspection, thermal.",
        "Existing partnership: source explicitly documents a FlytBase partnership."
      ],
      "relevance_score": 99,
      "evidence_classification": "existing_documented_partner",
      "unknown_information": [
        "Formal certifications, SLAs, and commercial capacity are not verified from search snippets."
      ]
    }
  ],
  "supporting_sources": [
    {
      "source_id": "P1",
      "category": "regional_integrators",
      "query": "Chile \"DJI Dock 2\" Autonomous thermal inspection drone deployment implementation integrator FlytBase partner",
      "title": "Adentu | Autonomous Drone Integrator in Chile",
      "url": "https://www.adentu.cl/mining-drones",
      "snippet": "Adentu is an official FlytBase partner in Chile delivering DJI Dock 2 deployment, thermal inspection, and Azure integration for mining operations.",
      "published_date": "2025-11-15",
      "date_status": "dated"
    }
  ],
  "unknown_information": [
    "Partner certifications, pricing, and delivery capacity are not verified by web search snippets alone."
  ],
  "warnings": [],
  "errors": [],
  "no_match_reason": null,
  "scoring_note": "Relevance scores (0-100) reflect deterministic evidence overlap across geography, technical capabilities, industry/use-case experience, and source quality; they do not indicate formal FlytBase certification or guaranteed delivery capability."
}
```

---

## Stage 6: Account Executive (AE) Handoff (`POST /ae-handoff`)

Stage 6 (`app/agents/ae_handoff.py`) deterministically consolidates the inbound lead and any available Stage 1–5 outputs into a single, evidence-backed Account Executive handoff brief without running new web searches, calling an LLM, sending emails, updating a CRM, or rerunning earlier stages.

### Request Fields (`AEHandoffRequest`)

- `lead` (`LeadQualificationRequest`, required)
- `qualification` (`LeadQualificationResponse`, optional)
- `research` (`ResearchResponse`, optional)
- `response_draft` (`ResponseDraftResponse`, optional)
- `case_study_matches` (`CaseStudyMatchResponse`, optional)
- `partner_identification` (`PartnerIdentificationResponse`, optional)

### Response Contents (`AEHandoffResponse`)

- `lead_snapshot` — Contact, company, role, industry, country, use case, and operational details supplied directly by the lead.
- `qualification_summary` — Score, category, scoring observations, MEDDIC gaps, and an explicit note that the score is a BDR prioritisation heuristic (not a win probability), when `qualification` is provided.
- `account_insights` — Stage 2 sourced findings with original `source_title`, `source_url`, `published_date`, `date_status`, `source_credibility`, and `evidence_classification`.
- `response_draft` — Stage 3 draft flagged as unsent and requiring mandatory human review (`requires_human_review: true`).
- `case_study_recommendations` — Stage 4 matches preserving `same_account_context` vs `peer_reference`, relevance scores, match reasons, and vendor-reported disclaimers.
- `partner_recommendations` — Stage 5 candidates preserving `existing_documented_partner` vs `potential_partner`, relationship caveats, scores, and source details.
- `known_facts` — Deduplicated, origin-tagged facts grounded strictly in supplied inputs (excluding unverified rumors).
- `open_questions` — Practical validation questions derived from missing MEDDIC elements, lead gaps, and research/partner unknowns.
- `recommended_next_steps` — Actionable AE prep steps based on available outputs and confirmed gaps.
- `sources` — Deduplicated source references across Stages 2, 4, and 5 with merged `evidence_context` and dates.
- `warnings` — Explicit notices for missing upstream stages, unverified/vendor-reported caveats, and unsent email draft review.

### Example Request (`POST /ae-handoff`)

```json
{
  "lead": {
    "lead_name": "Rodrigo Castillo",
    "email": "r.castillo@sqm.cl",
    "company_name": "Sociedad Quimica y Minera de Chile (SQM)",
    "job_title": "Head of Operations, Northern Operations Division",
    "industry": "Mining and lithium extraction",
    "country": "Chile",
    "site_count": 3,
    "use_case": "Autonomous inspection for Atacama lithium extraction sites",
    "source": "referral",
    "message": "We operate three large-scale, 24/7 lithium extraction sites in the Atacama. Our operations involve drone-based inspections and contracted inspection crews, which are expensive and expose personnel to hazardous conditions. An internal budget conversation is scheduled for Q3."
  }
}
```

When only `lead` is supplied, `POST /ae-handoff` still returns a structured `200 OK` handoff brief containing `lead_snapshot`, origin-tagged `known_facts`, gap-driven `open_questions`, `recommended_next_steps`, and explicit `warnings` for the five omitted upstream stages.
