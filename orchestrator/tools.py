"""
Narrow, schema-validated tools the agent orchestrator may call.

Deliberately NOT included here: a "book" tool. Booking only happens from
the workflow code (orchestrator/main.py) after explicit traveler approval —
never as a direct agent tool call. This enforces the Section 6 boundary in
AGENTS.md at the code level, not just by prompting.
"""
from __future__ import annotations

import os

import httpx

MOCKS_BASE_URL = os.environ.get("MOCKS_BASE_URL", "http://localhost:9000")


async def get_traveler_profile(traveler_id: str) -> dict:
    async with httpx.AsyncClient(base_url=MOCKS_BASE_URL, timeout=5.0) as client:
        resp = await client.get(f"/traveler-profile/{traveler_id}")
        resp.raise_for_status()
        return resp.json()


async def search_flights(origin: str, destination: str) -> dict:
    async with httpx.AsyncClient(base_url=MOCKS_BASE_URL, timeout=5.0) as client:
        resp = await client.post(
            "/flight-search", json={"origin": origin, "destination": destination}
        )
        resp.raise_for_status()
        return resp.json()


async def validate_policy(option_id: str) -> dict:
    async with httpx.AsyncClient(base_url=MOCKS_BASE_URL, timeout=5.0) as client:
        resp = await client.post("/policy/validate", json={"option_id": option_id})
        resp.raise_for_status()
        return resp.json()


# ---------------------------------------------------------------------------
# Tool definitions in the shape the Claude API's tool-use expects.
# The agent may call ONLY these three tools during the explanation step.
# ---------------------------------------------------------------------------

TOOL_DEFINITIONS = [
    {
        "name": "get_traveler_profile",
        "description": (
            "Fetch the traveler's stated preferences and loyalty tier. "
            "Use this to tailor the explanation, not to decide eligibility."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"traveler_id": {"type": "string"}},
            "required": ["traveler_id"],
        },
    },
    {
        "name": "search_flights",
        "description": (
            "Search for replacement flights between two airports. Returns "
            "candidate options with price, stops, airline, and seat status. "
            "This is the ONLY source of truth for what options exist."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "origin": {"type": "string"},
                "destination": {"type": "string"},
            },
            "required": ["origin", "destination"],
        },
    },
    {
        "name": "validate_policy",
        "description": (
            "Check whether a specific option_id passes deterministic policy "
            "rules (fare cap, seat availability). This is the ONLY source of "
            "truth for whether an option is valid — never infer validity "
            "yourself."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"option_id": {"type": "string"}},
            "required": ["option_id"],
        },
    },
]

TOOL_IMPLEMENTATIONS = {
    "get_traveler_profile": get_traveler_profile,
    "search_flights": search_flights,
    "validate_policy": validate_policy,
}
