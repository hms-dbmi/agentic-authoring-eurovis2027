"""The dimensions scored by code: `scored_by: code` in rubrics_v2.yaml.

These are spec questions, what was declared and what resolves against the
catalog, so they read the spec and never the query. Each record has the
model's shape plus `scored_by: "code"`; the rules transcribe the rubric's level text.
"""

from __future__ import annotations

import re

from . import rubric
from . import live as _live


def _item(aspect, note, fact, value, sign="-") -> dict:
    return {"aspect": aspect, "note": note[:100], "fact": fact,
            "value": str(value)[:24], "sign": sign}


def region(x_domain: dict | None) -> str:
    """A genomic domain as a reader writes it: genome-wide, chr1, or
    chr1:1–12,000,000. Shared with authoring/repairs.py."""
    d = x_domain or {}
    if not d.get("chromosome"):
        return "genome-wide"
    iv = d.get("interval")
    if isinstance(iv, list) and len(iv) == 2:
        return f"{d['chromosome']}:{iv[0]:,}–{iv[1]:,}"   # as queries write it
    return d["chromosome"]


def _view_name(inputs: dict, path: str, with_region: bool = True) -> str:
    """A view as a reader can find it — its position and region, "view 2
    (genome-wide)" — not its object path "/views[1]". Notes are read in the UI,
    where paths mean nothing; facts keep the paths."""
    # panels: a view, or one region of a view whose tracks differ. A container
    # view takes its first inner view's name
    panels = inputs["spec_declared"]["layout"]["panels"]
    for i, v in enumerate(panels):
        if (v["path"] == path or v["path"].startswith(path + "/")
                or path.startswith(v["path"].rstrip("/") + "/")):  # a track inside the view
            name = "the view" if len(panels) == 1 else f"view {i + 1}"
            return f"{name} ({region(v.get('x_domain'))})" if with_region else name
    return "a view"


def _record(findings: list[tuple], clean_note: str, clean_aspect: str,
            clean_fact: str) -> dict:
    """findings: (level, aspect, nature, evidence item). The worst one decides."""
    if not findings:
        return {"evidence": [_item(clean_aspect, clean_note, clean_fact, "none", "+")],
                "level": 2, "aspect": None, "nature": None, "scored_by": "code"}
    findings.sort(key=lambda f: f[0])
    level, aspect, nature, _ = findings[0]
    return {"evidence": [f[3] for f in findings][:12], "level": level,
            "aspect": aspect, "nature": nature, "scored_by": "code"}


def data_compliance(inputs: dict, query: str) -> dict:
    sd, cr = inputs["spec_declared"], inputs["catalog_resolved"]
    out = []
    for f in cr["field_resolves"]:
        if f.get("resolves") is False:
            out.append((0, "field", "incompatible", _item(
                "field", f"{f['channel']}: {f['field']} is not a field of {f.get('dataset')}",
                "field_resolution", f"{f['channel']}: {f['field']}")))
    for a in cr["assembly_match"]:
        if a.get("match") is False:
            how = "declared" if a.get("declared") else "default"
            out.append((0, "assembly", "misleading", _item(
                "assembly", f"{a['dataset']} is {a['catalog_assembly']}; {_view_name(inputs, a['view'], with_region=False)} uses "
                f"{a['spec_assembly']} ({how})", "assembly_match", a["spec_assembly"])))
    # G2 passes a render where only some tracks got data and leaves the
    # markdown to this dimension: a data option or the host kept them empty
    g2 = (inputs.get("gates") or {}).get("G2_renders_from_provided_data") or {}
    for w in g2.get("warnings") or []:
        if w.get("cause") == "a_some_tracks_received_no_data":
            out.append((1, "loading", "incomplete", _item(
                "loading", f"{w['path']} drew nothing: {w['detail']}", "gate_verdict", w["path"])))
    rec = _record(out, "every field resolves and no assembly disagrees",
                  "field", "field_resolution")
    # a view mixing builds cannot be right whatever it declares: a warning,
    # never a fault
    mixed = sorted({(a["view"], tuple(a["mixed_builds"]))
                    for a in cr["assembly_match"] if a.get("mixed_builds")})
    if mixed:
        rec["warnings"] = [f"{_view_name(inputs, v)} loads datasets from {' and '.join(b)}; no single "
                           f"assembly can place both" for v, b in mixed]
    return rec


