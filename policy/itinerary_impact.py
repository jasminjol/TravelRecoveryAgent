"""
Deterministic itinerary-impact and policy logic.

This module intentionally contains NO calls to the LLM. It is the
authoritative source of truth for "is this connection broken?" and
"is this replacement option acceptable?". The agent orchestrator may
only ever *display* the results of this module — never recompute or
override them.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


# Minimum connection time, by airport. Falls back to DEFAULT_MCT_MINUTES
# if the airport isn't listed. In production this would come from a
# reference-data service, not a hardcoded dict.
MIN_CONNECTION_TIME_MINUTES: dict[str, int] = {
    "ORD": 45,
    "LHR": 60,
    "SEA": 40,
}
DEFAULT_MCT_MINUTES = 50


@dataclass
class Segment:
    flight_id: str
    origin: str
    destination: str
    scheduled_departure: datetime
    scheduled_arrival: datetime


@dataclass
class ImpactResult:
    connection_broken: bool
    projected_arrival: datetime
    minimum_connection_time_minutes: int
    available_connection_minutes: float
    reason: str


def project_arrival(scheduled_arrival: datetime, delay_minutes: int) -> datetime:
    """Pure function: apply a delay to a scheduled arrival time."""
    return scheduled_arrival + timedelta(minutes=delay_minutes)


def evaluate_connection(
    inbound: Segment,
    outbound: Segment,
    delay_minutes: int,
) -> ImpactResult:
    """
    Determine whether a delay on `inbound` breaks the connection to
    `outbound`, using the connecting airport's minimum connection time.

    This is the single source of truth for "is the connection broken?" —
    the agent must never approximate or restate this decision on its own.
    """
    if inbound.destination != outbound.origin:
        raise ValueError(
            f"Segments do not connect: {inbound.destination} != {outbound.origin}"
        )

    connecting_airport = inbound.destination
    mct = MIN_CONNECTION_TIME_MINUTES.get(connecting_airport, DEFAULT_MCT_MINUTES)

    projected = project_arrival(inbound.scheduled_arrival, delay_minutes)
    available_minutes = (outbound.scheduled_departure - projected).total_seconds() / 60

    broken = available_minutes < mct
    reason = (
        f"Projected arrival {projected.isoformat()} leaves only "
        f"{available_minutes:.0f} min at {connecting_airport}, below the "
        f"{mct} min minimum connection time."
        if broken
        else (
            f"Projected arrival {projected.isoformat()} leaves "
            f"{available_minutes:.0f} min at {connecting_airport}, which "
            f"meets the {mct} min minimum connection time."
        )
    )

    return ImpactResult(
        connection_broken=broken,
        projected_arrival=projected,
        minimum_connection_time_minutes=mct,
        available_connection_minutes=available_minutes,
        reason=reason,
    )


@dataclass
class CandidateOption:
    option_id: str
    departure_time: datetime
    arrival_time: datetime
    stops: int
    airline: str
    fare_difference: float
    seat_status: str  # "available" | "waitlist" | "sold_out"


@dataclass
class PolicyValidation:
    option_id: str
    valid: bool
    reasons: list[str]


def validate_option(
    option: CandidateOption,
    earliest_departure: datetime,
    max_fare_increase: float = 500.0,
) -> PolicyValidation:
    """
    Deterministic acceptance rules for a replacement option. Extend this
    function (not the agent prompt) when business rules change.
    """
    reasons: list[str] = []

    if option.seat_status != "available":
        reasons.append(f"Seat status is '{option.seat_status}', not available.")

    if option.departure_time < earliest_departure:
        reasons.append("Departure time is before the earliest feasible connection.")

    if option.fare_difference > max_fare_increase:
        reasons.append(
            f"Fare increase ${option.fare_difference:.2f} exceeds policy cap "
            f"${max_fare_increase:.2f}."
        )

    return PolicyValidation(
        option_id=option.option_id,
        valid=len(reasons) == 0,
        reasons=reasons,
    )
