"""Run the multi-author-pg pipeline with direct orchestration.

Architecture:
  1. Agents start from blank (cold start) or an externally provided spec.
  2. Orchestrator calls agents directly in order: QDA -> VEC -> LS -> PG.
  3. Each agent uses structured output (ReviewDecision) to signal CONFIRM/UPDATE/ASK_USER.
  4. If anyone updates: new screenshot, restart all agents.
  5. If all confirm: done.
"""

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
from schemes.shared.tools import make_tools, T_QDA, T_VEC, T_LSI, T_PG
from schemes.shared.llm import make_client, get_api_key, aggregate_usage
from schemes.shared.messages import serialize_messages
from schemes.shared.orchestrator import ReviewDecision, ReviewDecisionInteractive, run_orchestrated_review
from prompt import (
    QDA_PROMPT, VEC_PROMPT, LSI_PROMPT, PG_REVIEWER_PROMPT, get_review_protocol,
    COLD_START_ADDENDUM, PARTIAL_EDIT_QDA, PARTIAL_EDIT_VEC, PARTIAL_EDIT_LSI, PARTIAL_EDIT_PG,
)

_MODEL = DEFAULT_MODEL


async def run_agents(
    query: str,
    state: PipelineState | None = None,
    user_proxy: AssistantAgent | None = None,
    partial_edit: bool = True,
    pipeline: bool = False,
) -> dict:
    """Run the multi-author-pg pipeline with direct orchestration."""
    api_key = get_api_key(_MODEL)

    if state is None:
        state = PipelineState()

    client = make_client(_MODEL, api_key, vision=True)
    interactive = user_proxy is not None
    decision_type = ReviewDecisionInteractive if interactive else ReviewDecision
    decision_fmt = ("Assessment: {assessment}\nFaults: {faults}\nChanges: {changes}\nNotes: {notes}\nAction: {action}"
                    + ("\nQuestion: {question}" if interactive else ""))

    # Swap review protocol in prompts for interactive mode
    def _prompt(base_prompt, addenda=""):
        prompt = base_prompt + addenda
        if interactive:
            non_interactive = get_review_protocol(interactive=False)
            interactive_proto = get_review_protocol(interactive=True)
            prompt = prompt.replace(non_interactive, interactive_proto)
        return prompt

    qda_addenda = COLD_START_ADDENDUM + (PARTIAL_EDIT_QDA if partial_edit else "")
    vec_addenda = COLD_START_ADDENDUM + (PARTIAL_EDIT_VEC if partial_edit else "")
    lsi_addenda = COLD_START_ADDENDUM + (PARTIAL_EDIT_LSI if partial_edit else "")
    pg_addenda = COLD_START_ADDENDUM + (PARTIAL_EDIT_PG if partial_edit else "")

    # Create agents with structured output
    qda_agent = AssistantAgent(
        "QDAAgent",
        description="Specialist: data-query alignment (datasets, fields, transforms, regions).",
        model_client=client,
        tools=make_tools(state, T_QDA),
        system_message=_prompt(QDA_PROMPT, qda_addenda),
        reflect_on_tool_use=True,
        max_tool_iterations=10,
        output_content_type=decision_type,
        output_content_type_format=decision_fmt,
    )

    vec_agent = AssistantAgent(
        "VECAgent",
        description="Specialist: visual elements (mark types, colors, overlays, encodings).",
        model_client=client,
        tools=make_tools(state, T_VEC),
        system_message=_prompt(VEC_PROMPT, vec_addenda),
        reflect_on_tool_use=True,
        max_tool_iterations=10,
        output_content_type=decision_type,
        output_content_type_format=decision_fmt,
    )

    lsi_agent = AssistantAgent(
        "LSIAgent",
        description="Specialist: layout, structure and interaction (arrangement, axes, linking, dimensions).",
        model_client=client,
        tools=make_tools(state, T_LSI),
        system_message=_prompt(LSI_PROMPT, lsi_addenda),
        reflect_on_tool_use=True,
        max_tool_iterations=10,
        output_content_type=decision_type,
        output_content_type_format=decision_fmt,
    )

    pg_reviewer = AssistantAgent(
        "PGReviewer",
        description="Reviewer: final quality review of the complete visualization — axes, dimensions, layout, interactions, mark types, colors, titles, tooltips, and overall readability.",
        model_client=client,
        tools=make_tools(state, T_PG),
        system_message=_prompt(PG_REVIEWER_PROMPT, pg_addenda),
        reflect_on_tool_use=True,
        max_tool_iterations=5,
        output_content_type=decision_type,
        output_content_type_format=decision_fmt,
    )

    agents_in_order = [qda_agent, vec_agent, lsi_agent, pg_reviewer]
    import tempfile
    output_dir = tempfile.mkdtemp(prefix="gosling_mapg_")

    # Phase 3: Orchestrated review loop
    all_messages, screenshot_paths, event_log = await run_orchestrated_review(
        agents_in_order, query, state, output_dir,
        user_proxy=user_proxy,
        # partial edit, pipeline variant: the specialists write in turn, then the first render
        pipeline_first_round=("QDAAgent", "VECAgent", "LSIAgent") if partial_edit and pipeline else (),
        skip_self_review=True,  # PG reviews all eight dimensions after every update
    )

    out = state.to_dict()
    out["messages"] = serialize_messages(all_messages)
    out["screenshot_paths"] = screenshot_paths
    out["event_log"] = event_log
    out["usage"] = aggregate_usage(client)
    return out


async def main():
    queries = sys.argv[1:] or [
        "show me the H3K4me3 ChIP-seq signal on chromosome 1",
    ]

    for q in queries:
        print(f"\n{'='*70}")
        print(f"Q: {q}")
        print(f"{'='*70}")

        final_state = await run_agents(q)

        print(f"\n  --- Final state ---")
        print(f"  screenshots: {len(final_state.get('screenshot_paths', []))}")

        spec = final_state.get("gosling_spec")
        if spec:
            print(f"  gosling_spec: {json.dumps(spec, indent=4)[:500]}...")
        else:
            print(f"  gosling_spec: None")


if __name__ == "__main__":
    asyncio.run(main())
