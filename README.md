# Travel Disruption Recovery Agent — Missed Connection Recovery

Skeleton implementation of the system described in `AGENTS.md`. Deterministic
code owns detection, policy, and booking; a bounded Claude tool-use loop only
explains the already-validated options to the traveler.

## Layout

```
policy/itinerary_impact.py   deterministic connection-time + policy rules (no LLM)
mocks/main.py                 mocked flight-status/search/policy/booking/notify services
orchestrator/db.py             SQLAlchemy models (RecoveryCase, RecoveryOption, BookingTransaction)
orchestrator/tools.py          the 3 tools the agent may call (no booking tool)
orchestrator/agent.py          bounded Claude tool-use loop + template fallback
orchestrator/main.py           FastAPI workflow: ingest -> options -> approve -> book
tests/test_policy.py           unit tests for the deterministic engine
tests/test_integration.py      full event -> booking path, using an in-process mock app
docker-compose.yml, Dockerfile one-command local stack (Postgres + both services)
demo.md                        step-by-step live-demo script
```

## Quickstart (local, no Docker)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# terminal 1
uvicorn mocks.main:app --port 9000

# terminal 2
export ANTHROPIC_API_KEY=sk-...   # optional — falls back to a template without it
export ANTHROPIC_WORKSPACE_ID=wrkspc_...  # optional workspace scope
uvicorn orchestrator.main:app --port 8000
```

Then follow `demo.md`.

## Quickstart (Docker)

```bash
docker compose up --build
```

Brings up Postgres, the mocks service, and the orchestrator together.
Compose reads `ANTHROPIC_API_KEY`, `ANTHROPIC_WORKSPACE_ID`, and
`ANTHROPIC_MODEL` from the project `.env` file automatically.

## Tests

```bash
pytest
```

`tests/conftest.py` routes all `httpx` calls to the mocks app in-process
(ASGI transport) and points the DB at a scratch SQLite file, so tests run
with no network access and no real Postgres/API key required.

## What's intentionally NOT here yet

- Real airline adapters (mocks only, per the AGENTS.md scope).
- Payment handling (out of scope for the MVP).
- OpenTelemetry tracing / CloudWatch wiring (documented as a deployment
  step in `AGENTS.md` Section 11, not implemented for the take-home).
- A second disruption type — by design, per the scope-control statement:
  prove one path completely before generalizing.
