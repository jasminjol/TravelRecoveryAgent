"""
Bounded agent loop: given a broken connection and a set of already
policy-validated options, ask Claude to explain the trade-offs in plain
language. The agent may call the tools in tools.py to ground its answer,
but the *set of valid options* and their facts always come from those
tool calls — the agent must not invent prices, times, or availability.

If the LLM is unavailable, `explain_options` falls back to a templated,
still-correct explanation (AGENTS.md Section 8: "LLM outage").
"""
from __future__ import annotations

import json
import os
from typing import Any

from orchestrator.tools import TOOL_DEFINITIONS, TOOL_IMPLEMENTATIONS

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5")
MAX_TOOL_ROUNDS = 4  # bounded loop — never let the agent call tools forever

SYSTEM_PROMPT = """You are a travel recovery assistant. A traveler's connecting \
flight has been put at risk by a delay. You have already been given the \
validated replacement options as facts — do not invent, adjust, or guess at \
any price, time, airline, or availability beyond what the tools return.

Your job:
1. Briefly explain why the original connection is at risk.
2. Compare the valid options using price, arrival time, stops, and airline.
3. Recommend one option, referencing the traveler's stated preferences if useful.
4. Never claim a booking exists or has been made. You are explaining options, \
not booking them.

Keep the explanation to 3-5 short sentences plus the traveler's approval question.
"""


def _fallback_explanation(options: list[dict]) -> str:
    """Deterministic, template-based explanation used if the LLM is down."""
    if not options:
        return "No valid replacement options were found. Escalating to human support."

    lines = ["Your connection is at risk. Here are the valid alternatives:"]
    for opt in options:
        price = opt.get("fare_difference", opt.get("price", 0))
        price_str = f"+${price:.0f}" if price > 0 else (f"-${abs(price):.0f}" if price < 0 else "no change")
        lines.append(
            f"- {opt['option_id']}: {opt['airline']}, {opt.get('stops', 0)} stop(s), "
            f"arrives {opt.get('arrival_time', 'n/a')}, fare {price_str}."
        )
    lines.append("Reply with the option you'd like, or ask a question first.")
    return "\n".join(lines)


async def _run_tool(name: str, tool_input: dict) -> Any:
    impl = TOOL_IMPLEMENTATIONS.get(name)
    if impl is None:
        return {"error": f"Unknown tool: {name}"}
    try:
        return await impl(**tool_input)
    except Exception as exc:  # noqa: BLE001 - surface tool failure to the model, not a crash
        return {"error": str(exc)}


async def explain_options(
    traveler_id: str,
    disruption_summary: str,
    validated_options: list[dict],
) -> str:
    """
    Run a bounded tool-use loop asking Claude to explain the trade-offs
    between already-validated options. Falls back to a template if the
    Anthropic client/API key isn't available (LLM outage handling).
    """
    try:
        import anthropic
    except ImportError:
        return _fallback_explanation(validated_options)

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return _fallback_explanation(validated_options)

    # Some Console accounts issue keys that aren't scoped to a single
    # workspace, in which case every request must carry this header.
    # Only added when set, so keys that don't need it are unaffected.
    workspace_id = os.environ.get("ANTHROPIC_WORKSPACE_ID")
    default_headers = {"anthropic-workspace-id": workspace_id} if workspace_id else None

    client = anthropic.Anthropic(api_key=api_key, default_headers=default_headers)

    user_message = (
        f"Traveler ID: {traveler_id}\n"
        f"Disruption: {disruption_summary}\n"
        f"Validated options (ground truth, do not alter): "
        f"{json.dumps(validated_options, default=str)}\n\n"
        "Explain the trade-offs and recommend one option. You may call "
        "get_traveler_profile to check preferences before recommending."
    )

    messages: list[dict] = [{"role": "user", "content": user_message}]

    for _ in range(MAX_TOOL_ROUNDS):
        response = client.messages.create(
            model=MODEL,
            max_tokens=600,
            system=SYSTEM_PROMPT,
            tools=TOOL_DEFINITIONS,
            messages=messages,
        )

        if response.stop_reason != "tool_use":
            # Final text response
            text_blocks = [b.text for b in response.content if b.type == "text"]
            return "\n".join(text_blocks).strip() or _fallback_explanation(validated_options)

        # Execute every requested tool call, then continue the loop.
        messages.append({"role": "assistant", "content": response.content})
        tool_results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            result = await _run_tool(block.name, block.input)
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(result, default=str),
                }
            )
        messages.append({"role": "user", "content": tool_results})

    # Exceeded bounded rounds without a final answer — fail safe to template.
    return _fallback_explanation(validated_options)
