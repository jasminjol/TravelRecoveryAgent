"""
Mocked external services standing in for real airline/partner systems.

Run standalone: `uvicorn mocks.main:app --port 9000`

These implement the fixed contracts from AGENTS.md Section 4. The
orchestrator and the agent never talk to a real airline — only to these
routes — which keeps the take-home demoable without any external
dependencies or credentials.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Mock Travel Partner Services")

# ---------------------------------------------------------------------------
# Seed data: one traveler, one itinerary, one disruption scenario.
# SEA -> ORD delayed 2 hours, breaking the ORD -> LHR connection.
# ---------------------------------------------------------------------------

TRAVELER_ID = "trav_001"
ITINERARY_ID = "itin_001"
AFFECTED_FLIGHT_ID = "UA100"       # SEA -> ORD
CONNECTION_FLIGHT_ID = "UA200"     # ORD -> LHR

_NOW = datetime(2026, 9, 22, 8, 0, 0)

_FLIGHT_STATUS = {
    AFFECTED_FLIGHT_ID: {
        "flight_id": AFFECTED_FLIGHT_ID,
        "status": "DELAYED",
        "scheduled_arrival": (_NOW + timedelta(hours=6)).isoformat(),
        "revised_arrival": (_NOW + timedelta(hours=8)).isoformat(),  # +2h delay
    }
}

_ITINERARIES = {
    TRAVELER_ID: {
        "itinerary_id": ITINERARY_ID,
        "segments": [
            {
                "flight_id": AFFECTED_FLIGHT_ID,
                "origin": "SEA",
                "destination": "ORD",
                "scheduled_departure": _NOW.isoformat(),
                "scheduled_arrival": (_NOW + timedelta(hours=6)).isoformat(),
            },
            {
                "flight_id": CONNECTION_FLIGHT_ID,
                "origin": "ORD",
                "destination": "LHR",
                "scheduled_departure": (_NOW + timedelta(hours=6, minutes=45)).isoformat(),
                "scheduled_arrival": (_NOW + timedelta(hours=15)).isoformat(),
            },
        ],
    }
}

_PROFILES = {
    TRAVELER_ID: {
        "traveler_id": TRAVELER_ID,
        "preferences": {"preferred_airline": "United", "max_extra_stops": 1},
        "loyalty_tier": "Gold",
        "contact": {"channel": "sms", "destination": "+1-555-0100"},
    }
}

_SEARCH_RESULTS = [
    {
        "option_id": "opt_A",
        "segments": [{"flight_id": "UA210", "origin": "ORD", "destination": "LHR"}],
        "departure_time": (_NOW + timedelta(hours=9)).isoformat(),
        "arrival_time": (_NOW + timedelta(hours=15, minutes=45)).isoformat(),
        "stops": 0,
        "airline": "United",
        "price": 0.0,  # same fare
        "seat_status": "available",
    },
    {
        "option_id": "opt_B",
        "segments": [{"flight_id": "AA450", "origin": "ORD", "destination": "LHR"}],
        "departure_time": (_NOW + timedelta(hours=8, minutes=30)).isoformat(),
        "arrival_time": (_NOW + timedelta(hours=13)).isoformat(),
        "stops": 0,
        "airline": "American",
        "price": 180.0,
        "seat_status": "available",
    },
    {
        "option_id": "opt_C",
        "segments": [
            {"flight_id": "DL700", "origin": "ORD", "destination": "JFK"},
            {"flight_id": "DL701", "origin": "JFK", "destination": "LHR"},
        ],
        "departure_time": (_NOW + timedelta(hours=9, minutes=15)).isoformat(),
        "arrival_time": (_NOW + timedelta(hours=17)).isoformat(),
        "stops": 1,
        "airline": "Delta",
        "price": -40.0,  # cheaper
        "seat_status": "waitlist",
    },
]

# idempotency_key -> booking record, so repeated approvals never double-book
_BOOKINGS: dict[str, dict] = {}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/flight-status/{flight_id}")
def get_flight_status(flight_id: str):
    record = _FLIGHT_STATUS.get(flight_id)
    if not record:
        raise HTTPException(status_code=404, detail="Unknown flight_id")
    return record


@app.get("/itinerary/{traveler_id}")
def get_itinerary(traveler_id: str):
    record = _ITINERARIES.get(traveler_id)
    if not record:
        raise HTTPException(status_code=404, detail="Unknown traveler_id")
    return record


@app.get("/traveler-profile/{traveler_id}")
def get_profile(traveler_id: str):
    record = _PROFILES.get(traveler_id)
    if not record:
        raise HTTPException(status_code=404, detail="Unknown traveler_id")
    return record


class SearchRequest(BaseModel):
    origin: str
    destination: str
    earliest_departure: Optional[str] = None


@app.post("/flight-search")
def search_flights(req: SearchRequest):
    # In this mock we ignore the specific origin/destination filters and
    # return the seeded ORD->LHR alternatives, since the demo scenario is
    # fixed. A real adapter would call the airline search API here.
    return {"options": _SEARCH_RESULTS}


class PolicyValidateRequest(BaseModel):
    option_id: str


@app.post("/policy/validate")
def validate_policy(req: PolicyValidateRequest):
    option = next((o for o in _SEARCH_RESULTS if o["option_id"] == req.option_id), None)
    if not option:
        raise HTTPException(status_code=404, detail="Unknown option_id")

    reasons = []
    if option["seat_status"] != "available":
        reasons.append(f"Seat status is '{option['seat_status']}'.")
    if option["price"] > 500:
        reasons.append("Fare increase exceeds policy cap.")

    return {"option_id": req.option_id, "valid": len(reasons) == 0, "reasons": reasons}


class BookingRequest(BaseModel):
    case_id: str
    option_id: str
    idempotency_key: str


@app.post("/booking")
def create_booking(req: BookingRequest):
    # Idempotency: replaying the same key returns the original result
    # instead of creating a second booking.
    existing = _BOOKINGS.get(req.idempotency_key)
    if existing:
        return existing

    transaction_id = f"txn_{uuid.uuid4().hex[:8]}"
    result = {
        "transaction_id": transaction_id,
        "status": "CONFIRMED",
        "provider_reference": f"PNR{uuid.uuid4().hex[:6].upper()}",
    }
    _BOOKINGS[req.idempotency_key] = result
    return result


@app.get("/booking/{transaction_id}")
def get_booking_status(transaction_id: str):
    for record in _BOOKINGS.values():
        if record["transaction_id"] == transaction_id:
            return {"status": record["status"]}
    raise HTTPException(status_code=404, detail="Unknown transaction_id")


class NotifyRequest(BaseModel):
    traveler_id: str
    message: str


@app.post("/notify")
def notify(req: NotifyRequest):
    # Stub: log-only. A real adapter would call SNS/Twilio/email here.
    print(f"[notify] to={req.traveler_id} message={req.message!r}")
    return {"delivered": True}
