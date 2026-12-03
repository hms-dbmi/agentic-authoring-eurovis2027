"""JSON Schema for the judge's response, derived from the rubric.

Derived rather than hand-written alongside it, so the schema and the rubric
cannot drift apart. That drift is how the v1 pipeline ended up with a prompt
describing eight dimensions and a rubric file defining them separately.

FIELD ORDER MATTERS. Object key order is preserved in generation, so `evidence`
precedes `level`: the verdict is reached after the evidence is in context rather
than rationalised after it. Do not reorder.
"""

from __future__ import annotations

import json

from . import prompt, rubric

# The note length the prompt asks for: the `value` carries the scannable part,
# the note only the why. A soft target: an overshoot is an advisory, since a
# retry regenerates the whole reply and could move the verdict.
EVIDENCE_MAX_CHARS = 120
# Only a runaway note is rejected and retried.
EVIDENCE_HARD_MAX_CHARS = 200
# Not a target: the judge makes one item per distinct thing it judged, so the
# spec bounds the count. This only stops a runaway. `run --max-evidence 2`
# restores the old cap for the ablation that checks whether the cap moves levels.
EVIDENCE_MAX_ITEMS = 12
VALUE_MAX_CHARS = 24
# Like the note: over the target is an advisory; only a runaway value is retried.
VALUE_HARD_MAX_CHARS = 48
# Prose ablation: `run --reasoning` adds a free-text field BEFORE
# `evidence`, to test whether v1's dropped observations/justification were
# doing work (chain of thought) or only transcribing it. Off by default.
REASONING = False
_REASONING_PROP = {
    "type": "string",
    "description": (
        "Free text, written first: what you see for this dimension and how it "
        "leads to the level. Not scored; only the fields after it are."
    ),
}

# Deferral experiment: `run --deferred` adds a `deferred` list after `evidence`,
# where a per-dimension call puts what it saw that another dimension owns, so
# those observations stop landing in its own evidence. Off by default.
DEFERRED = False


def _deferred_prop(name: str) -> dict:
    others = [d for d in rubric.dimensions() if d != name]
    return {
        "type": "array",
        "maxItems": 4,
        "items": {
            "type": "object",
            "properties": {
                "owner": {"type": "string", "enum": others,
                          "description": "The dimension that owns this observation."},
                "note": {"type": "string", "maxLength": EVIDENCE_HARD_MAX_CHARS,
                         "description": "What you saw, in one short sentence."},
            },
            "required": ["owner", "note"],
            "additionalProperties": False,
        },
        "description": (
            "Observations another dimension owns: not scored here and not in "
            "`evidence`. Empty list when there are none."
        ),
    }


# proactive_enhancements emits a list, one entry per addition, rather than a
# single object — see its `output` in the rubric.
LIST_DIMENSIONS = frozenset({"proactive_enhancements"})


def _code_aspects(name: str) -> set[str]:
    """Aspects code decides for this dimension (rubric `code_aspects`): not offered
    to the model, so it cannot file a note or a verdict on them."""
    return set(rubric.load_rubric()[name].get("code_aspects") or ())


def _item_aspects(name: str) -> list[str]:
    """The aspects one evidence item can be about: the dimension's failure
    aspects minus `both`, which describes a verdict, not one observation, and
    minus those code decides."""
    ft = rubric.load_rubric()[name].get("failure_tag") or {}
    return sorted(a for a in (ft.get("aspect") or {}) if a != "both" and a not in _code_aspects(name))


