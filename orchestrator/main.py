"""
Orchestrator service: the deterministic workflow that owns state and
policy, and calls the bounded agent only to produce an explanation.

Endpoints:
  POST /events/flight-delay      -> ingest a disruption event, create a case
  GET  /cases/{case_id}          -> fetch case + options + status
  POST /cases/{case_id}/approve  -> approve an option, execute idempotent booking
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from orchestrator import agent
from orchestrator.db import (
    BookingTransaction,
    RecoveryCase,
    RecoveryOption,
    get_session,
    init_db,
    write_audit,
)
from policy.itinerary_impact import (
    CandidateOption,
    Segment,
    evaluate_connection,
    validate_option,
)

MOCKS_BASE_URL = os.environ.get("MOCKS_BASE_URL", "http://localhost:9000")

app = FastAPI(title="Travel Disruption Recovery Orchestrator")


@app.on_event("startup")
def on_startup():
    init_db()


# ---------------------------------------------------------------------------
# 1. Event ingestion -> disruption detection -> case creation -> options
# ---------------------------------------------------------------------------

class FlightDelayEvent(BaseModel):
    event_id: str
    flight_id: str
    delay_minutes: int
    traveler_id: str


@app.post("/events/flight-delay")
async def ingest_flight_delay(event: FlightDelayEvent):
    async with httpx.AsyncClient(base_url=MOCKS_BASE_URL, timeout=5.0) as client:
        itin_resp = await client.get(f"/itinerary/{event.traveler_id}")
        itin_resp.raise_for_status()
        itinerary = itin_resp.json()

    segments = itinerary["segments"]
    inbound_data, outbound_data = segments[0], segments[1]

    if inbound_data["flight_id"] != event.flight_id:
        raise HTTPException(
            status_code=400,
            detail="event flight_id does not match the itinerary's first segment",
        )

    inbound = Segment(
        flight_id=inbound_data["flight_id"],
        origin=inbound_data["origin"],
        destination=inbound_data["destination"],
        scheduled_departure=datetime.fromisoformat(inbound_data["scheduled_departure"]),
        scheduled_arrival=datetime.fromisoformat(inbound_data["scheduled_arrival"]),
    )
    outbound = Segment(
        flight_id=outbound_data["flight_id"],
        origin=outbound_data["origin"],
        destination=outbound_data["destination"],
        scheduled_departure=datetime.fromisoformat(outbound_data["scheduled_departure"]),
        scheduled_arrival=datetime.fromisoformat(outbound_data["scheduled_arrival"]),
    )

    # --- Deterministic step: is the connection actually broken? ---
    impact = evaluate_connection(inbound, outbound, event.delay_minutes)

    with get_session() as session:
        existing = (
            session.query(RecoveryCase)
            .filter_by(disruption_event_id=event.event_id)
            .first()
        )
        if existing:
            # Deduplicate: replaying the same event_id is a no-op.
            return {"case_id": existing.case_id, "status": existing.status, "deduplicated": True}

        case = RecoveryCase(
            case_id=str(uuid.uuid4()),
            traveler_id=event.traveler_id,
            itinerary_id=itinerary["itinerary_id"],
            affected_flight_id=inbound.flight_id,
            connection_flight_id=outbound.flight_id,
            disruption_event_id=event.event_id,
            status="CONNECTION_BROKEN" if impact.connection_broken else "NO_ACTION_NEEDED",
            correlation_id=str(uuid.uuid4()),
        )
        session.add(case)
        write_audit(session, case.case_id, "DISRUPTION_DETECTED", {"impact": impact.reason})

        if not impact.connection_broken:
            session.flush()
            return {"case_id": case.case_id, "status": case.status, "reason": impact.reason}

        # --- Search + deterministic policy validation ---
        async with httpx.AsyncClient(base_url=MOCKS_BASE_URL, timeout=5.0) as client:
            search_resp = await client.post(
                "/flight-search", json={"origin": outbound.origin, "destination": outbound.destination}
            )
            search_resp.raise_for_status()
            raw_options = search_resp.json()["options"]

        valid_options = []
        for raw in raw_options:
            candidate = CandidateOption(
                option_id=raw["option_id"],
                departure_time=datetime.fromisoformat(raw["departure_time"]),
                arrival_time=datetime.fromisoformat(raw["arrival_time"]),
                stops=raw["stops"],
                airline=raw["airline"],
                fare_difference=raw["price"],
                seat_status=raw["seat_status"],
            )
            validation = validate_option(candidate, earliest_departure=impact.projected_arrival)
            if not validation.valid:
                continue

            option_row = RecoveryOption(
                option_id=candidate.option_id,
                case_id=case.case_id,
                flight_segments_json=json.dumps(raw["segments"]),
                departure_time=candidate.departure_time,
                arrival_time=candidate.arrival_time,
                stops=candidate.stops,
                airline=candidate.airline,
                fare_difference=candidate.fare_difference,
                seat_status=candidate.seat_status,
                policy_validation_status="VALID",
                expires_at=datetime.utcnow() + timedelta(minutes=15),
                source_timestamp=datetime.utcnow(),
            )
            session.add(option_row)
            valid_options.append(raw)

        case.status = "OPTIONS_PRESENTED"
        write_audit(session, case.case_id, "OPTIONS_VALIDATED", {"count": len(valid_options)})
        session.flush()

        case_id = case.case_id  # capture before session closes

    # --- Bounded agent step: explain, don't decide ---
    explanation = await agent.explain_options(
        traveler_id=event.traveler_id,
        disruption_summary=impact.reason,
        validated_options=valid_options,
    )

    return {
        "case_id": case_id,
        "status": "OPTIONS_PRESENTED",
        "impact": impact.reason,
        "options": valid_options,
        "explanation": explanation,
    }


# ---------------------------------------------------------------------------
# 2. Case lookup
# ---------------------------------------------------------------------------

@app.get("/cases/{case_id}")
def get_case(case_id: str):
    with get_session() as session:
        case = session.get(RecoveryCase, case_id)
        if not case:
            raise HTTPException(status_code=404, detail="Unknown case_id")
        options = session.query(RecoveryOption).filter_by(case_id=case_id).all()
        return {
            "case_id": case.case_id,
            "status": case.status,
            "selected_option_id": case.selected_option_id,
            "booking_transaction_id": case.booking_transaction_id,
            "options": [o.option_id for o in options],
        }


# ---------------------------------------------------------------------------
# 3. Approval + idempotent booking (the ONLY path that can create a booking)
# ---------------------------------------------------------------------------

class ApprovalRequest(BaseModel):
    option_id: str


@app.post("/cases/{case_id}/approve")
async def approve_option(case_id: str, req: ApprovalRequest):
    with get_session() as session:
        case = session.get(RecoveryCase, case_id)
        if not case:
            raise HTTPException(status_code=404, detail="Unknown case_id")
        if case.status == "BOOKED":
            if case.selected_option_id != req.option_id or not case.booking_transaction_id:
                raise HTTPException(status_code=409, detail="Case is already booked with another option")
            transaction = session.get(BookingTransaction, case.booking_transaction_id)
            if not transaction:
                raise HTTPException(status_code=500, detail="Booked transaction record is missing")
            return {
                "case_id": case_id,
                "status": "BOOKED",
                "booking": {
                    "transaction_id": transaction.transaction_id,
                    "status": transaction.status,
                    "provider_reference": transaction.provider_reference,
                },
                "idempotent_replay": True,
            }
        if case.status not in ("OPTIONS_PRESENTED", "APPROVED"):
            raise HTTPException(
                status_code=409, detail=f"Case is in status {case.status}, cannot approve"
            )

        option = (
            session.query(RecoveryOption)
            .filter_by(case_id=case_id, option_id=req.option_id)
            .first()
        )
        if not option:
            raise HTTPException(status_code=404, detail="Unknown option_id for this case")
        if option.expires_at < datetime.utcnow():
            raise HTTPException(status_code=409, detail="Option has expired; re-search required")

        approval_id = str(uuid.uuid4())
        case.selected_option_id = option.option_id
        case.approval_id = approval_id
        case.status = "APPROVED"
        case.version += 1
        write_audit(session, case_id, "APPROVAL_RECEIVED", {"option_id": option.option_id})

        # Idempotency key is derived from stable inputs, so retries of the
        # SAME approval never create a second booking.
        idempotency_key = hashlib.sha256(
            f"{case_id}:{option.option_id}:{approval_id}".encode()
        ).hexdigest()
        request_hash = hashlib.sha256(
            json.dumps({"case_id": case_id, "option_id": option.option_id}, sort_keys=True).encode()
        ).hexdigest()

        selected_option_id = option.option_id
        traveler_id = case.traveler_id

    # --- Revalidate immediately before booking (price/seat drift check) ---
    async with httpx.AsyncClient(base_url=MOCKS_BASE_URL, timeout=5.0) as client:
        revalidate_resp = await client.post("/policy/validate", json={"option_id": selected_option_id})
        revalidate_resp.raise_for_status()
        revalidation = revalidate_resp.json()

    if not revalidation["valid"]:
        with get_session() as session:
            case = session.get(RecoveryCase, case_id)
            case.status = "OPTIONS_PRESENTED"  # kick back for a new selection
            write_audit(session, case_id, "REVALIDATION_FAILED", revalidation)
        raise HTTPException(
            status_code=409,
            detail=f"Option no longer valid: {revalidation['reasons']}. Please choose again.",
        )

    # --- Execute booking with an idempotency key ---
    async with httpx.AsyncClient(base_url=MOCKS_BASE_URL, timeout=5.0) as client:
        booking_resp = await client.post(
            "/booking",
            json={
                "case_id": case_id,
                "option_id": selected_option_id,
                "idempotency_key": idempotency_key,
            },
        )
        booking_resp.raise_for_status()
        booking_result = booking_resp.json()

        await client.post(
            "/notify",
            json={
                "traveler_id": traveler_id,
                "message": (
                    f"Your rebooking is confirmed: {booking_result['provider_reference']}."
                ),
            },
        )

    with get_session() as session:
        case = session.get(RecoveryCase, case_id)
        existing_txn = (
            session.query(BookingTransaction).filter_by(idempotency_key=idempotency_key).first()
        )
        if not existing_txn:
            session.add(
                BookingTransaction(
                    transaction_id=booking_result["transaction_id"],
                    case_id=case_id,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    status=booking_result["status"],
                    provider_reference=booking_result["provider_reference"],
                )
            )
        case.booking_transaction_id = booking_result["transaction_id"]
        case.status = "BOOKED"
        write_audit(session, case_id, "BOOKING_CONFIRMED", booking_result)

    return {
        "case_id": case_id,
        "status": "BOOKED",
        "booking": booking_result,
    }
