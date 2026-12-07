"""
Database access layer. Uses SQLAlchemy so the same models run against
SQLite (fast local dev, no Docker required) or PostgreSQL (docker-compose /
production) depending on DATABASE_URL.
"""
from __future__ import annotations

import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "sqlite:///./travel_recovery.db"
)

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


class RecoveryCase(Base):
    __tablename__ = "recovery_case"

    case_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    traveler_id = Column(String, nullable=False)
    itinerary_id = Column(String, nullable=False)
    affected_flight_id = Column(String, nullable=False)
    connection_flight_id = Column(String, nullable=False)
    disruption_event_id = Column(String, nullable=False, unique=True)
    status = Column(String, nullable=False, default="DETECTED")
    selected_option_id = Column(String, nullable=True)
    approval_id = Column(String, nullable=True)
    booking_transaction_id = Column(String, nullable=True)
    correlation_id = Column(String, nullable=False, default=lambda: str(uuid.uuid4()))
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class RecoveryOption(Base):
    __tablename__ = "recovery_option"
    __table_args__ = (PrimaryKeyConstraint("case_id", "option_id"),)

    option_id = Column(String, nullable=False)
    case_id = Column(String, nullable=False)
    flight_segments_json = Column(Text, nullable=False)
    departure_time = Column(DateTime, nullable=False)
    arrival_time = Column(DateTime, nullable=False)
    stops = Column(Integer, nullable=False)
    airline = Column(String, nullable=False)
    fare_difference = Column(Float, nullable=False)
    seat_status = Column(String, nullable=False)
    policy_validation_status = Column(String, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    source_timestamp = Column(DateTime, nullable=False)


class BookingTransaction(Base):
    __tablename__ = "booking_transaction"

    transaction_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    case_id = Column(String, nullable=False)
    idempotency_key = Column(String, nullable=False, unique=True)
    request_hash = Column(String, nullable=False)
    status = Column(String, nullable=False)
    provider_reference = Column(String, nullable=True)
    error_code = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    case_id = Column(String, nullable=False)
    event_type = Column(String, nullable=False)
    payload_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


@contextmanager
def get_session():
    session: Session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def write_audit(session: Session, case_id: str, event_type: str, payload: dict) -> None:
    session.add(
        AuditLog(
            case_id=case_id,
            event_type=event_type,
            payload_json=json.dumps(payload, default=str),
        )
    )