def _evidence_schema(aspects: list[str], dimension: str) -> dict:
    item_props: dict = {}
    if aspects:
        # first, so the observation is framed by its subject; the UI's name column
        item_props["aspect"] = {
            "type": "string",
            "enum": aspects,
            "description": "Which part of this dimension the note is about.",
        }
    return {
        "type": "array",
        "minItems": 1,
        "maxItems": EVIDENCE_MAX_ITEMS,
        "items": {
            "type": "object",
            # `note` precedes `sign` for the same reason evidence precedes level:
            # the observation is made first, then classified.
            "properties": {
                **item_props,
                "note": {
                    "type": "string",
                    "maxLength": EVIDENCE_MAX_CHARS,
                    "description": (
                        "One thing you saw in the spec, the screenshot or the "
                        "supplied facts. The observation itself, not the rule it "
                        "satisfies or violates."
                    ),
                },
                "fact": {
                    "type": ["string", "null"],
                    "enum": list(prompt.citable_fact_names(dimension)) + [None],
                    "description": (
                        "The pre-computed fact this note rests on, by its name "
                        "in the facts block; null if it rests only on the spec "
                        "or the screenshot."
                    ),
                },
                "value": {
                    "type": "string",
                    "maxLength": VALUE_MAX_CHARS,
                    "description": (
                        "The concrete thing the note is about, in 1-3 words: "
                        "a mark name ('line'), a 'channel: field' ('y: peak')."
                    ),
                },
                "sign": {
                    "type": "string",
                    "enum": ["+", "-"],
                    "description": (
                        "'+' if the observation is good for the artifact on this "
                        "dimension, '-' if it is bad for it. NOT whether it "
                        "agrees with the level: a note explaining why something "
                        "scored 0 is '-'. Not a quota, and does not constrain "
                        "the level."
                    ),
                },
            },
            "required": [*item_props, "note", "fact", "value", "sign"],
            "additionalProperties": False,
        },
        "description": (
            "What was seen. Required even at level 2 — auditability is what lets "
            "a later rubric revision re-analyse the corpus without re-running it."
        ),
    }


def _dimension_schema(name: str, spec: dict) -> dict:
    """One dimension's object. Keys in load-bearing order."""
    labels = spec.get("labels") or {}
    ft = spec.get("failure_tag") or {}
    aspects = sorted(a for a in (ft.get("aspect") or {}) if a not in _code_aspects(name))
    natures = ft.get("natures_available") or sorted(rubric.load_rubric()["nature"])

    props: dict = {"reasoning": _REASONING_PROP} if REASONING else {}
    props["evidence"] = _evidence_schema(_item_aspects(name), name)
    if DEFERRED:
        props["deferred"] = _deferred_prop(name)
    props["level"] = {
        "type": "integer",
        "enum": [2, 1, 0],
        "description": "; ".join(f"{k}={v}" for k, v in sorted(
            labels.items(), reverse=True)),
    }
    required = (["reasoning"] if REASONING else []) + ["evidence"] + (
        ["deferred"] if DEFERRED else []) + ["level"]

    if aspects:
        props["aspect"] = {
            "type": ["string", "null"],
            "enum": aspects + [None],
            "description": (
                "Which part of this dimension's subject failed. Required when "
                "level is 1 or 0; null when level is 2."
            ),
        }
        props["nature"] = {
            "type": ["string", "null"],
            "enum": list(natures) + [None],
            "description": (
                "What kind of failure, from the shared vocabulary. Required when "
                "level is 1 or 0; null when level is 2. Note the level mapping: "
                "suboptimal=1, incompatible=0, misleading=0, incomplete=1 or 0 "
                "depending on whether the reading survives."
            ),
        }
        required += ["aspect", "nature"]

    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


def _addition_schema(name: str, spec: dict) -> dict:
    labels = spec.get("labels") or {}
    types = sorted((spec.get("addition_types") or {}).keys())
    return {
        "type": "array",
        "description": (
            "One entry per unsolicited addition. Empty list when nothing was "
            "added — this replaces a run-level NA. Do not emit a run-level score."
        ),
        "items": {
            "type": "object",
            "properties": {
                **({"reasoning": _REASONING_PROP} if REASONING else {}),
                "evidence": _evidence_schema([], name),
                "type": {"type": "string", "enum": types},
                "level": {
                    "type": "integer",
                    "enum": [2, 1, 0],
                    "description": "; ".join(
                        f"{k}={v}" for k, v in sorted(labels.items(), reverse=True)),
                },
            },
            "required": (["reasoning"] if REASONING else []) + ["evidence", "type", "level"],
            "additionalProperties": False,
        },
    }


