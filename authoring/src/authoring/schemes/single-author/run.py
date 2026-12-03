"""Run the single-author pipeline with direct orchestration."""

from __future__ import annotations

import asyncio
import json
import os
import sys

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".env"))

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/
from config import DEFAULT_MODEL

from autogen_agentchat.agents import AssistantAgent

from schemes.shared.state import PipelineState
from schemes.shared.tools import make_tools, T_AUTHOR
from schemes.shared.llm import make_client, get_api_key, aggregate_usage
from schemes.shared.messages import serialize_messages
from schemes.shared.orchestrator import ReviewDecision, ReviewDecisionInteractive, run_orchestrated_review
from prompt import AUTHOR_PROMPT, COLD_START_ADDENDUM, get_review_protocol

_MODEL = DEFAULT_MODEL


async def run_agents(query, state=None, user_proxy=None):
    api_key = get_api_key(_MODEL)
    if state is None:
        state = PipelineState()

    client = make_client(_MODEL, api_key, vision=True)
    interactive = user_proxy is not None
    decision_type = ReviewDecisionInteractive if interactive else ReviewDecision
    decision_fmt = ("Assessment: {assessment}\nFaults: {faults}\nChanges: {changes}\nNotes: {notes}\nAction: {action}"
                    + ("\nQuestion: {question}" if interactive else ""))

    def _prompt(base_prompt, addenda=""):
        prompt = base_prompt + addenda
        if interactive:
            prompt = prompt.replace(get_review_protocol(False), get_review_protocol(True))
        return prompt

    author = AssistantAgent(
        "GoslingAuthor",
        description="Author: edits the Gosling spec (data, visual, layout, presentation).",
        model_client=client,
        tools=make_tools(state, T_AUTHOR),
        system_message=_prompt(AUTHOR_PROMPT, COLD_START_ADDENDUM),
        reflect_on_tool_use=True,
        max_tool_iterations=10,
        output_content_type=decision_type,
        output_content_type_format=decision_fmt,
    )

    agents_in_order = [author]
    import tempfile
    output_dir = tempfile.mkdtemp(prefix="gosling_sa_")

    all_messages, screenshot_paths, event_log = await run_orchestrated_review(
        agents_in_order, query, state, output_dir,
        user_proxy=user_proxy,
    )

    out = state.to_dict()
    out["messages"] = serialize_messages(all_messages)
    out["screenshot_paths"] = screenshot_paths
    out["event_log"] = event_log
    out["usage"] = aggregate_usage(client)
    return out


async def main():
    for q in sys.argv[1:] or ["show me the H3K4me3 ChIP-seq signal on chromosome 1"]:
        print(f"\n{'='*70}\nQ: {q}\n{'='*70}")
        r = await run_agents(q)
        print(f"\n  screenshots: {len(r.get('screenshot_paths', []))}")
        s = r.get("gosling_spec")
        print(f"  spec: {json.dumps(s, indent=4)[:500]}..." if s else "  spec: None")

if __name__ == "__main__":
    asyncio.run(main())
