# InboundIQ

InboundIQ is a modular FastAPI + Pydantic backend scaffold built for the **FlytBase Business Development Representative – Inbound** assignment. It organizes inbound lead processing into six independently testable stages supported by clean service abstractions.

> **Current Status:** Stages 1 (**Lead Qualification**, `POST /qualify`), 2 (**Account Research**, `POST /research`), and 3 (**Personalised Response Generation**, `POST /draft-response`) are implemented and unit-tested. Stages 4–6 remain stubbed.

---

## Architecture Overview

InboundIQ separates **API routing**, **configuration**, **data contracts**, **external services**, and **agent logic**:

1. **API Layer (`app/main.py`)**
   - Creates the FastAPI application and exposes HTTP endpoints (currently `GET /health`).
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