def interaction_and_coordination(inputs: dict, query: str) -> dict:
    it = inputs["spec_declared"]["interaction"]
    # views declared static cannot drift apart, so they need no link
    movable = [v for v in inputs["spec_declared"]["layout"]["views"]
               if v["n_tracks"] and not v["static"]]
    ca = inputs["derived"]["conventions_applicable"]
    shared = {k for k, n in it["linking_ids"].items() if n > 1}
    # the browser decides whether a brush works when used; code is the fallback
    observed = inputs.get("interaction_observed") or {}
    live = {b["linking_id"]: b["verdict"] for b in (observed.get("brush") or {}).get("brushes", [])
            if b.get("linking_id") and _live.conclusive(b.get("verdict"))}
    out = []
    # a brush that looks linked but drives nothing; a leftover id on any other
    # track changes nothing a reader sees, and missing coordination is the
    # shared-linkingId check below
    for k in it["orphan_linking_ids"]:
        if k in it["brush_linking_ids"]:
            out.append((0, "brush", "misleading", _item(
                "brush", f"the brush's linkingId {k!r} is used nowhere else, so it drives no view",
                "interaction_declared", k)))
    # unlinked views still read as drawn and only drift apart once zoomed (1);
    # a detail view that depends on the link is the brush checks' 0
    if ca["coordination"] and not shared and len(movable) > 1:
        out.append((1, "coordination", "incomplete", _item(
            "coordination", "views over overlapping genomic space share no linkingId",
            "conventions_applicable", "linkingId")))
    if ca["brush"] and not it["has_brush"]:
        out.append((0, "brush", "incomplete", _item(
            "brush", "a narrow view details a wider one, but no brush shows where",
            "conventions_applicable", "brush")))
    for p in it.get("brush_problems") or []:
        if p["kind"] in ("self_linked", "not_overlaid") \
                and live.get(p["linking_id"], "").startswith("brush works"):
            continue
        if p["kind"] == "self_linked":
            # not misleading: it supports no wrong reading, it visibly fails
            # when dragged. It cannot carry the brushing task at all.
            out.append((0, "brush", "incompatible", _item(
                "brush", f"the track the brush is drawn over also carries {p['linking_id']!r}, "
                "so it moves with the brush", "interaction_declared", p["linking_id"])))
        elif p["kind"] == "not_overlaid":
            # cannot function: there is no brush on screen to drag
            out.append((0, "brush", "incompatible", _item(
                "brush", f"the brush in {_view_name(inputs, p['host'])} is a track of its own, "
                "not overlaid on one, so it is not drawn",
                "interaction_declared", p["linking_id"])))
        elif p["kind"] == "outside":
            # misleading: the overview shows no selection while the detail
            # shows a region the overview does not even contain
            out.append((0, "brush", "misleading", _item(
                "brush", f"the brush starts off its view: {_view_name(inputs, p['view'])} is not inside "
                f"{_view_name(inputs, p['host'], with_region=False)}",
                "interaction_declared", p["linking_id"])))
        else:
            # the brush is there, but the view it selects for is not a part of
            # the one it sits on, so it marks out nothing
            host = _view_name(inputs, p["host"]) if p.get("host") else "its view"
            detail = _view_name(inputs, p["view"])
            why = "is wider" if p.get("wider") else "shows the same region"
            out.append((1, "brush", "incomplete", _item(
                "brush", f"the brush on {host} selects for {detail}, which {why}",
                "interaction_declared", p["linking_id"])))
    # no tooltip is expected by convention; values with no y-axis and no
    # tooltip are axes_and_legends' value_reference
    for g in it.get("tooltip_gaps") or []:
        out.append((1, "tooltip", "incomplete", _item(
            "tooltip", f"tooltip omits {', '.join(g['missing'])}",
            "interaction_declared", g["path"].split("/")[-1] or "tooltip")))
    coded = {p["linking_id"] for p in it.get("brush_problems") or []
             if p["kind"] in ("self_linked", "not_overlaid")} | set(it["orphan_linking_ids"])
    for k, v in live.items():
        if v.startswith("BROKEN") and k not in coded:
            out.append((0, "brush", "incompatible", {**_item(
                "brush", f"live check: {v.removeprefix('BROKEN: ')}", "interaction_observed", k),
                "by": "browser"}))
    disclosure = (observed.get("disclosure") or {}).get("verdict") or ""
    if disclosure.startswith("BROKEN"):
        out.append((1, "disclosure", "incomplete", {**_item(
            "disclosure", f"live check: {disclosure.split(': ', 1)[-1]}", "interaction_observed",
            "visibility"), "by": "browser"}))
    if ca["disclosure"] and not it["visibility_tracks"]:
        out.append((1, "disclosure", "incomplete", _item(
            "disclosure", f"{', '.join(ca['disclosure'])} has no visibility condition",
            "conventions_applicable", "visibility")))
    rec = _record(out, "every expected affordance is declared", "coordination",
                  "interaction_declared")
    # what the browser confirmed, so a live check that changed nothing still shows
    works = [{**_item("brush", "live check: dragging the linked track moves the brush",
                      "interaction_observed", k, "+"), "by": "browser"}
             for k, v in live.items() if v.startswith("brush works")]
    if disclosure.startswith("disclosure appears to work"):
        works.append({**_item("disclosure", "live check: the zoom condition switches",
                              "interaction_observed", "visibility", "+"), "by": "browser"})
    return {**rec, "evidence": rec["evidence"] + works}