def _disputed_facts_schema() -> dict:
    """A fact the render contradicts, reported rather than silently resolved.

    The spec is the truth for what was asked for, the render for what a reader
    sees. When a fact (computed from the spec) and the screenshot disagree, the
    score follows the render and the disagreement is listed here — a dispute is
    how a wrong fact gets found (notes, "A fact can simply be WRONG").
    """
    return {
        "type": "array",
        "description": (
            "Facts the screenshot contradicts. Empty list when none. Score the "
            "dimension by what is drawn; name the fact here."
        ),
        "items": {
            "type": "object",
            "properties": {
                "fact": {"type": "string", "enum": list(prompt.fact_names())},
                "fact_says": {"type": "string", "maxLength": EVIDENCE_MAX_CHARS},
                "render_shows": {"type": "string", "maxLength": EVIDENCE_MAX_CHARS},
            },
            "required": ["fact", "fact_says", "render_shows"],
            "additionalProperties": False,
        },
    }


def _visibility_schema(check_ids: list[str]) -> dict:
    """One verdict per checklist item (visibility.checklist): is the declared
    visible thing actually on screen. An item not seen is treated as not
    declared and the code rules rerun (judge.score)."""
    return {
        "type": "array",
        "description": "One entry per visibility checklist item; empty when there is none.",
        "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string", **({"enum": check_ids} if check_ids else {})},
                "visible": {"type": "boolean"},
                "note": {"type": "string", "maxLength": EVIDENCE_MAX_CHARS},
            },
            "required": ["id", "visible", "note"],
            "additionalProperties": False,
        },
    }


def build(dimensions: tuple[str, ...] | None = None,
          check_ids: list[str] | None = None) -> dict:
    """The response schema for one artifact.

    `dimensions` restricts the schema to a subset — used when the gates have
    failed and only some dimensions are being collected for diagnosis, or when a
    dimension is NA for this artifact.
    """
    r = rubric.load_rubric()
    names = dimensions or rubric.judged_dimensions()
    props, required = {}, []
    for name in names:
        spec = r[name]
        props[name] = (_addition_schema(name, spec) if name in LIST_DIMENSIONS
                       else _dimension_schema(name, spec))
        required.append(name)
    props["disputed_facts"] = _disputed_facts_schema()
    required.append("disputed_facts")
    props["visibility"] = _visibility_schema(check_ids or [])
    required.append("visibility")
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


def response_format(dimensions: tuple[str, ...] | None = None,
                    name: str = "gosling_judge_v2",
                    check_ids: list[str] | None = None) -> dict:
    """Wrapped as a Responses API strict structured output format (`text.format`).

    Shape must be a constraint, not a request: asking for JSON in a prompt is
    what let the v1 pipeline drift and leave 19 runs unscored.
    """
    return {
        "type": "json_schema",
        "name": name,
        "strict": True,
        "schema": build(dimensions, check_ids),
    }


# ── Post-parse validation ────────────────────────────────────────────────────
# Two things the generated schema cannot enforce, and why.
#
# The CONDITIONAL. The rubric says `aspect` and `nature` are required when the
# level is 1 or 0 and forbidden when it is 2. Strict structured output requires
# every declared property to appear in `required`, so the conditional cannot be
# expressed there — the fields are typed ["string", "null"] instead, which
# permits level 2 with an aspect and level 0 without one. Enforced here rather
# than by dropping strict mode, because strict is what guarantees the shape
# cannot drift, which is the reason for generating the schema at all.
#
# The EVIDENCE CAPS. `maxLength` and `maxItems` are advisory in practice: models
# overshoot and strict mode does not truncate. Unenforced, the ~600-chars-per-run
# target does not hold.


