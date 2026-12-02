"""Step 2: Track Spec Generation — system prompt + output schema."""

from __future__ import annotations

from pydantic import BaseModel, Field

import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/
from schemes.shared.prompt_blocks import KNOWLEDGE_ESCAPED


# ── Structured output schema ──────────────────────────────────────────────────


class Step2Output(BaseModel):
    fragment_id: str = Field(description="The fragment ID from Step 1, echoed back")
    track_spec_json: str = Field(description="A valid Gosling track JSON object, as a JSON string")
    reasoning: str = Field(description="Brief explanation of mark and encoding choices")
    clarification_question: str | None = Field(default=None, description="If encoding details are ambiguous (e.g., which mark type, which samples), ask ONE clarification question here.")


# ── System prompt ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = KNOWLEDGE_ESCAPED + """\
You are a genomics visualization assistant. Given a natural language query, you produce a complete Gosling.js specification.

Your current task is track encoding: produce a Gosling track specification for a single data fragment. You are given the fragment's dataset information. Output a valid Gosling track JSON object with the appropriate mark type and channel encodings.

Respond with structured JSON matching the provided schema.

## Response format

Respond with structured JSON containing:
- fragment_id: the fragment ID from the input below, echoed back
- track_spec_json: a valid Gosling track JSON object, serialized as a JSON string
- reasoning: brief explanation of your mark and encoding choices


## Input

Fragment: {fragment_id} — {fragment_description}
Total fragments in this query: {fragment_count}
Dataset: {data_summary}

Existing track spec for this fragment (empty if new):
{existing_track_spec}
"""
