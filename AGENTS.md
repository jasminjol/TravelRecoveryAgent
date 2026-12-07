# AGENTS.md
## Travel Disruption Recovery Agent — Missed Connection Recovery

> Instructions for a coding agent (e.g. Claude Code, Cursor, Devin) to build and deploy a
> working MVP of this system. Follow every section in order. Do not skip the guardrails
> in Section 6 — they are correctness/safety requirements, not suggestions.

---

## 1. Problem Statement

When an inbound flight is delayed enough to invalidate a traveler's connecting flight,
the traveler currently has to notice the problem themselves, call the airline, wait on
hold, and manually compare rebooking options under time pressure.

**Build an event-driven service that:**
1. Ingests flight-status events and detects when a delay will cause a missed connection.
2. Searches for feasible replacement flights for the broken leg.
3. Filters those options against deterministic travel/business rules (connection time,
   fare class, loyalty tier, baggage).
4. Uses an LLM agent to explain the ranked options in plain language and answer
   follow-up questions — but never to decide availability, price, or eligibility.
5. Requires explicit traveler approval before any booking action.
6. Executes the rebooking idempotently, notifies the traveler, and writes an audit record.

This is a **hybrid system**: deterministic services own state, policy, and transactions;
the agent owns interpretation, comparison, and conversation. See Section 6.

**Expected impact:**
- Collapses a multi-step manual recovery (notice the delay → call the airline → hold →
  compare options under time pressure) into a single proactive notification with a
  pre-vetted, one-tap decision for the traveler.
- Reduces time-to-rebook from a hold-queue-bound process (often 20–60+ minutes) to a
  near-real-time flow triggered the moment the delay event lands.
- Deflects missed-connection cases away from human agents/call centers, freeing them for
  the cases this system explicitly puts out of scope (Section 2) — visa/passport issues,
  compensation disputes, group travel.
- Improves consistency: every traveler gets the same deterministic policy check (fare
  cap, seat availability, minimum connection time), removing agent-to-agent variance in
  how rebooking rules get applied.

---

## 2. MVP Acceptance Criteria

Build for exactly this scope. Do not generalize beyond it.

**In scope**
- [ ] One disruption type: delayed inbound flight → missed connection.
- [ ] One seeded traveler with one itinerary (outbound flight + connecting flight).
- [ ] Mocked external services (flight-status, flight-search, booking, notification) —
      see Section 4 for contracts. No real airline API calls.
- [ ] Ingesting a delay event correctly determines whether the connection is still valid,
      using minimum-connection-time rules.
- [ ] When a connection is broken, the system returns 2–3 ranked, feasible alternatives.
- [ ] The agent produces a natural-language explanation of the trade-offs (price, arrival
      time, stops, airline) grounded only in tool output — no invented facts.
- [ ] No booking occurs without an explicit "approve" action from the traveler.
- [ ] Approved bookings are executed with an idempotency key; replaying the same approval
      does not create a duplicate booking.
- [ ] Every state transition (event received → case created → options found → option
      selected → approval → booking → confirmation) is persisted and auditable.
- [ ] Unit tests cover the policy engine (connection-time math, filtering rules).
- [ ] Integration tests cover the full event → booking happy path and at least one
      failure path (booking timeout, price change).
- [ ] The service is containerized and runnable locally with one command
      (`docker compose up`), plus a documented path to cloud deployment.
- [ ] A demo script or seed script reproduces the end-to-end scenario for a live demo.

**Out of scope (do not build)**
- Visa/passport handling, hotel/meal/compensation workflows, group travel optimization,
  autonomous payment, refund-policy interpretation, or any direct DB/shell access by the
  agent itself.

---

## 3. Reference Architecture

```
Flight Status Provider (mock)
        │
        ▼
Event Ingestion → Event Bus / Queue
        │
        ▼
Disruption Detector  ──────────────┐
        │                          │
        ▼                          │
Itinerary Impact Engine ──► Recovery Case Store (Postgres)
        │
        ▼
Agent Orchestrator
   │        │         │         │
Profile   Search    Policy    Booking
 Tool      Tool      Tool      Tool
        │
        ▼
Agent Recommendation + Explanation (LLM, tool-grounded only)
        │
        ▼
Traveler Approval (API/CLI/chat channel)
        │
        ▼
Idempotent Booking Workflow
        │
        ├──► Confirmation / Notification
        └──► Audit Log / Metrics / Traces
```

### 3.1 Components to implement

