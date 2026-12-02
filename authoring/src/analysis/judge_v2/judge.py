"""Score one artifact: compute inputs, evaluate gates, call the model.

The model is called once per artifact and only for what the script could not
settle. Both gates and the whole of the compatibility tables are script-side.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import time
from typing import Any

import config
from . import code_dims, compute, prompt, rubric, schema, visibility

# another family than the authoring models (OpenAI), against self-preference
DEFAULT_MODEL = "claude-sonnet-5"
MAX_ATTEMPTS = 3


def _b64(png_path: str | None) -> str | None:
    if not png_path or not os.path.exists(png_path):
        return None
    with open(png_path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def score(spec: dict, query: str, *, png_path: str | None = None,
          task: str | None = None, render_observed: dict | None = None,
          interaction_observed: dict | None = None,
          client: Any = None, model: str = DEFAULT_MODEL,
          dimensions: tuple[str, ...] | None = None,
          effort: str | None = None) -> dict:
    """Inputs, gates, and — when the gates pass — the graded dimensions.

    When a gate fails the composite is 0 and scoring STOPS: no model call is
    made and no dimension readings are produced. The gate's own `failures`
    record why. Nothing is stored under `diagnostic` any more — see the note at
    the early return.

    The same applies when there is NO SCREENSHOT (B2). Id 37 scored composite 2.0
    with no rendered image at all, reasoning purely from the spec — "a brush
    track is declared… the detail track uses the same linkingId, so the views
    can coordinate" — which is an inference about behaviour from a string match.
    `evidence_complete: false` was recorded and changed nothing, so the
    absence-is-not-success rule applied to G2's data events but never to the
    image. A visual dimension cannot be graded from a spec, so an artifact with
    no screenshot is DIAGNOSTIC, not a 2.

    (Id 37 also turns out not to render at all — `.gosling-component` never
    appears, 120s cap — which is presumably why the corpus has no screenshot for
    it. Its missing image is a render failure, not a data gap.)
    """
    inputs = compute.compute(spec, query, task, render_observed)
    # live.observe(spec): the browser's verdict on brushes and zoom conditions
    inputs["interaction_observed"] = interaction_observed
    gates = inputs["gates"]
    # the model scores only what code cannot (rubric `scored_by`)
    names = dimensions or rubric.judged_dimensions()

    # withheld deliberately (--no-screenshot) is an ablation and still scores;
    # absent because none exists is missing evidence and does not
    have_shot = png_path is not None and os.path.exists(png_path)
    # G1 reports complete=False only when validateGoslingSpec never ran. That is
    # absent evidence rather than a defect, so it blocks scoring instead of
    # scoring 0 — the same treatment as a missing screenshot.
    validated = bool(gates["G1_schema_valid"].get("complete"))
    scorable = bool(gates["gate"]) and have_shot and validated

    result: dict[str, Any] = {
        "inputs": inputs,
        "gates": gates,
        "screenshot_available": have_shot,
        "schema_validated": validated,
        "not_scorable_reason": (
            None if scorable else
            ("no_schema_validation" if not validated else
             "gate_failed" if not gates["gate"] else "no_screenshot")),
        "composite": 0.0 if not scorable else None,
        # the thirds `composite` averages (rubrics_v2.yaml `composite`), each
        # shown on its own. 0.0 alongside composite's 0.0 for the same
        # not-scorable reason; None until a dimension reading exists.
        "group_scores": {g: 0.0 for g in rubric.composite_groups()} if not scorable else None,
        "dimensions": None,
        "diagnostic": None,
        # facts the model reports the screenshot contradicts — see schema
        "disputed_facts": [],
        "problems": [],
        # recorded, never retried on — see schema.advisories
        "advisories": [],
    }

    # spec questions, settled in code before (and without) any model call
    code = code_dims.score(inputs, query) if scorable else {}
    # the visible things the code credits, for the model to check on screen
    checklist = visibility.checklist(spec, inputs) if scorable else []

    if client is None:
        # inputs, gates and the code-scored dimensions — no composite, since
        # the model-scored dimensions are missing
        if code:
            result["dimensions"] = code
        return result

    # STOP AT A FAILED GATE. No model call, no diagnostic readings.
    #
    # Earlier the dimensions were still requested and stored under `diagnostic`,
    # on the reasoning that a gate failure is when you most want to know what
    # else was wrong. Two things told against it. Those readings were repeatedly
    # misread as scores despite the labelling — the first question asked of the
    # viewer was "why are all dimensions scored if a gate fails?" — and they cost
    # a model call each on artifacts whose composite is 0 by definition. On
    # topup5 that is 13 of 21 calls spent on numbers that must not be used.
    #
    # The gate's own `failures` already say WHY it failed, which is the part
    # worth keeping; what is lost is commentary on dimensions of an artifact a
    # user cannot see.
    if not scorable:
        return result

    judged, problems, attempts = _call(client, model, query, spec, inputs,
                                       _b64(png_path), names, checklist, effort)
    result["problems"] = problems
    # per model call: seconds, tokens, accepted; a retry shows as a second entry
    result["attempts"] = attempts
    if judged is None:
        return result
    result["disputed_facts"] = judged.pop("disputed_facts", [])
    # IMAGE CHECK: a declared axis, legend or brush the screenshot does not show
    # is scored as not declared — the code rules rerun without it (visibility.py)
    verdicts = {v["id"]: v for v in judged.pop("visibility", []) if isinstance(v, dict)}
    result["visibility"] = [
        {"id": it["id"], "kind": it["kind"], "what": it["what"],
         "visible": verdicts.get(it["id"], {}).get("visible"),
         "note": verdicts.get(it["id"], {}).get("note")}
        for it in checklist]
    not_seen = [i for i, v in verdicts.items() if v.get("visible") is False]
    code.update(visibility.rescore(
        spec, query, task, render_observed, checklist, not_seen,
        inputs["interaction_observed"]))
    result["advisories"] = schema.advisories(judged, names, inputs)

    merged = {d: (judged.get(d) if d in judged else code.get(d)) for d in rubric.dimensions()
              if d in code or d in judged}
    for d in rubric.capped_dimensions():
        if d in merged:
            merged[d] = code_dims.cap_with_code(judged.get(d), code.get(d),
                                                rubric.load_rubric()[d].get("code_aspects") or ())
    # a self-linked brush: interaction charges it, query the range shown, layout neither
    if "layout_and_composition" in merged:
        merged["layout_and_composition"] = code_dims.drop_self_link_consequences(
            merged["layout_and_composition"], inputs, "layout_and_composition")
    if "layout_and_composition" in merged:
        merged["layout_and_composition"] = code_dims.cap_layout(
            merged["layout_and_composition"], inputs)
    if "encoding" in merged:
        merged["encoding"] = code_dims.cap_encoding(
            visibility.cap_encoding(merged["encoding"], checklist, not_seen), inputs)
    if "styling_and_visual_clarity" in merged:
        merged["styling_and_visual_clarity"] = code_dims.cap_styling(
            code_dims.drop_overplot_separability(
                visibility.drop_letter_notes(merged["styling_and_visual_clarity"], checklist, not_seen),
                inputs),
            inputs)
    if "proactive_enhancements" in merged:
        merged["proactive_enhancements"] = code_dims.drop_legend_axis_additions(merged["proactive_enhancements"])
    result["dimensions"] = merged
    result["group_scores"] = _group_scores(merged)
    result["composite"] = _composite(result["group_scores"])
    # near the top the composite hardly moves; the fault count does
    result["faults"] = _faults(merged)
    # for comparison while tuning: every scored dimension weighted the same
    result["dimension_mean"] = _dimension_mean(merged)

    return result


def _call(client: Any, model: str, query: str, spec: dict, inputs: dict,
          png_b64: str | None, names: tuple[str, ...], checklist: list[dict],
          effort: str | None = None):
    """One model call, retried when the response violates the rubric's rules.

    Retries feed the problems back rather than re-asking blindly: the failures
    validate_response catches are specific enough to fix.
    """
    system = prompt.system_prompt(names)
    content = prompt.user_content(query, spec, inputs, png_b64, checklist)
    ids = [it["id"] for it in checklist]
    effort = effort or config.JUDGE_REASONING_EFFORT
    if config.is_claude_model(model) and not config.CLAUDE_JUDGE_ONE_CALL:
        return _call_per_dimension(client, model, system, content, names, ids, effort)
    return _attempts(client, model, system, [{"role": "user", "content": content}],
                     names, ids, effort)


def _attempts(client: Any, model: str, system: str, messages: list,
              names: tuple[str, ...], ids: list[str], effort: str | None, label: str = ""):
    """Request, validate, and on a rubric violation send the problems back."""
    problems: list[str] = []
    attempts: list[dict] = []
    tag = f"{label}: " if label else ""
    for attempt in range(MAX_ATTEMPTS):
        t0 = time.monotonic()
        raw, stop, usage = _request(client, model, system, messages, names, ids, effort)
        attempts.append({"seconds": round(time.monotonic() - t0, 1), **usage, "accepted": False,
                         **({"dimension": label} if label else {})})
        print(f"[judge] {model} {tag}attempt {attempt + 1}: {attempts[-1]['seconds']}s, "
              f"in {usage.get('input_tokens')} / out {usage.get('output_tokens')} tokens", flush=True)
        if stop:
            problems.append(f"{tag}attempt {attempt + 1}: {stop}")
            continue
        try:
            parsed = _no_em_dash(json.loads(raw))
        except json.JSONDecodeError as e:
            problems.append(f"{tag}attempt {attempt + 1}: unparseable ({e})")
            continue
        if ids is None:
            parsed.setdefault("visibility", [])
        # Claude in one call is not decoded against the schema, so its shape is checked here
        shape = (schema.shape_errors(parsed, schema.build(names, ids or []))
                 if config.is_claude_model(model) and config.CLAUDE_JUDGE_ONE_CALL else [])
        bad = shape[:10] + (schema.validate_response(parsed, names, check_ids=ids or []) if not shape else [])
        if not bad:
            attempts[-1]["accepted"] = True
            return parsed, problems, attempts
        problems += [f"{tag}attempt {attempt + 1}: {b}" for b in bad]
        messages = messages + [
            {"role": "assistant", "content": raw},
            {"role": "user", "content":
                "That response violates the rubric's rules:\n- "
                + "\n- ".join(bad)
                + "\nReturn a corrected object. Bring the level and the evidence "
                  "into agreement, EITHER WAY: if you can name the observation "
                  "that shows the defect, add it as a '-' item and keep the "
                  "level; if you cannot, then that level is not the one your "
                  "evidence supports, so change the level. Do not invent an "
                  "observation you did not make."},
        ]
    return None, problems, attempts


def _call_per_dimension(client: Any, model: str, system: str, content: list,
                        names: tuple[str, ...], ids: list[str], effort: str | None):
    """Claude: one strict call per dimension, in parallel. Anthropic's grammar
    limit rejects the whole judge schema but accepts each dimension's. Same
    system prompt and evidence in every call; the first also answers the
    visibility checklist; disputed facts are pooled."""
    def part(i: int, name: str):
        ask = [{"type": "input_text", "text":
                f"## This reply\nScore only `{name}`; the response format allows nothing else. "
                + ("Observations another dimension owns go in `deferred`, naming that "
                   "dimension, not in `evidence`; they do not count here."
                   if schema.DEFERRED else
                   "Observations another dimension owns are left out, even if this reply is "
                   "the only place you could put them.")
                + (" Also answer the visibility checklist." if i == 0 and ids else "")}]
        return _attempts(client, model, system, [{"role": "user", "content": content + ask}],
                         (name,), ids if i == 0 else None, effort, label=name)
    with ThreadPoolExecutor(len(names)) as ex:
        parts = list(ex.map(lambda x: part(*x), enumerate(names)))
    problems = [p for _, pr, _ in parts for p in pr]
    attempts = [a for _, _, at in parts for a in at]
    if any(parsed is None for parsed, _, _ in parts):
        return None, problems, attempts
    merged = {name: parsed[name] for name, (parsed, _, _) in zip(names, parts)}
    merged["visibility"] = parts[0][0]["visibility"]
    seen, disputed = set(), []
    for parsed, _, _ in parts:
        for d in parsed.get("disputed_facts") or []:
            key = json.dumps(d, sort_keys=True)
            if key not in seen:
                seen.add(key)
                disputed.append(d)
    merged["disputed_facts"] = disputed
    return merged, problems, attempts


def client_for(model: str) -> Any:
    """The SDK client for a judge model: Anthropic for Claude, else OpenAI."""
    if config.is_claude_model(model):
        import anthropic
        return anthropic.Anthropic(api_key=config.claude_api_key(), max_retries=5)
    import openai
    return openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"), max_retries=5)


def _request(client: Any, model: str, system: str, messages: list, names, ids,
             effort: str | None) -> tuple[str, str | None, dict]:
    """One judge request: (raw JSON text, why it is unusable or None, token usage)."""
    if not config.is_claude_model(model):
        resp = client.responses.create(
            model=model, instructions=system, input=messages,
            text={"format": schema.response_format(names, check_ids=ids)},
            store=False, **config.reasoning_args(effort))
        return resp.output_text, None, _usage(resp)
    s = schema.build(names, ids or [])
    if config.CLAUDE_JUDGE_ONE_CALL:
        # the whole schema is too large for Anthropic's decoder: it goes in the prompt instead
        output_config = {"effort": effort} if effort and effort != "none" else {}
        resp = client.messages.create(
            model=model, max_tokens=16000,
            system=system + "\n\n## Response format\nReply with one JSON object and nothing else, "
                   "matching this JSON Schema exactly:\n" + json.dumps(s),
            messages=[{**m, "content": _claude_content(m["content"])} for m in messages],
            **({"output_config": output_config} if output_config else {}))
        if resp.stop_reason in ("refusal", "max_tokens"):
            return "", f"stopped: {resp.stop_reason}", _usage(resp)
        text = next((b.text for b in resp.content if b.type == "text"), "")
        # a reply wrapped in a code fence is still the object
        text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text)
        return text, None, _usage(resp)
    if ids is None:   # a later per-dimension call: the first one answers the checklist
        s = {**s, "properties": {k: v for k, v in s["properties"].items() if k != "visibility"},
             "required": [k for k in s["required"] if k != "visibility"]}
    output_config = {"format": {"type": "json_schema", "schema": _claude_schema(s)}}
    if effort and effort != "none":   # Claude has no "none"; its default then applies
        output_config["effort"] = effort
    resp = client.messages.create(
        model=model, max_tokens=16000, system=system,
        messages=[{**m, "content": _claude_content(m["content"])} for m in messages],
        output_config=output_config)
    if resp.stop_reason in ("refusal", "max_tokens"):
        return "", f"stopped: {resp.stop_reason}", _usage(resp)
    return next((b.text for b in resp.content if b.type == "text"), ""), None, _usage(resp)


def _usage(resp: Any) -> dict:
    u = getattr(resp, "usage", None)
    return {"input_tokens": getattr(u, "input_tokens", None),
            "output_tokens": getattr(u, "output_tokens", None)}


# Keywords Anthropic structured outputs reject; validate_response enforces the
# caps that matter (note length, evidence count) after the reply.
_CLAUDE_UNSUPPORTED = {"minLength", "maxLength", "minimum", "maximum", "multipleOf",
                       "minItems", "maxItems", "pattern"}


def _claude_schema(node: Any) -> Any:
    """The same schema in Anthropic's dialect: a nullable enum (type list plus
    enum, which it rejects) as anyOf, unsupported keywords dropped. Accepts the
    same values."""
    if isinstance(node, list):
        return [_claude_schema(v) for v in node]
    if not isinstance(node, dict):
        return node
    if isinstance(node.get("type"), list):
        enum = node.get("enum")
        rest = {k: v for k, v in node.items() if k not in ("type", "enum")}
        branches = [{"type": t, **({"enum": [v for v in enum if v is not None]}
                                   if enum is not None and t != "null" else {})}
                    for t in node["type"]]
        return _claude_schema({**rest, "anyOf": branches})
    return {k: _claude_schema(v) for k, v in node.items() if k not in _CLAUDE_UNSUPPORTED}


def _fit_claude(data: str, max_side: int = 8000) -> str:
    """A PNG scaled down to the Messages API's largest side; Claude downsizes
    large images before the model sees them, so this changes nothing it reads."""
    import io
    from PIL import Image
    img = Image.open(io.BytesIO(base64.b64decode(data)))
    if max(img.size) <= max_side:
        return data
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _claude_content(content: Any) -> Any:
    """Responses-API input items as Messages-API content blocks."""
    if not isinstance(content, list):
        return content
    out = []
    for item in content:
        if item.get("type") == "input_image":
            data = _fit_claude(item["image_url"].split("base64,", 1)[1])
            out.append({"type": "image", "source": {"type": "base64",
                                                    "media_type": "image/png", "data": data}})
        else:
            out.append({"type": "text", "text": item.get("text", "")})
    return out


def _no_em_dash(x: Any) -> Any:
    """Every string in the model's reply with em dashes turned into commas;
    the prompt asks for none, this makes sure."""
    if isinstance(x, str):
        return re.sub(r"\s*—\s*", ", ", x)
    if isinstance(x, list):
        return [_no_em_dash(v) for v in x]
    if isinstance(x, dict):
        return {k: _no_em_dash(v) for k, v in x.items()}
    return x


def _group_scores(judged: dict) -> dict[str, float]:
    """Mean level per rubric `composite` group. No dimension is NA any more,
    but a group whose readings are missing (an unparseable model response)
    is left out rather than counted as 0 or 2."""
    out = {}
    for g, names in rubric.composite_groups().items():
        levels = [judged[n]["level"] for n in names
                  if isinstance(judged.get(n), dict) and isinstance(judged[n].get("level"), int)]
        if levels:
            out[g] = round(sum(levels) / len(levels), 4)
    return out


def _faults(dims: dict) -> list[str]:
    """The scored dimensions below 2 (additions are unscored and not counted)."""
    scored = {d for ds in rubric.composite_groups().values() for d in ds}
    return [d for d in rubric.dimensions() if d in scored and isinstance(dims.get(d), dict)
            and isinstance(dims[d].get("level"), int) and dims[d]["level"] < 2]


def _dimension_mean(dims: dict) -> float | None:
    """Plain mean of the scored dimensions' levels (1/7 each), next to the composite's equal groups."""
    scored = {d for ds in rubric.composite_groups().values() for d in ds}
    levels = [dims[d]["level"] for d in scored
              if isinstance(dims.get(d), dict) and isinstance(dims[d].get("level"), int)]
    return round(sum(levels) / len(levels), 4) if levels else None


def _composite(group_scores: dict[str, float]) -> float:
    """gate * mean(group scores), with the gate already known to pass: equal
    thirds, see rubrics_v2.yaml `composite`. New evaluations only —
    `composite` is computed once, at score time, so stored runs keep theirs."""
    vals = list(group_scores.values())
    return round(sum(vals) / len(vals), 4) if vals else 0.0
