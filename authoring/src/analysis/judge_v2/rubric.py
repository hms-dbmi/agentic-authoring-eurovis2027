"""Load rubrics_v2.yaml and expose the vocabularies the checks need.

Nothing here interprets the rubric's prose — it only surfaces the machine-readable
parts: the mark enum, synonyms, idioms, the compatibility tables, and the
dimension list.
"""

from __future__ import annotations

import functools
import os

import yaml

RUBRIC_PATH = os.path.join(os.path.dirname(__file__), "..", "rubrics_v2.yaml")

# Marks excluded from the data-type compatibility tables, per the rubric.
# `rule` is an annotation mark, `brush`/`header` are not chart-type choices, and
# link marks are governed by LINK_MARKS below (applied in inputs_spec.py) rather
# than by data type.
NON_DATA_MARKS = frozenset({"rule", "brush", "header"})
LINK_MARKS = frozenset({"withinLink", "betweenLink"})


@functools.lru_cache(maxsize=1)
def load_rubric(path: str | None = None) -> dict:
    with open(path or RUBRIC_PATH) as f:
        return yaml.safe_load(f)


@functools.lru_cache(maxsize=1)
def dimensions() -> tuple[str, ...]:
    """Dimension names, in rubric order. A dimension is a top-level mapping
    carrying `labels`."""
    r = load_rubric()
    return tuple(k for k, v in r.items() if isinstance(v, dict) and "labels" in v)


@functools.lru_cache(maxsize=1)
def composite_groups() -> dict[str, tuple[str, ...]]:
    """The rubric's `composite` section: group name -> its dimensions."""
    return {g: tuple(ds) for g, ds in load_rubric()["composite"].items()}


@functools.lru_cache(maxsize=1)
def code_dimensions() -> tuple[str, ...]:
    """Dimensions marked `scored_by: code` — scored in code_dims.py from the
    facts, never sent to the model. Spec questions; see the rubric comments."""
    r = load_rubric()
    return tuple(d for d in dimensions() if r[d].get("scored_by") == "code")


def capped_dimensions() -> tuple[str, ...]:
    """Model-scored dimensions whose code verdict caps the model's level
    (`capped_by_code: true`): scored in code_dims.py as well, and merged in judge.py."""
    r = load_rubric()
    return tuple(d for d in dimensions() if r[d].get("capped_by_code"))


@functools.lru_cache(maxsize=1)
def judged_dimensions() -> tuple[str, ...]:
    """Dimensions the model scores: everything not scored by code."""
    return tuple(d for d in dimensions() if d not in code_dimensions())


@functools.lru_cache(maxsize=1)
def marks() -> frozenset[str]:
    return frozenset(load_rubric()["marks"]["enum"])


@functools.lru_cache(maxsize=1)
def synonyms() -> dict[str, str]:
    """Everyday word -> the single mark it denotes."""
    return dict(load_rubric()["mark_synonyms"])


@functools.lru_cache(maxsize=1)
def idioms() -> dict[str, frozenset[str]]:
    """Idiom name -> its required mark set."""
    return {k: frozenset(v["marks"]) for k, v in load_rubric()["idioms"].items()}


def idiom_counts_as(name: str) -> dict[str, str]:
    """Marks that stand in for a required mark of this idiom (bar for rect)."""
    return load_rubric()["idioms"][name].get("counts_as") or {}


@functools.lru_cache(maxsize=1)
def data_type_marks() -> dict[str, dict[str, frozenset[str]]]:
    """Gosling data.type -> {appropriate, defensible, incompatible} mark sets.

    Entries that defer (csv, json) are returned with a `defer_to` marker so the
    caller routes them to field_signature_marks instead of treating them as
    unclassified.
    """
    out = {}
    for name, entry in load_rubric()["data_type_marks"].items():
        if entry.get("defer_to"):
            out[name] = {"defer_to": entry["defer_to"]}
            continue
        out[name] = {
            tier: frozenset(entry.get(tier) or [])
            for tier in ("appropriate", "defensible", "incompatible")
        }
    return out


@functools.lru_cache(maxsize=1)
def field_signature_marks() -> dict[str, dict[str, frozenset[str]]]:
    return {
        name: {
            tier: frozenset(entry.get(tier) or [])
            for tier in ("appropriate", "defensible", "incompatible")
        }
        for name, entry in load_rubric()["field_signature_marks"].items()
    }


def tier_for(mark: str, table_entry: dict) -> str | None:
    """Which tier a mark falls in for one table entry, or None if unclassified."""
    for tier in ("appropriate", "defensible", "incompatible"):
        if mark in table_entry.get(tier, ()):
            return tier
    return None