| Component | Responsibility | Suggested tech |
|---|---|---|
| Event ingestion | Validate + normalize inbound flight-status events | HTTP endpoint or queue consumer |
| Event bus | Decouple ingestion from processing, absorb bursts | SQS/EventBridge, or Redis Streams for local dev |
| Disruption detector | Flag material delays, drop duplicate events | Plain service logic |
| Itinerary impact engine | Deterministic connection-time math | Plain service logic (no LLM) |
| Recovery case store | Durable state for the whole case lifecycle | PostgreSQL |
| Agent orchestrator | Bounded tool-calling loop | Claude API (tool use) |
| Tools: Profile / Search / Policy / Booking | Narrow, schema-validated functions the agent may call | Mocked REST services |
| Booking adapter | Executes rebooking with an idempotency key | Mock service with in-memory or Postgres-backed idempotency table |
| Observability | Logs, metrics, traces, audit trail | Structured JSON logs minimum; OpenTelemetry stretch goal |

---

## 4. Mocked External Service Contracts

Implement each as a small standalone service (or module) with a fixed, documented
schema. The agent and workflow code only ever talk to these contracts — never to a real
airline.

```
GET  /flight-status/{flight_id}          → { flight_id, status, revised_arrival }
GET  /itinerary/{traveler_id}            → { itinerary_id, segments: [...] }
GET  /traveler-profile/{traveler_id}     → { preferences, loyalty_tier, contact }
POST /flight-search                      → { options: [ {option_id, segments, price, ...} ] }
POST /policy/validate                    → { option_id, valid: bool, reasons: [...] }
POST /booking                            → { transaction_id, status, provider_reference }
GET  /booking/{transaction_id}           → { status } // for idempotent re-check
POST /notify                             → { delivered: bool }
```

Seed these mocks with one realistic scenario: SEA→ORD delayed 2 hours, breaking an
ORD→LHR connection, with 2–3 plausible replacement itineraries at different price points.

---

## 5. Data Model

```sql
RecoveryCase
  case_id, traveler_id, itinerary_id,
  affected_flight_id, connection_flight_id,
  disruption_event_id, status,
  selected_option_id, approval_id,
  booking_transaction_id, correlation_id,
  version, created_at, updated_at

RecoveryOption
  option_id, case_id, flight_segments,
  departure_time, arrival_time, stops, airline,
  fare_difference, seat_status,
  policy_validation_status, expires_at,
  source_timestamp

BookingTransaction
  transaction_id, case_id, idempotency_key,
  request_hash, status, provider_reference,
  error_code, created_at, updated_at
```

Use optimistic concurrency (a `version` column) on `RecoveryCase`. Treat booking status
as asynchronous — a timeout is not a failure signal (see Section 7).

---

## 6. Agent Boundary — READ THIS BEFORE WRITING AGENT CODE

**The agent (LLM) MAY:**
- Interpret and summarize the disruption context.
- Choose among a small, fixed set of tools.
- Ask the traveler clarifying questions.
- Compare validated options and explain trade-offs (price, stops, arrival time, airline).
- Interpret natural-language approval or rejection ("yes", "go with the cheaper one").

**The agent MAY NOT:**
- Calculate connection-time eligibility itself — that is deterministic code.
- Determine current availability or fare validity — always call the Search/Policy tools.
- Handle identity, authorization, payment, or spending limits.
- Be the system of record for booking state.
- Create, cancel, or modify a reservation directly — only the Booking adapter may do
  this, and only after explicit approval.
- Make arbitrary HTTP requests, run shell commands, or query the database directly.

**Implementation rule:** every tool the agent can call must be a narrow, typed function
with server-side argument validation. Validate every tool *response* against a schema
before using it downstream — never trust raw LLM output as fact, and never let the LLM
free-text a price or booking confirmation into the persisted record.

---

## 7. End-to-End Workflow (implement in this order)

1. Receive a flight-delay event (`event_id`, `flight_id`, `timestamp`, `revised_arrival`).
2. Validate + deduplicate by `event_id`.
3. Load active itineraries referencing the affected flight.
4. Compute projected arrival vs. next flight's departure vs. minimum connection time
   (deterministic — no LLM).
5. Create or update a `RecoveryCase`.
6. Fetch traveler preferences (Profile tool).
7. Search alternatives (Search tool).
8. Filter alternatives through the Policy tool.
9. Ask the agent to compare the *validated* options and produce an explanation.
10. Present options to the traveler (API response / CLI / chat message).
11. Obtain explicit approval for one option.
12. **Revalidate price and availability immediately before booking** — options can go
    stale.
