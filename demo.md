# Demo Script — Missed Connection Recovery

Runs the seeded scenario: SEA→ORD (UA100) delayed 2 hours, breaking the
ORD→LHR (UA200) connection for traveler `trav_001`.

## 1. Start everything

```bash
docker compose up --build
# or, for local dev without Docker:
#   uvicorn mocks.main:app --port 9000 &
#   uvicorn orchestrator.main:app --port 8000 &
```

(No `ANTHROPIC_API_KEY`? The agent step automatically falls back to a
templated explanation — the rest of the flow still works end to end. See
the note in step 2 for what to expect, and the talking point at the
bottom for how to frame this on purpose rather than apologize for it.)

## 2. Trigger the disruption event

```bash
curl -s -X POST http://localhost:8000/events/flight-delay \
  -H "Content-Type: application/json" \
  -d '{
        "event_id": "evt_demo_1",
        "flight_id": "UA100",
        "delay_minutes": 120,
        "traveler_id": "trav_001"
      }' | jq
```

Expect: `status: "OPTIONS_PRESENTED"`, 2–3 options, and an `explanation`
field comparing them.

- **With `ANTHROPIC_API_KEY` set:** the `explanation` is Claude's actual
  tool-use output — natural-language trade-offs, possibly referencing the
  traveler's profile it looked up.
- **Without it:** the `explanation` is the deterministic template from
  `agent.py`'s `_fallback_explanation()` — a plain bullet list of the same
  options, still fully correct, just not LLM-generated prose.
- Both paths hit the exact same options/policy-validation logic; only the
  wording of the final explanation changes.

## 3. Replay the same event (shows deduplication)

```bash
curl -s -X POST http://localhost:8000/events/flight-delay \
  -H "Content-Type: application/json" \
  -d '{"event_id": "evt_demo_1", "flight_id": "UA100", "delay_minutes": 120, "traveler_id": "trav_001"}' | jq
```

Expect: `"deduplicated": true` — no second case is created.

## 4. Approve an option

Grab a `case_id` and `option_id` from step 2's response, then:

```bash
curl -s -X POST http://localhost:8000/cases/<CASE_ID>/approve \
  -H "Content-Type: application/json" \
  -d '{"option_id": "<OPTION_ID>"}' | jq
```

Expect: `status: "BOOKED"` with a `transaction_id` and `provider_reference`.

## 5. Replay the same approval (shows idempotency)

```bash
curl -s -X POST http://localhost:8000/cases/<CASE_ID>/approve \
  -H "Content-Type: application/json" \
  -d '{"option_id": "<OPTION_ID>"}' | jq
```

Expect: the identical `transaction_id` as step 4 — no duplicate booking.

## 6. Show the case + audit trail

```bash
curl -s http://localhost:8000/cases/<CASE_ID> | jq
```

Talking points while this runs:
- Point out that the connection-time math (step 2) and the fare/seat policy
  check are plain Python, not LLM output — the agent only explains what
  those checks already decided.
- Point out that `POST /booking` is never a tool the LLM can call directly;
  it only runs from the workflow code after `/approve`.
- Point out the idempotency key in step 5 and why the airline-timeout
  scenario in the reliability section requires querying status before
  retrying, not blindly re-submitting.
- If running without `ANTHROPIC_API_KEY`: call this out as a deliberate
  demonstration of the "LLM outage" reliability requirement (AGENTS.md
  Section 8) — the deterministic pipeline (detection → search → policy →
  booking) is fully correct and running live; only the explanation step
  degrades gracefully to a template instead of failing the request.