def validate_response(response: dict,
                      dimensions: tuple[str, ...] | None = None,
                      check_ids: list[str] | None = None) -> list[str]:
    """Problems that should trigger a retry. Empty list means acceptable.

    See `advisories` for checks that are recorded but not enforced.
    """
    problems: list[str] = []
    names = dimensions or rubric.judged_dimensions()
    if not isinstance(response.get("disputed_facts"), list):
        problems.append("disputed_facts: expected a list (empty when none)")
    vis = response.get("visibility")
    if not isinstance(vis, list):
        problems.append("visibility: expected a list (empty when there is no checklist)")
    else:
        got = [v.get("id") for v in vis if isinstance(v, dict)]
        want = list(check_ids or [])
        if sorted(got) != sorted(want):
            problems.append(f"visibility: answer every checklist item exactly once "
                            f"(expected {want}, got {got})")

    for name in names:
        got = response.get(name)
        if got is None:
            problems.append(f"{name}: missing")
            continue

        if name in LIST_DIMENSIONS:
            if not isinstance(got, list):
                problems.append(f"{name}: expected a list of additions")
                continue
            for i, item in enumerate(got):
                problems += _check_evidence(f"{name}[{i}]", item.get("evidence"),
                                            item.get("level"))
            continue

        level, aspect, nature = got.get("level"), got.get("aspect"), got.get("nature")
        problems += _check_evidence(name, got.get("evidence"), level,
                                    _item_aspects(name))
        if level == 2:
            if aspect is not None:
                problems.append(f"{name}: aspect set at level 2 ({aspect!r})")
            if nature is not None:
                problems.append(f"{name}: nature set at level 2 ({nature!r})")
        elif level in (1, 0):
            if aspect is None:
                problems.append(f"{name}: aspect required at level {level}")
            if nature is None:
                problems.append(f"{name}: nature required at level {level}")
            else:
                # the level mapping is part of the vocabulary, not advice
                fixed = {"incompatible": 0, "misleading": 0, "suboptimal": 1}
                want = fixed.get(nature)
                if want is not None and want != level:
                    problems.append(
                        f"{name}: nature {nature!r} implies level {want}, got {level}"
                    )
    return problems


def _check_evidence(where: str, evidence, level=None,
                    aspects: list[str] = ()) -> list[str]:
    """Shape and caps, plus the level-0 polarity rule (B1).

    A MARKDOWN MUST NAME THE DEFECT. Measured on the top-up: ids 948 and 500
    both scored `encoding` level 0 with two '+' notes and no '-' note — an
    unexplained 0, which cannot be checked or argued with.

    ENFORCED AT LEVEL 0 ONLY, and that boundary is measured rather than assumed.

    Extending it to level 1 was tried, on the theory that the earlier evidence
    against it was confounded — that experiment had run with a retry message
    forbidding level changes and with an older sign definition ("something you
    saw", which an absence cannot satisfy). Both had since changed. Re-measured
    over the same 21 artifacts anyway:

        level 0 only      24 markdowns,  7 unexplained, mean composite 1.623
        levels 1 and 0    14 markdowns,  0 unexplained, mean composite 1.753

    So the confounds did not explain it away. Enforcing at level 1 removes every
    unexplained markdown by removing the markdowns: findings fall 24 -> 14 and
    the mean rises. Id 666's `encoding` walked out one step at a time — level 0
    with "the fourth view renders empty in the screenshot, so the requested
    range bars are not visible", then level 1 with the note dropped, then level 2
    with no markdown at all — softening at every tightening of the rule.

    Third data point for the polarity result: a constraint on HOW a verdict must
    be reported moves the verdict rather than improving its explanation. Level 0
    is worth the trade because an unexplained 0 is the strongest claim the rubric
    can make and two of them (ids 948, 500) were simply wrong. Level 1 is not:
    the unexplained ones are surfaced by `advisories` and rendered as a visible
    flag in the viewer, so a reader can discount them without the judge being
    pushed into silence. The unexplained COUNT is itself a reportable property
    of the judge.
    """
    if not isinstance(evidence, list) or not evidence:
        return [f"{where}: evidence must be a non-empty list"]
    out = []
    if len(evidence) > EVIDENCE_MAX_ITEMS:
        out.append(f"{where}: {len(evidence)} evidence items, max {EVIDENCE_MAX_ITEMS}")
    signs = []
    for i, e in enumerate(evidence):
        if not isinstance(e, dict):
            out.append(f"{where}: evidence[{i}] is not an object")
            continue
        note, sign = e.get("note"), e.get("sign")
        if not isinstance(note, str) or not note.strip():
            out.append(f"{where}: evidence[{i}].note is not a non-empty string")
        elif len(note) > EVIDENCE_HARD_MAX_CHARS:
            out.append(f"{where}: evidence[{i}].note is {len(note)} chars, "
                       f"max {EVIDENCE_HARD_MAX_CHARS}")
        if aspects and e.get("aspect") not in aspects:
            out.append(f"{where}: evidence[{i}].aspect is {e.get('aspect')!r}, "
                       f"expected one of {list(aspects)}")
        value, fact = e.get("value"), e.get("fact")
        if not isinstance(value, str) or not value.strip() or len(value) > VALUE_HARD_MAX_CHARS:
            out.append(f"{where}: evidence[{i}].value must be a non-empty string "
                       f"of at most {VALUE_HARD_MAX_CHARS} chars")
        if fact is not None and fact not in prompt.fact_names():
            out.append(f"{where}: evidence[{i}].fact is {fact!r}, not a fact name")
        if sign not in ("+", "-"):
            out.append(f"{where}: evidence[{i}].sign is {sign!r}, expected '+' or '-'")
        else:
            signs.append(sign)
    if level == 0 and signs and "-" not in signs:
        out.append(f"{where}: level 0 but no evidence item is marked '-'. A "
                   f"level 0 asserts something present is wrong, so name the "
                   f"observation that shows it, or use the level your evidence "
                   f"supports.")
    return out


