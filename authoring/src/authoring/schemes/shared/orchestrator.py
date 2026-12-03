"""Direct orchestration of review agents without AutoGen team infrastructure.

Instead of routing through a PI coordinator via SelectorGroupChat, this module
calls each agent's on_messages() directly in a fixed order. Agents use structured
output (ReviewDecision) to cleanly signal CONFIRM, UPDATE, or ASK_USER.

Context sharing follows AutoGen GroupChat semantics: each agent sees only the
chat_message (final response) from other agents, NOT their tool calls or tool
results. Round messages (screenshots + spec) from the orchestrator are also
shared. Each agent's own tool history is maintained internally by AutoGen's
model_context.

Detailed experiment logging (tool calls, results, timestamps) is collected
separately for analysis, but never fed back into LLM context.
"""

from __future__ import annotations

import asyncio
import json
import os
import time as _time
from typing import Literal, Sequence

from pydantic import BaseModel
from autogen_agentchat.agents import AssistantAgent
from autogen_agentchat.messages import (
    MultiModalMessage,
    TextMessage,
    ToolCallRequestEvent,
    ToolCallExecutionEvent,
)
from autogen_core import CancellationToken, Image
from pathlib import Path

from schemes.shared.screenshot import take_screenshot, SCREENSHOT_TASK_MESSAGE
from authoring.repairs import repair
import config
from analysis.judge_v2.live import needed as live_checks_needed
from schemes.shared.interaction_check import run_interaction_check
from schemes.shared.state import PipelineState
from schemes.shared.messages import print_messages


class ReviewDecision(BaseModel):
    """Structured output for Mode A (no user interaction)."""
    assessment: str
    faults: list[str] = []  # what is still wrong, one line each; empty on CONFIRM
    changes: str = ""  # what was changed and why; empty when nothing was
    notes: str = ""    # what the next agent or round should keep or know
    action: Literal["CONFIRM", "UPDATE"]


class ReviewDecisionInteractive(BaseModel):
    """Structured output for Mode B (user proxy available)."""
    assessment: str
    faults: list[str] = []
    changes: str = ""
    notes: str = ""
    action: Literal["CONFIRM", "UPDATE", "ASK_USER"]
    question: str = ""


# Share of pixels that may differ before two renders count as visibly different;
# repeated renders of one spec differ slightly (antialiasing, data timing).
_SAME_RENDER_FRACTION = 0.001


def visibly_changed(a: str, b: str) -> bool:
    """Whether two screenshots differ by more than render noise."""
    from PIL import Image as PILImage, ImageChops
    with PILImage.open(a) as ia, PILImage.open(b) as ib:
        if ia.size != ib.size:
            return True
        diff = ImageChops.difference(ia.convert("RGB"), ib.convert("RGB")).convert("L")
        changed = sum(diff.point(lambda v: 255 if v > 16 else 0).histogram()[255:])
        return changed / (ia.size[0] * ia.size[1]) > _SAME_RENDER_FRACTION


# Keys that cannot change whether a brush or a visibility condition works, so an
# update touching only these keeps an earlier passed check.
_PRESENTATION_KEYS = {"title", "subtitle", "description", "tooltip", "color", "stroke",
                      "strokeWidth", "opacity", "legend"}


def _brush_key(spec: dict) -> str:
    """What a brush's working depends on, in order: every brush, linkingId and
    region, each with its effective layout and static (inherited, linear by
    default), and whether a brush is still overlaid. Nodes carrying none of
    these, and other tracks' layers, do not count."""
    out = []
    def walk(n, layout="linear", static=False):
        if not isinstance(n, dict):
            return
        layout, static = n.get("layout", layout), n.get("static", static)
        x = n.get("x") if isinstance(n.get("x"), dict) else {}
        rec = {k: n[k] for k in ("linkingId", "xDomain") if k in n}
        rec.update({f"x.{k}": x[k] for k in ("linkingId", "domain") if k in x})
        if n.get("mark") == "brush":
            rec["mark"] = "brush"
        if any(isinstance(c, dict) and c.get("mark") == "brush" for c in n.get("tracks") or []):
            rec["alignment"] = n.get("alignment")   # a brush must stay overlaid
        if rec:
            out.append({**rec, "layout": layout, "static": static})
        for k in ("views", "tracks"):
            for c in n.get(k) or []:
                walk(c, layout, static)
    walk(spec)
    return json.dumps(out, sort_keys=True)


