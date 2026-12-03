"""Run the fixed pipeline (step 1 → step 2 → step 3) against the OpenAI or Anthropic API."""

from __future__ import annotations

import json
import os
import sys

import openai
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".env"))

from step1_data import SYSTEM_PROMPT as STEP1_PROMPT, Step1Output
from step2_encoding import SYSTEM_PROMPT as STEP2_PROMPT, Step2Output
from step3_composition import SYSTEM_PROMPT as STEP3_PROMPT, Step3Output
from tools import validate_track_spec, validate_gosling_spec
from schemes.shared.tools import catalog_summary, inspect_dataset
from schemes.shared.llm import add_billing

_client = openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"), max_retries=5)

_usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "cached_input_tokens": 0, "service_tiers": []}

_anthropic_client = None

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/
from config import GERANIUM_DIR, DATASET_VERSION, DATASET_VERSION_DIR, DEFAULT_MODEL, is_claude_model

_MODEL = DEFAULT_MODEL

_CATALOG_PATH = os.environ.get("EVAL_DATA_CATALOG", os.path.join(DATASET_VERSION_DIR, f"data_catalog_L2_{DATASET_VERSION}.json"))


def _get_anthropic_client():
    global _anthropic_client
    if _anthropic_client is None:
        import anthropic
        _anthropic_client = anthropic.Anthropic(api_key=os.getenv("CLAUDE_API_KEY"), max_retries=5)
    return _anthropic_client


def _track_usage(resp):
    if hasattr(resp, "usage") and resp.usage:
        _usage["input_tokens"] += getattr(resp.usage, "input_tokens", 0)
        _usage["output_tokens"] += getattr(resp.usage, "output_tokens", 0)
        _usage["calls"] += 1


def _track_usage_openai(resp):
    """Track usage for OpenAI Responses API (uses input_tokens/output_tokens)."""
    _track_usage(resp)
    add_billing(_usage, resp)


def _track_usage_anthropic(resp):
    """Track usage for Anthropic API (uses input_tokens/output_tokens)."""
    _track_usage(resp)


def reset_usage():
    _usage["input_tokens"] = 0
    _usage["output_tokens"] = 0
    _usage["calls"] = 0
    _usage["cached_input_tokens"] = 0
    _usage["service_tiers"] = []


def get_usage() -> dict:
    return {**_usage, "service_tiers": list(_usage["service_tiers"])}


def _load_catalog() -> list[dict]:
    with open(_CATALOG_PATH) as f:
        return json.load(f)


def _data_summary(catalog: list[dict], catalog_id: str) -> str:
    """Return the full inspect_data output for a single dataset.

    Uses inspect_dataset() which provides live field schema, sample rows,
    query instructions, and statistics — the same information available to
    agentic schemes via the inspect_data tool.
    """
    return inspect_dataset(catalog_id)


def _extract_json(text: str) -> str:
    """Extract JSON from text, handling markdown code blocks."""
    import re
    m = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.DOTALL)
    if m:
        return m.group(1)
    return text


def _call_claude(prompt: str, user_input: str) -> str:
    """Make a Claude API call and return the text response."""
    client = _get_anthropic_client()
    resp = client.messages.create(
        model=_MODEL,
        max_tokens=8192,
        system=prompt,
        messages=[{"role": "user", "content": user_input}],
    )
    _track_usage_anthropic(resp)
    return resp.content[0].text


def _call_step1(query: str, catalog: list[dict],
                existing_state: str = "(none)", extra_context: str = "") -> Step1Output:
    """Single LLM call for step 1."""
    prompt = STEP1_PROMPT.format(
        catalog_json=catalog_summary(catalog),
        existing_state=existing_state,
    )
    user_input = query
    if extra_context:
        user_input = f"{query}\n\n{extra_context}"

    if is_claude_model(_MODEL):
        text = _call_claude(prompt, user_input)
        data = json.loads(_extract_json(text))
        return Step1Output(**data)
    else:
        resp = _client.responses.parse(
            model=_MODEL,
            instructions=prompt,
            input=user_input,
            text_format=Step1Output,
            store=False,
        )
        _track_usage_openai(resp)
        return resp.output_parsed


def run_step1(query: str, catalog: list[dict],
              existing_state: str = "(none)",
              user_proxy_prompt: str | None = None) -> Step1Output:
    s1 = _call_step1(query, catalog, existing_state)

    # Handle clarification if UserProxy is available
    if s1.clarification_question and user_proxy_prompt:
        from eval.user_proxy import call_user_proxy
        answer = call_user_proxy(user_proxy_prompt, s1.clarification_question, model=_MODEL)
        extra = f"Clarification from user:\nQ: {s1.clarification_question}\nA: {answer}"
        s1 = _call_step1(query, catalog, existing_state, extra_context=extra)

    return s1