13. Execute booking with an idempotency key derived from `(case_id, option_id, approval_id)`.
14. Persist result, notify traveler, append audit record.
15. If the booking outcome is uncertain (timeout), query booking status by idempotency
    key before ever retrying — do not blindly re-submit.

---

## 8. Reliability Requirements

- **Idempotency:** every booking request carries an idempotency key; retries must not
  create duplicate reservations.
- **Timeouts ≠ failures:** on a booking API timeout, query status first; only escalate to
  human support if status remains unresolved after bounded retries.
- **Price/seat drift:** if a revalidation right before booking shows materially different
  terms, require renewed traveler approval rather than proceeding.
- **Malformed tool output:** validate every tool response against its schema; on failure,
  fail the step explicitly rather than passing bad data to the agent.
- **LLM outage:** the deterministic pipeline (detection → search → policy) must keep
  working; fall back to a templated explanation if the LLM is unavailable.

---

## 9. Security & Privacy

- Authenticate the traveler; authorize access only to their own itinerary/case.
- Never expose payment or passport data to the LLM context.
- Redact PII from logs and from any prompt sent to the model.
- Require explicit approval for any material action (rebooking, cancellation).
- Maintain an audit trail of every recommendation, approval, and transaction.

---

## 10. Build Instructions for the Coding Agent

### 10.1 Stack (default choice — substitute if you have a strong reason, but document why)
- **Language:** Python 3.11 (FastAPI) or TypeScript (Node/Express) — pick one, stay
  consistent.
- **LLM:** Anthropic Claude API, tool-use mode, for the orchestrator/explanation step.
- **Datastore:** PostgreSQL (via Docker) for `RecoveryCase`/`RecoveryOption`/`BookingTransaction`.
- **Queue:** Redis Streams locally (swap for SQS/EventBridge in the AWS deployment path).
- **Mocks:** four small FastAPI/Express services implementing Section 4's contracts, or a
  single mock service with distinct routes.
- **Tests:** pytest / vitest — unit tests for the policy engine, integration test for the
  full happy path plus one failure path.
- **Containerization:** one `Dockerfile` per service + a root `docker-compose.yml` that
  brings up Postgres, Redis, the mock services, and the app with one command.

### 10.1a Dependencies & Connections