# Ten times Gosling's csv default (1000 rows): a raised cap that actually
# draws this many marks overplots. Train has no cap above 5000.
OVERPLOT_ROWS = 10_000


def _overplotted(inputs: dict) -> list[tuple[list[str], int, int]]:
    """(marks, rows drawn, sampleLength) for blocks whose raised row cap the
    render shows filled: rows counted by the renderer, not guessed from the cap."""
    tracks = (((inputs.get("render_observed") or {}).get("renders") or {})
              .get("tracks_by_index") or [])
    out = []
    for b in inputs["spec_declared"]["data_blocks"]:
        cap, marks = b.get("row_cap"), set(b.get("marks_drawn_from_it") or [])
        if not isinstance(cap, (int, float)) or cap < OVERPLOT_ROWS:
            continue
        rows = max((t["rows"] for t in tracks if isinstance(t.get("rows"), int)
                    and marks & set(t.get("marks") or [])), default=0)
        if rows >= OVERPLOT_ROWS:
            out.append((sorted(marks), rows, int(cap)))
    return out


def cap_encoding(record: dict | None, inputs: dict) -> dict | None:
    """Cap the model's encoding level for computed faults: sequence letters
    drawn for absent bases (misleading, 0), a sequence split into one lane per
    base (1), and marks overplotted by a raised row cap (1)."""
    if not isinstance(record, dict):
        return record
    faults = []                                   # (level, aspect, nature, note)
    for i in inputs["spec_declared"]["idioms_built"]:
        if i.get("letters_unfiltered"):
            faults.append((0, "channel", "misleading",
                           "letters drawn for every base, so absent bases are labelled too"))
        if i.get("lanes"):
            faults.append((1, "channel", "suboptimal",
                           "sequence split into one lane per base, not one row"))
    for marks, rows, cap in _overplotted(inputs):
        faults.append((1, "mark", "suboptimal",
                       f"{rows:,} {'/'.join(marks)} marks drawn (sampleLength {cap:,}); they overplot"))
    if not faults:
        return record
    notes = [{**_item(a, n, "idioms_built", "sequence_track"), "by": "code"} for _, a, _, n in faults]
    out = {**record, "evidence": notes + record.get("evidence", [])}
    level, aspect, nature, _ = min(faults)
    if isinstance(record.get("level"), int) and record["level"] > level:
        out.update(level=level, aspect=aspect, nature=nature)
    return out