_MAX_STEP2_RETRIES = 2


def _call_step2(query: str, step1: Step1Output, fragment_idx: int, catalog: list[dict],
                extra_context: str = "", existing_track_spec: str = "(none)") -> Step2Output:
    """Single LLM call for step 2."""
    frag = step1.fragments[fragment_idx]
    prompt = STEP2_PROMPT.format(
        fragment_id=frag.id,
        fragment_description=frag.description,
        fragment_count=len(step1.fragments),
        data_summary=_data_summary(catalog, frag.catalog_id),
        existing_track_spec=existing_track_spec,
    )
    user_input = query
    if extra_context:
        user_input = f"{query}\n\n{extra_context}"

    if is_claude_model(_MODEL):
        text = _call_claude(prompt, user_input)
        data = json.loads(_extract_json(text))
        return Step2Output(**data)
    else:
        resp = _client.responses.parse(
            model=_MODEL,
            instructions=prompt,
            input=user_input,
            text_format=Step2Output,
            store=False,
        )
        _track_usage_openai(resp)
        return resp.output_parsed


def run_step2(query: str, step1: Step1Output, fragment_idx: int, catalog: list[dict],
              existing_track_spec: str = "(none)",
              user_proxy_prompt: str | None = None) -> tuple[Step2Output, list[str]]:
    """Run step 2 with validation and up to {_MAX_STEP2_RETRIES} retries.

    Returns (step2_output, validation_errors). Errors are empty if valid.
    """
    s2 = _call_step2(query, step1, fragment_idx, catalog,
                      existing_track_spec=existing_track_spec)

    # Handle clarification before validation
    if s2.clarification_question and user_proxy_prompt:
        from eval.user_proxy import call_user_proxy
        answer = call_user_proxy(user_proxy_prompt, s2.clarification_question, model=_MODEL)
        extra = f"Clarification from user:\nQ: {s2.clarification_question}\nA: {answer}"
        s2 = _call_step2(query, step1, fragment_idx, catalog, extra_context=extra,
                          existing_track_spec=existing_track_spec)

    for attempt in range(_MAX_STEP2_RETRIES):
        try:
            track = json.loads(s2.track_spec_json)
        except json.JSONDecodeError as e:
            errors = [f"Invalid JSON: {e}"]
        else:
            errors = validate_track_spec(track)

        if not errors:
            return s2, []

        # Retry with error feedback
        error_msg = (
            f"[Validation failed on attempt {attempt + 1}] "
            f"The previous track spec had the following errors:\n"
            + "\n".join(f"- {e}" for e in errors)
            + "\n\nPlease fix these issues and regenerate the track spec."
        )
        print(f"    validation errors (attempt {attempt + 1}): {errors}")
        s2 = _call_step2(query, step1, fragment_idx, catalog, extra_context=error_msg,
                          existing_track_spec=existing_track_spec)

    # Final validation after last retry
    try:
        track = json.loads(s2.track_spec_json)
        errors = validate_track_spec(track)
    except json.JSONDecodeError as e:
        errors = [f"Invalid JSON: {e}"]

    return s2, errors


_MAX_STEP3_RETRIES = 2


def _call_step3(query: str, step1: Step1Output, track_specs: list[dict],
                extra_context: str = "", existing_gosling_spec: str = "(none)") -> Step3Output:
    """Single LLM call for step 3."""
    track_specs_str = "\n\n".join(
        f"Fragment: {step1.fragments[i].id}\n{json.dumps(spec, indent=2)}"
        for i, spec in enumerate(track_specs)
    )
    prompt = STEP3_PROMPT.format(
        track_count=len(track_specs),
        track_specs=track_specs_str,
        existing_gosling_spec=existing_gosling_spec,
    )
    user_input = query
    if extra_context:
        user_input = f"{query}\n\n{extra_context}"

    if is_claude_model(_MODEL):
        text = _call_claude(prompt, user_input)
        data = json.loads(_extract_json(text))
        return Step3Output(**data)
    else:
        resp = _client.responses.parse(
            model=_MODEL,
            instructions=prompt,
            input=user_input,
            text_format=Step3Output,
            store=False,
        )
        _track_usage_openai(resp)
        return resp.output_parsed


