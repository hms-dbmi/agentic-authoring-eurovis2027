"""Shared prompt blocks for all Gosling authoring schemes.

Every agent in every scheme gets the same KNOWLEDGE; the role blocks say only
what an agent is responsible for, never what it knows.
"""

from __future__ import annotations

import os

from schemes.shared.gosling_ref import load_gosling_reference

_KB_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "kb")


def _kb(name: str) -> str:
    with open(os.path.join(_KB_DIR, name)) as f:
        return f.read().strip()


# ── Shared knowledge ──────────────────────────────────────────────────────────
# First in every prompt, so all agents share one cached prefix.
# The bare condition (AUTHORING_BARE=1, see config.bare) leaves out the tuning rules.

_BARE = os.environ.get("AUTHORING_BARE") == "1"
KNOWLEDGE = ("# Knowledge\n\n" + _kb("genomics_kim2026.md") + "\n\n---\n\n"
             + ("" if _BARE else _kb("genomics_tuning.md") + "\n\n---\n\n")
             + _kb("general.md") + "\n\n---\n" + load_gosling_reference() + "\n\n---\n\n")

# Brace-escaped for str.format() templates (fixed-pipeline).
KNOWLEDGE_ESCAPED = KNOWLEDGE.replace("{", "{{").replace("}", "}}")


# ── Overview ──────────────────────────────────────────────────────────────────

OVERVIEW = """\
You are a genomics visualization assistant. Given a natural language query, you refine a Gosling.js specification."""


# ── Dimensions and who owns them ──────────────────────────────────────────────
# The same eight dimensions name the sections of the genomics KB. Roles only assign
# them; what is good on each lives in the knowledge.

DIMENSIONS = {
    "Data": "the right datasets, fields, transforms, regions (`xDomain`, `assembly`) and samples (`categories`)",
    "Query": "everything the query asks for is there, read as written",
    "Encoding": "marks, encoding channels, colour scales and overlay structure that fit the data",
    "Layout and Composition": "view arrangement, track order and grouping, width, height and spacing",
    "Styling and Clarity": "palette, colour consistency, opacity and titles",
    "Axes and Legends": "axes, value references and legends",
    "Interaction": "linking, brushes, tooltips and `visibility` conditions",
    "Additions": "what to add beyond the request when the query is underspecified, held to the same conventions",
}


def _list(names) -> str:
    return "\n".join(f"- **{n}**: {DIMENSIONS[n]}" for n in names)


def areas(*names: str) -> str:
    """The dimensions a role owns, and its check before confirming."""
    return f"""\
## Your dimensions

You are responsible for these dimensions; the rules for each are in the knowledge section under the same name:
{_list(names)}

Before you CONFIRM, check each of your dimensions against those rules."""


QDA_AREA = areas("Data", "Query", "Additions")
# axes and legends decode the encoding, so they go with it
VEC_AREA = areas("Encoding", "Styling and Clarity", "Axes and Legends")
LSI_AREA = areas("Layout and Composition", "Interaction")
ALL_AREAS = areas(*DIMENSIONS)

PG_REVIEWER_CONTENT = f"""\
## Your role

You review the complete visualization last, after the authors, and make it presentation-ready. The authors own all eight dimensions; you review them all, with particular attention to these three (the rules for each are in the knowledge section under the same name):
{_list(["Styling and Clarity", "Axes and Legends", "Additions"])}

## Before you CONFIRM

Check all eight dimensions against the knowledge section:
{_list(DIMENSIONS)}

Use `inspect_data` to check filter values against the data."""


# ── Cold start addenda ────────────────────────────────────────────────────────

COLD_START_SOLO = """

## Cold start

If the orchestrator indicates no spec exists yet and screenshot is unavailable:
1. Call `get_data_catalog()` to see available datasets.
2. Call `inspect_data(catalog_id)` for datasets relevant to the query.
   If you can ask the user (see the review protocol) and the query and catalog leave a choice open, ask now, before step 3.
3. Create a complete initial Gosling spec via `update_spec()`.
4. Return action: UPDATE.
"""

COLD_START_MULTI = """

## Cold start

If the orchestrator indicates no spec exists yet and screenshot is unavailable:
1. Call `get_data_catalog()` to see available datasets.
2. Call `inspect_data(catalog_id)` for datasets relevant to the query.
   If you can ask the user (see the review protocol) and the query and catalog leave a choice open, ask now, before step 3.
3. Create an initial Gosling spec via `update_spec()`.
4. Return action: UPDATE.

If the round message shows a spec, build upon it rather than starting from scratch.
"""