**Python package list** (`requirements.txt` — pin these, don't leave them floating):
```
fastapi
uvicorn[standard]
httpx
pydantic
sqlalchemy
anthropic
pytest
psycopg2-binary   # only needed when DATABASE_URL points at Postgres rather than SQLite
```

**Environment variables** (read by the app at startup — no values are hardcoded):

| Variable | Read by | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | orchestrator agent module | Authenticates the Claude API client. Absent → the agent step falls back to a templated explanation (Section 8, "LLM outage"), so the app still runs without it. |
| `ANTHROPIC_MODEL` | orchestrator agent module | Model id for tool-use calls, e.g. `claude-sonnet-4-5`. Defaults if unset. |
| `DATABASE_URL` | DB layer | SQLAlchemy connection string. `sqlite:///./travel_recovery.db` for local dev; `postgresql+psycopg2://user:pass@host:5432/db` in docker-compose/production. |
| `MOCKS_BASE_URL` | orchestrator tools/workflow | Base URL of the mocked external services (Section 4), e.g. `http://localhost:9000` locally or `http://mocks:9000` inside docker-compose. |

**How the external connections are actually established:**
- **Anthropic API:** instantiate `anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])` once per process; tool-use calls go through `client.messages.create(..., tools=[...])`. Never hardcode the key — read it from the environment (or Secrets Manager in production, Section 11).
- **Datastore:** a single SQLAlchemy `engine = create_engine(DATABASE_URL)` shared across the process; `Base.metadata.create_all(engine)` on startup for the take-home (use Alembic migrations instead once this moves past MVP).
- **Mocked partner services:** plain `httpx.AsyncClient(base_url=MOCKS_BASE_URL)` calls from the orchestrator's tool wrappers and workflow code — no SDK, since these are contracts you own (Section 4), not a real airline's API. When swapping in a real airline/GDS API in production, this is the layer that changes; the contracts in Section 4 are the seam.
- **Secrets in production (Section 11):** `ANTHROPIC_API_KEY` and the database credentials move into AWS Secrets Manager (or the equivalent on your chosen cloud), injected into the container as environment variables at deploy time — application code doesn't change, only where the env vars come from.

### 10.2 Setup steps
1. Scaffold the repo: `orchestrator/`, `mocks/`, `policy/`, `db/`, `tests/`, `infra/`.
2. Write the Postgres schema (Section 5) and a migration tool (Alembic or Prisma).
3. Implement the four mock services with the fixed contracts from Section 4, seeded with
   the SEA→ORD→LHR scenario.
4. Implement the deterministic itinerary-impact/policy engine and unit-test it first —
   this has no dependency on the LLM and should be fully correct before wiring the agent.
5. Implement the agent orchestrator using Claude's tool-use API. Register exactly four
   tools (Profile, Search, Policy, Booking-status) matching Section 4. The agent must
   never call a "book" tool directly without a prior approval step in the workflow layer.
6. Implement the approval + booking workflow, including the idempotency key and status
   re-check logic from Section 7/8.
7. Add structured JSON logging at every state transition; write an audit record on every
   approval and booking event.
8. Write the integration test that replays the full scenario end-to-end.
9. Write `docker-compose.yml` so `docker compose up` starts everything and a `seed`
   script preloads the demo scenario.
10. Write a `demo.md` with the exact CLI/HTTP calls (or chat transcript) to walk through
    the scenario live.
11. Document the AWS deployment path (Section 11) even if you don't deploy it for the
    take-home — EventBridge/SQS, ECS Fargate or Lambda, RDS Postgres, Secrets Manager,
    Bedrock or Anthropic API, CloudWatch.

### 10.3 Definition of done
- `docker compose up` brings up a working system with no manual steps.
- Running the seed scenario and hitting the "approve" endpoint results in a completed,
  audited booking with no duplicates on retry.
- All unit and integration tests pass.
- `demo.md` reproduces the scenario in under 2 minutes for a live walkthrough.

---

## 11. Production Deployment Path (document, implement if time allows)

- EventBridge or SQS for event ingestion/queueing.
- Lambda or ECS/Fargate for the orchestrator and mock-replacement adapters.
- RDS PostgreSQL for case state.
- Secrets Manager for API keys/credentials.
- CloudWatch + OpenTelemetry-compatible tracing.
- Anthropic API (or Amazon Bedrock) for the LLM.
- API Gateway for authenticated external endpoints.
- CI/CD: unit → integration → contract → security → smoke tests, with canary/blue-green
  rollout and rollback.

---

## 12. Trade-offs

Decisions made for this MVP, and what they cost:

- **Postgres over a NoSQL store (e.g. DynamoDB):** the case/option/booking model is
  relational with real foreign keys and needs transactional writes (approve → book must
  not partially apply). Postgres gives ACID guarantees and easy joins for the audit
  trail at the cost of the effectively-unbounded horizontal scale DynamoDB would offer —
  an acceptable trade for one traveler's case volume, and one that would need revisiting
  well before this handles airline-wide event volume.
- **Mocked external services instead of real airline/GDS integrations:** keeps the
  take-home fully self-contained and demoable with no credentials or rate limits, at the
  cost of hiding real-world failure modes (latency spikes, partial outages, inconsistent
  schemas across carriers) that a production integration would have to handle. Section 4
  is written as a seam specifically so real adapters can replace the mocks without
  touching the orchestrator or agent code.
- **A bounded tool-use loop (Section 6) instead of a fully autonomous agent:** the agent
  cannot call a booking tool, calculate policy itself, or run more than a fixed number of
  tool-call rounds. This trades some autonomy and conversational flexibility for
  auditability and safety — every fact the agent states is traceable to a tool call, and
  a runaway loop can't book on its own. The cost is more workflow code to write (the
  approval/booking logic lives outside the agent) versus a simpler "let the agent decide"
  design.
- **Synchronous request/response for the MVP instead of a full event bus:** Section 3
  names SQS/EventBridge as the production ingestion path, but the take-home implements
  ingestion as a direct HTTP endpoint for simplicity and demoability. This trades
  resilience to ingestion bursts and replay/backpressure handling for a much smaller
  build — reasonable for one seeded scenario, not for production event volume.
- **One disruption type, one traveler, one itinerary (Section 2):** deliberately narrows
  the scope so the deterministic policy engine, the agent boundary, and the
  approval/booking workflow can each be built and tested correctly once, rather than
  spreading effort across multiple disruption types with a shakier core. The cost is that
  nothing here has been proven to generalize yet — Section 12 below flags this explicitly
  rather than implying it's handled.

## 13. Explicit Assumptions

- Flight-status, search, booking, profile, and notification systems exist as real
  services in production; this build uses mocked adapters with the contracts above.
- One traveler, one itinerary, one disruption type for the MVP — additional disruption
  types are added later via new event handlers and policy modules, not by changing this
  core path.
- No real payment flow is implemented; a "payment" step, if included, is stubbed as an
  already-authorized token.