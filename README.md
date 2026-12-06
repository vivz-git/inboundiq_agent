# InboundIQ

InboundIQ is a modular FastAPI + Pydantic backend scaffold built for the **FlytBase Business Development Representative – Inbound** assignment. It organizes inbound lead processing into six independently testable stages supported by clean service abstractions.

> **Current Status:** Stage 1 (**Lead Qualification**) is implemented with `POST /qualify`, deterministic MEDDIC analysis, and unit tests. Stages 2–6 remain stubbed until Stage 1 is reviewed.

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
