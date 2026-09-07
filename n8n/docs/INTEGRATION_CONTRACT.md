# Backend + Frontend Integration Contract

This workflow pack targets the internal n8n API implemented in this repository.

## Backend endpoints consumed by n8n

| Method | Path | Workflow |
|---|---|---|
| POST | `/api/v1/internal/n8n/executions/start` | 01–06 |
| POST | `/api/v1/internal/n8n/executions/{id}/success` | 01–06 |
| POST | `/api/v1/internal/n8n/executions/failure-report` | 99 |
| POST | `/api/v1/internal/n8n/leads/{lead_id}/welcome?event_id=...` | 01 |
| GET | `/api/v1/internal/n8n/leads/{lead_id}/hot-check` | 03 |
| POST | `/api/v1/internal/n8n/leads/{lead_id}/hot-lead-actions?event_id=...` | 03 |
| GET | `/api/v1/internal/n8n/follow-ups/due` | 04 |
| POST | `/api/v1/internal/n8n/follow-ups/{lead_id}/execute` | 04 |
| POST | `/api/v1/internal/n8n/appointments/{appointment_id}/booking-actions?event_id=...` | 05 |
| GET | `/api/v1/internal/n8n/appointments/reminders/due` | 06 |
| POST | `/api/v1/internal/n8n/appointments/{appointment_id}/send-reminder` | 06 |

## Integration status

The backend contract is implemented:

- `N8nClient` authenticates event webhooks with `X-N8N-Webhook-Key`;
- Docker Compose pins n8n 2.32.6 and supplies the required service-to-service environment;
- failure reports correlate existing executions by n8n execution ID before creating a fallback row;
- appointment actions reject replays by event ID and deduplicate individual effects;
- the seed creates the seven canonical workflow records used by the frontend.

Runtime activation still requires instance-specific configuration:

1. import the checked-in workflows into the target n8n instance;
2. configure non-development secret values;
3. associate workflow 99 as the Error Workflow for workflows 01–06 after import.

## Event ownership

```text
lead.created                  → workflow 01
lead.qualification.updated    → workflow 02
lead.hot                      → workflow 03
appointment.created           → workflow 05
```

Human handoff stays in LangGraph/FastAPI. Workflow 02 only records the qualification result. It does not run HOT actions and therefore cannot duplicate workflow 03.

Follow-up and meeting reminders are schedule-driven and poll backend endpoints. FastAPI remains authoritative for eligibility and idempotency.

## Frontend responsibility

The React frontend should **never call n8n directly**. It talks only to FastAPI.

Existing/expected UI features:

- workflow list and active/inactive status;
- actual total executions / success / failures / duration;
- execution history;
- lead-specific automation history;
- manual workflow test through FastAPI;
- manual retry of failed `WorkflowExecution` through FastAPI.

The integration phase must make sure real n8n callbacks update the same `WorkflowExecution` rows rendered by the existing Automations page and Lead Detail automation tab.

## Deferred credentials

Not part of this n8n replacement:

- Google Calendar OAuth and refresh token handling;
- real email provider credentials;
- WhatsApp / HubSpot / Salesforce / Odoo / Twilio.

## n8n 2.x environment-expression requirement

The current portable workflow exports reference `AI_SALES_BACKEND_URL`, `INTERNAL_API_KEY`, and `N8N_WEBHOOK_SECRET` through `$env`. Ensure the n8n service receives these variables and explicitly permits env access for the local portfolio stack (`N8N_BLOCK_ENV_ACCESS_IN_NODE=false`). For production hardening, prefer migrating the two secrets to n8n Credentials after import, then restore stricter environment access.
