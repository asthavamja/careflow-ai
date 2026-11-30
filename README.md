# CareFlow AI

CareFlow AI is a **synthetic-data training project** that demonstrates how a
hospital front desk can receive and coordinate routine administrative requests.
It combines FastAPI, LangGraph, PostgreSQL/Supabase, Streamlit, and n8n.

It is for learning and demonstration only. It is **not a clinical system** and
must not be used with real patient data or for real clinical decisions.

## What the system does

Patients can submit requests through the Patient Portal or email/API intake.
CareFlow:

1. Classifies the request and extracts information from the message.
2. Stops urgent requests and sends an alert to staff.
3. Requests missing details once, when necessary.
4. Creates bookings, cancellations, reschedules, registrations, document
   follow-up, and waitlist entries.
5. Uses staff approvals for uncertain or higher-risk cases.
6. Sends notifications through n8n and records request activity.

Staff use the dashboard to review requests, make approval decisions, review
simulated documents, acknowledge urgent alerts, and view monitoring and reports.

The model assists with language understanding and wording. Application code
owns exact validation, date resolution, identity checks, appointment codes,
slot booking, and other database changes.

## Main components

| Path | Purpose |
| --- | --- |
| `api/` | FastAPI endpoints, authentication, validation, and database access |
| `agents/` | Intake, routing, scheduling, booking, and workflow logic |
| `patient_portal/` | Patient-facing Streamlit portal |
| `dashboard/` | Staff Streamlit dashboard |
| `common/` | Shared API client |
| `scripts/` | Demo reset and evaluation utilities |
| `scripts/migrations/` | SQL migrations |
| `tests/` | Automated tests |
| `docs/` | Prompt-evaluation and LangSmith notes |

## Guardrails

- Administrative support only: the system must not diagnose, prescribe, or
  recommend treatment.
- Urgent wording stops the ordinary booking path and escalates to staff.
- A department must not be inferred from symptoms.
- Unclear identity or risky requests go to staff review.
- Staff-only endpoints require an authenticated staff session.
- Document submissions are simulated status records; no document files are
  uploaded or stored.
- LangSmith tracing is disabled by default because workflow state may contain
  patient text.
- Do not expose the demo publicly or connect it to real patient records without
  a separate security, privacy, and operations review.

## Configuration

Create a local `.env` from `.env.example`. Never commit `.env` or share secrets.

Install the project dependencies with Python 3.10 or newer:

```powershell
python -m pip install -r requirements.txt
```

The application uses:

- Database: `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`
- LLM: `GROQ_API_KEY`, optional `GROQ_MODEL`
- n8n: `N8N_SHARED_SECRET`, `N8N_WEBHOOK_URL`
- Streamlit: optional `CAREFLOW_API_URL`
- LangSmith: `LANGSMITH_TRACING=false` by default

## Run locally

Start the API:

```powershell
python -m uvicorn api.main:app --reload
```

Start the Patient Portal on port 8501:

```powershell
python -m streamlit run patient_portal/app.py --server.port 8501
```

Start the Staff Dashboard on port 8502:

```powershell
python -m streamlit run dashboard/app.py --server.port 8502
```

## Tests and evaluations

Run the automated test suite:

```powershell
python -m unittest discover -s tests -v
```

The tests cover request processing, validation, urgent matching, scheduling,
booking races, staff authorization, and dashboard behavior. Passing unit tests
does not by itself prove that live Supabase, n8n, or email delivery is working.

Prompt evaluation cases are in `data/eval_cases.json`. Evaluation scripts are
under `scripts/`; see `docs/PROMPT_EVAL.md`.

## Reset the demo

`scripts/reset_demo.py` removes demo requests, appointments, approvals,
notifications, and workflow checkpoints, then restores demo settings and slot
state. It requires typing `RESET` to proceed.

**Only run it against the demo database** after checking the configured database
connection.