_LEGEND_OR_AXIS = re.compile(r"\blegends?\b|\bax[ie]s\b", re.I)


def drop_legend_axis_additions(entries):
    """Drop additions that are a legend or an axis: the rubric says they are
    not additions (axes_and_legends and styling score them). Only `other` and
    `annotation`, so a context track whose note mentions its axis stays."""
    if not isinstance(entries, list):
        return entries
    about = lambda e: e.get("type") in ("other", "annotation") and any(
        _LEGEND_OR_AXIS.search(n.get("note") or "") for n in e.get("evidence") or [])
    return [e for e in entries if not about(e)]


def _said_once(code_notes: list[dict], evidence: list) -> list:
    """The model's notes without its '-' notes on a fault code already charged: same
    aspect, citing the same fact. A restatement that cites no fact stays."""
    charged = {(n["aspect"], n["fact"]) for n in code_notes}
    return [e for e in evidence if not (isinstance(e, dict) and e.get("sign") == "-"
                                        and (e.get("aspect"), e.get("fact")) in charged)]


def cap_layout(record: dict | None, inputs: dict) -> dict | None:
    """Cap the model's layout level at 1 for computed level-1 faults: rows drawn
    at different widths, a duplicated track, nested views out of zoom order. The
    reason is added as a `by: code` note; the record stays model-scored."""
    if not isinstance(record, dict):
        return record
    derived = inputs.get("derived") or {}
    capped = []                                   # (aspect, note)
    dw = derived.get("drawn_widths") or {}
    if dw.get("mismatched"):
        capped.append(("proportion", {**_item(
            "proportion", f"rows drawn at {', '.join(f'{w:g}' for w in dw['mismatched'])} px "
            f"beside {max(dw['drawn']):g} px", "drawn_widths",
            f"width {dw['mismatched'][0]:g}"), "by": "code"}))
    dup = ((inputs.get("spec_declared") or {}).get("layout") or {}).get("duplicated_tracks") or []
    if dup:
        names = "; ".join(f"{_view_name(inputs, a)} and {_view_name(inputs, b)}" for a, b in dup[:2])
        capped.append(("structure", {**_item(
            "structure", f"the same track is drawn twice: {names}", "layout_declared",
            f"{len(dup)} duplicate"), "by": "code"}))
    vo = derived.get("view_order") or {}
    if vo.get("in_order") is False:
        # the first three panels where the zoom direction turns
        g = [x for i, x in enumerate(vo["out_of_order"]) if i == 0 or x[1] != vo["out_of_order"][i - 1][1]]
        i = next(i for i in range(1, len(g) - 1) if (g[i][1] - g[i - 1][1]) * (g[i + 1][1] - g[i][1]) < 0)
        names = ", ".join(_view_name(inputs, p) for p, _ in g[i - 1:i + 2])
        capped.append(("ordering", {**_item(
            "ordering", f"{names}: zoom goes back and forth", "view_order", "out of order"),
            "by": "code"}))
    if not capped:
        return record
    # the fault is said once: the model's ordering notes go too, whatever they cite
    ordering = any(a == "ordering" for a, _ in capped)
    own = [e for e in _said_once([n for _, n in capped], record.get("evidence", []))
           if not (ordering and e.get("aspect") == "ordering" and e.get("sign") == "-")]
    out = {**record, "evidence": [n for _, n in capped] + own}
    if isinstance(record.get("level"), int) and record["level"] > 1:
        out.update(level=1, aspect=capped[0][0], nature="suboptimal")
    return out


