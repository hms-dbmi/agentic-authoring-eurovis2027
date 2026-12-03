"""System prompts for the one-shot Gosling spec generation.

The shared knowledge comes first, as in every scheme; one-shot-vanilla gets the docs only and
never asks. With a user to ask (one-shot, S2/S3), the output instruction is the question-or-spec
form instead of "the JSON spec only", and the asking wording is the agents' (prompt_blocks).
"""

from __future__ import annotations

import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/
from schemes.shared.gosling_ref import load_gosling_reference
from schemes.shared.prompt_blocks import ASK_INTENT, KNOWLEDGE, ask_early, ask_one_question


OVERVIEW = """\
You are a genomics visualization assistant. Given a natural language query, you produce a complete Gosling.js specification.
"""

TASK = """
## Your task

You will receive a natural language query and a data catalog (JSON) describing available genomics datasets. Output a single, complete, valid Gosling.js spec as a JSON object.

Use the dataset URLs and field names exactly as given in the catalog. Do not invent URLs or field names.
"""

# without a user: the spec only
OUTPUT_SPEC = """
Respond with ONLY the JSON spec, no explanation.
"""

# with a user (one-shot in S2/S3): one question at most, then the spec
OUTPUT_ASK = f"""
A user is available to answer one question before you write the spec. Respond with a JSON object in one of two forms:
- To ask: {{"type": "question", "content": "<your question>"}}
- To give the spec: {{"type": "spec", "content": <gosling_spec_object>}}

{ask_early(later=False)} {ask_one_question()} {ASK_INTENT}
"""

WORKFLOW = TASK + OUTPUT_SPEC

# one-shot-vanilla: the Gosling docs only, none of the shared knowledge.
VANILLA = os.environ.get("ONE_SHOT_VANILLA") == "1"
SYSTEM_PROMPT = (OVERVIEW + WORKFLOW + load_gosling_reference() if VANILLA
                 else KNOWLEDGE + OVERVIEW + WORKFLOW)

# one-shot with a user to ask; vanilla never gets one (eval.runner)
INTERACTIVE_SYSTEM_PROMPT = KNOWLEDGE + OVERVIEW + TASK + OUTPUT_ASK
