"""Interactive runner for Mode B: thin wrapper that creates UserProxy and delegates.

Each scheme's run.py accepts an optional `user_proxy` parameter.
This module creates the UserProxy agent and calls the scheme's run function.
No duplicated agent setup, screenshot logic, or team construction.
"""

from __future__ import annotations

import os
import sys

from autogen_agentchat.agents import AssistantAgent

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "authoring"))
from config import DEFAULT_MODEL

from schemes.shared.llm import make_client, get_api_key
from schemes.shared.state import PipelineState


def _make_user_proxy(user_proxy_prompt: str, model: str = DEFAULT_MODEL) -> AssistantAgent:
    """Create the UserProxy agent for Mode B, on the same client as the authors."""
    client = make_client(model, get_api_key(model))
    return AssistantAgent(
        "User",
        description="A genomics researcher requesting a visualization. Ask them to clarify ambiguous requirements.",
        model_client=client,
        system_message=user_proxy_prompt,
    )


async def run_interactive_single(
    query: str,
    user_proxy_prompt: str,
    model: str = DEFAULT_MODEL,
    state: PipelineState | None = None,
) -> dict:
    """Mode B for single-author schemes: delegates to run.py with user_proxy."""
    from run import run_agents
    user_proxy = _make_user_proxy(user_proxy_prompt, model)
    return await run_agents(query, state=state, user_proxy=user_proxy)


async def run_interactive_multi(
    query: str,
    user_proxy_prompt: str,
    model: str = DEFAULT_MODEL,
    state: PipelineState | None = None,
    scheme_type: str = "multi-author",
) -> dict:
    """Mode B for multi-author schemes: delegates to run.py with user_proxy."""
    from run import run_agents
    user_proxy = _make_user_proxy(user_proxy_prompt, model)
    return await run_agents(query, state=state, user_proxy=user_proxy)