# how layout files the range a self-linked view shows; query keeps its `region` note
SELF_LINK_ASPECTS = {"layout_and_composition": {"alignment", "structure"}}


def drop_self_link_consequences(record: dict | None, inputs: dict, dimension: str) -> dict | None:
    """Layout without the notes a self-linked brush causes: the view the brush is drawn
    over carries its linkingId, so it shows the linked view's range, not its own. That
    range is query's (the Data layer); interaction charges the cause. Layout's arrangement
    is not at fault, so if those were its only '-' notes, its level is restored."""
    # Limitation: by aspect, not by which view a note names; a separate alignment or
    # structure fault in the same spec is dropped too (rare: 2% of artifacts self-link)
    aspects = SELF_LINK_ASPECTS.get(dimension, set())
    probs = inputs["spec_declared"]["interaction"].get("brush_problems") or []
    if not isinstance(record, dict) or not aspects or not any(p["kind"] == "self_linked" for p in probs):
        return record
    said = lambda e: isinstance(e, dict) and e.get("sign") == "-" and e.get("aspect") in aspects
    evidence = record.get("evidence") or []
    if not any(said(e) for e in evidence):
        return record
    kept = [e for e in evidence if not said(e)]
    out = {**record, "evidence": kept}
    if not any(isinstance(e, dict) and e.get("sign") == "-" for e in kept):
        out.update(level=2, aspect=None, nature=None)
    return out


def drop_overplot_separability(record: dict | None, inputs: dict) -> dict | None:
    """Styling without its separability notes when encoding carries the computed
    overplot: colours that blur under thousands of marks are encoding's (styling's
    not_scored_here), so the fault is said once. If those were styling's only '-'
    notes, its level is restored; the computed caps apply after this."""
    if not isinstance(record, dict) or not _overplotted(inputs):
        return record
    said = lambda e: isinstance(e, dict) and e.get("sign") == "-" and e.get("aspect") == "separability"
    evidence = record.get("evidence") or []
    if not any(said(e) for e in evidence):
        return record
    kept = [e for e in evidence if not said(e)]
    out = {**record, "evidence": kept}
    if not any(isinstance(e, dict) and e.get("sign") == "-" for e in kept):
        out.update(level=2, aspect=None, nature=None)
    return out


def cap_styling(record: dict | None, inputs: dict) -> dict | None:
    """Cap the model's styling level at 1 when a track title overprints its
    y-axis, or the root subtitle is too long for one line and is cut off; the
    screenshot alone shows neither reliably."""
    if not isinstance(record, dict):
        return record
    styling = inputs["spec_declared"]["styling"]
    hits = styling.get("title_axis_overlap") or []
    cut = styling.get("subtitle_cut")
    if not hits and not cut:
        return record
    notes = [{**_item("legibility", f'title "{h["title"]}" overprints its left y-axis',
                      "styling_declared", h["title"]), "by": "code"} for h in hits]
    if cut:
        notes.append({**_item("legibility", f"subtitle is {cut['chars']} characters, about {cut['fits']} fit "
                              "on one line; the end is cut off", "styling_declared", "subtitle"), "by": "code"})
    out = {**record, "evidence": notes + _said_once(notes, record.get("evidence", []))}
    if isinstance(record.get("level"), int) and record["level"] > 1:
        out.update(level=1, aspect="legibility", nature="suboptimal")
    return out