def main() -> None:  # pragma: no cover - CLI convenience
    print(json.dumps(build(), indent=2))


if __name__ == "__main__":  # pragma: no cover
    main()


def advisories(response: dict,
               dimensions: tuple[str, ...] | None = None,
               inputs: dict | None = None) -> list[str]:
    """Inconsistencies worth recording but NOT worth rejecting a response over.

    The polarity-versus-level check lives here rather than in
    `validate_response` because enforcing it changed the judgments it was meant
    to describe. Measured on 18 artifacts: requiring a '-' item at levels 1 and 0
    halved the markdowns (6 -> 3), raised the mean composite (1.905 -> 1.969),
    removed a markdown that a screenshot confirmed was correct, and left one
    artifact unscored after three attempts — the judge would not mark an ABSENCE
    ("no tooltip is declared") as something it saw, so `incomplete` faults could
    not satisfy the rule.

    A constraint on how a verdict is reported should not move the verdict. So the
    inconsistency is surfaced as data: a dimension marked down whose evidence
    names no defect is a signal about the judge, and suppressing it by retrying
    loses the signal rather than fixing it.
    """
    out: list[str] = []
    for name in (dimensions or rubric.dimensions()):
        got = response.get(name)
        entries = got if isinstance(got, list) else [got] if isinstance(got, dict) else []
        for entry in entries:
            for i, e in enumerate((entry or {}).get("evidence") or []):
                note = e.get("note") if isinstance(e, dict) else None
                if isinstance(note, str) and len(note) > EVIDENCE_MAX_CHARS:
                    out.append(f"{name}: evidence[{i}].note is {len(note)} chars, "
                               f"over the {EVIDENCE_MAX_CHARS} target")
                value = e.get("value") if isinstance(e, dict) else None
                if isinstance(value, str) and len(value) > VALUE_MAX_CHARS:
                    out.append(f"{name}: evidence[{i}].value is {len(value)} chars, "
                               f"over the {VALUE_MAX_CHARS} target")
    for name in (dimensions or rubric.dimensions()):
        got = response.get(name)
        if not isinstance(got, dict):
            continue
        level = got.get("level")
        signs = [e.get("sign") for e in (got.get("evidence") or [])
                 if isinstance(e, dict)]
        # A level 2 may legitimately carry a '-' about something this dimension
        # does not own — layout noting an empty plot area caused by a data
        # failure, for instance. So this is reported for reading, not as an
        # inconsistency: it usually means an observation leaked in from a
        # neighbouring dimension.
        if level == 2 and "-" in signs:
            out.append(f"{name}: level 2 with a '-' note — check whether the "
                       f"observation belongs to another dimension")
        # level 0 is now ENFORCED in validate_response (see B1 there), so only
        # level 1 is reported here
        if level == 1 and "-" not in signs:
            out.append(f"{name}: level 1 but no evidence item is marked "
                       f"'-' — the observation that caused the markdown is unstated")
        seen = [(e.get("aspect"), str(e.get("value", "")).strip().lower())
                for e in (got.get("evidence") or []) if isinstance(e, dict)]
        dupes = sorted({f"{a}={v}" for a, v in seen if seen.count((a, v)) > 1})
        if dupes:
            out.append(f"{name}: repeated evidence values {dupes}")
    uj = unjudged_marks(response, inputs)
    if uj:
        out.append(f"encoding: declared marks with no evidence item {uj}")
    # Citations outside the dimension's own facts: a '+' usually means
    # DIMENSION_INPUTS is too narrow, a '-' that an observation is charged to a
    # dimension that does not own it. Recorded, not blocked (see
    # prompt.citable_fact_names), so the ownership list can be widened from data.
    for name, e in _evidence_items(response, dimensions):
        fact = e.get("fact")
        if fact and fact not in prompt.owned_fact_names(name):
            out.append(f"{name}: cites {fact} outside its facts "
                       f"({e.get('sign')}) {e.get('note', '')!r}")
    return out


