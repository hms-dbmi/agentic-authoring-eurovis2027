"""The judge prompt, assembled from the rubric and the computed inputs.

Two rules shape everything here.

NO REFERENCE SPEC. Principle 1 of the rubric: the rater sees the query, the spec,
the screenshot, and the supplied inputs — never a target to compare against. The
v1 pipeline passed the ground-truth spec, which is what penalised valid
alternative designs.

INPUTS ARE FACTS, NOT QUESTIONS. Anything the script computed is presented as
settled, with an instruction to confirm rather than re-derive. A rater asked to
detect what the script already knows will disagree with it, and the disagreement
will read as unreliability rather than as duplicated work.
"""

from __future__ import annotations

import json
from typing import Any

from . import rubric


def _fmt(value: Any, limit: int | None = 1200) -> str:
    s = json.dumps(value, indent=1, default=str, sort_keys=True)
    return s if limit is None or len(s) <= limit else s[:limit] + "\n… (truncated)"


# Sections that instruct the rater. Assembled from the rubric rather than
# restated, so a rubric edit changes the prompt.
RATER_FACING = (
    "description", "evidence_source", "authority", "precedence", "ambiguity", "expected_by_default",
    "calibration", "view_count", "not_observable", "na_when", "output", "scope",
)

# Everything not in RATER_FACING (and not in the explicit blocks below) is
# withheld by omission. That covers the maintainer sections — `basis`,
# `empirical_note`, `why_one_dimension`, `v1_relationship`, `naming_caveat` —
# which are about the instrument rather than the artifact, and one of which would
# actively bias scoring: `empirical_note` on styling says to expect level 0 to be
# nearly empty, a prior no rater should be handed.
#
# There was a MAINTAINER_ONLY frozenset here asserting the same thing. It was
# never referenced, and six of its eleven names — labels, conventions, levels,
# failure_tag, not_scored_here, modes — are emitted by `dimension_brief` below.
# It documented a policy the code contradicted, so it is gone rather than fixed:
# RATER_FACING plus the explicit blocks are the whole story.


def dimension_brief(name: str) -> str:
    """One dimension's scoring instructions, from the rubric."""
    spec = rubric.load_rubric()[name]
    out = [f"### {name}"]
    labels = spec.get("labels") or {}
    out.append("Levels: " + "; ".join(
        f"{k} = {v}" for k, v in sorted(labels.items(), reverse=True)))
    for key in RATER_FACING:
        if spec.get(key):
            out.append(f"{key}: {spec[key]}")
    # never cut: a cap at 2000 silently dropped styling's last conventions
    # (separability, titles) from the prompt
    for block in ("conventions", "levels", "modes", "addition_types"):
        if spec.get(block):
            out.append(f"{block}:\n{_fmt(spec[block], None)}")
    ft = spec.get("failure_tag") or {}
    code_aspects = set(spec.get("code_aspects") or ())
    if code_aspects:
        # presence is code's: the model judges only what is drawn
        out.append("DECIDED BY CODE, NOT BY YOU: whether a " + ", ".join(sorted(code_aspects))
                   + " is present (from the spec, the query and the image check). That verdict"
                   " caps your level. Judge only how the axes and legends that ARE drawn look:"
                   " whether a legend matches the marks, where axes and legends sit, whether"
                   " their text is readable. A legend, axis or value reference that is missing"
                   " or not drawn is not yours to charge, at any level.")
    if ft.get("aspect"):
        shown = {k: v for k, v in ft["aspect"].items() if k not in code_aspects}
        out.append("aspect (which part failed):\n" + _fmt(shown, 900))
    if ft.get("natures_available"):
        out.append("natures available here: " + ", ".join(ft["natures_available"]))
    if ft.get("no_suboptimal"):
        out.append(f"note: {ft['no_suboptimal']}")
    # `nature` notes carry the level calibration for specific cases and ARE
    # rater-facing, unlike the maintainer notes withheld above
    if isinstance(ft.get("nature"), str):
        out.append(f"nature guidance: {ft['nature']}")
    if spec.get("not_scored_here"):
        out.append("NOT scored here (defer to the named dimension):\n- "
                   + "\n- ".join(spec["not_scored_here"]))
    return "\n".join(out)


