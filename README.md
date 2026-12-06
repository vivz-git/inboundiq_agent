# InboundIQ

InboundIQ is a modular FastAPI + Pydantic backend scaffold built for the **FlytBase Business Development Representative – Inbound** assignment. It organizes inbound lead processing into six independently testable stages supported by clean service abstractions.

> **Current Status:** Project skeleton, environment configuration, service interfaces, and `/health` endpoint are set up. The six pipeline agents are intentionally stubbed and awaiting review before implementation.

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