def _evidence_items(response: dict, dimensions: tuple[str, ...] | None = None):
    """(dimension, evidence item) for every item, list dimensions included."""
    for name in (dimensions or rubric.dimensions()):
        got = response.get(name)
        for entry in (got if isinstance(got, list) else [got]):
            if isinstance(entry, dict):
                for e in entry.get("evidence") or []:
                    if isinstance(e, dict) and e.get("by") != "code":
                        yield name, e


def citation_stats(response: dict, dimensions: tuple[str, ...] | None = None) -> dict:
    """Per dimension: evidence items citing a fact, citing outside the
    dimension's own facts, and '-' items citing nothing. A rising uncited-'-'
    share after a block is the block being worked around (fact: null)."""
    out: dict[str, dict[str, int]] = {}
    for name, e in _evidence_items(response, dimensions):
        c = out.setdefault(name, {"cited": 0, "outside": 0, "uncited_minus": 0})
        fact = e.get("fact")
        if fact:
            c["cited"] += 1
            c["outside"] += fact not in prompt.owned_fact_names(name)
        elif e.get("sign") == "-":
            c["uncited_minus"] += 1
    return out


def unjudged_marks(response: dict, inputs: dict | None) -> list[str]:
    """Declared marks that no `mark` evidence item names.

    With no count cap, a missing row should mean "not judged", never "did not
    fit" — this makes that visible. Exact match: the prompt asks for the Gosling
    mark name as the value.
    """
    enc = response.get("encoding")
    if not inputs or not isinstance(enc, dict):
        return []
    declared = {m.get("mark") for m in rubric.dig(inputs, "spec_declared.marks") or []
                if isinstance(m, dict)} - {None}
    judged = {str(e.get("value", "")).strip() for e in enc.get("evidence") or []
              if isinstance(e, dict) and e.get("aspect") == "mark"}
    return sorted(declared - judged)


def shape_errors(value, node: dict, path: str = "$") -> list[str]:
    """Where `value` breaks the JSON Schema `node`: type, enum, required and unexpected
    keys, items, anyOf. For replies not decoded against the schema (Claude in one call)."""
    if not isinstance(node, dict):
        return []
    if "anyOf" in node:
        return [] if any(not shape_errors(value, n, path) for n in node["anyOf"]) else [f"{path}: matches none of its allowed forms"]
    out = []
    kinds = node.get("type")
    if kinds is not None:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        ok = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
        def is_kind(k):
            if k == "integer":
                return isinstance(value, int) and not isinstance(value, bool)
            if k == "number":
                return isinstance(value, (int, float)) and not isinstance(value, bool)
            return isinstance(value, ok.get(k, object))
        if not any(is_kind(k) for k in kinds):
            return [f"{path}: expected {'/'.join(kinds)}"]
    if "enum" in node and value not in node["enum"]:
        out.append(f"{path}: {str(value)[:40]!r} is not one of the allowed values")
    if isinstance(value, dict):
        props = node.get("properties") or {}
        out += [f"{path}: missing {k}" for k in node.get("required") or [] if k not in value]
        if node.get("additionalProperties") is False:
            out += [f"{path}: unexpected key {k}" for k in value if k not in props]
        for k, v in value.items():
            if k in props:
                out += shape_errors(v, props[k], f"{path}.{k}")
    if isinstance(value, list) and isinstance(node.get("items"), dict):
        for i, v in enumerate(value):
            out += shape_errors(v, node["items"], f"{path}[{i}]")
    return out