def run_step3(query: str, step1: Step1Output, track_specs: list[dict],
              existing_gosling_spec: str = "(none)",
              user_proxy_prompt: str | None = None) -> tuple[Step3Output, list[str]]:
    """Run step 3 with validation and up to {_MAX_STEP3_RETRIES} retries.

    Returns (step3_output, validation_errors). Errors are empty if valid.
    """
    s3 = _call_step3(query, step1, track_specs,
                      existing_gosling_spec=existing_gosling_spec)

    # Handle clarification before validation
    if s3.clarification_question and user_proxy_prompt:
        from eval.user_proxy import call_user_proxy
        answer = call_user_proxy(user_proxy_prompt, s3.clarification_question, model=_MODEL)
        extra = f"Clarification from user:\nQ: {s3.clarification_question}\nA: {answer}"
        s3 = _call_step3(query, step1, track_specs, extra_context=extra,
                          existing_gosling_spec=existing_gosling_spec)

    for attempt in range(_MAX_STEP3_RETRIES):
        try:
            spec = json.loads(s3.gosling_spec_json)
        except json.JSONDecodeError as e:
            errors = [f"Invalid JSON: {e}"]
        else:
            errors = validate_gosling_spec(spec)

        if not errors:
            return s3, []

        error_msg = (
            f"[Validation failed on attempt {attempt + 1}] "
            f"The previous Gosling spec had the following errors:\n"
            + "\n".join(f"- {e}" for e in errors)
            + "\n\nPlease fix these issues and regenerate the complete spec."
        )
        print(f"    step 3 validation errors (attempt {attempt + 1}): {errors}")
        s3 = _call_step3(query, step1, track_specs, extra_context=error_msg,
                          existing_gosling_spec=existing_gosling_spec)

    # Final validation after last retry
    try:
        spec = json.loads(s3.gosling_spec_json)
        errors = validate_gosling_spec(spec)
    except json.JSONDecodeError as e:
        errors = [f"Invalid JSON: {e}"]

    return s3, errors


def run_fixed_pipeline_interactive(
    query: str,
    catalog: list[dict],
    user_proxy_prompt: str,
    max_rounds: int = 15,
) -> dict:
    """Run the fixed pipeline with a clarification loop for ambiguous queries.

    Each round runs step1→step2→step3. If any step produces a
    clarification_question or step1 returns an error (data ambiguity),
    the question/error is relayed to the user proxy and the pipeline
    restarts with the accumulated context. Validation errors within
    steps 2/3 are retried internally (not user-facing).
    """
    from eval.user_proxy import call_user_proxy

    clarification_history = []
    ctx = ""  # accumulated clarification context
    unanswered_error = False

    for _round in range(max_rounds):
        # ── Step 1: Data resolution ──
        s1 = _call_step1(query, catalog, extra_context=ctx)

        if s1.clarification_question:
            answer = call_user_proxy(user_proxy_prompt, s1.clarification_question, model=_MODEL)
            clarification_history.append({"step": 1, "question": s1.clarification_question, "answer": answer})
            ctx += f"\nUser clarification — Q: {s1.clarification_question}\nA: {answer}"
            continue

        if s1.error:
            # An unanswered error gets one best-effort round, then the run stops
            if unanswered_error:
                break
            answer = call_user_proxy(user_proxy_prompt, s1.error, model=_MODEL)
            clarification_history.append({"step": 1, "question": s1.error, "answer": answer})
            if not answer.strip():
                unanswered_error = True
                answer = ("(no answer) Build the closest spec the catalog allows "
                          "and state the limitation in a subtitle.")
            ctx += f"\nUser clarification — Q: {s1.error}\nA: {answer}"
            continue

        if not s1.fragments:
            break

        # ── Step 2: Per-fragment track encoding ──
        tracks = []
        asked = False
        for i in range(len(s1.fragments)):
            s2 = _call_step2(query, s1, i, catalog, extra_context=ctx)

            if s2.clarification_question:
                answer = call_user_proxy(user_proxy_prompt, s2.clarification_question, model=_MODEL)
                clarification_history.append({"step": 2, "question": s2.clarification_question, "answer": answer})
                ctx += f"\nUser clarification — Q: {s2.clarification_question}\nA: {answer}"
                asked = True
                break

            # Internal validation retries (not user-facing)
            valid_track = None
            for attempt in range(_MAX_STEP2_RETRIES):
                try:
                    track = json.loads(s2.track_spec_json)
                except json.JSONDecodeError as e:
                    errs = [f"Invalid JSON: {e}"]
                else:
                    errs = validate_track_spec(track)
                if not errs:
                    valid_track = track
                    break
                retry_extra = (
                    ctx + "\n"
                    f"[Attempt {attempt + 1}] Track spec errors:\n"
                    + "\n".join(f"- {e}" for e in errs)
                    + "\nFix and regenerate."
                )
                s2 = _call_step2(query, s1, i, catalog, extra_context=retry_extra)

            if valid_track is None:
                try:
                    valid_track = json.loads(s2.track_spec_json)
                except json.JSONDecodeError:
                    valid_track = {}
            tracks.append(valid_track)

        if asked:
            continue

        # ── Step 3: View composition ──
        s3 = _call_step3(query, s1, tracks, extra_context=ctx)

        if s3.clarification_question:
            answer = call_user_proxy(user_proxy_prompt, s3.clarification_question, model=_MODEL)
            clarification_history.append({"step": 3, "question": s3.clarification_question, "answer": answer})
            ctx += f"\nUser clarification — Q: {s3.clarification_question}\nA: {answer}"
            continue

        # Internal validation retries
        for attempt in range(_MAX_STEP3_RETRIES):
            try:
                spec = json.loads(s3.gosling_spec_json)
            except json.JSONDecodeError as e:
                errs = [f"Invalid JSON: {e}"]
            else:
                errs = validate_gosling_spec(spec)
            if not errs:
                return {
                    "gosling_spec": spec,
                    "clarification_history": clarification_history,
                    "usage": get_usage(),
                }
            retry_extra = (
                ctx + "\n"
                f"[Attempt {attempt + 1}] Spec errors:\n"
                + "\n".join(f"- {e}" for e in errs)
                + "\nFix and regenerate."
            )
            s3 = _call_step3(query, s1, tracks, extra_context=retry_extra)

        # Validation retries exhausted, return best effort
        try:
            spec = json.loads(s3.gosling_spec_json)
        except json.JSONDecodeError:
            spec = None
        return {
            "gosling_spec": spec,
            "clarification_history": clarification_history,
            "usage": get_usage(),
        }

    # Max clarification rounds exhausted
    return {
        "gosling_spec": None,
        "clarification_history": clarification_history,
        "usage": get_usage(),
    }


