# AI Sales Assistant — Agentic Lead Qualification & Sales Automation

An AI-assisted sales platform that captures inbound leads, qualifies them conversationally, applies deterministic business scoring, and coordinates follow-ups, alerts, and appointments through controlled n8n workflows.

> **AI extracts context. Business logic calculates the score. n8n orchestrates automation. Humans remain in control.**

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-0.2%2B-1C3C3C)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![n8n](https://img.shields.io/badge/n8n-2.32.6-EA4B71?logo=n8n&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=111827)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

## Why this project?

Inbound sales teams need more than a chatbot: they need a consistent path from first contact to a prioritized, traceable sales action. This repository demonstrates that path as a full-stack product:

- a public lead capture, qualification, and booking journey;
- an authenticated CRM for leads, pipeline, conversations, tasks, appointments, analytics, and operations;
- LangGraph orchestration with optional OpenAI structured output and a deterministic fallback;
- transparent lead scoring owned by backend business rules;
- a transactional automation outbox, Redis-backed worker, and seven-workflow n8n pack;
- scoped public access, JWT authentication, RBAC, object-level authorization, and audit records.

The repository contains **77 backend test cases, 25 frontend unit/component tests, 3 Playwright scenarios, and 5 n8n workflow-pack tests**. See [Testing](#testing) for the latest verified local results and limitations.

## Contents

- [End-to-end journey](#end-to-end-journey)
- [Architecture](#architecture)
- [AI qualification flow](#ai-qualification-flow)
- [Key engineering decision](#key-engineering-decision--ai-extracts-business-logic-decides)
- [Deterministic lead scoring](#deterministic-lead-scoring)
- [Event-driven automation](#event-driven-automation)
- [Automation workflows](#automation-workflows)
- [Human-in-the-loop](#human-in-the-loop)
- [Security and access control](#security-and-access-control)
- [Product and stack](#product-capabilities)
- [Run the project](#running-locally)
- [Testing](#testing)
- [Integration scope](#demo-and-integration-scope)
- [Documentation](#documentation)

## End-to-end journey

1. A visitor submits the consent-aware demo form.
2. FastAPI creates the lead, assigns a sales representative when available, creates a chatbot conversation, and returns a temporary public token.
3. The visitor continues through the public chat. In the default local configuration, a deterministic qualification path is used; with OpenAI enabled, the LangGraph agent returns validated structured output.
4. Allowed lead fields are persisted and the backend scoring service recalculates score and temperature. The deterministic step flow also applies qualification status thresholds.
5. Qualification changes and HOT transitions are stored as automation events in the same database transaction.
6. An ARQ worker dispatches pending events to authenticated n8n webhooks. Scheduled n8n workflows also query FastAPI for due follow-ups and reminders.
7. n8n calls protected FastAPI internal actions for execution tracking, notifications, tasks, email logs, and appointment actions.
8. The sales team reviews the result in the CRM and can take over conversations marked for human handoff.

## Architecture

```mermaid
flowchart LR
    Visitor[Website visitor]
    Sales[Sales team]
    UI[React and TypeScript UI]
    API[FastAPI API]
    Graph[LangGraph qualification agent]
    Score[Deterministic scoring service]
    DB[(PostgreSQL)]
    Redis[(Redis)]
    Outbox[(automation_events outbox)]
    Worker[ARQ worker]
    N8N[n8n workflows]
    Internal[Protected FastAPI actions]
    Adapters[Email and calendar adapters]

    Visitor --> UI
    Sales --> UI
    UI --> API
    API --> Graph
    Graph --> Score
    API --> DB
    Score --> DB
    API -->|same transaction| Outbox
    Outbox -. stored in .-> DB
    Worker --> Redis
    Worker -->|poll and retry| Outbox
    Worker -->|authenticated webhook| N8N
    N8N -->|X-Internal-Key| Internal
    Internal --> DB
    Internal --> Adapters
```

FastAPI and PostgreSQL are the business source of truth. n8n does not query the business database directly and contains no OpenAI node; it orchestrates controlled side effects through backend endpoints.

## AI qualification flow

The OpenAI-enabled path is a compiled LangGraph `StateGraph`:

```mermaid
flowchart TD
    Start([START]) --> Validate[validate_input]
    Validate --> Safety[safety_check]
    Safety -->|safe| Context[load_context]
    Safety -->|blocked| Persist[persist]
    Safety -->|data exfiltration attempt| Handoff[handoff_or_continue]
    Context --> Model[call_openai]
    Model --> Apply[apply_extracted_fields]
    Apply --> Score[calculate_score]
    Score --> Handoff
    Handoff --> Persist
    Persist --> End([END])
```

- **State:** runtime database objects, message, language, known/missing fields, rolling summary, structured model output, telemetry, and routing flags.
- **Context:** lead profile, conversation summary, and a bounded recent-message history loaded from PostgreSQL.
- **Model:** OpenAI Responses API with a strict Pydantic schema. Retryable provider failures fall back to the deterministic agent.
- **Field safety:** only allowlisted lead fields can be applied; model output cannot set score, temperature, or lead status.
- **Persistence:** messages and summaries are stored by the surrounding conversation service and graph persistence node.

The default `AI_MOCK_MODE=true` path is deterministic and requires no OpenAI key. It still uses the same authoritative backend scoring service.

## Key Engineering Decision — AI Extracts, Business Logic Decides

The LLM is used for probabilistic work:

- interpreting the conversation;
- extracting structured lead facts;
- identifying intent and missing fields;
- recommending continuation or human handoff.

The backend remains responsible for critical decisions:

- validating and normalizing extracted fields;
- calculating the lead score;
- classifying leads as COLD, WARM, or HOT;
- applying qualification status thresholds in the deterministic step flow;
- persisting state and emitting automation events.

This separation makes scoring predictable, testable, auditable, and adjustable without changing prompts. It also prevents a model response from directly promoting a lead or overwriting CRM state.

## Deterministic lead scoring

`backend/app/services/scoring.py` is the scoring source of truth. Factor maxima total 105 points; the final score is capped at 100.

| Factor | Maximum | Implemented rule summary |
|---|---:|---|
| Budget fit | 25 | Budget range, with the maximum at `budget_max >= 10,000` |
| Urgency | 20 | Timeline, with the maximum for immediate demand |
| Service fit | 18 | Highest fit for AI, automation, or RAG interest |
| Decision authority | 15 | Highest when a decision maker is identified |
| Company size | 12 | Tiered from the normalized company-size label |
| Profile completeness | 15 | Additive completeness across identity, contact, need, and interest |

A question without an answer gives no points, and "Not defined yet" or "I don't know" counts as no answer. A lead about whom little is known therefore stays COLD, then gets warmer as the answers arrive: in the form, in the conversation, or when a salesperson completes the lead in the CRM, which recalculates the score.

Default thresholds are persisted in application settings and consumed by backend scoring:

| Classification | Default range |
|---|---:|
| COLD | 0–39 |
| WARM | 40–69 |
| HOT | 70–100 |
| Auto-qualification | 70+ |

Admins can update the HOT, WARM, and auto-qualification thresholds through `/api/v1/settings`. Temperature calculation consumes the HOT/WARM settings, while the deterministic step flow also consumes `auto_qualify_at`. The LangGraph path currently recalculates score and temperature but does not automatically promote lead status. Factor rules are static code, not runtime-configurable weights.

## Event-driven automation

Business operations do not call workflow side effects inline. They persist an outbox row and commit it with the business change; the worker then dispatches it independently.

```mermaid
sequenceDiagram
    participant API as FastAPI operation
    participant DB as PostgreSQL
    participant Worker as ARQ worker
    participant N8N as n8n
    participant Internal as FastAPI internal API

    API->>DB: Commit business data and automation event
    Worker->>DB: Lock pending outbox rows
    Worker->>N8N: POST event with event ID and shared webhook key
    N8N->>Internal: Register workflow execution
    Internal-->>N8N: duplicate and workflow-enabled flags
    N8N->>Internal: Execute controlled action
    N8N->>Internal: Mark success or report failure
    Worker->>DB: Mark dispatched or schedule bounded retry
```

The dispatcher uses row locks, recovers stale dispatches, and applies bounded backoff. Workflow execution idempotency is:

```text
workflow_slug:event_id
```

Duplicate webhook deliveries stop before side effects. Follow-ups, reminders, welcome messages, public booking requests, and appointment automation add operation-specific idempotency checks.

## Automation workflows

The checked-in pack targets n8n 2.32.6.

| Workflow | Trigger | Purpose |
|---|---|---|
| AI Sales — Lead Capture | `lead.created` webhook | Register execution and invoke the backend welcome action |
| AI Sales — AI Qualification | `lead.qualification.updated` webhook | Record post-qualification actions and handoff signals without recalculating AI or score |
| AI Sales — Hot Lead Alert | `lead.hot` webhook | Revalidate HOT state, then create priority sales actions |
| AI Sales — Follow-up | 30-minute schedule | Ask FastAPI for due leads and execute backend-owned follow-up rules |
| AI Sales — Appointment Booking | `appointment.created` webhook | Coordinate booking actions through backend calendar/email abstractions |
| AI Sales — Meeting Reminder | 30-minute schedule | Query due appointments and request idempotent reminders |
| AI Sales — Global Error Handler | n8n error trigger | Sanitize and correlate workflow failures in FastAPI |

Webhook workflows authenticate FastAPI with `X-Internal-Key`; inbound event workflows verify `X-N8N-Webhook-Key`. Workflow 99 must be associated with workflows 01–06 after import because that relationship is instance-specific.

## Human-in-the-loop

Handoff is triggered when structured model output requests it, the detected intent is `handoff`, or the recommended action is `HUMAN_HANDOFF`. A suspicious data-exfiltration request also escalates, while a prompt-injection attempt is safely blocked without automatic escalation.

FastAPI persists the handoff on the conversation, changes its status to `HUMAN_HANDOFF`, records an activity, and creates one deduplicated notification for the assigned sales representative. The CRM conversation view is the human continuation point.

As soon as a salesperson replies from that view, the conversation is assigned to them (`ASSIGNED`): the visitor reads the reply, signed with the salesperson's name, in the same chat, and the assistant no longer answers in that conversation.

## Security and access control

- Argon2 password hashing.
- Short-lived JWT access tokens plus opaque, hashed, rotated refresh tokens.
- Three roles: `ADMIN`, `SALES_MANAGER`, and `SALES_REPRESENTATIVE`.
- Permission checks plus object-level scoping for leads, conversations, appointments, and tasks.
- Temporary signed public tokens restricted to `PUBLIC_CHAT` and `PUBLIC_BOOKING`, bound to one lead and conversation, and expired after 60 minutes by default.
- Per-IP Redis rate limits on public endpoints and Redis-backed login lockout after repeated failures. Rate limiting fails open if Redis is unavailable.
- Prompt-injection and SQL/data-exfiltration pattern checks, bounded input length, strict structured output, field allowlisting, response sanitization, and deterministic provider fallback.
- Shared-key authentication in both directions between FastAPI and n8n.
- Audit records for authentication and CRM actions.

These are application controls, not a claim of regulatory compliance or completed production hardening. The stored Settings values for MFA and session timeout are not currently an implemented MFA/session enforcement system.

## Product capabilities

| Area | Implemented surface |
|---|---|
| Public journey | Landing page, consent-aware lead capture, scoped qualification chat, availability, idempotent booking |
| CRM | Dashboard, leads, lead detail, Kanban pipeline, conversations, tasks, appointments |
| Operations | Automations, execution history, notifications, analytics, team, audit logs, integrations, settings |
| AI | LangGraph qualification, strict structured output, deterministic fallback, memory summary, field extraction, handoff |
| Automation | Transactional events, ARQ dispatcher, retries, seven n8n workflows, protected callbacks |

## Tech stack

- **AI:** LangGraph, OpenAI Responses API, Pydantic structured output, deterministic fallback.
- **Backend:** Python 3.11+, FastAPI, SQLAlchemy 2 async, Pydantic, Alembic, ARQ.
- **Data:** PostgreSQL 16, Redis 7.
- **Automation:** n8n 2.32.6, transactional outbox, authenticated webhooks.
- **Frontend:** React 18, TypeScript, Vite, TanStack Query, Zustand, Tailwind CSS, Radix UI.
- **Quality:** pytest, Ruff, mypy, Bandit, Vitest, Testing Library, Playwright, GitHub Actions.
- **Infrastructure:** Docker and Docker Compose.

## Repository structure

```text
AI-Sales/
├── backend/
│   ├── app/                 # API, domain services, agents, models, workers
│   ├── alembic/versions/    # PostgreSQL migrations
│   ├── scripts/             # setup, seed, and operational helpers
│   ├── docker-compose.yml
│   └── README.md
├── frontend/
│   ├── src/                 # public journey and authenticated CRM
│   ├── e2e/                 # Playwright scenarios
│   └── README.md
├── n8n/
│   ├── workflows/           # seven importable workflow exports
│   ├── scripts/             # generation, validation, import, smoke test
│   ├── tests/
│   └── README.md
└── .github/workflows/       # backend, frontend, and n8n quality checks
```

## Running locally

### Option A — Demo UI

This mode runs the complete frontend experience with a persistent browser-side mock repository. It does not require FastAPI, PostgreSQL, Redis, OpenAI, or n8n.

```bash
git clone https://github.com/TsinjoNantosoa/AI-Sales.git
cd AI-Sales/frontend
cp .env.example .env
npm ci
npm run dev
```

Keep `VITE_USE_MOCKS=true`, then open `http://localhost:5173`.

Demo accounts are seeded in the mock repository:

| Role | Email | Password |
|---|---|---|
| Admin | `admin@aisales.demo` | `Demo123!` |
| Sales Manager | `manager@aisales.demo` | `Demo123!` |
| Sales Representative | `sales@aisales.demo` | `Demo123!` |

### Option B — Full-stack mode

Start PostgreSQL, Redis, FastAPI, the ARQ worker, n8n, and n8n's own PostgreSQL database:

```bash
cd AI-Sales/backend
cp .env.example .env
docker compose up --build
```

In a second terminal:

```bash
cd AI-Sales/frontend
cp .env.example .env
# Set VITE_USE_MOCKS=false in frontend/.env
npm ci
npm run dev
```

Services:

- Frontend: `http://localhost:5173`
- FastAPI: `http://localhost:8000`
- Swagger: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`
- n8n: `http://localhost:5678`
- Business PostgreSQL host port: `5433`

Docker Compose runs Alembic migrations and development seed data before starting the API. n8n workflow JSON files must still be imported into the running instance; see [n8n/README.md](n8n/README.md).

### Core environment variables

| Variable | Purpose | Default local mode |
|---|---|---|
| `VITE_USE_MOCKS` | Select browser mock repository or FastAPI | `true` |
| `VITE_API_URL` | Frontend API base URL | `http://localhost:8000/api/v1` |
| `DATABASE_URL` | Async business database connection | Required by backend |
| `REDIS_URL` | Rate limiting, lockout, and ARQ | Required for full behavior |
| `JWT_SECRET_KEY` | Signs access and public JWTs | Replace example value |
| `OPENAI_API_KEY` | Enables OpenAI provider | Optional |
| `AI_MOCK_MODE` | Select deterministic agent path | `true` |
| `N8N_ENABLED` | Select local automation or n8n outbox provider | `false` outside Compose |
| `N8N_WEBHOOK_SECRET` | FastAPI-to-n8n shared key | Replace example value |
| `INTERNAL_API_KEY` | n8n-to-FastAPI shared key | Replace example value |
| `EMAIL_MOCK_MODE` | Log email actions without delivery | `true` |
| `GOOGLE_CALENDAR_MOCK_MODE` | Use simulated calendar behavior | `true` |

For all variables, use [backend/.env.example](backend/.env.example) and [frontend/.env.example](frontend/.env.example). Never place provider secrets in `VITE_*` variables.

### Manual backend setup

If Docker is used only for data services:

```bash
cd backend
cp .env.example .env
pip install -e ".[dev]"
docker compose up -d postgres redis
alembic upgrade head
python scripts/seed.py
uvicorn app.main:app --reload --port 8000
```

## Testing

Commands:

```bash
# Backend
cd backend
ruff check app scripts
mypy app
bandit -r app -ll
pytest -q

# Frontend
cd frontend
npm run typecheck
npm run lint
npm run test
npm run build
npm run test:e2e

# n8n
cd n8n
python scripts/validate_workflows.py
python -m unittest discover -s tests -v

# Compose syntax
cd backend
docker compose config --quiet
```

Verified locally on 2026-09-07:

- backend scoring tests: **7 passed**;
- complete pytest run without a PostgreSQL test database: **41 passed, 36 skipped**;
- Ruff and mypy: **passed**;
- Bandit medium/high findings: **0**;
- frontend: typecheck passed, lint passed with 5 existing Fast Refresh warnings, **25 tests passed**, production build passed;
- Playwright demo mode: **2 passed**, API/PostgreSQL scenario skipped;
- n8n: static validation passed for **7/7 workflows**, **5 tests passed**;
- Docker Compose configuration parsed successfully.

The database-backed backend tests and API-mode Playwright scenario require a reachable PostgreSQL test database. They were not reported as passing in the local audit because the Docker Desktop daemon was unavailable.

## Demo and integration scope

| Integration | Purpose | Current status |
|---|---|---|
| OpenAI | Structured conversational extraction | Implemented adapter; optional and disabled by default through `AI_MOCK_MODE=true` |
| Deterministic agent | Offline qualification fallback/demo | Implemented and enabled by default |
| n8n | External workflow orchestration | Seven validated workflow exports; disabled by default and requires import/activation |
| Email | Welcome, follow-up, alerts, confirmations | Mock log adapter only; SMTP delivery is not implemented |
| Google Calendar | Slots, meeting links, booking synchronization | Simulated adapter only |
| HubSpot | CRM synchronization | UI/catalog placeholder; no connector |
| Slack | Team notifications | UI/catalog placeholder; no connector |
| Airtable / Odoo | Future integration options | Landing-page `coming_soon` presentation only |

The Integrations page stores connection metadata and returns a mock connection test; a “connected” badge is not proof of a live third-party OAuth/API connection.

## Engineering principles

- Use AI where probabilistic interpretation is useful; keep business-critical rules deterministic.
- Keep FastAPI and PostgreSQL authoritative.
- Decouple workflow orchestration from business transactions.
- Make retries safe through persisted event and operation idempotency.
- Scope anonymous access to one lead, one conversation, and explicit permissions.
- Stop automation and notify a human when the agent requests handoff or detects a data-access concern.

## Current scope

**Implemented:** public lead journey, CRM surfaces, deterministic scoring, LangGraph/OpenAI adapter, deterministic fallback, RBAC/object scoping, audit data, transactional automation events, worker dispatch, and n8n workflow definitions.

**Demo or mock by default:** frontend repository data, AI provider, email delivery, calendar synchronization, integration connection tests, and local automation execution.

**Not represented as implemented:** production email delivery, live Google Calendar OAuth synchronization, HubSpot/Slack/Airtable/Odoo connectors, MFA enforcement, compliance certification, production monitoring, or production SLA.

## Documentation

- [Backend architecture, API, and tests](backend/README.md)
- [Frontend modes, routes, and scripts](frontend/README.md)
- [n8n workflow pack and activation](n8n/README.md)
- [n8n integration contract](n8n/docs/INTEGRATION_CONTRACT.md)
- [Security policy](SECURITY.md)
- [Client presentation sheet](FICHE_PRESENTATION_CLIENT.md)

## Author

**Sandaniaina Tsinjo Nantosoa**  
AI Engineer — RAG · AI Agents · Automation

- [Portfolio](https://tsinjona.netlify.app)
- [LinkedIn](https://www.linkedin.com/in/sandaniaina-tsinjo-nantosoa-b6209a330/)
- [GitHub](https://github.com/TsinjoNantosoa)
