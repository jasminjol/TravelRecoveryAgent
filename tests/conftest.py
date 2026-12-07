"""
Test wiring: instead of spinning up real network services, route every
httpx.AsyncClient call to the mocks FastAPI app in-process (ASGI transport),
and point the orchestrator at a throwaway SQLite file. This keeps
integration tests fast and network-free while still exercising the real
HTTP contracts between services.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_travel_recovery.db")
os.environ.pop("ANTHROPIC_API_KEY", None)  # force the agent's fallback template path

import httpx
import pytest

from mocks.main import app as mocks_app


@pytest.fixture(autouse=True)
def route_httpx_to_mock_app(monkeypatch):
    real_async_client = httpx.AsyncClient

    class PatchedAsyncClient(real_async_client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.ASGITransport(app=mocks_app)
            kwargs["base_url"] = "http://mocks.local"
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", PatchedAsyncClient)
    yield


@pytest.fixture(autouse=True)
def fresh_db():
    from orchestrator.db import Base, engine

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
