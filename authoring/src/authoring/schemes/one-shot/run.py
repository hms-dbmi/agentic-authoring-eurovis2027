"""Run the one-shot scheme: a single LLM call to generate a Gosling spec directly.

No tools, no pipeline, no agent loop. The simplest baseline.
The LLM receives the query + data catalog + Gosling reference and outputs JSON.

Supports both raw docs and curated reference via GOSLING_REF env var.
"""

from __future__ import annotations

import json
import os
import re
import sys

import openai
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".env"))

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/
import config
from config import DEFAULT_MODEL, is_claude_model
from schemes.shared.tools import load_catalog, catalog_summary
from schemes.shared.llm import add_billing
from prompt import SYSTEM_PROMPT, INTERACTIVE_SYSTEM_PROMPT

_MODEL = DEFAULT_MODEL

_openai_client = openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"), max_retries=5)
_anthropic_client = None
_usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "cached_input_tokens": 0, "service_tiers": []}


def _get_anthropic_client():
    global _anthropic_client
    if _anthropic_client is None:
        import anthropic
        _anthropic_client = anthropic.Anthropic(api_key=os.getenv("CLAUDE_API_KEY"), max_retries=5)
    return _anthropic_client


def _track_usage_openai(resp):
    if hasattr(resp, "usage") and resp.usage:
        _usage["input_tokens"] += getattr(resp.usage, "input_tokens", 0)
        _usage["output_tokens"] += getattr(resp.usage, "output_tokens", 0)
        _usage["calls"] += 1
        add_billing(_usage, resp)


def _track_usage_anthropic(resp):
    if hasattr(resp, "usage") and resp.usage:
        _usage["input_tokens"] += getattr(resp.usage, "input_tokens", 0)
        _usage["output_tokens"] += getattr(resp.usage, "output_tokens", 0)
        _usage["calls"] += 1


def reset_usage():
    _usage["input_tokens"] = 0
    _usage["output_tokens"] = 0
    _usage["calls"] = 0
    _usage["cached_input_tokens"] = 0
    _usage["service_tiers"] = []


def get_usage() -> dict:
    return {**_usage, "service_tiers": list(_usage["service_tiers"])}


def _extract_json(text: str) -> dict | None:
    """Try to parse JSON from text, handling markdown code blocks."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except json.JSONDecodeError:
                pass
    return None


def _call_llm(system_prompt: str, messages: list[dict]) -> str:
    """Make a single LLM call. Returns raw text content."""
    if is_claude_model(_MODEL):
        client = _get_anthropic_client()
        resp = client.messages.create(
            model=_MODEL,
            max_tokens=8192,
            system=system_prompt,
            messages=messages,
        )
        _track_usage_anthropic(resp)
        return resp.content[0].text
    else:
        resp = _openai_client.responses.create(
            model=_MODEL,
            # In input, not instructions: json_object needs "json" in the input messages.
            input=[{"role": "developer", "content": system_prompt}] + messages,
            text={"format": {"type": "json_object"}},
            store=False,
            **config.reasoning_args(config.AUTHORING_REASONING_EFFORT),
        )
        _track_usage_openai(resp)
        return resp.output_text


def run_one_shot(query: str, catalog: list[dict]) -> dict:
    """Generate a Gosling spec in a single LLM call."""
    user_message = (
        f"Query: {query}\n\n"
        f"## Available datasets\n\n{catalog_summary(catalog)}"
    )

    content = _call_llm(SYSTEM_PROMPT, [{"role": "user", "content": user_message}])
    gosling_spec = _extract_json(content)

    return {
        "gosling_spec": gosling_spec,
        "raw_response": content,
        "usage": get_usage(),
    }


def run_one_shot_interactive(
    query: str,
    catalog: list[dict],
    user_proxy_prompt: str,
    max_questions: int = 1,
) -> dict:
    """Generate a Gosling spec, after at most `max_questions` clarifying questions: one by default,
    so one-shot stays a single answer (one call, or two when it asks)."""
    from eval.user_proxy import call_user_proxy

    cat_summary = catalog_summary(catalog)
    system = INTERACTIVE_SYSTEM_PROMPT
    messages = [
        {"role": "user", "content": f"Query: {query}\n\n## Available datasets\n\n{cat_summary}"},
    ]
    clarification_history = []

    for round_i in range(max_questions):
        content = _call_llm(system, messages)
        parsed = _extract_json(content)

        if parsed is None:
            question = content.strip()
            answer = call_user_proxy(user_proxy_prompt, question, model=_MODEL)
            clarification_history.append({"question": question, "answer": answer})
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": answer})
            continue

        resp_type = parsed.get("type")
        if resp_type == "question":
            question = parsed["content"]
            answer = call_user_proxy(user_proxy_prompt, question, model=_MODEL)
            clarification_history.append({"question": question, "answer": answer})
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": answer})
            continue

        if resp_type == "spec":
            gosling_spec = parsed.get("content")
        else:
            gosling_spec = parsed

        return {
            "gosling_spec": gosling_spec,
            "raw_response": content,
            "clarification_history": clarification_history,
            "usage": get_usage(),
        }

    # the questions are used up: the next call gives the spec
    messages.append({
        "role": "user",
        "content": "Please generate the final Gosling spec now with the information you have. Output only the JSON spec, no questions.",
    })
    content = _call_llm(SYSTEM_PROMPT, messages)
    gosling_spec = _extract_json(content)
    # a reply still in the question format: unwrap a spec, and a further question is no spec
    if isinstance(gosling_spec, dict) and gosling_spec.get("type") in ("spec", "question"):
        gosling_spec = gosling_spec.get("content") if gosling_spec["type"] == "spec" else None

    return {
        "gosling_spec": gosling_spec,
        "raw_response": content,
        "clarification_history": clarification_history,
        "usage": get_usage(),
    }


if __name__ == "__main__":
    catalog = load_catalog()
    queries = sys.argv[1:] or [
        "show me the H3K4me3 ChIP-seq signal on chromosome 1",
    ]

    for q in queries:
        print(f"\n{'='*70}")
        print(f"Q: {q}")
        print(f"{'='*70}")

        reset_usage()
        result = run_one_shot(q, catalog)

        spec = result.get("gosling_spec")
        u = result.get("usage", {})
        print(f"\nUsage: input={u.get('input_tokens', 0):,} output={u.get('output_tokens', 0):,} calls={u.get('calls', 0)}")
        print(f"System prompt length: {len(SYSTEM_PROMPT):,} chars")
        if spec:
            print(json.dumps(spec, indent=2)[:1000])
        else:
            print("Failed to generate spec")
            print(result.get("raw_response", "")[:500])
