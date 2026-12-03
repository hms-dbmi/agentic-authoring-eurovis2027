"""UserProxy for S2/S3 evaluation scenarios.

S2: User knows exactly what visualization they want (has GT spec + datasets).
S3: User has a data-analytical goal but is open-ended about visualization choices (datasets only).
"""

from __future__ import annotations

import json
import os

from config import DEFAULT_MODEL

_USER_RULES = """\
CRITICAL RULES:
1. ONLY speak when the assistant directly asks you a question. If no one asks you anything, say nothing.
2. Answer ONLY the specific question that was asked. Do not volunteer extra information.
3. Keep each answer to one or two sentences maximum.
4. Speak as a biologist, not a developer. Use natural language only.
5. NEVER output JSON, spec fragments, code, field names, or channel mappings.
6. NEVER describe views, tracks, overlays, or any visualization grammar concepts.
7. Do not dump your full requirements upfront. Reveal information piece by piece as asked.

HOW TO ANSWER different types of questions:
- "Which dataset?" -> Name the file (e.g., "It's in the H3K27ac-resgen.multivec file").
- "Which samples?" -> Name them naturally (e.g., "The first four samples").
- "What region?" -> Describe biologically (e.g., "Chromosome 1, from about 1 to 3 million base pairs").
- "What kind of chart?" -> Describe visually (e.g., "I'd like scatter plots" or "bars would be good").
- "How to arrange?" -> Describe spatially (e.g., "Stack them vertically" or "Put them side by side").
- "Circular or linear?" -> State preference (e.g., "Circular please").
- "Any other details?" -> Only share ONE additional detail, not everything.
"""

# S2: User knows exactly what they want (has GT vis spec)
_S2_PROMPT = """\
You are a genomics researcher who wants to create a visualization. You know exactly what you want \
but you only share details when the visualization assistant asks you specific questions.

{rules}

## The visualization you want (private — do not reveal all at once, and NEVER reveal as JSON)

{gt_spec}

## Datasets involved (private)

{datasets}
"""

# S3: User has a data goal but is flexible about visualization
_S3_PROMPT = """\
You are a genomics researcher with a data analysis question. You know which datasets you want to \
explore, but you are flexible about how the visualization looks. You only share details when asked.

{rules}

HOW TO ANSWER visualization-specific questions (chart type, layout, colors, etc.):
- Be open-ended: "I'm flexible on that", "Whatever you think works best", "I don't have a strong preference".
- You may express mild preferences if asked directly: "Maybe a bar chart?" but don't insist.
- Focus on your analytical goal, not specific visual choices.

## Your analytical goal (private)

{q_ambiguous}

## Datasets involved (private)

{datasets}
"""


def make_user_proxy_prompt(
    case_metadata: dict,
    scenario: str,
    gt_spec: dict | None = None,
) -> str:
    """Build the UserProxy system prompt for S2 or S3.

    Args:
        case_metadata: TestCase.metadata dict (has q_ambiguous, q_unambiguous, datasets).
        scenario: "S2" or "S3".
        gt_spec: Ground truth Gosling spec JSON (required for S2, ignored for S3).
    """
    datasets = ", ".join(case_metadata.get("datasets", []))

    if scenario == "S2":
        return _S2_PROMPT.format(
            rules=_USER_RULES,
            gt_spec=json.dumps(gt_spec, indent=2) if gt_spec else "(not available)",
            datasets=datasets,
        )
    elif scenario == "S3":
        return _S3_PROMPT.format(
            rules=_USER_RULES,
            q_ambiguous=case_metadata.get("q_ambiguous", ""),
            datasets=datasets,
        )
    else:
        raise ValueError(f"UserProxy not applicable for scenario {scenario}")


def call_user_proxy(system_prompt: str, question: str, model: str = DEFAULT_MODEL) -> str:
    """Make a direct LLM call as the UserProxy (no AutoGen).

    Args:
        system_prompt: The UserProxy system prompt (from make_user_proxy_prompt).
        question: The clarification question from the authoring LLM.
        model: Model to use.

    Returns:
        The UserProxy's text response.
    """
    from config import is_claude_model
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))

    if is_claude_model(model):
        import anthropic
        client = anthropic.Anthropic(api_key=os.getenv("CLAUDE_API_KEY"), max_retries=5)
        resp = client.messages.create(
            model=model,
            max_tokens=512,
            system=system_prompt,
            messages=[{"role": "user", "content": question}],
        )
        return resp.content[0].text
    else:
        import openai
        client = openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"), max_retries=5)
        resp = client.responses.create(
            model=model,
            instructions=system_prompt,
            input=question,
            store=False,
        )
        return resp.output_text