def axes_and_legends(inputs: dict, query: str) -> dict:
    sd = inputs["spec_declared"]
    al = sd["axes_legends"]
    out = []
    # ONE AXIS PER ALIGNED GROUP: views over the same domain and layout share
    # one. Per view, 87 of 165 train views failed while a sibling on the same
    # domain carried the axis.
    views = {v["path"]: v for v in sd["layout"]["views"]}
    def group(p):
        v = views.get(p) or {}
        return (repr(sorted((v.get("x_domain") or {}).items())), v.get("layout"))
    has_axis = {group(p) for p, v in al["per_view"].items()
                if v["n_axis_visible"] or v["n_axis_undeclared"]}
    for view, v in al["per_view"].items():
        if v["n_axis_visible"] == 0 and v["n_axis_undeclared"] == 0 \
                and group(view) not in has_axis:
            out.append((0, "genomic_axis", "incomplete", _item(
                "genomic_axis", f"no track in {_view_name(inputs, view)} shows an axis",
                "axes_and_legends_declared", view)))
        if v["quantitative_tracks_without_y"] and not sd["interaction"]["has_tooltip"]:
            out.append((0, "value_reference", "incomplete", _item(
                "value_reference", "quantitative values with no y-axis and no tooltip",
                "axes_and_legends_declared", v["quantitative_tracks_without_y"][0].split("/")[-1])))
        # values must be readable without interaction: a tooltip adds them, it
        # does not replace the y-axis. The shape stays readable, so 1, not 0.
        for path in v.get("y_axis_hidden", []):
            out.append((1, "value_reference", "suboptimal", _item(
                "value_reference", "y-axis hidden; values cannot be read without interaction",
                "axes_and_legends_declared", path.split("/")[-1])))
    # colour that tells categories apart needs a key, whatever the query says
    for c in al["colour_channels"]:
        if c["type"] == "nominal" and not c["legend"] \
                and not c["conventional_palette_idiom"] and not c["labelled_elsewhere"] \
                and (c["n_categories"] or 2) > 1:
            out.append((1, "legend", "incomplete", _item(
                "legend", f"color: {c['field']} tells categories apart and has no legend",
                "axes_and_legends_declared", f"color: {c['field']}")))
    return _record(out, "an axis in every view and values retrievable", "genomic_axis",
                   "axes_and_legends_declared")


SCORERS = {
    "data_compliance": data_compliance,
    "interaction_and_coordination": interaction_and_coordination,
    "axes_and_legends": axes_and_legends,
}


def score(inputs: dict, query: str) -> dict:
    """Every dimension code scores — `scored_by: code`, and the code verdict of each
    `capped_by_code` one — keyed like the model's response."""
    names = rubric.code_dimensions() + rubric.capped_dimensions()
    missing = set(names) - set(SCORERS)
    assert not missing, f"rubric needs code scores for {missing}, but no scorer exists"
    return {d: SCORERS[d](inputs, query) for d in names}


def cap_with_code(model: dict | None, code: dict | None, code_aspects=()) -> dict | None:
    """A model-scored record capped by its code verdict: the lower level wins, with
    its aspect and nature; the code's notes are added, marked `by: code`.
    `code_aspects` are the code's to decide: when every '-' note the model gives
    is about one of them, its lower level does not stand and the code's does."""
    if not isinstance(model, dict):
        return code
    if not isinstance(code, dict):
        return model
    minus = [e for e in model.get("evidence") or [] if isinstance(e, dict) and e.get("sign") == "-"]
    if (code_aspects and minus and all(e.get("aspect") in code_aspects for e in minus)
            and isinstance(model.get("level"), int) and isinstance(code.get("level"), int)
            and model["level"] < code["level"]):
        model = {**model, "level": code["level"], "aspect": code.get("aspect"), "nature": code.get("nature")}
    notes = [{**e, "by": e.get("by", "code")} for e in code.get("evidence") or []]
    out = {**model, "evidence": notes + (model.get("evidence") or [])}
    if isinstance(code.get("level"), int) and isinstance(model.get("level"), int) \
            and code["level"] < model["level"]:
        out.update(level=code["level"], aspect=code.get("aspect"), nature=code.get("nature"))
    if code.get("warnings"):
        out["warnings"] = code["warnings"]
    return out
