-- Recovery case state store.
-- Compatible with PostgreSQL (production) and SQLite (local dev via SQLAlchemy).

CREATE TABLE IF NOT EXISTS recovery_case (
    case_id               TEXT PRIMARY KEY,
    traveler_id           TEXT NOT NULL,
    itinerary_id          TEXT NOT NULL,
    affected_flight_id    TEXT NOT NULL,
    connection_flight_id  TEXT NOT NULL,
    disruption_event_id   TEXT NOT NULL UNIQUE,
    status                TEXT NOT NULL DEFAULT 'DETECTED',
    selected_option_id    TEXT,
    approval_id           TEXT,
    booking_transaction_id TEXT,
    correlation_id        TEXT NOT NULL,
    version               INTEGER NOT NULL DEFAULT 1,
    created_at            TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at            TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS recovery_option (
    option_id                TEXT NOT NULL,
    case_id                  TEXT NOT NULL REFERENCES recovery_case(case_id),
    flight_segments_json     TEXT NOT NULL,
    departure_time           TIMESTAMP NOT NULL,
    arrival_time             TIMESTAMP NOT NULL,
    stops                    INTEGER NOT NULL,
    airline                  TEXT NOT NULL,
    fare_difference          REAL NOT NULL,
    seat_status               TEXT NOT NULL,
    policy_validation_status  TEXT NOT NULL,
    expires_at                TIMESTAMP NOT NULL,
    source_timestamp          TIMESTAMP NOT NULL,
    PRIMARY KEY (case_id, option_id)
);

CREATE TABLE IF NOT EXISTS booking_transaction (
    transaction_id     TEXT PRIMARY KEY,
    case_id            TEXT NOT NULL REFERENCES recovery_case(case_id),
    idempotency_key    TEXT NOT NULL UNIQUE,
    request_hash       TEXT NOT NULL,
    status             TEXT NOT NULL,
    provider_reference TEXT,
    error_code         TEXT,
    created_at         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      TEXT NOT NULL,
    event_type   TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
