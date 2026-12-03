"""Run the multi-author pipeline with direct orchestration (no PG).

Same as multi-author-pg but without PGReviewer.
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
from schemes.shared.tools import make_tools, T_QDA, T_VEC, T_LSI
from schemes.shared.llm import make_client, get_api_key, aggregate_usage
from schemes.shared.messages import serialize_messages
from schemes.shared.orchestrator import ReviewDecision, ReviewDecisionInteractive, run_orchestrated_review
from prompt import (
    QDA_PROMPT, VEC_PROMPT, LSI_PROMPT, get_review_protocol,
    COLD_START_ADDENDUM, PARTIAL_EDIT_QDA, PARTIAL_EDIT_VEC, PARTIAL_EDIT_LSI,
)

_MODEL = DEFAULT_MODEL


async def run_agents(query, state=None, user_proxy=None, partial_edit=True,
                     pipeline=False):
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

    qda_addenda = COLD_START_ADDENDUM + (PARTIAL_EDIT_QDA if partial_edit else "")
    vec_addenda = COLD_START_ADDENDUM + (PARTIAL_EDIT_VEC if partial_edit else "")
    lsi_addenda = COLD_START_ADDENDUM + (PARTIAL_EDIT_LSI if partial_edit else "")

    qda_agent = AssistantAgent(
        "QDAAgent",
        description="Specialist: data-query alignment.",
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
        description="Specialist: visual elements.",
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
        description="Specialist: layout, structure and interaction.",
        model_client=client,
        tools=make_tools(state, T_LSI),
        system_message=_prompt(LSI_PROMPT, lsi_addenda),
        reflect_on_tool_use=True,
        max_tool_iterations=10,
        output_content_type=decision_type,
        output_content_type_format=decision_fmt,
    )

    agents_in_order = [qda_agent, vec_agent, lsi_agent]
    import tempfile
    output_dir = tempfile.mkdtemp(prefix="gosling_ma_")

    all_messages, screenshot_paths, event_log = await run_orchestrated_review(
        agents_in_order, query, state, output_dir,
        user_proxy=user_proxy,
        # partial edit, pipeline variant: the specialists write in turn, then the first render
        pipeline_first_round=("QDAAgent", "VECAgent", "LSIAgent") if partial_edit and pipeline else (),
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
