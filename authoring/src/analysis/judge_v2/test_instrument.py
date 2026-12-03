"""Consistency checks on the instrument. Run: python -m analysis.judge_v2.test_instrument

Not a test suite for the scoring logic — a guard on the three places where the
rubric, the prompt and the fact pipeline are separate artifacts that can drift.
Each of these has drifted at least once already.
"""

from __future__ import annotations

import sys

from . import code_dims, compute, derive, judge, prompt, rubric, schema, visibility


def test_rubric_sections_have_a_reader():
    """Every top-level YAML section is read by code.

    Sections nobody reads cannot be validated, so they drift. `gates`,
    `judge_inputs`, `output_schema`, `scenario_scope` and `link_marks` were all
    unread prose, and two of them contradicted the code by the time they were
    found. They now live in judge-redesign-notes.md.
    """
    r = rubric.load_rubric()
    read = {"spine", "nature", "composite", "marks", "mark_synonyms", "idioms",
            "data_type_marks", "field_signature_marks"}
    unread = [k for k in r
              if k not in read and not (isinstance(r[k], dict) and "labels" in r[k])]
    assert not unread, (
        f"rubric sections no code reads: {unread}. Either give them a reader or "
        f"move them to artifacts/redesign-architecture/judge-redesign-notes.md")


def test_dimension_inputs_paths_resolve():
    """Every path in DIMENSION_INPUTS names a real key in compute()'s output."""
    empty = compute.compute({"tracks": []}, "")
    claimed = {p for ps in rubric.DIMENSION_INPUTS.values() for p in ps}
    for path in sorted(claimed | set(rubric.SHARED_INPUTS)):
        group = path.split(".")[0]
        assert group in empty, f"{path}: no such input group"
        if empty[group] is None:      # render_observed is None without a render
            continue
        assert path.split(".")[1] in empty[group], f"{path}: no such key"


def test_prompt_fact_table_resolves():
    """Every PASSTHROUGH path names a real key, so a rename cannot silently
    drop a fact from the judge's view."""
    empty = compute.compute({"tracks": []}, "")
    for label, path in prompt.PASSTHROUGH:
        assert rubric.dig(empty, path) is not None or path.endswith(".terms"), \
            f"{label} -> {path}: resolves to nothing"


def test_unsent_inputs_is_explained():
    """Facts a dimension claims but the judge never receives.

    Not an error — some arrive folded into another fact — but the set must not
    grow unnoticed, because an unexplained entry is a dimension resting on
    evidence the judge does not have. Update rubric.FOLDED_INTO deliberately.
    """
    # every unsent fact must reach the judge folded into another one. Only
    # model-scored dimensions count: code-scored ones never reach the model.
    claimed = {p for d, ps in rubric.DIMENSION_INPUTS.items()
               if d in rubric.judged_dimensions() for p in ps}
    expected = set(rubric.FOLDED_INTO) & claimed
    actual = claimed - prompt.sent_paths()
    assert actual == expected, (
        f"unsent set changed.\n  newly unsent: {sorted(actual - expected)}\n"
        f"  now sent:     {sorted(expected - actual)}")


def test_schema_covers_every_dimension():
    """The response schema names exactly the model-scored dimensions, plus
    disputed_facts and the visibility checklist; every code-scored dimension has
    a scorer instead."""
    s = schema.build()
    want = set(rubric.judged_dimensions()) | {"disputed_facts", "visibility"}
    assert set(s["properties"]) == want, (
        f"schema/rubric mismatch: {set(s['properties']) ^ want}")
    # code-only dimensions, and the code cap of each capped one
    assert set(code_dims.SCORERS) == set(rubric.code_dimensions()) | set(rubric.capped_dimensions())


def test_composite_groups_cover_every_dimension():
    """Every single-level dimension sits in exactly one composite group, so
    none is silently left out of (or counted twice in) the composite."""
    grouped = [d for ds in rubric.composite_groups().values() for d in ds]
    assert len(grouped) == len(set(grouped)), f"in two groups: {grouped}"
    want = set(rubric.dimensions()) - set(schema.LIST_DIMENSIONS)
    assert set(grouped) == want, f"group/dimension mismatch: {set(grouped) ^ want}"
    g = judge._group_scores({"query_compliance": {"level": 2}, "data_compliance": {"level": 0},
                             "encoding": {"level": 2}, "interaction_and_coordination": {"level": None}})
    assert g == {"data": 1.0, "visualization": 2.0}, g  # NA group drops out
    assert judge._composite(g) == 1.5


def test_code_dimension_decisions():
    """The query is not read: a named bin size is not charged here; a legend wherever
    colour tells categories apart unlabelled; coordination missing where expected is 1, 0 where a detail
    view depends on it."""
    url = "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ"
    data = {"type": "multivec", "url": url, "row": "sample", "column": "position",
            "value": "peak", "categories": ["GSM2048305", "GSM1375210"]}
    track = {"mark": "bar", "data": data, "x": {"field": "position", "type": "genomic"},
             "y": {"field": "peak", "type": "quantitative"},
             "color": {"field": "sample", "type": "nominal"},
             "tooltip": [{"field": "peak", "type": "quantitative"},
                         {"field": "position", "type": "genomic"}]}
    def levels(spec, q):
        i = compute.compute(spec, q)
        return {d: r["level"] for d, r in code_dims.score(i, q).items()}
    one = {"tracks": [track]}
    lv = levels(one, "bar chart of peak")
    assert lv["data_compliance"] == 2 and lv["axes_and_legends"] == 1, lv
    assert levels(one, "bar chart of peak at 1 kb resolution")["data_compliance"] == 2
    keyed = {"tracks": [{**track, "color": {**track["color"], "legend": True}}]}
    assert levels(keyed, "bar chart of peak")["axes_and_legends"] == 2
    unlabelled_rows = {"tracks": [{**track, "row": {"field": "sample", "type": "nominal"}}]}
    assert levels(unlabelled_rows, "bar chart of peak")["axes_and_legends"] == 1
    labelled_rows = {"tracks": [{**track, "row": {"field": "sample", "type": "nominal", "legend": True}}]}
    assert levels(labelled_rows, "bar chart of peak")["axes_and_legends"] == 2
    # two views over the same chromosome, no linkingId: coordination expected
    two = {"views": [{"xDomain": {"chromosome": "chr1"}, "tracks": [track]},
                     {"xDomain": {"chromosome": "chr1", "interval": [1, 5000]},
                      "tracks": [track]}]}
    # a narrow view inside a wider one with no brush or link: the detail depends on it (0)
    assert levels(two, "two views")["interaction_and_coordination"] == 0
    # the same region side by side, unlinked: readable, drifts apart once zoomed (1)
    same = {"views": [{"xDomain": {"chromosome": "chr1", "interval": [1, 5000]}, "tracks": [track]}] * 2}
    assert levels(same, "two views")["interaction_and_coordination"] == 1
    # views declared static cannot drift apart, so they need no link
    fixed = {"views": [{**same["views"][0], "static": True}] * 2}
    assert levels(fixed, "two views")["interaction_and_coordination"] == 2