# For the authors of a -pg scheme, so they do not undo the reviewer's changes.
PG_HANDOFF = """
PGReviewer reviews after you and may adjust your output; keep its changes unless they are wrong."""


# ── Partial edit blocks ───────────────────────────────────────────────────────
# Partial-edit mode: each specialist writes only the parts of its own dimensions.

# Which parts of a spec each dimension covers, so a specialist knows what is its to write.
SPEC_PARTS = {
    "Data": "`data` blocks (url, type, fields), `dataTransform`, `assembly`, regions (`xDomain`), multivec `categories`",
    "Query": "that every view and track the query asks for exists",
    "Additions": "any context track or view added beyond the request",
    "Encoding": "`mark`, encoding channels (`x`, `y`, `color`, `size`, `row`, ...), colour scales, overlay layers",
    "Styling and Clarity": "colours, `opacity`, `title` and `subtitle`",
    "Layout and Composition": "`views`, `arrangement`, `layout`, track order, `width`, `height`, `spacing`",
    "Axes and Legends": "`axis` on channels, `legend`",
    "Interaction": "`linkingId`, brush layers, `tooltip`, `visibility`",
}


def partial_edit(*names: str, first: bool = False, extra: str = "") -> str:
    """The partial-edit addendum for a specialist owning `names`."""
    if first:
        turn = ("You go first: create the views and tracks the query needs, with your parts complete. "
                "For every other part, use only the minimum needed to render: one plain `mark` and the "
                "channels the data requires. Do not add titles, sizes, a brush, linking, axis settings or "
                "colours; those belong to the other specialists. List the placeholders in `notes`.\n\n")
    else:
        turn = ("If you have not yet written your parts in this run, write them now and return UPDATE, "
                "even if the placeholders would pass review: replacing them is your job here. After that, "
                "review as usual and update only for a fault.\n\n")
    parts = "\n".join(f"- **{n}**: {SPEC_PARTS[n]}" for n in names)
    return f"""

## Partial edit mode

You write only the parts of the spec that belong to your dimensions; the other specialists write theirs.

{turn}{extra}Your parts:
{parts}

- Keep every other part exactly as you find it. Where your part needs one from another dimension, leave a placeholder and say so in `notes`.
- Make your parts complete and correct: the other specialists will not write them.
"""


PARTIAL_EDIT_QDA = partial_edit("Data", "Query", "Additions", first=True)
PARTIAL_EDIT_VEC = partial_edit(
    "Encoding", "Styling and Clarity", "Axes and Legends",
    # the draft needs some mark to be valid; it must not anchor the choice
    extra=("QDA's marks are placeholders, chosen without regard to encoding: choose each mark from the "
           "data and the query as if none were set.\n\n"))
PARTIAL_EDIT_LSI = partial_edit("Layout and Composition", "Interaction")

PARTIAL_EDIT_PG = """

## Partial edit mode

The specialists have each written their parts. Review the assembled spec on all eight dimensions, with particular attention to Styling and Clarity, Axes and Legends, and Additions, and fix what remains: you may edit any part. Check especially that the parts fit together, e.g. that every placeholder was filled.
"""


# ── Review protocol functions ─────────────────────────────────────────────────

_REVIEW_PROTOCOL_SOLO_BASE = """

## Review protocol

You will see a screenshot of the current visualization.
Compare it against the original query carefully.

- If you see a fault (the query is not met, or a rule in the knowledge section is broken): fix it via `update_spec` (the round message has the current spec), then return UPDATE. A new screenshot will be rendered and you will review again. Every update costs a render and another review round.
- Do not update for taste: rewording a title, nudging a region or a range, or restyling something that already meets the query and the rules. Mention such ideas in your assessment and CONFIRM.
- If you find no fault: state why it looks correct.
{ask_user_block}
After your review, your response must indicate your decision:
- **action: CONFIRM** — when you find no fault, even if you can imagine alternatives
- **action: UPDATE** — ONLY after you have already called `update_spec` in this turn. Never return UPDATE without first calling `update_spec`.
{ask_user_action}
Fill the fields of your decision:
- **assessment**: your verdict in one or two sentences: what you verified and why you decide as you do. List what is wrong under faults, not here.
- **faults**: each thing still wrong when you looked, one short line each, e.g. "detail titles overlap the sample labels" (empty when you CONFIRM).
- **changes**: what you changed and why (leave empty if you changed nothing).
- **notes**: what the next agent or round must keep or know, e.g. "the brush uses linkingId 'detail'" (leave empty if nothing). Only facts about the spec or the user's intent, not about the harness (e.g. that no screenshot exists yet).
The harness records which tools you called, so do not list them.
"""