def _check_key(spec: dict, check: str = "") -> str:
    """The parts of the spec a check depends on: while they are unchanged, a
    passed check still holds."""
    if check == "brush":
        return _brush_key(spec)
    def strip(node):
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k not in _PRESENTATION_KEYS}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node
    return json.dumps(strip(spec), sort_keys=True)


def _render_validation(iter_dir: str) -> str | None:
    """Gosling's verdict from the render log: "" if valid, the reason if not, None if unknown."""
    from glob import glob
    from analysis.judge_v2.gates import condense
    for path in glob(os.path.join(iter_dir, "*.render.json")):
        try:
            with open(path) as f:
                sv = (json.load(f).get("renders") or {}).get("spec_validation") or {}
        except (OSError, ValueError):
            continue
        if sv.get("state") == "success":
            return ""
        if sv.get("state") in ("warn", "error"):
            return condense(sv.get("details")) or sv.get("message") or sv["state"]
    return None


def _render_data(iter_dir: str) -> str | None:
    """Whether every data track received data at render, from the render log; None if unknown."""
    from glob import glob
    for path in glob(os.path.join(iter_dir, "*.render.json")):
        try:
            with open(path) as f:
                tracks = (json.load(f).get("renders") or {}).get("tracks_by_index") or []
        except (OSError, ValueError):
            continue
        data = [t for t in tracks if t.get("expected")]
        if not data:
            return None
        empty = [t for t in data if not t.get("got_data")]
        if not empty:
            rows = ", ".join(str(t.get("rows")) for t in data)
            return (f"Data reached every data track (rows: {rows}), so a track that looks blank "
                    "is a scale or encoding problem, not missing data.")
        names = "; ".join("+".join(t.get("marks") or ["?"]) for t in empty)
        return (f"{len(empty)} of {len(data)} data tracks received no data ({names}): "
                "check the data URL and field names.")
    return None


def _verdict(result: dict) -> str:
    return result.get("error") or result.get("verdict") or json.dumps(result)[:300]


def _passed(verdict: str) -> bool:
    return not verdict.startswith(("BROKEN", "could not verify", "interaction check", "unknown check"))


def build_screenshot_message(
    png_path: str,
    query: str,
    spec: dict | None = None,
    iteration: int = 0,
    source: str = "orchestrator",
    repairs: list[dict] | None = None,
    unchanged_by: str | None = None,
    live_checks: dict[str, str] | None = None,
    validation: str | None = None,
    data_note: str | None = None,
) -> MultiModalMessage:
    """Build a MultiModalMessage with screenshot, query context, and current spec."""
    parts = []
    if iteration == 0 and query:
        parts.append(f"Original query: {query}\n\n")
        parts.append("An initial Gosling spec has been generated and rendered.\n\n")
    else:
        parts.append(f"Screenshot after revision (iteration {iteration + 1}).\n\n")
    parts.append(SCREENSHOT_TASK_MESSAGE)
    if unchanged_by:
        parts.append(f"Note: {unchanged_by}'s last update did not visibly change the render. If it was "
                     "meant to (a fix to something you can see), that approach did not work: try a "
                     "different one, or CONFIRM and say what remains. If it was not meant to be visible "
                     "(a tooltip, a linkingId), ignore this.\n\n")
    if validation == "":
        parts.append("Gosling's validator accepts this spec (checked during rendering).\n\n")
    if data_note:
        parts.append(data_note + "\n\n")
    if live_checks:
        parts.append("The harness tested the interactions in a live render:\n"
                     + "".join(f"- {c}: {v}\n" for c, v in live_checks.items()) + "\n")
    if repairs:
        parts.append("The harness repaired the spec before rendering (keep these changes):\n"
                     + "".join(f"- {r['where']}: {r['detail']}\n" for r in repairs) + "\n")
    if spec:
        parts.append(
            "## Current Gosling Spec\n\n```json\n"
            + json.dumps(spec, indent=2)
            + "\n```\n"
        )
    text = "".join(parts)
    return MultiModalMessage(
        content=[text, Image.from_file(Path(png_path))],
        source=source,
        # for the UI trace; the agents read the same in the text
        metadata={k: json.dumps(v) for k, v in (
            ("validation", "accepts the spec" if validation == "" else None),
            ("data", data_note),
            ("live_checks", live_checks),
            ("repairs", [{"where": r["where"], "detail": r["detail"]} for r in repairs or []]),
        ) if v},
    )