# ---------------------------------------------------------------------------
# Which computed inputs bear on which dimension.
#
# NOT derivable from rubrics_v2.yaml: the dimensions declare `not_scored_here`
# (what they must ignore) but never the inputs they read. So this is a judgment,
# written once here.
#
# ITS ONE CONSUMER IS THE VIEWER, which groups its facts panel by it. The prompt
# does NOT read this table — `prompt.user_content` hand-writes the fact set it
# sends. The two therefore diverge, and that divergence is legitimate: the viewer
# shows a human triager more than the judge received. It is also easy to misread
# as "the judge saw this", so `unsent_inputs()` below reports it, and the viewer
# marks the facts concerned.
#
# Paths are dotted into the `inputs` structure from compute.compute().
# A fact may appear under several dimensions: `conventions_applicable` carries
# conditions owned by four of them, and splitting it per key would misrepresent
# it as four separate facts.
DIMENSION_INPUTS: dict[str, tuple[str, ...]] = {
    "encoding": (
        "spec_declared.marks",
        "spec_declared.channels",
        "spec_declared.data_types",
        "spec_declared.idioms_built",
        # rows loaded but not drawn setting the y range (a readability fact)
        "derived.y_range_rows",
        # `row_cap`: a raised sampleLength, for overplotting from marks drawn
        "spec_declared.data_blocks",
    ),
    "query_compliance": (
        "query_derived.requested_elements",
        "query_derived.reference_ambiguous",
        "derived.elements_missing",
        "derived.sample_selection",
        # filters live here, and "does a filter exclude what was asked" is
        # this dimension's one judged check
        "spec_declared.data_blocks",
        # cited by the judge for its own subject:
        # the region is each view's xDomain, the samples are the row names,
        # the field per view is in the encodings
        "spec_declared.layout",
        "catalog_resolved.field_canonical",
        "spec_declared.channels",
        # the render half of the region: views drawn over a narrower range than declared
        "derived.drawn_ranges",
    ),
    "data_compliance": (
        "catalog_resolved.url_wellformed",
        "catalog_resolved.field_resolves",
        "catalog_resolved.assembly_match",
        "catalog_resolved.field_canonical",
        "catalog_resolved.inline_values",
        "spec_declared.data_blocks",
        "derived.inline_values_final",
        # the render half: which tracks actually received data
        "render_observed.renders",
    ),
    "layout_and_composition": (
        "spec_declared.layout",
        "derived.view_order",
        "derived.conventions_applicable",
        # the render half: widths as drawn, which can differ from declared
        "derived.drawn_widths",
    ),
    "interaction_and_coordination": (
        "spec_declared.interaction",
        "derived.conventions_applicable",
    ),
    "axes_and_legends": (
        "spec_declared.axes_legends",
        "spec_declared.idioms_built",
        "derived.conventions_applicable",
        # legend against the samples drawn
        "catalog_resolved.field_canonical",
    ),
    "styling_and_visual_clarity": (
        "spec_declared.styling",
        "spec_declared.channels",
        "spec_declared.idioms_built",
        # legend against the samples drawn
        "catalog_resolved.field_canonical",
    ),
    "proactive_enhancements": (
        "spec_declared.interaction",
        "spec_declared.styling",
        "derived.conventions_applicable",
        # finding an addition means reading the declared tracks
        "spec_declared.data_blocks",
        "spec_declared.channels",
        "spec_declared.idioms_built",
    ),
}

# Facts whose subject a CODE-scored dimension owns. A model-judged dimension
# that does not own one may not cite it: whatever it concluded from it, the
# code dimension already scored, as when query_compliance charged a tooltip gap
# that interaction had already charged.
CODE_SUBJECT_FACTS: dict[str, str] = {
    "interaction_declared": "interaction_and_coordination",
}

# Facts that bear on every dimension, so grouping them under one would imply an
# ownership they do not have.
SHARED_INPUTS: tuple[str, ...] = (
    "gates.G1_schema_valid",
    "gates.G2_renders_from_provided_data",
    # the structural subset, informational only since G1 takes its verdict from
    # gosling.validateGoslingSpec
    "spec_declared.schema_valid",
    # console and page errors from the render. Shared rather than owned: a
    # PIXI/WebGL error bears on styling, a failed data request on
    # data_compliance, and a thrown exception on nothing in particular — so
    # assigning it to one dimension would misattribute the other two.
    "render_observed.render_errors",
    # set only when the render itself failed (id 37: the component never
    # mounts). Bears on the gate, not on any single dimension.
    "render_observed.render_failed",
)