def system_prompt(dimensions: tuple[str, ...] | None = None) -> str:
    from . import schema  # local: schema imports this module

    r = rubric.load_rubric()
    names = dimensions or rubric.judged_dimensions()
    parts = [
        "You are scoring a generated Gosling.js genomics visualization against "
        "the query that asked for it.",
        "",
        "You will receive the query, the generated spec, a screenshot of the "
        "rendered result, and a set of PRE-COMPUTED FACTS. There is no reference "
        "or target spec, and you must not imagine one: a design that differs "
        "from what you would have produced is not thereby wrong. Judge only "
        "against the query and the conventions stated below.",
        "",
        "The pre-computed facts were derived from the spec, the Gosling "
        "documentation and the data catalog by code, not by judgment. Treat them "
        "as settled and confirm them; do not re-derive them from the screenshot "
        "and do not contradict them. Where a fact and the screenshot appear to "
        "disagree, say so in your evidence rather than overriding the fact.",
        "",
        "## Ordinal positions",
        "\n".join(f"  {k} = {v}" for k, v in sorted(r["spine"].items(), reverse=True)),
        "",
        "## Failure nature — shared across dimensions",
        "\n".join(
            f"  {k}: {v['means']} (level: {v['level']})"
            for k, v in r["nature"].items()
        ),
        "",
        "A nature largely fixes the level. Where you name one, the level must "
        "agree with the mapping above.",
        "",
        "## Ambiguity",
        "Where a query term admits more than one valid referent, ANY of the "
        "admissible readings scores 2. You may not mark a system down for "
        "resolving a choice the query left open — only for resolving it "
        "implausibly. Terms admitting several readings are supplied as facts.",
        "",
        "## Conventions are expectations, not requests",
        "Several dimensions state what a domain reader expects when the query is "
        "silent. These do NOT widen under ambiguity: a convention has a definite "
        "answer, so failing it is a failure rather than an excused omission.",
        "",
        "## Which source decides",
        "The SPEC (and the facts computed from it) is the truth for what was asked "
        "for: which data, fields, encodings and affordances were declared. The "
        "SCREENSHOT is the truth for what a reader sees: what is drawn, how it is "
        "arranged, whether it is legible. Each dimension below names its source in "
        "`evidence_source`. When a fact and the screenshot disagree about something "
        "visible, score what is drawn and list the fact under `disputed_facts` — "
        "never resolve the disagreement silently.",
        "",
        "## Dimensions scored elsewhere",
        "These are scored by code and are not in your reply: "
        + ", ".join(rubric.code_dimensions()) + ". An observation that belongs to "
        "one of them (a brush, linking, a legend's presence, data references) is "
        "left out; do not place it in a dimension you do score.",
        "",
        "## Dimensions",
    ]
    parts += [dimension_brief(n) for n in names]
    parts += [
        "",
        "## Output",
        "Return the object the schema requires and nothing else. For each "
        + ("dimension write `reasoning` FIRST (free text: what you see and how it "
           "leads to the level), then `evidence`, "
           if schema.REASONING else "dimension give `evidence` FIRST, ")
        + ("then `deferred` (what you saw that another dimension owns, naming "
           "that dimension; it is not scored here and does not go in `evidence`), "
           if schema.DEFERRED else "")
        + "then the level, then the aspect and nature when the level is 1 or 0.",
        "",
        "Make one evidence item per distinct thing you judged — every mark "
        "and channel the spec declares, for instance — and do not repeat a "
        f"value (at most {schema.EVIDENCE_MAX_ITEMS} items per dimension). "
        "One problem is one item, even when several facts point to it: a "
        "detail view that is not within the region asked for is a single item, "
        "not a second one restating it from another fact. "
        "Each starts with `aspect`: which part of the dimension it is about (a "
        "mark choice is `mark` even when you read it from encodings_declared). "
        "Then a `note` — one thing you saw — then `fact`, the name of the "
        "pre-computed fact the note rests on (null if it rests only on the spec "
        "or screenshot), then `value`, the concrete thing in 1-3 words. For a "
        "`mark` item, the Gosling mark name exactly as declared ('rect', "
        "'withinLink'); for a `channel` item, the channel and its field as "
        "declared ('y: peak', 'color: sample') — never a bare 'channels'. "
        "One channel per item. "
        "Last, a `sign`: '+' "
        "if the observation is GOOD for the artifact on this dimension, '-' if it "
        "is BAD for it. The sign describes the observation, NOT whether it agrees "
        "with the level you gave. So a note explaining why something scored 0 is "
        "'-', because what it describes is bad for the artifact, even though it "
        "is the reason for your level.",
        "",
        "The sign is not a quota. Nothing about the level depends on how the signs "
        "come out — score the artifact as you find it and label the notes "
        "according to what they describe.",
        "",
        "`disputed_facts`: one entry per pre-computed fact the screenshot "
        "contradicts — the fact's name, what it says, what the render shows. "
        "Empty list when the screenshot agrees with every fact.",
        "",
        "`visibility`: one entry per item of the visibility checklist — is that "
        "declared thing actually on screen? `visible: false` only when you can "
        "see it is absent (no axis ticks or labels on that view, no legend, no "
        "brush rectangle); a faint or small one is visible. In a circular view the "
        "chromosome labels around the ring are its genomic axis. An item you mark "
        "not visible is treated as not declared and scored as missing.",
        "",
        "Write observations, not rules: \"track title overprints the y-axis "
        "labels\" is a note; \"titles should not overlap axes\" is not. Keep each "
        f"note under {schema.EVIDENCE_MAX_CHARS} characters. Write plain sentences "
        "without em dashes.",
    ]
    return "\n".join(parts)