_MAX_ASK_USER_PER_AGENT = 3


def build_cold_start_message(query: str, source: str = "orchestrator") -> TextMessage:
    """Build a TextMessage for cold start when no spec exists yet."""
    return TextMessage(
        content=(
            f"Original query: {query}\n\n"
            "No Gosling spec exists yet. Screenshot is unavailable.\n\n"
            "Create an initial Gosling spec for this query. "
            "Use `get_data_catalog()` to see available datasets, "
            "`inspect_data(catalog_id)` to examine fields and sample data, "
            "then `update_spec(gosling_spec)` to create the spec.\n\n"
            "Return action: UPDATE after creating the spec."
        ),
        source=source,
    )

def _build_event_log(
    agent_name: str,
    agent_messages: list,
    round_num: int,
    t0: float,
    agent_elapsed: float = 0.0,
) -> dict:
    """Build a detailed event log of an agent's activity for experiment analysis.

    This is NOT sent to other agents (they only see chat_message).
    It is collected for experiment logging / viewer.
    """
    events = []
    for msg in agent_messages:
        # created_at is stamped when autogen produced the message; reading the
        # clock here instead gave every event the time the trace was built.
        created = getattr(msg, "created_at", None)
        ts = (created.timestamp() if created else _time.time()) - t0

        if isinstance(msg, ToolCallRequestEvent):
            for call in msg.content:
                events.append({
                    "t": round(ts, 2),
                    "type": "tool_call",
                    "agent": agent_name,
                    "tool": call.name,
                    "arguments": call.arguments,
                })

        elif isinstance(msg, ToolCallExecutionEvent):
            for result in msg.content:
                events.append({
                    "t": round(ts, 2),
                    "type": "tool_result",
                    "agent": agent_name,
                    "tool": result.call_id if hasattr(result, "call_id") else "",
                    "content": result.content,
                })

        else:
            content = getattr(msg, "content", None)
            source = getattr(msg, "source", "")

            if isinstance(content, (ReviewDecision, ReviewDecisionInteractive)):
                events.append({
                    "t": round(ts, 2),
                    "type": "decision",
                    "agent": agent_name,
                    "assessment": content.assessment,
                    "faults": list(getattr(content, "faults", []) or []),
                    "changes": getattr(content, "changes", ""),
                    "notes": getattr(content, "notes", ""),
                    "action": content.action,
                    "question": getattr(content, "question", ""),
                })
            elif isinstance(content, str) and content.strip():
                events.append({
                    "t": round(ts, 2),
                    "type": "message",
                    "agent": source,
                    "content": content,
                })

    return {
        "agent": agent_name,
        "round": round_num + 1,
        "elapsed": round(agent_elapsed, 2),
        "events": events,
    }