def test_brush_and_drawn_width_rules():
    """The brush spec: the overview carries the brush's own id (0),
    the detail repeats the overview's domain (1), and the overlay overview is
    drawn at 600 where 900 is declared (layout capped at 1)."""
    line = {"mark": "line", "x": {"field": "position", "type": "genomic"},
            "y": {"field": "peak", "type": "quantitative"}}
    linked = {**line, "x": {**line["x"], "linkingId": "b"}}
    brush = {"mark": "brush", "x": {"linkingId": "b"}}
    dom = {"chromosome": "chr1"}
    def problems(overview, detail_domain):
        spec = {"views": [{"width": 900, "xDomain": dom, "tracks": [overview]},
                          {"width": 900, "xDomain": detail_domain, "tracks": [linked]}]}
        it = compute.compute(spec, "q")["spec_declared"]["interaction"]
        return sorted(p["kind"] for p in it["brush_problems"])
    bad = {**linked, "alignment": "overlay", "tracks": [{}, brush]}
    good = {**line, "alignment": "overlay", "tracks": [{}, brush]}
    assert problems(bad, dom) == ["covers_whole", "self_linked"]
    assert problems(good, {**dom, "interval": [1, 5000000]}) == []

    spec = {"views": [{"width": 900, "tracks": [good]}, {"width": 900, "tracks": [linked]}]}
    shape = lambda w: {"pseudo": False, "shape": {"width": w}}
    render = {"renders": {"tracks_by_index": [shape(600), shape(900)]}}
    inputs = compute.compute(spec, "q", None, render)
    assert inputs["derived"]["drawn_widths"]["mismatched"] == [600]
    capped = code_dims.cap_layout({"level": 2, "evidence": []}, inputs)
    assert capped["level"] == 1 and capped["evidence"][0]["by"] == "code"
    # the model restating the same fact is dropped; its other notes stay
    model = [{"aspect": "proportion", "sign": "-", "fact": "drawn_widths", "note": "Top view drawn at 600, not 900"},
             {"aspect": "spacing", "sign": "-", "fact": None, "note": "Views sit too close"}]
    notes = [e["note"] for e in code_dims.cap_layout({"level": 1, "evidence": model}, inputs)["evidence"]]
    # (the two views also draw the same line track genome-wide: a duplicate)
    assert notes[-1:] == ["Views sit too close"] and not any("600, not 900" in n for n in notes), notes
    assert compute.compute(spec, "q")["derived"]["drawn_widths"]["comparable"] is False
    # one view drawn smaller than declared is not unequal widths
    one = {"render": {"renders": {"tracks_by_index": [shape(600)]}}}
    assert compute.compute(spec, "q", None, one["render"])["derived"]["drawn_widths"]["mismatched"] == []


def test_sequence_letters_image_check_caps_encoding():
    # bars count as the sequence idiom's rect; letters are asked about only
    # when the view starts zoomed in enough to show them
    data = {"type": "multivec", "url": "u", "row": "sample", "column": "position",
            "value": "peak", "categories": ["A", "T", "G", "C"]}
    x = {"field": "start", "type": "genomic"}
    def spec(interval):
        return {"width": 800, "alignment": "overlay",
                "xDomain": {"chromosome": "chr1", "interval": interval},
                "tracks": [{"data": data, "mark": "bar", "x": x},
                           {"data": data, "mark": "text", "x": x,
                            "visibility": [{"measure": "width", "operation": "gt",
                                            "threshold": 26, "target": "mark"}]}]}
    s = spec([3000000, 3000010])
    inputs = compute.compute(s, "q")
    assert [i["idiom"] for i in inputs["spec_declared"]["idioms_built"]] == ["sequence_track"]
    items = visibility.checklist(s, inputs)
    letters = [it for it in items if it["kind"] == "idiom_layer"]
    assert len(letters) == 1, items
    capped = visibility.cap_encoding({"level": 2, "evidence": []}, items, [letters[0]["id"]])
    assert (capped["level"], capped["aspect"], capped["nature"]) == (1, "mark", "incomplete")
    assert capped["evidence"][0]["by"] == "image"
    # the model's own styling note on the letters goes; others stay
    styling = {"level": 1, "evidence": [
        {"sign": "-", "note": "Base letters are not visible in this rendering."},
        {"sign": "-", "note": "The title text overlaps the bars."}]}
    kept = visibility.drop_letter_notes(styling, items, [letters[0]["id"]])
    assert [e["note"] for e in kept["evidence"]] == ["The title text overlaps the bars."]
    assert visibility.drop_letter_notes(styling, items, []) == styling
    # the axes and interaction rescoring does not take the letters item
    assert visibility.rescore(s, "q", None, None, items, [letters[0]["id"]]) == {}
    # zoomed out, missing letters are the disclosure working: not asked
    wide = spec([1, 200000000])
    assert not [it for it in visibility.checklist(wide, compute.compute(wide, "q"))
                if it["kind"] == "idiom_layer"]


def test_sequence_lanes_and_unfiltered_letters():
    def mv(cats):
        return {"type": "multivec", "url": "u", "row": "sample", "column": "position",
                "value": "peak", "categories": cats}
    x = {"field": "position", "type": "genomic"}
    row = {"field": "sample", "type": "nominal"}
    zero = [{"type": "filter", "field": "peak", "oneOf": [0], "not": True}]
    def spec(cats, lanes, filtered):
        bar = {"data": mv(cats), "mark": "bar", "x": x, **({"row": row} if lanes else {})}
        text = {"data": mv(cats), "mark": "text", "x": x, **({"row": row} if lanes else {}),
                **({"dataTransform": zero} if filtered else {})}
        return {"alignment": "overlay", "tracks": [bar, text]}
    def idioms(s):
        return compute.compute(s, "q")["spec_declared"]["idioms_built"]
    # the lane case: both faults, encoding to 0 (misleading wins)
    lane = spec(["A", "T", "G", "C", "N"], lanes=True, filtered=False)
    [i] = idioms(lane)
    assert (i["lanes"], i["letters_unfiltered"]) == (True, True)
    capped = code_dims.cap_encoding({"level": 2, "evidence": []}, compute.compute(lane, "q"))
    assert (capped["level"], capped["nature"], len(capped["evidence"])) == (0, "misleading", 2)
    # Gosling's template shape: one row, zero-filtered letters
    [i] = idioms(spec(["A", "T", "G", "C"], lanes=False, filtered=True))
    assert (i["lanes"], i["letters_unfiltered"]) == (False, False)
    # a labelled multivec heatmap is not a sequence
    assert idioms(spec(["sample 1", "sample 2"], lanes=True, filtered=False)) == []


def test_raised_row_cap_that_draws_many_marks_caps_encoding():
    sv = {"tracks": [{"data": {"type": "csv", "url": "u", "sampleLength": 1000000},
                      "mark": "withinLink", "x": {"field": "a", "type": "genomic"},
                      "x1": {"field": "b", "type": "genomic"}}]}
    def capped(rows, spec=sv):
        render = {"renders": {"tracks_by_index": [{"marks": ["withinLink"], "rows": rows}]}}
        return code_dims.cap_encoding({"level": 2, "evidence": []},
                                      compute.compute(spec, "q", None, render))
    hit = capped(36274)
    assert (hit["level"], hit["aspect"]) == (1, "mark")
    assert "36,274 withinLink marks drawn" in hit["evidence"][0]["note"]
    # a raised cap on a small file draws few marks: no cap
    assert capped(800)["level"] == 2
    # the train-typical 5000 cap is left to the model
    small = {"tracks": [{**sv["tracks"][0], "data": {"type": "csv", "url": "u", "sampleLength": 5000}}]}
    assert capped(5000, small)["level"] == 2