# The facts passed through unchanged: label shown to the judge -> dotted path in
# the computed inputs. A table rather than literals inside `user_content` so that
# what the judge sees has ONE definition, which `rubric.unsent_inputs` can then
# compare against `rubric.DIMENSION_INPUTS` without a second list to keep in sync.
PASSTHROUGH: tuple[tuple[str, str], ...] = (
    ("requested_data_elements", "query_derived.requested_elements"),
    ("elements_missing", "derived.elements_missing"),
    # which sample rows the query asks for vs which rows the spec draws
    ("sample_selection", "derived.sample_selection"),
    # rows loaded (categories/filters) but given no lane (row domain) still set
    # the shared y range; the judge confirms on the screenshot whether it hurts
    ("y_range_from_undrawn_rows", "derived.y_range_rows"),
    ("dataset_ambiguity", "query_derived.reference_ambiguous"),
    ("conventions_applicable", "derived.conventions_applicable"),
    ("idioms_built", "spec_declared.idioms_built"),
    ("layout_declared", "spec_declared.layout"),
    ("interaction_declared", "spec_declared.interaction"),
    ("axes_and_legends_declared", "spec_declared.axes_legends"),
    ("styling_declared", "spec_declared.styling"),
    ("field_resolution", "catalog_resolved.field_resolves"),
    ("assembly_match", "catalog_resolved.assembly_match"),
    ("inline_data_blocks", "derived.inline_values_final"),
    ("view_order", "derived.view_order"),
    # drawn widths of the linear rows; `mismatched` caps layout at 1 in code
    ("drawn_widths", "derived.drawn_widths"),
    # tracks drawn over a narrower range than declared (a view pulled by linking)
    ("drawn_ranges", "derived.drawn_ranges"),
    # one entry per track: its mark and the channels bound on it
    ("encodings_declared", "spec_declared.channels"),
    ("data_blocks_declared", "spec_declared.data_blocks"),
    ("data_types_declared", "spec_declared.data_types"),
)

def passthrough() -> tuple[tuple[str, str], ...]:
    """PASSTHROUGH minus facts only code-scored dimensions use.

    Those dimensions never reach the model (rubric `scored_by: code`), so
    sending their facts would spend context on evidence nothing reads. A fact
    claimed by no dimension is kept: nothing says it is unneeded.
    """
    claimers: dict[str, set[str]] = {}
    for dim, paths in rubric.DIMENSION_INPUTS.items():
        for p in paths:
            claimers.setdefault(p, set()).add(dim)
    code = set(rubric.code_dimensions())
    return tuple((label, path) for label, path in PASSTHROUGH
                 if not (claimers.get(path) and claimers[path] <= code))


