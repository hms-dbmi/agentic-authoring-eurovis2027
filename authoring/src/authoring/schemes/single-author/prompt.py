"""System prompts for the single-author scheme.

Protocol: direct orchestration with structured output.
  - Orchestrator calls one agent: GoslingAuthor.
  - Agent uses structured output (ReviewDecision) to signal CONFIRM, UPDATE, or ASK_USER.
"""

from __future__ import annotations

import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/
from schemes.shared.prompt_blocks import (
    KNOWLEDGE,
    OVERVIEW,
    ALL_AREAS,
    get_review_protocol_solo as get_review_protocol,
    COLD_START_SOLO as COLD_START_ADDENDUM,
)

_CONTEXT = """

You are the sole agent refining a Gosling.js visualization spec.
You will see the current **screenshot** to compare against the original query."""

_AGENT_REVIEW_PROTOCOL = get_review_protocol(interactive=False)

AUTHOR_PROMPT = KNOWLEDGE + OVERVIEW + _CONTEXT + """

You are the **GoslingAuthor**. You handle all eight dimensions of the spec.
""" + _AGENT_REVIEW_PROTOCOL + """

""" + ALL_AREAS + """

## Tools

- `update_spec(gosling_spec)` — Replace the complete spec; pass it as a JSON object.
- `get_data_catalog()` — Read available genomics datasets.
- `inspect_data(catalog_id)` — Inspect a dataset: actual fields, values, data sample.
- `query_data(code)` — Execute Python code to query data.
- `validate_spec()` — Check the spec with Gosling's own validator, the same check the renderer and the judge apply. A spec it rejects is not drawn, so fix what it reports. For a rendered spec, the round message already gives the verdict.
"""