if __name__ == "__main__":
    catalog = _load_catalog()

    # Parse --output <path> flag
    args = sys.argv[1:]
    output_path = None
    if "--output" in args:
        idx = args.index("--output")
        output_path = args[idx + 1]
        args = args[:idx] + args[idx + 2:]

    queries = args or [
        "show me the H3K4me3 ChIP-seq signal on chromosome 1",
        "compare H3K4me3 and ATAC-seq signals side by side",
        "plot the Hi-C contact matrix as a heatmap",
    ]

    output_specs = []

    for q in queries:
        print(f"{'='*70}")
        print(f"Q: {q}")
        print(f"{'='*70}")

        # Step 1
        s1 = run_step1(q, catalog)
        print(f"  reasoning: {s1.reasoning[:100]}")
        if s1.error:
            print(f"  ERROR: {s1.error}")
            print()
            continue
        for f in s1.fragments:
            print(f"  [{f.catalog_id}] {f.id}: {f.description}")

        # Step 2: per fragment (with validation + retry)
        track_specs = []
        step2_failed = False
        for i, frag in enumerate(s1.fragments):
            s2, errors = run_step2(q, s1, i, catalog)
            track = json.loads(s2.track_spec_json)
            print(f"\n  --- Track spec for '{s2.fragment_id}' ---")
            print(f"  reasoning: {s2.reasoning}")
            print(f"  spec: {json.dumps(track, indent=4)}")
            if errors:
                print(f"  VALIDATION ERRORS (after retries): {errors}")
                step2_failed = True
            track_specs.append(track)

        if step2_failed:
            print("  Skipping step 3 due to step 2 validation errors.\n")
            continue

        # Step 3: view composition (with validation + retry)
        s3, errors = run_step3(q, s1, track_specs)
        gosling_spec = json.loads(s3.gosling_spec_json)
        print(f"\n  === Final Gosling spec ===")
        print(f"  reasoning: {s3.reasoning}")
        print(f"  spec: {json.dumps(gosling_spec, indent=4)}")
        if errors:
            print(f"  VALIDATION ERRORS (after retries): {errors}")
        else:
            output_specs.append(gosling_spec)

        print()

    if output_path and output_specs:
        result = output_specs[0] if len(output_specs) == 1 else output_specs
        with open(output_path, "w") as f:
            json.dump(result, f, indent=2)
        print(f"Gosling spec saved to {output_path}")