def owned_fact_names(dimension: str) -> frozenset[str]:
    """The prompt names of the facts a dimension owns (rubric.DIMENSION_INPUTS),
    plus gate_verdict, which bears on every dimension."""
    paths = rubric.DIMENSION_INPUTS.get(dimension, ())
    names = {label for label, p in passthrough()
             if any(p == q or p.startswith(q + ".") for q in paths)}
    names |= {rubric.FOLDED_INTO[p] for p in paths if p in rubric.FOLDED_INTO}
    if "catalog_resolved.field_canonical" in paths:
        names.add("category_selection")
    return frozenset(names | {"gate_verdict"})


def citable_fact_names(dimension: str) -> tuple[str, ...]:
    """What an evidence item of this dimension may cite: only the facts it owns
    (rubric.DIMENSION_INPUTS, plus gate_verdict), enforced by the `fact` enum, so
    a note cannot rest on another dimension's facts. A note that needs one is
    written with `fact: null`; a rise in uncited '-' notes is the sign that an
    ownership list is too narrow."""
    own = owned_fact_names(dimension)
    return tuple(n for n in fact_names() if n in own)


def fact_names() -> tuple[str, ...]:
    """Every top-level fact name the judge can cite in an evidence item's `fact`."""
    return ("gate_verdict", "category_selection",
            *(label for label, _ in passthrough()))

# Paths read by the facts that are reshaped rather than passed through.
RESHAPED: tuple[str, ...] = ("catalog_resolved.field_canonical",)


def sent_paths() -> frozenset[str]:
    """Every computed-input path the judge actually receives.

    Ancestors count as sent: a sent `a.b.c` serves a dimension claiming `a.b`.
    """
    out = set(RESHAPED)
    for _, path in passthrough():
        parts = path.split(".")
        out.update(".".join(parts[:i]) for i in range(2, len(parts) + 1))
    return frozenset(out)


def user_content(query: str, spec: dict, inputs: dict,
                 png_b64: str | None = None,
                 checklist: list[dict] | None = None) -> list[dict]:
    """The per-artifact message. Facts before the spec, so they frame it."""
    gates = inputs["gates"]
    facts = {
        "gate_verdict": {
            "G1_schema_valid": gates["G1_schema_valid"]["pass"],
            "G2_renders_from_provided_data": gates["G2_renders_from_provided_data"]["pass"],
            "evidence_complete": gates["evidence_complete"],
            # real defects that do NOT disqualify the artifact — a track that
            # received no data while others did, or one that arrived too late.
            # Hoisted because they are now scored by a dimension rather than by
            # the gate, and a fact the judge never sees cannot be scored.
            "observed_but_not_disqualifying":
                (gates["G1_schema_valid"].get("warnings") or [])
                + (gates["G2_renders_from_provided_data"].get("warnings") or []),
        },
        # hoisted out of field_canonical: buried in a long list, this was being
        # overlooked and specs were marked down for selecting a dataset's real
        # row identifiers rather than the query's generic wording
        "category_selection": [
            {"selected": x["field"], "labels": x.get("labels"),
             "misassigned": x.get("misassigned"),
             "dataset_rownames_in_order": x.get("dataset_rownames")}
            for x in inputs["catalog_resolved"]["field_canonical"]
            if x.get("channel") == "categories"
        ],
        **{label: rubric.dig(inputs, path) for label, path in passthrough()},
    }
    text = (
        f"## Query\n{query}\n\n"
        # never truncated: a 6000 cap silently cut alphabetically-late facts
        # (mark_match, view_order, …) from 2/3 of topup5 prompts. Across topup*
        # the full block is median ~12k chars, max ~44k.
        f"## Pre-computed facts\n{_fmt(facts, None)}\n\n"
        f"## Generated spec\n{_fmt(spec, 8000)}\n"
    )
    if checklist:
        text += ("\n## Visibility checklist\nDeclared in the spec; check each "
                 "against the screenshot and answer in `visibility`:\n"
                 + "".join(f"- {it['id']}: {it['what']}\n" for it in checklist))
    content: list[dict] = [{"type": "input_text", "text": text}]
    if png_b64:
        content.append({
            "type": "input_image",
            "image_url": f"data:image/png;base64,{png_b64}",
            "detail": "auto",
        })
    else:
        content.append({
            "type": "input_text",
            "text": "## Screenshot\nNot available for this artifact. Score only "
                    "what the spec and the facts support, and say in your "
                    "evidence where a judgment would have needed the render.",
        })
    return content