def test_overview_matches_the_width_of_a_side_by_side_row():
    t = lambda w: {"mark": "bar", "width": w, "data": {"type": "csv", "url": "u"},
                   "x": {"field": "a", "type": "genomic"}}
    def spec(top, a, b, spacing):
        return {"views": [{"tracks": [t(top)]},
                          {"arrangement": "horizontal", "spacing": spacing,
                           "views": [{"tracks": [t(a)]}, {"tracks": [t(b)]}]}]}
    def lay(s):
        return compute.compute(s, "q")["spec_declared"]["layout"]
    ok = lay(spec(500, 245, 245, 10))            # the ground truth's shape
    assert (ok["row_widths"], ok["widths_equal"]) == ([500, 500], True)
    off = lay(spec(900, 520, 520, 40))           # overview narrower than the row
    assert (off["row_widths"], off["widths_equal"]) == ([900, 1080], False)


def test_claude_judge_request_shape():
    # strict structured output per dimension: the dimension's schema in
    # Anthropic's dialect, the screenshot as a base64 block, effort alongside
    import json
    from types import SimpleNamespace as NS
    import config
    seen = {}
    class Messages:
        def create(self, **kw):
            seen.update(kw)
            return NS(stop_reason="end_turn", content=[NS(type="text", text='{"ok": 1}')], usage=None)
    content = [{"type": "input_text", "text": "q"},
               {"type": "input_image", "image_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aE9sAAAAASUVORK5CYII=", "detail": "auto"}]
    old, config.CLAUDE_JUDGE_ONE_CALL = config.CLAUDE_JUDGE_ONE_CALL, False
    raw, stop, _ = judge._request(NS(messages=Messages()), "claude-opus-5", "sys",
                                  [{"role": "user", "content": content}], ("encoding",), [], "high")
    assert (raw, stop) == ('{"ok": 1}', None)
    assert seen["system"] == "sys" and seen["output_config"]["effort"] == "high"
    sent = seen["output_config"]["format"]["schema"]
    assert set(sent["properties"]) == {"encoding", "disputed_facts", "visibility"}
    text = json.dumps(sent)
    assert "maxLength" not in text and "maxItems" not in text
    def walk(n):   # no enum on a type list anywhere: Anthropic rejects it
        if isinstance(n, dict):
            assert not (isinstance(n.get("type"), list) and "enum" in n), n
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(sent)
    assert judge._claude_schema({"type": ["string", "null"], "enum": ["a", None]}) == \
        {"anyOf": [{"type": "string", "enum": ["a"]}, {"type": "null"}]}
    blocks = seen["messages"][0]["content"]
    assert blocks[1]["source"] == {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aE9sAAAAASUVORK5CYII="}
    judge._request(NS(messages=Messages()), "claude-opus-5", "sys",
                   [{"role": "user", "content": content}], ("encoding",), [], "none")
    assert "effort" not in seen["output_config"]
    # a later per-dimension call: no visibility field to answer
    judge._request(NS(messages=Messages()), "claude-opus-5", "sys",
                   [{"role": "user", "content": content}], ("encoding",), None, None)
    assert set(seen["output_config"]["format"]["schema"]["properties"]) == {"encoding", "disputed_facts"}
    config.CLAUDE_JUDGE_ONE_CALL = old


def test_claude_per_dimension_merge(monkeypatch=None):
    # one call per dimension; visibility from the first, disputed facts pooled
    calls = []
    def fake(client, model, system, messages, names, ids, effort, label=""):
        calls.append((names, ids, messages[0]["content"][-1]["text"]))
        (name,) = names
        return ({name: {"level": 2}, "visibility": [{"id": i} for i in ids or []],
                 "disputed_facts": [{"fact": "f"}]}, [], [{"dimension": name, "accepted": True}])
    real, judge._attempts = judge._attempts, fake
    try:
        merged, problems, attempts = judge._call_per_dimension(
            None, "claude-opus-5", "sys", [{"type": "input_text", "text": "q"}],
            ("encoding", "styling_and_visual_clarity"), ["v1"], None)
    finally:
        judge._attempts = real
    assert set(merged) == {"encoding", "styling_and_visual_clarity", "visibility", "disputed_facts"}
    assert merged["visibility"] == [{"id": "v1"}] and merged["disputed_facts"] == [{"fact": "f"}]
    asked = {names[0]: (ids, text) for names, ids, text in calls}
    assert asked["encoding"][0] == ["v1"] and asked["styling_and_visual_clarity"][0] is None
    assert "Score only `encoding`" in asked["encoding"][1]
    assert [a["dimension"] for a in attempts] == ["encoding", "styling_and_visual_clarity"]


def test_note_length_is_a_soft_target():
    # over the target: an advisory, no retry; only a runaway note is rejected
    from . import schema as sc
    ev = lambda n: {"evidence": [{"aspect": "mark", "note": "x" * n, "fact": None,
                                  "value": "v", "sign": "-"}], "level": 1,
                    "aspect": "mark", "nature": "suboptimal"}
    long = {"encoding": ev(sc.EVIDENCE_MAX_CHARS + 6), "disputed_facts": [], "visibility": []}
    assert not [b for b in sc.validate_response(long, ("encoding",)) if "chars" in b]
    assert any("over the" in a for a in sc.advisories(long, ("encoding",)))
    long_value = {**long, "encoding": {**ev(10), "evidence": [{**ev(10)["evidence"][0], "value": "v" * 30}]}}
    assert not [b for b in sc.validate_response(long_value, ("encoding",)) if "value" in b]
    assert any("value is 30 chars" in a for a in sc.advisories(long_value, ("encoding",)))
    runaway = {**long, "encoding": ev(sc.EVIDENCE_HARD_MAX_CHARS + 1)}
    assert any("chars, max" in b for b in sc.validate_response(runaway, ("encoding",)))


def test_legends_and_axes_are_not_additions():
    note = lambda t: {"evidence": [{"sign": "+", "note": t}]}
    entries = [{"type": "other", "level": 2, **note("Legend mapping colours to bases.")},
               {"type": "annotation", "level": 1, **note("An extra y axis on the right.")},
               {"type": "context_track", "level": 2, **note("Ideogram track with its own axis.")},
               {"type": "other", "level": 2, **note("Bases labelled with letters.")}]
    kept = code_dims.drop_legend_axis_additions(entries)
    assert [e["type"] for e in kept] == ["context_track", "other"]


def test_g1_message_keeps_the_deepest_validator_errors():
    # Ajv reports every failed anyOf alternative; the cause is the deepest path
    import json
    from .gates import condense
    errs = [{"keyword": "additionalProperties", "dataPath": "", "message": "should NOT have additional properties",
             "params": {"additionalProperty": "arrangement"}},
            {"keyword": "enum", "dataPath": ".views[0].tracks[0].tracks[1].mark",
             "message": "should be equal to one of the allowed values", "params": {}},
            {"keyword": "anyOf", "dataPath": ".views[0].tracks[0].tracks[1].mark", "message": "x", "params": {}}]
    assert condense(json.dumps(errs)) == \
        ".views[0].tracks[0].tracks[1].mark: should be equal to one of the allowed values"
    assert condense("not json") == "not json"


def test_title_over_left_y_axis_caps_styling():
    # an overlay group titled on itself, and a track titled by its view; both
    # draw the quantitative y on the left, declared or not
    q = {"field": "peak", "type": "quantitative"}
    spec = {"views": [
        {"tracks": [{"title": "overview", "alignment": "overlay", "y": dict(q),
                     "tracks": [{"mark": "line"}, {"mark": "brush"}]}]},
        {"title": "detail", "tracks": [{"mark": "line", "y": {**q, "axis": "left"}}]},
        {"title": "right", "tracks": [{"mark": "line", "y": {**q, "axis": "right"}}]},
        {"title": "nominal", "tracks": [{"mark": "line", "y": {**q, "type": "nominal"}}]},
        {"tracks": [{"mark": "line", "y": dict(q)}]}]}
    inputs = compute.compute(spec, "q")
    hits = inputs["spec_declared"]["styling"]["title_axis_overlap"]
    assert [h["title"] for h in hits] == ["overview", "detail"], hits
    capped = code_dims.cap_styling({"level": 2, "evidence": []}, inputs)
    assert capped["level"] == 1 and capped["aspect"] == "legibility"
    assert len(capped["evidence"]) == 2 and capped["evidence"][0]["by"] == "code"
    # the model's own notes on the overlap (same aspect, same fact) are dropped, however
    # worded; a note on another aspect stays
    model = [{"aspect": "legibility", "sign": "-", "fact": "styling_declared", "note": "Panel titles overprint the y labels."},
             {"aspect": "legibility", "sign": "-", "fact": "styling_declared",
              "note": "Detail title text sits over the left edge near the y ticks"},
             {"aspect": "consistency", "sign": "-", "fact": "styling_declared", "note": "Overview and detail use different blues."}]
    capped = code_dims.cap_styling({"level": 1, "evidence": model}, inputs)
    assert [e["note"] for e in capped["evidence"][2:]] == ["Overview and detail use different blues."]
    clean = compute.compute({"tracks": [{"mark": "line", "y": dict(q)}]}, "q")
    assert code_dims.cap_styling({"level": 2, "evidence": []}, clean)["level"] == 2


def test_evidence_advisories():
    """Repeated values and declared-but-unjudged marks are reported, not retried."""
    inputs = {"spec_declared": {"marks": [{"mark": "line"}, {"mark": "brush"}]}}
    item = {"aspect": "mark", "note": "n", "fact": None, "value": "line", "sign": "+"}
    resp = {"encoding": {"level": 2, "evidence": [item, dict(item)]}}
    adv = schema.advisories(resp, ("encoding",), inputs)
    assert any("repeated evidence values ['mark=line']" in x for x in adv), adv
    assert any("declared marks with no evidence item ['brush']" in x for x in adv), adv
    assert schema.unjudged_marks(resp, None) == []


def test_assembly_in_effect_per_track():
    """Per-view assemblies are honoured, an unset one is Gosling's hg38, and a
    view mixing builds is a warning, not a fault."""
    from . import catalog
    url = {e["name"]: e["url"] for e in catalog.load_catalog()
           if e["name"] in ("rearrangement.PD35930a.csv", "UCSC.HG38.Human.CytoBandIdeogram.csv")}
    hg19 = {"mark": "rect", "data": {"type": "csv", "url": url["rearrangement.PD35930a.csv"]},
            "x": {"field": "start1", "type": "genomic"}}
    hg38 = {"mark": "rect", "data": {"type": "csv", "url": url["UCSC.HG38.Human.CytoBandIdeogram.csv"]},
            "x": {"field": "chromStart", "type": "genomic"}}
    def dc(spec):
        return code_dims.score(compute.compute(spec, "q"), "q")["data_compliance"]
    assert dc({"views": [{"assembly": "hg19", "tracks": [hg19]},
                         {"assembly": "hg38", "tracks": [hg38]}]})["level"] == 2
    assert dc({"tracks": [hg19]})["level"] == 0          # unset is hg38
    mixed = dc({"assembly": "hg19", "tracks": [hg19, hg38]})
    assert mixed["level"] == 2 and mixed.get("warnings"), mixed


def test_drawn_rows_follow_categories_and_row_domain():
    """As rendered: categories pick the rows loaded,
    row.domain the rows given a lane; the row count is the catalog's
    `n_samples` tag (228 for H3K27ac), not its 4 listed rowNames."""
    url = "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ"

    def drawn(data, row):
        t = {"data": {"url": url, "type": "multivec", "row": "sample", "column": "position",
                      "value": "peak", **data},
             "mark": "line", "x": {"field": "position", "type": "genomic"},
             "row": {"field": "sample", "type": "nominal", **row}}
        ss = compute.compute({"tracks": [t]}, "the first 20 samples of H3K27ac-resgen.multivec")
        return len(ss["derived"]["sample_selection"]["shown"])

    assert drawn({"categories": [f"s{i}" for i in range(20)]}, {}) == 20
    assert drawn({}, {"domain": [str(i) for i in range(20)]}) == 20
    assert drawn({"categories": ["a", "b", "c", "d"]}, {"domain": ["a"]}) == 1
    assert drawn({}, {}) == 228

    # rows loaded but not drawn set the shared y range: a fact for encoding
    t = {"data": {"url": url, "type": "multivec", "row": "sample", "column": "position",
                  "value": "peak"},
         "mark": "line", "x": {"field": "position", "type": "genomic"},
         "y": {"field": "peak", "type": "quantitative"},
         "row": {"field": "sample", "type": "nominal", "domain": ["0"]}}
    yr = compute.compute({"tracks": [t]}, "")["derived"]["y_range_rows"]
    assert yr["tracks"] == [{"path": "/tracks[0]", "rows_loaded": 228, "rows_drawn": 1}], yr
    t["y"]["domain"] = [0, 0.003]          # an explicit y range is not set by hidden rows
    assert not compute.compute({"tracks": [t]}, "")["derived"]["y_range_rows"]["any"]


def test_image_check_rescores_what_is_not_seen():
    """judge.score end to end with a fake model: a declared brush the model
    reports as not visible is scored as if never declared (visibility.py)."""
    import json as _json
    from types import SimpleNamespace as NS

    data = {"url": "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ",
            "type": "multivec", "row": "sample", "column": "position", "value": "peak"}
    x = {"field": "position", "type": "genomic"}
    spec = {"views": [
        {"alignment": "overlay", "xDomain": {"chromosome": "chr1"}, "tracks": [
            {"data": data, "mark": "line", "x": x}, {"mark": "brush", "x": {"linkingId": "b"}}]},
        {"xDomain": {"chromosome": "chr1", "interval": [1, 5_000_000]},
         "tracks": [{"data": data, "mark": "line", "x": {**x, "linkingId": "b"}}]},
    ]}
    render = {"renders": {"spec_validation": {"state": "success"}, "tracks_expected": [],
                          "tracks_without_data_event": [], "empty_tracks": []}}
    names = rubric.judged_dimensions()

    def fake_client(brush_visible):
        def create(**kw):
            props = kw["text"]["format"]["schema"]["properties"]
            ids = props["visibility"]["items"]["properties"]["id"].get("enum", [])
            text = kw["input"][0]["content"][0]["text"]
            aspect = lambda n: props[n]["properties"]["evidence"]["items"][
                "properties"]["aspect"]["enum"][0]            # any valid aspect
            ans = {n: ([] if n in schema.LIST_DIMENSIONS else
                       {"level": 2, "aspect": None, "nature": None, "evidence": [
                           {"aspect": aspect(n), "note": "fine", "fact": None, "value": "v",
                            "sign": "+"}]})
                   for n in names}
            ans["disputed_facts"] = []
            ans["visibility"] = [{"id": i, "visible": brush_visible or f"- {i}: " not in text
                                  or "brush" not in text.split(f"- {i}: ")[1].split("\n")[0],
                                  "note": "n"} for i in ids]
            return NS(output_text=_json.dumps(ans))
        return NS(responses=NS(create=create))

    import os, tempfile
    png = os.path.join(tempfile.mkdtemp(), "s.png"); open(png, "wb").write(__import__("base64").b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aE9sAAAAASUVORK5CYII="))
    seen = judge.score(spec, "q", png_path=png, render_observed=render, client=fake_client(True),
                       model="gpt-5.4")  # the fake is an OpenAI client
    unseen = judge.score(spec, "q", png_path=png, render_observed=render, client=fake_client(False),
                       model="gpt-5.4")  # the fake is an OpenAI client
    assert seen["dimensions"]["interaction_and_coordination"]["level"] == 2, seen["dimensions"]
    got = unseen["dimensions"]["interaction_and_coordination"]
    assert got["level"] == 0 and got["evidence"][0]["by"] == "image", got
    # the brush is unseen, but the views still share its linkingId
    assert not any(e.get("aspect") == "coordination" for e in got["evidence"]), got
    assert any(v["kind"] == "brush" and v["visible"] is False for v in unseen["visibility"])


def test_brush_position_cases():
    """Linked region by POSITION against the brush's view: inside is the point
    of a brush; the same or wider starts around everything (1); anywhere else
    starts off-view (0, misleading). chr1:30-42 Mb is longer than chr1:1-12 Mb
    but not wider: it covers none of it."""
    data = {"url": "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ",
            "type": "multivec", "row": "sample", "column": "position", "value": "peak"}

    def level(over, detail):
        x = {"field": "position", "type": "genomic"}
        spec = {"views": [
            {"alignment": "overlay", "xDomain": over, "tracks": [
                {"data": data, "mark": "line", "x": x}, {"mark": "brush", "x": {"linkingId": "b"}}]},
            {"xDomain": detail, "tracks": [{"data": data, "mark": "line", "x": {**x, "linkingId": "b"}}]},
        ]}
        return code_dims.interaction_and_coordination(compute.compute(spec, ""), "")["level"]

    c1 = {"chromosome": "chr1", "interval": [1_000_000, 12_000_000]}
    assert level(c1, {"chromosome": "chr1", "interval": [2_000_000, 4_000_000]}) == 2
    assert level(c1, {"chromosome": "chr1"}) == 1
    assert level(c1, {"chromosome": "chr1", "interval": [30_000_000, 42_000_000]}) == 0
    assert level(c1, {"chromosome": "chr1", "interval": [10_000_000, 20_000_000]}) == 0
    assert level(c1, {"chromosome": "chr2"}) == 0

    # a brush stacked as its own track, not overlaid, is not drawn at all
    x = {"field": "position", "type": "genomic"}
    spec = {"views": [
        {"xDomain": c1, "tracks": [{"data": data, "mark": "line", "x": x},
                                   {"mark": "brush", "x": {"linkingId": "b"}}]},
        {"xDomain": {"chromosome": "chr1", "interval": [2_000_000, 4_000_000]},
         "tracks": [{"data": data, "mark": "line", "x": {**x, "linkingId": "b"}}]},
    ]}
    r = code_dims.interaction_and_coordination(compute.compute(spec, ""), "")
    assert r["level"] == 0 and r["nature"] == "incompatible", r


def test_overlay_view_is_a_view_and_wider_detail_is_caught():
    """`alignment: overlay` on a node in `views` is a view (only inside `tracks`
    is it an overlay group), and a brush linked to a view WIDER than its own
    selects everything. Both were missed once: a chr1 overview with a brush
    above a genome-wide "detail" scored layout 2 and interaction 2."""
    data = {"url": "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ",
            "type": "multivec", "row": "sample", "column": "position", "value": "peak"}
    line = {"data": data, "mark": "line", "y": {"field": "peak", "type": "quantitative"}}
    spec = {"views": [
        {"alignment": "overlay", "xDomain": {"chromosome": "chr1"}, "tracks": [
            {**line, "x": {"field": "position", "type": "genomic"}},
            {"mark": "brush", "x": {"linkingId": "b"}}]},
        {"tracks": [{**line, "x": {"field": "position", "type": "genomic", "linkingId": "b"}}]},
    ]}
    i = compute.compute(spec, "")
    views = {v["path"]: v for v in i["spec_declared"]["layout"]["views"]}
    assert views["/views[0]"]["n_tracks"] == 2, views
    assert i["derived"]["view_order"]["in_order"] is True, i["derived"]["view_order"]  # two: either way
    kinds = [p["kind"] for p in i["spec_declared"]["interaction"]["brush_problems"]]
    assert kinds == ["covers_whole"], kinds
    # code has placed this brush, so the image check must not ask about it: the
    # model read the whole-view tint as "not visible", and removing the brush
    # invented "used once" and "share no linkingId"
    assert not [it for it in visibility.checklist(spec, i) if it["kind"] == "brush"]


def test_live_check_decides_whether_a_brush_works():
    """The browser's verdict overrides code on function; inconclusive changes nothing."""
    line = {"mark": "line", "data": {"type": "vector", "url": "u"}}
    x = lambda **kw: {"field": "p", "type": "genomic", **kw}
    # the overview's own x carries the brush id: code says self_linked
    spec = {"views": [
        {"xDomain": {"chromosome": "chr1"}, "tracks": [{**line, "x": x(linkingId="b"), "alignment": "overlay",
                                                        "tracks": [{}, {"mark": "brush", "x": {"linkingId": "b"}}]}]},
        {"xDomain": {"chromosome": "chr1", "interval": [1, 1000]}, "tracks": [{**line, "x": x(linkingId="b")}]}]}
    i = compute.compute(spec, "")
    level = lambda obs: (i.update(interaction_observed=obs), code_dims.interaction_and_coordination(i, ""))[1]
    assert level(None)["level"] == 0
    works = {"brush": {"brushes": [{"linking_id": "b", "verdict": "brush works: panning moved it"}]}}
    assert level(works)["level"] == 2
    unsure = {"brush": {"brushes": [{"linking_id": "b", "verdict": "could not verify: static"}]}}
    assert level(unsure)["level"] == 0
    never = {"disclosure": {"verdict": "BROKEN: the threshold is wider than the whole genome"}}
    assert any(e.get("by") == "browser" for e in level({**works, **never})["evidence"])


def test_self_linked_brush_range_is_query_not_layout():
    """A self-linked overview (artifact 48): layout's notes about the range it shows are
    dropped (other notes stay, the level is restored); query keeps its region note."""
    line = {"mark": "line", "data": {"type": "vector", "url": "u"}}
    x = lambda **kw: {"field": "p", "type": "genomic", **kw}
    spec = {"views": [
        {"xDomain": {"chromosome": "chr1"}, "tracks": [{**line, "x": x(linkingId="b"), "alignment": "overlay",
                                                        "tracks": [{}, {"mark": "brush", "x": {"linkingId": "b"}}]}]},
        {"xDomain": {"chromosome": "chr1", "interval": [1, 1000]}, "tracks": [{**line, "x": x(linkingId="b")}]}]}
    i = compute.compute(spec, "")
    note = lambda aspect: {"sign": "-", "aspect": aspect, "note": "overview shows the detail's range"}
    query = {"level": 1, "aspect": "region", "nature": "incomplete", "evidence": [note("region")]}
    assert code_dims.drop_self_link_consequences(query, i, "query_compliance") is query
    layout = {"level": 1, "aspect": "alignment", "nature": "misleading",
              "evidence": [note("alignment"), note("proportion")]}
    kept = code_dims.drop_self_link_consequences(layout, i, "layout_and_composition")
    assert kept["level"] == 1 and [e["aspect"] for e in kept["evidence"]] == ["proportion"], kept
    # no self-link: nothing is dropped
    plain = compute.compute({"tracks": [{**line, "x": x()}]}, "")
    assert code_dims.drop_self_link_consequences(query, plain, "query_compliance") is query


def test_drawn_ranges_flags_a_view_pulled_to_another_range():
    """Artifact 48 as rendered: the chr1 overview drawn as the detail's 1–5 Mb is
    narrower than declared; the detail drawn as declared is not; no report, no verdict."""
    r = {"renders": {"tracks_by_index": [
        {"title": "Overview", "x_domain": {"chromosome": "chr1"}, "drawn_x_domain": [1, 5e6]},
        {"title": "Detail", "x_domain": {"chromosome": "chr1", "interval": [1, 5000000]},
         "drawn_x_domain": [1, 5e6]},
        # an overlay group without its view's xDomain (678): unknown, not the whole genome
        {"title": None, "x_domain": None, "drawn_x_domain": [1, 3000500]}]}}
    got = derive.drawn_ranges(r)
    assert got["comparable"] and [t["track"] for t in got["narrower"]] == ["Overview"], got
    assert got["narrower"][0]["drawn"] == "chr1:1–5,000,000", got
    assert got["narrower"][0]["within_declared"] is True, got
    # chr2 starts after chr1, so a drawn chr2 range reads as chr2 positions
    chr2 = {"renders": {"tracks_by_index": [{"title": "t", "x_domain": {"chromosome": "chr2"},
                                             "drawn_x_domain": [248956422 + 1e6, 248956422 + 2e6]}]}}
    assert derive.drawn_ranges(chr2)["narrower"][0]["drawn"] == "chr2:1,000,000–2,000,000"
    # no xDomain at all: the region may be on the x channel (2167), so nothing is compared
    nodom = {"renders": {"tracks_by_index": [{"title": "g", "x_domain": None, "drawn_x_domain": [1, 5e5]}]}}
    assert derive.drawn_ranges(nodom)["narrower"] == []
    assert derive.drawn_ranges({"renders": {"tracks_by_index": [{"marks": ["line"]}]}})["comparable"] is False
    assert derive.drawn_ranges(None)["comparable"] is False


def test_gene_track_on_beddb_is_not_a_cytoband():
    """A gene track drawn as Gosling's gene template does (rect body, strand triangles, names)
    reads as a gene annotation, not a cytoband ideogram: no stain classes in its data. Bands with
    stain classes are an ideogram whatever the format."""
    data = {"url": "https://server.gosling-lang.org/api/v1/tileset_info/?d=gene-annotation", "type": "beddb",
            "genomicFields": [{"index": 1, "name": "start"}, {"index": 2, "name": "end"}],
            "exonIntervalFields": [{"index": 12, "name": "start"}, {"index": 13, "name": "end"}]}
    x = {"field": "start", "type": "genomic"}
    spec = {"tracks": [{"alignment": "overlay", "data": data, "x": x, "tracks": [
        {"mark": "rect"}, {"mark": "triangleLeft"}, {"mark": "triangleRight"}, {"mark": "text"}]}]}
    idioms = {i["idiom"] for i in compute.compute(spec, "q")["spec_declared"]["idioms_built"]}
    assert "cytoband_ideogram" not in idioms and "gene_annotation" in idioms, idioms
    # the content decides, not the format: bands with stain classes on a beddb are an ideogram
    bands = {"url": "https://example.org/api/v1/tileset_info/?d=cytobands", "type": "beddb",
             "genomicFields": [{"index": 1, "name": "start"}, {"index": 2, "name": "end"}]}
    stain = {"field": "Stain", "type": "nominal", "domain": ["gneg", "gpos25", "gpos50", "gpos75", "gpos100"]}
    ideogram = {"tracks": [{"alignment": "overlay", "data": bands, "x": x, "tracks": [
        {"mark": "rect", "color": stain}, {"mark": "triangleLeft"}, {"mark": "triangleRight"}]}]}
    idioms = {i["idiom"] for i in compute.compute(ideogram, "q")["spec_declared"]["idioms_built"]}
    assert "cytoband_ideogram" in idioms, idioms

def test_gene_data_drawn_as_bars_is_an_incomplete_gene_annotation():
    """Gene features drawn with marks outside the idiom still count as a gene annotation,
    missing its layers; the same marks on other data are no idiom."""
    x = {"field": "start", "type": "genomic"}
    genes = {"url": "https://example.org/genes.beddb", "type": "beddb",
             "genomicFields": [{"index": 1, "name": "start"}, {"index": 2, "name": "end"}]}
    spec = {"tracks": [{"data": genes, "mark": "bar", "x": x,
                        "dataTransform": [{"type": "filter", "field": "type", "oneOf": ["gene"]}]}]}
    (g,) = [i for i in compute.compute(spec, "q")["spec_declared"]["idioms_built"]]
    assert g["idiom"] == "gene_annotation" and not g["complete"] and "rect" in g["missing"], g
    other = {"tracks": [{"data": dict(genes, url="https://example.org/peaks.beddb"), "mark": "bar", "x": x}]}
    assert compute.compute(other, "q")["spec_declared"]["idioms_built"] == []

def test_rows_drawn_at_different_widths_and_duplicated_tracks():
    """Rows are compared as drawn, a circular view left out and side-by-side views as one row;
    a track drawn twice (a brush layer aside) caps layout at 1."""
    ring = {"pseudo": False, "shape": {"x": 0, "y": 0, "width": 900, "height": 900, "innerRadius": 200}}
    lin = lambda x, y, w: {"pseudo": False, "shape": {"x": x, "y": y, "width": w, "height": 40}}
    side = {"renders": {"tracks_by_index": [ring, lin(0, 950, 600), lin(610, 950, 600), lin(0, 1000, 1210)]}}
    spec = {"tracks": [{"mark": "line", "data": {"type": "vector", "url": "u"}, "x": {"field": "p", "type": "genomic"}}]}
    assert compute.compute(spec, "q", None, side)["derived"]["drawn_widths"]["mismatched"] == []
    narrow = {"renders": {"tracks_by_index": [ring, lin(0, 950, 900), lin(0, 1000, 600)]}}
    assert compute.compute(spec, "q", None, narrow)["derived"]["drawn_widths"]["mismatched"] == [600]

    bands = {"url": "https://example.org/cytobands.csv", "type": "csv", "chromosomeField": "Chromosome",
             "genomicFields": ["chromStart", "chromEnd"]}
    chr1 = {"chromosome": "chr1"}
    ideo = {"mark": "rect", "data": bands, "x": {"field": "chromStart", "type": "genomic"},
            "color": {"field": "Stain", "type": "nominal"}}
    host = {**ideo, "alignment": "overlay", "tracks": [{}, {"mark": "brush", "x": {"linkingId": "d"}}]}
    twice = {"views": [{"xDomain": chr1, "tracks": [host]}, {"xDomain": chr1, "tracks": [ideo]}]}
    inputs = compute.compute(twice, "q")
    assert len(inputs["spec_declared"]["layout"]["duplicated_tracks"]) == 1
    capped = code_dims.cap_layout({"level": 2, "evidence": []}, inputs)
    assert capped["level"] == 1 and "drawn twice" in capped["evidence"][0]["note"], capped
    # the same data over another region is overview and detail, not a copy
    detail = {"views": [twice["views"][0], {"xDomain": {**chr1, "interval": [1, 5000000]}, "tracks": [ideo]}]}
    assert compute.compute(detail, "q")["spec_declared"]["layout"]["duplicated_tracks"] == []

def test_colour_list_on_quantitative_is_not_a_mismatch():
    """Gosling interpolates a colour list on a quantitative field, so it is a ramp, not a palette."""
    track = {"mark": "bar", "data": {"type": "vector", "url": "u"}, "x": {"field": "p", "type": "genomic"},
             "color": {"field": "v", "type": "quantitative", "range": ["#fff7bc", "#fec44f", "#d95f0e"]}}
    (sc,) = compute.compute({"tracks": [track]}, "q")["spec_declared"]["styling"]["colour_scales"]
    assert sc["range_form"] == "array" and sc["structure_mismatch"] is None, sc

def test_static_views_are_not_charged():
    """Interaction reads the spec only: a view declared static is not marked down."""
    line = {"mark": "line", "data": {"type": "vector", "url": "u"},
            "x": {"field": "p", "type": "genomic"}}
    spec = {"views": [{"static": True, "xDomain": {"chromosome": "chr1"}, "tracks": [line]}]}
    q = "an explorable view of chr1"
    rec = code_dims.interaction_and_coordination(compute.compute(spec, q), q)
    assert rec["level"] == 2, rec["evidence"]


def test_regions_read_per_track_from_x_domain():
    """The BRUSH ground truth: overview and detail are two tracks of one view,
    regions in `x.domain`, the detail linked to the brush."""
    data = {"url": "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ",
            "type": "multivec", "row": "sample", "column": "position", "value": "peak"}
    x = lambda d, **kw: {"field": "position", "type": "genomic", "domain": d, **kw}
    spec = {"tracks": [
        {"data": data, "mark": "line", "x": x({"chromosome": "chr1"}), "alignment": "overlay",
         "tracks": [{}, {"mark": "brush", "x": {"linkingId": "b"}}]},
        {"data": data, "mark": "line",
         "x": x({"chromosome": "chr1", "interval": [200000000, 220000000]}, linkingId="b")}]}
    i = compute.compute(spec, "an overview and detail view on chr1")
    assert [p["x_domain"] for p in i["spec_declared"]["layout"]["panels"]] == [
        {"chromosome": "chr1"}, {"chromosome": "chr1", "interval": [200000000, 220000000]}]
    assert i["spec_declared"]["interaction"]["brush_problems"] == []
    assert i["derived"]["view_order"]["in_order"] is True
    assert code_dims.interaction_and_coordination(i, "")["level"] == 2


def test_view_order_uses_scope_containment():
    """Genome > chromosome > interval, so a chr1 view above a whole-genome one
    is detail-first (id 36), which span-only comparison never saw."""
    c = derive._contains
    assert c((None, None), ("chr1", None)) and c(("chr1", None), ("chr1", (0, 5)))
    assert c(("chr1", (0, 9)), ("chr1", (2, 7))) and not c(("chr1", None), ("chr2", (0, 5)))
    assert not c((None, None), (None, None))
    # by position, not length: two unrelated loci side by side (the
    # cancer-variant ground truth) are not overview and detail
    assert not c(("chr1", (490000, 496000)), ("chr1", (205000, 207000)))
    order = lambda *ds: derive.view_order({"layout": {"panels": [
        {"path": f"/v{i}", "x_domain": d} for i, d in enumerate(ds)]}})["in_order"]
    g, c1, iv = None, {"chromosome": "chr1"}, {"chromosome": "chr1", "interval": [0, 10]}
    assert order(c1, g) and order(g, c1)               # two views: either direction
    assert order(g, c1, iv) and order(iv, c1, g)       # one direction
    assert order(g, c1, c1) and order(c1, iv, iv)      # equal neighbours are fine
    assert order(g, iv, c1) is False                   # back and forth
    # two independent pairs side by side are each in order
    c2, iv2 = {"chromosome": "chr2"}, {"chromosome": "chr2", "interval": [0, 10]}
    assert order(c1, iv, c2, iv2) and order(c1, iv, iv2, c2)


def test_query_phrases_match_their_spelling_variants():
    """Unit and chromosome forms parse like the plain ones; what the query asks
    for (genome-wide, views, layouts) comes from the model's reading."""
    from . import inputs_query as Q
    el = lambda q: Q.requested_elements(q)
    assert el("on chr1 1 to 3 Mb")["intervals"] == [(1_000_000, 3_000_000)]
    assert el("chr1:103.9-104.1 Mb")["intervals"] == [(103_900_000, 104_100_000)]
    assert el("on chromosome X")["chromosomes"] == ["chrX"]


def test_brush_expected_by_scope_containment():
    """A brush is expected where one view contains another, by the same ranking
    as view order. Span-only comparison missed genome vs chr1 (both span None)
    and expected one between a whole chr2 and a chr1 interval."""
    applies = lambda *scopes: derive._brush_applies(list(scopes))
    assert applies(("chr1", None), (None, None))
    assert applies(("chr1", None), ("chr1", (0, 5))) and applies(("chr1", (0, 9)), ("chr1", (2, 7)))
    assert not applies(("chr2", None), ("chr1", (0, 5)))
    assert not applies((None, None), (None, (0, 3088269831)))   # both genome-wide
    assert not applies(("chr1", (0, 5)), ("chr1", (0, 5)))


def main() -> int:
    fails = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_"):
            continue
        try:
            fn()
            print(f"ok    {name}")
        except AssertionError as e:
            print(f"FAIL  {name}\n      {e}")
            fails += 1
    return 1 if fails else 0


def test_fact_ownership_and_citations():
    """Every sent fact has an owner; code-subject facts are blocked where not
    owned; citations outside ownership are reported, not hidden."""
    owned = set().union(*(prompt.owned_fact_names(d) for d in rubric.dimensions()))
    orphans = set(prompt.fact_names()) - owned
    assert not orphans, f"sent facts no dimension owns: {sorted(orphans)}"

    assert "interaction_declared" not in prompt.citable_fact_names("query_compliance")
    assert "interaction_declared" in prompt.citable_fact_names("proactive_enhancements")
    assert "layout_declared" in prompt.citable_fact_names("query_compliance")

    item = lambda fact, sign: {"aspect": "region", "note": "n", "fact": fact,
                               "value": "v", "sign": sign}
    resp = {"query_compliance": {"level": 2, "evidence": [
        item("layout_declared", "+"), item("styling_declared", "+"), item(None, "-")]}}
    adv = schema.advisories(resp, ("query_compliance",))
    assert any("cites styling_declared outside its facts" in a for a in adv), adv
    assert not any("layout_declared" in a for a in adv), adv
    st = schema.citation_stats(resp, ("query_compliance",))["query_compliance"]
    assert st == {"cited": 2, "outside": 1, "uncited_minus": 1}, st



def test_brush_on_an_overlaid_view_is_not_a_panel():
    """A brush overlaid on a view (alignment on the view) has no region of its own; it once
    made a panel of its own, read as genome-wide, so overview and detail looked out of zoom order."""
    data = {"url": "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ",
            "type": "multivec", "row": "sample", "column": "position", "value": "peak"}
    x = {"field": "position", "type": "genomic"}
    spec = {"arrangement": "vertical", "views": [
        {"alignment": "overlay", "xDomain": {"chromosome": "chr1"}, "tracks": [
            {"data": data, "mark": "bar", "x": x}, {"mark": "brush", "x": {"linkingId": "d"}}]},
        {"linkingId": "d", "xDomain": {"chromosome": "chr1", "interval": [1, 1_000_000]},
         "tracks": [{"data": data, "mark": "bar", "x": x}]}]}
    inputs = compute.compute(spec, "q")
    assert [p["path"] for p in inputs["spec_declared"]["layout"]["panels"]] == ["/views[0]", "/views[1]"]
    assert inputs["derived"]["view_order"].get("in_order") is not False
    assert inputs["spec_declared"]["interaction"]["brush_problems"] == []


if __name__ == "__main__":
    sys.exit(main())


def test_inline_values_the_query_gives_are_not_fabricated():
    """Reference lines at thresholds the query names are given, not invented."""
    rules = {"data": {"type": "json", "values": [{"c": "chr2", "p": 1, "v": 0.0001}, {"c": "chr5", "p": 1, "v": 0.0004}],
                      "chromosomeField": "c", "genomicFields": ["p"]},
             "mark": "rule", "x": {"field": "p", "type": "genomic"}, "y": {"field": "v", "type": "quantitative"}}
    kind = lambda q: compute.compute({"tracks": [rules]}, q)["derived"]["inline_values_final"][0]["kind"]
    assert kind("rules at signal values 0.0001 and 0.0004") == "annotation"
    assert kind("rules at signal value 0.0001") == "fabricated"     # 0.0004 was not given
    assert kind("reference lines on the signal") == "fabricated"


def test_hints_are_not_sent_to_the_model():
    """Only code reads the query reading; the model is sent no marks, layouts,
    genome-wide scope, sample selection or multi-referent terms derived from it."""
    from . import prompt
    sent = {path for _, path in prompt.PASSTHROUGH}
    for gone in ("query_derived.requested_marks", "derived.match", "query_derived.requested_arrangement",
                 "query_derived.multi_referent_terms.terms"):
        assert gone not in sent, gone


def test_claude_one_call_checks_the_shape_and_retries():
    """Claude in one call: the reply is not decoded against the schema, so a malformed
    one is sent back with its shape errors, and a fenced valid one is accepted."""
    import json as _json, os, tempfile
    from types import SimpleNamespace as NS
    import config
    from . import schema as S
    names = rubric.judged_dimensions()
    spec = {"tracks": [{"mark": "line", "data": {"type": "vector", "url": "https://resgen.io/api/v1/tileset_info/?d=x"},
                        "x": {"field": "position", "type": "genomic"}, "y": {"field": "peak", "type": "quantitative"}}]}
    render = {"renders": {"spec_validation": {"state": "success"}, "tracks_expected": [],
                          "tracks_without_data_event": [], "empty_tracks": []}}
    calls = []
    def create(**kw):
        calls.append(kw)
        sch = _json.loads(kw["system"].split("matching this JSON Schema exactly:\n", 1)[1])
        props = sch["properties"]
        aspect = lambda n: props[n]["properties"]["evidence"]["items"]["properties"]["aspect"]["enum"][0]
        ans = {n: ([] if n in S.LIST_DIMENSIONS else {"level": 2, "aspect": None, "nature": None, "evidence": [
            {"aspect": aspect(n), "note": "fine", "fact": None, "value": "v", "sign": "+"}]}) for n in names}
        ans["disputed_facts"] = []
        ids = props["visibility"]["items"]["properties"]["id"].get("enum", [])
        ans["visibility"] = [{"id": i, "visible": True, "note": "n"} for i in ids]
        if len(calls) == 1:
            del ans[names[0]]        # malformed first reply
        text = "```json\n" + _json.dumps(ans) + "\n```"
        return NS(stop_reason="end_turn", content=[NS(type="text", text=text)], usage=NS(input_tokens=1, output_tokens=1))
    png = os.path.join(tempfile.mkdtemp(), "s.png"); open(png, "wb").write(__import__("base64").b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aE9sAAAAASUVORK5CYII="))
    old, config.CLAUDE_JUDGE_ONE_CALL = config.CLAUDE_JUDGE_ONE_CALL, True
    try:
        res = judge.score(spec, "q", png_path=png, render_observed=render,
                          client=NS(messages=NS(create=create)), model="claude-test")
    finally:
        config.CLAUDE_JUDGE_ONE_CALL = old
    assert len(calls) == 2 and "format" not in calls[0].get("output_config", {})   # not decoded against the schema
    assert any("missing" in p for p in res["problems"]), res["problems"]
    assert res["dimensions"] and all(n in res["dimensions"] for n in names if n in res["dimensions"]), res
    assert res["attempts"][-1]["accepted"] and len(res["attempts"]) == 2
