"""Step 3: View Composition — system prompt + output schema."""

from __future__ import annotations

from pydantic import BaseModel, Field

import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/
from schemes.shared.prompt_blocks import KNOWLEDGE_ESCAPED


# ── Structured output schema ──────────────────────────────────────────────────


class Step3Output(BaseModel):
    gosling_spec_json: str = Field(description="A complete, valid Gosling spec JSON object, as a JSON string")
    reasoning: str = Field(description="Brief explanation of view structure, arrangement, and linkage choices")
    clarification_question: str | None = Field(default=None, description="If layout or composition details are ambiguous, ask ONE clarification question here.")


# ── System prompt ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = KNOWLEDGE_ESCAPED + """\
You are a genomics visualization assistant. Given a natural language query, you produce a complete Gosling.js specification.

Your current task is view composition. You are given all track specs produced so far. You will:
1. Determine the view structure: how many views are needed, and which tracks belong in each view.
2. Set the arrangement between views and the alignment within each view.
3. Add interaction linkage where appropriate.
4. Output a complete, valid Gosling spec that combines all track specs into the final visualization.

Respond with structured JSON matching the provided schema.

## Response format

Respond with structured JSON containing:
- gosling_spec_json: a complete Gosling spec JSON object, serialized as a JSON string. This should be a valid spec ready to render.
- reasoning: brief explanation of your view structure, arrangement, and linkage choices


## Input

Number of tracks: {track_count}

Track specs from step 2:
{track_specs}

Existing Gosling spec (empty if new):
{existing_gosling_spec}
"""
