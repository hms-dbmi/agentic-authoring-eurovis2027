"""Shared LLM client factory for all agent-based schemes.

Extracts the duplicated client-creation and usage-tracking boilerplate
into a single module.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/
from config import is_claude_model


# ── Billing facts (cached input, service tier) ──────────────────────────────

def add_billing(usage: dict, resp) -> None:
    """Add an OpenAI response's cached input tokens and billed service tier to usage."""
    u = getattr(resp, "usage", None)
    details = getattr(u, "prompt_tokens_details", None) or getattr(u, "input_tokens_details", None)
    usage["cached_input_tokens"] = usage.get("cached_input_tokens", 0) + (getattr(details, "cached_tokens", 0) or 0)
    tier = getattr(resp, "service_tier", None)
    tiers = usage.setdefault("service_tiers", [])
    if tier and tier not in tiers:
        tiers.append(tier)


# ── Tracked client classes ──────────────────────────────────────────────────

def _make_anthropic_tracked_class():
    from autogen_ext.models.anthropic import AnthropicChatCompletionClient

    class TrackedAnthropicClient(AnthropicChatCompletionClient):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.call_count = 0

        async def create(self, *args, **kwargs):
            self.call_count += 1
            return await super().create(*args, **kwargs)

    return TrackedAnthropicClient


# ── Client factory ──────────────────────────────────────────────────────────

def make_client(model: str, api_key: str, vision: bool = False):
    """Create a tracked LLM client (OpenAI or Anthropic)."""
    if is_claude_model(model):
        cls = _make_anthropic_tracked_class()
        return cls(
            model=model,
            api_key=api_key,
            max_retries=5,
            timeout=120,
            model_info={
                "vision": vision,
                "function_calling": True,
                "json_output": True,
                "structured_output": True,
                "family": "claude-4-sonnet",
            },
        )
    # Every OpenAI model goes through the Responses API.
    from schemes.shared.responses_client import ResponsesClient
    return ResponsesClient(
        model=model,
        api_key=api_key,
        max_retries=5,
        timeout=120,
        model_info={
            "vision": vision,
            "function_calling": True,
            "json_output": True,
            "structured_output": True,
            "family": "o1",
        },
    )


def get_api_key(model: str) -> str:
    """Get the appropriate API key for the model."""
    if is_claude_model(model):
        key = os.getenv("CLAUDE_API_KEY", "")
        if not key:
            raise RuntimeError("CLAUDE_API_KEY not set in .env")
        return key
    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OPENAI_API_KEY not set in .env")
    return key


def aggregate_usage(*clients) -> dict:
    """Aggregate usage stats from multiple tracked clients."""
    total_input = 0
    total_output = 0
    total_calls = 0
    billing = {"cached_input_tokens": 0, "service_tiers": []}
    for c in clients:
        u = c.total_usage()
        total_input += u.prompt_tokens
        total_output += u.completion_tokens
        total_calls += c.call_count
        b = getattr(c, "billing", {})
        billing["cached_input_tokens"] += b.get("cached_input_tokens", 0)
        billing["service_tiers"] += [t for t in b.get("service_tiers", []) if t not in billing["service_tiers"]]
    return {
        "input_tokens": total_input,
        "output_tokens": total_output,
        "calls": total_calls,
        **billing,
    }