async def run_review_round(
    agents: Sequence[AssistantAgent],
    cancellation_token: CancellationToken,
    user_proxy=None,
    shared_history: list | None = None,
    agent_cursors: dict | None = None,
    round_num: int = 0,
    t0: float = 0.0,
    event_log: list | None = None,
    continue_on_update: bool = False,
    state: PipelineState | None = None,
    updaters: list | None = None,
) -> tuple[Literal["ALL_CONFIRMED", "UPDATE"], list, str]:
    """Call each agent in order via on_messages(). Return outcome, messages, and updater name.

    `continue_on_update`: an UPDATE does not end the round; the next agent builds on
    the unrendered spec (the partial-edit authoring pipeline). The last updater is returned.

    Context sharing (GroupChat-equivalent):
    - The round's screenshot/cold-start message is already in shared_history
      before this function is called.
    - Each agent receives ALL unseen entries from shared_history, which
      includes round messages and other agents' chat_messages.
    - After responding, the agent's chat_message (final response only) is
      appended to shared_history. Tool calls and results stay internal to the
      agent's model_context -- other agents never see them.

    Decision logic:
    - If any agent returns action=UPDATE, stop immediately (need re-render).
    - If all agents return action=CONFIRM, return ALL_CONFIRMED.
    - ASK_USER is relayed to user_proxy (up to _MAX_ASK_USER_PER_AGENT times).

    Returns:
        (outcome, round_messages, updater_name) where updater_name is the agent
        that returned UPDATE (empty string if ALL_CONFIRMED).
    """
    if shared_history is None:
        shared_history = []
    last_update = ""
    if agent_cursors is None:
        agent_cursors = {}
    if event_log is None:
        event_log = []

    round_messages = []

    for agent in agents:
        if agent.name not in agent_cursors:
            agent_cursors[agent.name] = 0

        # Build input: everything unseen (includes round msg + other agents' chat_messages)
        unseen = shared_history[agent_cursors[agent.name]:]
        input_messages: list = list(unseen)

        agent_start = _time.time()
        response = await agent.on_messages(input_messages, cancellation_token)
        agent_elapsed = _time.time() - agent_start

        # Collect inner_messages for logging (NOT shared with other agents)
        agent_msgs: list = []
        if response.inner_messages:
            agent_msgs.extend(response.inner_messages)
            round_messages.extend(response.inner_messages)

        chat_msg = response.chat_message
        if chat_msg:
            agent_msgs.append(chat_msg)
            round_messages.append(chat_msg)

        action = _extract_action(chat_msg)

        # Handle ASK_USER loop
        ask_count = 0
        while action == "ASK_USER" and ask_count < _MAX_ASK_USER_PER_AGENT:
            ask_count += 1
            question = _extract_question(chat_msg)

            if user_proxy is None or not question:
                print(f"  [{agent.name}] ASK_USER ignored (no user proxy): {question[:100] if question else '(empty)'}")
                round_messages.append(
                    TextMessage(content=f"[WARNING] {agent.name} asked a question but no user is available. Question: {question}", source="orchestrator")
                )
                action = "CONFIRM"
                break

            # Relay question to user_proxy
            print(f"  [{agent.name}] ASK_USER: {question}")
            user_response = await user_proxy.on_messages(
                [TextMessage(content=question, source=agent.name)],
                cancellation_token,
            )
            if user_response.inner_messages:
                round_messages.extend(user_response.inner_messages)
            if user_response.chat_message:
                round_messages.append(user_response.chat_message)

            answer_text = ""
            if user_response.chat_message:
                answer_content = getattr(user_response.chat_message, "content", "")
                if isinstance(answer_content, str):
                    answer_text = answer_content

            print(f"  [User] {answer_text[:200]}")

            # User answer goes to shared_history so other agents can see it
            user_msg = TextMessage(content=answer_text, source="User")
            shared_history.append(user_msg)

            # Log user response
            event_log.append({
                "agent": "User",
                "round": round_num + 1,
                "elapsed": 0,
                "events": [{
                    "t": round(_time.time() - t0, 2),
                    "type": "user_response",
                    "question": question,
                    "answer": answer_text,
                    "asked_by": agent.name,
                }],
            })

            # Call the SAME agent again with the user's answer.
            followup_start = _time.time()
            followup_response = await agent.on_messages(
                [user_msg],
                cancellation_token,
            )
            agent_elapsed += _time.time() - followup_start
            if followup_response.inner_messages:
                agent_msgs.extend(followup_response.inner_messages)
                round_messages.extend(followup_response.inner_messages)

            chat_msg = followup_response.chat_message
            if chat_msg:
                agent_msgs.append(chat_msg)
                round_messages.append(chat_msg)

            action = _extract_action(chat_msg)

        # If we exhausted ASK_USER attempts and still ASK_USER, treat as CONFIRM
        if action == "ASK_USER":
            action = "CONFIRM"

        # GroupChat style: share only the chat_message with other agents
        if chat_msg:
            shared_history.append(chat_msg)
        # plus what this agent found in the data, so later agents need not repeat it;
        # added before its own cursor moves, so it is not shown back to itself
        findings = _data_findings(agent.name, agent_msgs)
        if findings is not None:
            shared_history.append(findings)
            round_messages.append(findings)
        agent_cursors[agent.name] = len(shared_history)

        # Log detailed activity for experiment analysis (not sent to LLM)
        event_log.append(_build_event_log(agent.name, agent_msgs, round_num, t0, agent_elapsed))

        if action == "UPDATE":
            if updaters is not None:
                updaters.append(agent.name)  # everyone who updated before the next render
            if not continue_on_update:
                return ("UPDATE", round_messages, agent.name)
            last_update = agent.name
            spec_now = json.dumps(state.gosling_spec, indent=2) if state is not None else "(not available)"
            note = TextMessage(source="orchestrator", content=(
                f"{agent.name} updated the spec; it has not been rendered yet. Add your parts to it.\n\n"
                f"## Current Gosling Spec\n\n```json\n{spec_now}\n```"))
            shared_history.append(note)
            round_messages.append(note)

    if continue_on_update and last_update:
        return ("UPDATE", round_messages, last_update)
    return ("ALL_CONFIRMED", round_messages, "")


