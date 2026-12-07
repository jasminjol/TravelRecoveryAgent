from datetime import datetime, timedelta

import pytest

from policy.itinerary_impact import (
    CandidateOption,
    Segment,
    evaluate_connection,
    validate_option,
)

BASE = datetime(2026, 9, 22, 8, 0, 0)


def make_segments(delay_minutes_buffer: int):
    """Build inbound/outbound segments with a given natural buffer (minutes)
    between inbound arrival and outbound departure, before any delay."""
    inbound = Segment(
        flight_id="UA100",
        origin="SEA",
        destination="ORD",
        scheduled_departure=BASE,
        scheduled_arrival=BASE + timedelta(hours=4),
    )
    outbound = Segment(
        flight_id="UA200",
        origin="ORD",
        destination="LHR",
        scheduled_departure=BASE + timedelta(hours=4, minutes=delay_minutes_buffer),
        scheduled_arrival=BASE + timedelta(hours=12),
    )
    return inbound, outbound


def test_connection_survives_small_delay():
    inbound, outbound = make_segments(delay_minutes_buffer=90)  # 90 min natural buffer
    result = evaluate_connection(inbound, outbound, delay_minutes=20)
    assert result.connection_broken is False


def test_connection_broken_by_large_delay():
    inbound, outbound = make_segments(delay_minutes_buffer=90)
    result = evaluate_connection(inbound, outbound, delay_minutes=120)
    assert result.connection_broken is True
    assert "ORD" in result.reason


def test_connection_exactly_at_minimum_is_not_broken():
    # ORD's MCT is 45 minutes in our reference table.
    inbound, outbound = make_segments(delay_minutes_buffer=45)
    result = evaluate_connection(inbound, outbound, delay_minutes=0)
    assert result.connection_broken is False


def test_mismatched_segments_raise():
    inbound, _ = make_segments(delay_minutes_buffer=90)
    bad_outbound = Segment(
        flight_id="XX999",
        origin="JFK",  # does not match inbound.destination ("ORD")
        destination="LHR",
        scheduled_departure=BASE + timedelta(hours=5),
        scheduled_arrival=BASE + timedelta(hours=12),
    )
    with pytest.raises(ValueError):
        evaluate_connection(inbound, bad_outbound, delay_minutes=0)


def test_option_valid_when_available_and_within_fare_cap():
    option = CandidateOption(
        option_id="opt_A",
        departure_time=BASE + timedelta(hours=5),
        arrival_time=BASE + timedelta(hours=11),
        stops=0,
        airline="United",
        fare_difference=100.0,
        seat_status="available",
    )
    result = validate_option(option, earliest_departure=BASE + timedelta(hours=4, minutes=45))
    assert result.valid is True
    assert result.reasons == []


def test_option_invalid_when_sold_out():
    option = CandidateOption(
        option_id="opt_B",
        departure_time=BASE + timedelta(hours=5),
        arrival_time=BASE + timedelta(hours=11),
        stops=0,
        airline="United",
        fare_difference=100.0,
        seat_status="sold_out",
    )
    result = validate_option(option, earliest_departure=BASE)
    assert result.valid is False
    assert any("Seat status" in r for r in result.reasons)


def test_option_invalid_when_fare_exceeds_cap():
    option = CandidateOption(
        option_id="opt_C",
        departure_time=BASE + timedelta(hours=5),
        arrival_time=BASE + timedelta(hours=11),
        stops=0,
        airline="United",
        fare_difference=999.0,
        seat_status="available",
    )
    result = validate_option(option, earliest_departure=BASE, max_fare_increase=500.0)
    assert result.valid is False
    assert any("Fare increase" in r for r in result.reasons)