_REVIEW_PROTOCOL_MULTI_BASE = """

## Review protocol

You will see a screenshot of the current visualization.
Compare it against the original query carefully, focusing ONLY on your area of responsibility.

**Always start by stating your assessment**: briefly describe what you observe in the screenshot regarding your area, what matches the query, and what does not. Then act:

- If you see a fault in YOUR area (the query is not met, or a rule in the knowledge section is broken): fix it via `update_spec` (the round message has the current spec), then return UPDATE. A new screenshot will be rendered and all agents will review again. Every update costs a render and another review round.
- Do not update for taste: rewording a title, nudging a region or a range, or restyling something that already meets the query and the rules. Mention such ideas in your assessment and CONFIRM.
- If you find no fault in YOUR area: state why it looks correct.
{ask_user_block}
After your review, your response must indicate your decision:
- **action: CONFIRM** — when you find no fault in your area, even if you can imagine alternatives
- **action: UPDATE** — ONLY after you have already called `update_spec` in this turn. Never return UPDATE without first calling `update_spec`.
{ask_user_action}
Fill the fields of your decision:
- **assessment**: your verdict in one or two sentences: what you verified and why you decide as you do. List what is wrong under faults, not here.
- **faults**: each thing still wrong when you looked, one short line each, e.g. "detail titles overlap the sample labels" (empty when you CONFIRM).
- **changes**: what you changed and why (leave empty if you changed nothing).
- **notes**: what the next agent or round must keep or know, e.g. "the brush uses linkingId 'detail'" (leave empty if nothing). Only facts about the spec or the user's intent, not about the harness (e.g. that no screenshot exists yet).
The harness records which tools you called, so do not list them.

You may be called multiple times if another agent's changes affect your area.
Do NOT comment on issues outside your responsibility.
"""

# Asking the simulated user: the wording every scheme that can ask shares (the agents' review
# protocols and one-shot), so the schemes differ in what they can do, not in how they are told to ask.
ASK_INTENT = "Ask only about intent, never to check how the result renders or behaves."


def ask_early(action: str = "building a spec", area: str = "",
              choices: str = "which dataset, which sample, which region", later: bool = True) -> str:
    """When to ask: at the start, about a choice the query and catalog leave open. `later` adds
    that a later question is only for what could not be seen at the start (schemes that iterate)."""
    return (f"Ask early. In your first turn, before {action}, check whether the query and the catalog "
            f"leave a choice open{area} that changes the result ({choices}); if so, ask then."
            + (" Later, ask only about something you could not have seen at the start." if later else ""))


def ask_one_question(area: str = "") -> str:
    """How to ask: every open choice in one question, each with an option the user can accept."""
    return (f"Put every open choice{area} in that one question, each with a sensible option the user can "
            "accept, because the user answers only what you ask and each later question costs another exchange.")


_ASK_USER_BLOCK_SOLO = f"""\
- If the query is ambiguous or you need clarification about the user's intent: use action ASK_USER with your question. A user is available to answer. {ASK_INTENT}
- {ask_early()}
- {ask_one_question()}
"""

_ASK_USER_BLOCK_MULTI = f"""\
- If the query is ambiguous or you need clarification about the user's intent in YOUR area: use action ASK_USER with your question. A user is available to answer. {ASK_INTENT}
- {ask_early("building or changing the spec", " in YOUR area", "which dataset, which sample, which region, which arrangement")}
- {ask_one_question(" in YOUR area")}
"""

_ASK_USER_ACTION = """\
- **action: ASK_USER** — if you need clarification from the user (include your question)
"""


def get_review_protocol_solo(interactive: bool = False) -> str:
    """Solo-agent review protocol (no multi-agent framing)."""
    if interactive:
        return _REVIEW_PROTOCOL_SOLO_BASE.format(
            ask_user_block=_ASK_USER_BLOCK_SOLO,
            ask_user_action=_ASK_USER_ACTION,
        )
    return _REVIEW_PROTOCOL_SOLO_BASE.format(ask_user_block="", ask_user_action="")


def get_review_protocol_multi(interactive: bool = False) -> str:
    """Multi-agent review protocol (with area framing and team references)."""
    if interactive:
        return _REVIEW_PROTOCOL_MULTI_BASE.format(
            ask_user_block=_ASK_USER_BLOCK_MULTI,
            ask_user_action=_ASK_USER_ACTION,
        )
    return _REVIEW_PROTOCOL_MULTI_BASE.format(ask_user_block="", ask_user_action="")