# Tools whose results are facts about the data, worth sharing with the other agents.
_FINDING_TOOLS = {"inspect_data", "query_data"}
_FINDING_CHARS = {"inspect_data": 1500, "query_data": 800}


def _compact(tool: str, content: str) -> str:
    """A tool result cut to its findings: inspect_data loses its query how-to."""
    lines, skip = [], False
    for line in content.splitlines():
        if "How to query" in line:
            skip = True
        elif line.startswith("=== Data sample"):
            skip = False
        if not skip and line.strip() and not line.strip().startswith("```"):
            lines.append(line.strip())
    return "\n".join(lines)[:_FINDING_CHARS.get(tool, 800)]


def _data_findings(agent_name: str, msgs: list) -> TextMessage | None:
    """One shared message with this turn's data-tool results, or None if there were none."""
    calls, found = {}, []
    for m in msgs:
        if isinstance(m, ToolCallRequestEvent):
            calls.update({c.id: c for c in m.content})
        elif isinstance(m, ToolCallExecutionEvent):
            for r in m.content:
                call = calls.get(r.call_id)
                tool = getattr(r, "name", None) or getattr(call, "name", None)
                if tool in _FINDING_TOOLS and not getattr(r, "is_error", False):
                    found.append(f"- {tool}({getattr(call, 'arguments', '')}):\n{_compact(tool, str(r.content))}")
    if not found:
        return None
    return TextMessage(source="orchestrator", content=(
        f"Data findings from {agent_name} (checked with tools this run):\n" + "\n".join(found)
        + "\n\nUse these instead of running the same tools again. Re-check with `inspect_data` only "
          "if the spec or the screenshot contradicts them, or if the spec uses a field or value "
          "they do not cover."))


def _extract_action(chat_msg) -> Literal["CONFIRM", "UPDATE", "ASK_USER"]:
    """Extract the action from a chat message (structured or plain text)."""
    if chat_msg is None:
        return "CONFIRM"  # No response treated as implicit confirm

    content = getattr(chat_msg, "content", "")

    # Structured output: ReviewDecision or ReviewDecisionInteractive
    if isinstance(content, (ReviewDecision, ReviewDecisionInteractive)):
        return content.action

    # Pydantic model with .action attribute (StructuredMessage wrapping)
    if hasattr(content, "action"):
        return content.action

    # Fallback: parse string content
    if isinstance(content, str):
        upper = content.upper()
        if "ASK_USER" in upper:
            return "ASK_USER"
        if "UPDATE" in upper:
            return "UPDATE"
        return "CONFIRM"

    return "CONFIRM"