# Facts not sent as themselves because their content reaches the judge inside
# another fact (value: the prompt name of that fact). The ONLY legitimate
# reason for a claimed fact to be unsent — test_instrument holds it to that.
FOLDED_INTO: dict[str, str] = {
    "spec_declared.marks": "encodings_declared",
    "catalog_resolved.url_wellformed": "gate_verdict",
    "render_observed.renders": "gate_verdict",
    "catalog_resolved.inline_values": "inline_data_blocks",
}


def dig(inputs: dict, dotted: str):
    """Resolve a dotted path into the computed inputs. None when absent."""
    cur = inputs
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def unsent_inputs(inputs: dict) -> list[str]:
    """Facts a dimension claims that never reach the judge.

    DIMENSION_INPUTS is the viewer's grouping, not the prompt's — `prompt.SENT`
    decides what the judge actually sees. A fact shown under a dimension in the
    viewer but absent from the prompt reads as "the judge considered this" when
    it did not, so the divergence is reported rather than assumed away.

    Returns dotted paths that are present in `inputs`, claimed by a dimension,
    and not sent.
    """
    from . import prompt  # local: prompt imports this module

    claimed = {p for ps in DIMENSION_INPUTS.values() for p in ps}
    return sorted(p for p in claimed - prompt.sent_paths()
                  if dig(inputs, p) is not None)


# Labels for the dotted input paths, so a panel reads as prose rather than as
# code. The paths themselves and their dimension ownership live in
# DIMENSION_INPUTS above — the prompt does not read this table.
FACT_LABELS = {
    "spec_declared.marks": "marks",
    "spec_declared.channels": "encodings (mark + channels per track)",
    "spec_declared.data_types": "data types",
    "spec_declared.data_blocks": "data blocks",
    "spec_declared.idioms_built": "idioms built",
    "spec_declared.layout": "layout / views",
    "spec_declared.interaction": "interaction declared",
    "spec_declared.axes_legends": "axes / legends",
    "spec_declared.styling": "styling",
    "spec_declared.schema_valid": "structural subset (informational)",
    "catalog_resolved.url_wellformed": "data.url wellformed",
    "catalog_resolved.field_resolves": "field resolution",
    "catalog_resolved.assembly_match": "assembly match",
    "catalog_resolved.field_canonical": "canonical fields",
    "catalog_resolved.inline_values": "inline values (raw)",
    "query_derived.requested_elements": "data elements requested",
    "query_derived.reference_ambiguous": "ambiguous references",
    "derived.elements_missing": "elements missing",
    "derived.inline_values_final": "inline values (classified)",
    "derived.view_order": "view order",
    "derived.y_range_rows": "y range set by undrawn rows",
    "derived.drawn_widths": "drawn row widths",
    "derived.drawn_ranges": "drawn ranges vs declared",
    "derived.conventions_applicable": "conventions applicable",
    "render_observed.renders": "render observed",
    "gates.G1_schema_valid": "G1 schema valid",
    "gates.G2_renders_from_provided_data": "G2 renders from provided data",
}


def facts_by_dimension(inputs: dict) -> dict[str, list[dict]]:
    """Pre-computed facts, grouped by dimension, as plain data.

    Same grouping/labeling/sent-marking as the viewer's `_facts_html`
    (DIMENSION_INPUTS ownership, FACT_LABELS prose, unsent_inputs() marking),
    but as JSON instead of HTML, so a live API response can carry it too —
    one source of truth for the grouping instead of two hand-kept copies.
    """
    if not inputs:
        return {}
    from . import prompt  # local: prompt imports this module

    unsent = frozenset(unsent_inputs(inputs))
    # path -> the name the judge sees (and cites in evidence `fact`); a sent
    # path may be the parent of the passthrough one (multi_referent_terms.terms)
    sent_as = {"catalog_resolved.field_canonical": "category_selection",
               "gates.G1_schema_valid": "gate_verdict",
               "gates.G2_renders_from_provided_data": "gate_verdict"}
    for label, path in prompt.PASSTHROUGH:
        sent_as[path] = label
        if path.count(".") > 1:
            sent_as.setdefault(path.rsplit(".", 1)[0], label)

    def block(path: str) -> dict | None:
        v = dig(inputs, path)
        if v in (None, [], {}):
            return None
        return {"path": path, "label": FACT_LABELS.get(path, path),
                "value": v, "sent": path not in unsent,
                "sent_as": sent_as.get(path), "via": FOLDED_INTO.get(path)}

    out = {}
    for name in dimensions():
        blocks = [b for b in (block(p) for p in DIMENSION_INPUTS.get(name, ())) if b]
        if blocks:
            out[name] = blocks
    shared = [b for b in (block(p) for p in SHARED_INPUTS) if b]
    if shared:
        out["_shared"] = shared
    return out
