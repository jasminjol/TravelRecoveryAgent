import pytest
from fastapi.testclient import TestClient

from mocks.main import AFFECTED_FLIGHT_ID, TRAVELER_ID
from orchestrator.main import app

client = TestClient(app)


def test_happy_path_detects_books_and_is_idempotent():
    # 1. Ingest the disruption event.
    event = {
        "event_id": "evt_001",
        "flight_id": AFFECTED_FLIGHT_ID,
        "delay_minutes": 120,
        "traveler_id": TRAVELER_ID,
    }
    resp = client.post("/events/flight-delay", json=event)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "OPTIONS_PRESENTED"
    assert len(body["options"]) >= 1
    assert "explanation" in body and body["explanation"]

    case_id = body["case_id"]
    option_id = body["options"][0]["option_id"]

    # 2. Replaying the same event is deduplicated, not double-processed.
    resp_dup = client.post("/events/flight-delay", json=event)
    assert resp_dup.status_code == 200
    assert resp_dup.json()["deduplicated"] is True

    # 3. Approve an option -> booking is executed.
    resp_approve = client.post(f"/cases/{case_id}/approve", json={"option_id": option_id})
    assert resp_approve.status_code == 200
    approve_body = resp_approve.json()
    assert approve_body["status"] == "BOOKED"
    first_transaction_id = approve_body["booking"]["transaction_id"]

    # 4. Case reflects the booked state.
    resp_case = client.get(f"/cases/{case_id}")
    assert resp_case.status_code == 200
    assert resp_case.json()["status"] == "BOOKED"
    assert resp_case.json()["booking_transaction_id"] == first_transaction_id

    # 5. Replaying the same approval returns the persisted booking.
    resp_replay = client.post(f"/cases/{case_id}/approve", json={"option_id": option_id})
    assert resp_replay.status_code == 200
    assert resp_replay.json()["idempotent_replay"] is True
    assert resp_replay.json()["booking"]["transaction_id"] == first_transaction_id


def test_approving_unknown_case_returns_404():
    resp = client.post("/cases/does-not-exist/approve", json={"option_id": "opt_A"})
    assert resp.status_code == 404


def test_approving_unknown_option_returns_404():
    event = {
        "event_id": "evt_002",
        "flight_id": AFFECTED_FLIGHT_ID,
        "delay_minutes": 120,
        "traveler_id": TRAVELER_ID,
    }
    resp = client.post("/events/flight-delay", json=event)
    case_id = resp.json()["case_id"]

    bad_resp = client.post(f"/cases/{case_id}/approve", json={"option_id": "opt_does_not_exist"})
    assert bad_resp.status_code == 404


def test_distinct_cases_can_reuse_provider_option_ids():
    base_event = {
        "flight_id": AFFECTED_FLIGHT_ID,
        "delay_minutes": 120,
        "traveler_id": TRAVELER_ID,
    }
    first = client.post(
        "/events/flight-delay",
        json={**base_event, "event_id": "evt_reuse_options_1"},
    )
    second = client.post(
        "/events/flight-delay",
        json={**base_event, "event_id": "evt_reuse_options_2"},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["case_id"] != second.json()["case_id"]