def _extract_question(chat_msg) -> str:
    """Extract the question from an ASK_USER response."""
    if chat_msg is None:
        return ""

    content = getattr(chat_msg, "content", "")

    if isinstance(content, ReviewDecisionInteractive):
        return content.question

    if hasattr(content, "question"):
        return getattr(content, "question", "")

    if isinstance(content, str):
        return content.strip()

    return ""


async def run_orchestrated_review(
    agents: Sequence[AssistantAgent],
    query: str,
    state: PipelineState,
    output_dir: str,
    max_rounds: int = 15,
    user_proxy=None,
    skip_self_review: bool = False,
    pipeline_first_round: Sequence[str] = (),
) -> tuple[list, list[str], list]:
    """Full orchestrated review loop: render, review, re-render until converged.

    A round opens with one round message (the render of the current spec, a failed
    render, or the cold start when there is no spec yet), then agents take turns
    until one updates (next round) or all confirm (done). A turn is one agent's call:
    its tool calls and one decision; asking the user and continuing is one turn.

    `pipeline_first_round`: the agents that, in the cold-start round, each write their
    part in turn before the first render (partial-edit mode); the others wait for it.

    `skip_self_review`: the agents that changed the spec since the last render do
    not review it; the others do. Only for teams with a reviewer
    of all eight dimensions (the -pg schemes), so every change is still checked.

    Context sharing follows GroupChat semantics: each agent sees only
    chat_messages from other agents, plus orchestrator round messages
    (screenshots + spec). Tool calls/results stay agent-internal.

    Agent ordering uses round-robin rotation: after an UPDATE, the next round
    starts from the agent that made the update. This avoids wasting calls on
    agents that already confirmed before the updater.

    Returns:
        (all_messages, screenshot_paths, event_log)
    """
    t0 = _time.time()
    all_messages: list = []
    screenshot_paths: list[str] = []
    event_log: list = []
    cancellation_token = CancellationToken()

    # Shared context: round messages (screenshots, cold-start) + agent chat_messages
    shared_history: list[MultiModalMessage | TextMessage] = []
    # Per-agent cursor: how far each agent has read in shared_history
    agent_cursors: dict[str, int] = {}

    # Round-robin: start_idx rotates based on who last updated
    agents_list = list(agents)
    start_idx = 0
    prev_png, last_updater = None, None
    prev_data = None  # the last data line sent; repeated only when it changes
    round_updaters: list[str] = []  # who updated in the last round, i.e. since the last render
    passed: dict[str, tuple[str, str]] = {}  # check -> (spec key, verdict) of its last pass

    for round_i in range(max_rounds):
        spec = state.gosling_spec

        if spec:
            # The harness repairs (authoring/repairs.py) apply before every render,
            # so agents see and build on the repaired spec instead of fighting it.
            spec, fixed = (spec, []) if config.bare() else repair(spec)
            if fixed:
                state.gosling_spec = spec
                event_log.append({"agent": "orchestrator", "round": round_i + 1, "events": [{
                    "t": round(_time.time() - t0, 2), "type": "repairs",
                    "rules": [r["rule"] for r in fixed]}]})
            # Normal: render screenshot
            iter_dir = os.path.join(output_dir, f"iter_{round_i}")
            print(f"  [round {round_i + 1}] Rendering screenshot...")
            ss_start = _time.time()
            # The live checks the judge would run (brush, disclosure) run beside the
            # render; a check that passed on an unchanged spec is not repeated.
            checks = live_checks_needed(spec)
            key = {c: _check_key(spec, c) for c in checks}
            todo = [c for c in checks if passed.get(c, ("",))[0] != key[c]]
            png_path, *results = await asyncio.gather(
                asyncio.to_thread(take_screenshot, spec, iter_dir),
                *(asyncio.to_thread(run_interaction_check, spec, c) for c in todo))
            live = {c: "passed earlier, not rerun: unchanged since then" for c in checks if c not in todo}
            for c, r in zip(todo, results):
                live[c] = _verdict(r)
                if _passed(live[c]):
                    passed[c] = (key[c], live[c])
            ss_elapsed = _time.time() - ss_start
            event_log.append({
                "agent": "orchestrator",
                "round": round_i + 1,
                "events": [{
                    "t": round(_time.time() - t0, 2),
                    "type": "screenshot",
                    "elapsed": round(ss_elapsed, 2),
                    "success": png_path is not None,
                    "output_dir": iter_dir,
                    **({"live_checks": live} if live else {}),
                }],
            })
            if png_path:
                # an update that left the render as it was: say so, so the agent
                # does not repeat an approach that has no effect
                unchanged = (last_updater if prev_png and last_updater
                             and not visibly_changed(prev_png, png_path) else None)
                if unchanged:
                    event_log[-1]["events"][0]["unchanged_by"] = unchanged
                screenshot_paths.append(png_path)
                prev_png = png_path
                data_note = _render_data(iter_dir)
                round_msg = build_screenshot_message(
                    png_path, query=query, spec=state.gosling_spec, iteration=round_i,
                    repairs=fixed, unchanged_by=unchanged, live_checks=live,
                    validation=_render_validation(iter_dir),
                    data_note=data_note if data_note != prev_data else None,
                )
                prev_data = data_note
            else:
                # Screenshot failed — let agents see the spec and fix it
                print(f"  [round {round_i + 1}] WARNING: Screenshot render failed, letting agents fix the spec.")
                round_msg = TextMessage(
                    content=(
                        f"Screenshot rendering FAILED at round {round_i + 1}. "
                        + (f"Gosling's validator rejects the spec, so it is not drawn: {reason}.\n\n"
                           if (reason := _render_validation(iter_dir)) else
                           "The current spec could not be rendered; it likely contains errors.\n\n")
                        + f"Original query: {query}\n\n"
                        "## Current Gosling Spec\n\n```json\n"
                        + json.dumps(state.gosling_spec, indent=2)
                        + "\n```\n\n"
                        "Review the spec, identify what is wrong, fix it via `update_spec`, and return UPDATE."
                    ),
                    source="orchestrator",
                    metadata={"validation": json.dumps(f"rejects the spec: {reason}")} if reason else {},
                )
        else:
            # Cold start: no spec yet, no screenshot
            print(f"  [round {round_i + 1}] No spec yet, cold start round.")
            round_msg = build_cold_start_message(query)
        # so the UI labels each agent's turn with this round, as the timing table does
        round_msg.metadata = {**(round_msg.metadata or {}), "round": str(round_i + 1)}

        # Add round message to shared history so ALL agents see it,
        # including agents that were skipped in earlier rounds.
        all_messages.append(round_msg)
        shared_history.append(round_msg)

        # Rotate agent order: start from start_idx
        n = len(agents_list)
        rotated = [agents_list[(start_idx + i) % n] for i in range(n)]
        if skip_self_review and round_updaters and n > 1:
            # nobody reviews the render of their own change; PG covers it. In the
            # pipeline several agents changed the spec before one render.
            rotated = [a for a in rotated if a.name not in round_updaters]
        round_updaters = []
        if pipeline_first_round and not spec:
            rotated = [a for a in rotated if a.name in pipeline_first_round]
        agent_names = [a.name for a in rotated]
        print(f"  [round {round_i + 1}] Agent order: {' → '.join(agent_names)}")

        outcome, round_messages, updater = await run_review_round(
            rotated, cancellation_token,
            user_proxy=user_proxy,
            shared_history=shared_history,
            agent_cursors=agent_cursors,
            round_num=round_i,
            t0=t0,
            event_log=event_log,
            continue_on_update=bool(pipeline_first_round) and not spec,
            state=state,
            updaters=round_updaters,
        )
        print_messages(round_messages)
        all_messages.extend(round_messages)

        # Check outcome
        if outcome == "UPDATE":
            # Next round starts from the agent that updated
            for idx, a in enumerate(agents_list):
                if a.name == updater:
                    start_idx = idx
                    break
            last_updater = updater
            print(f"  [round {round_i + 1}] {updater} made changes, re-rendering...")
            continue
        else:
            print(f"  [round {round_i + 1}] All agents confirmed. Done.")
            break
    else:
        print(f"  Max rounds ({max_rounds}) reached.")

    return all_messages, screenshot_paths, event_log
