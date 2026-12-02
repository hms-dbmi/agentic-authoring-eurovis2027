"""Image check for the code checks that grade something visible.

`axes_and_legends` and `interaction_and_coordination` are capped by code checks of
what the spec DECLARES. Declared is not drawn: a brush that is a track of its
own, an axis squeezed into a 10px track, a legend cut off. The rubric's rule is
that the render is the truth for what is seen, so anything visible gets an
image check.

So the model gets a checklist of the visible things the code credits AND
requires — a genomic axis per view, colour legends, brushes — and says for each
whether the screenshot shows it. Not the y axis: the code does not require one
(3 of 26 train ground truths hide it on purpose), so an unseen y axis could not
lower anything and asking would be noise. An item it does not see is treated as NOT
DECLARED: the spec is edited to remove it and the same code rules run again, so
an invisible brush scores exactly what a missing brush scores. No new levels.
"""

from __future__ import annotations

import copy
import re

from . import code_dims, compute, live
from .spec import walk

# the code-scored dimensions whose subject is visible, and the items each owns;
# `idiom_layer` belongs to encoding, which the model scores (cap_encoding)
CHECKED = ("axes_and_legends", "interaction_and_coordination")
KINDS = {"axes_and_legends": {"genomic_axis", "legend"},
         "interaction_and_coordination": {"brush"}}


def checklist(spec: dict, inputs: dict) -> list[dict]:
    """The visible things the code credits, one item each, with stable ids."""
    ps = walk(spec)
    tracks = {t.path: t for t in ps.tracks}
    per_view = inputs["spec_declared"]["axes_legends"]["per_view"]
    # placement already scored by code; a whole-view brush is an edgeless tint
    # the model tends to call not visible
    probs = {p["brush"] for p in inputs["spec_declared"]["interaction"]["brush_problems"]
             if p["kind"] in ("not_overlaid", "covers_whole", "outside")}
    items: list[dict] = []

    def add(kind, view, what, targets, declared=True):
        items.append({"id": f"v{len(items) + 1}", "kind": kind, "view": view,
                      "what": f"{code_dims._view_name(inputs, view)}: {what}",
                      "targets": targets, "declared": declared})

    for view, v in per_view.items():
        in_view = [p for p, t in tracks.items() if t.view_path == view]
        # OUR RENDERER cannot draw the axis of a linear track <= 400 px wide: it
        # shows "Unknown track type: axis-track" instead (as rendered:
        # 400 fails, 410 works, every time; the VIS 2026 corpus screenshots have
        # it too). Not the spec's fault, so no axis item there until it is fixed.
        narrow = any(isinstance(tracks[p].width, (int, float)) and tracks[p].width <= 400
                     and tracks[p].mark != "brush" for p in in_view)
        layout = next((x.layout for x in walk(spec).views if x.path == view), None)
        # the code credits an axis that is declared or left undeclared; removing
        # it means every track in the view, a brush's undeclared one included
        if (v["n_axis_visible"] or v["n_axis_undeclared"]) and not (narrow and layout != "circular"):
            # expected from an unset `axis` alone (Gosling's default), not a declared one
            add("genomic_axis", view, "genomic axis", in_view, declared=bool(v["n_axis_visible"]))
    # ONE item per colour field, wherever its legend is drawn: Gosling draws a
    # field's legend once even when several tracks declare it (
    # per-track items made the model report the copies as missing)
    by_field: dict[str, list[str]] = {}
    for c in inputs["spec_declared"]["axes_legends"]["colour_channels"]:
        if c.get("legend") and c.get("path") in tracks:
            by_field.setdefault(c["field"], []).append(c["path"])
    for field, paths in by_field.items():
        add("legend", tracks[paths[0]].view_path, f"legend for colour ({field})", paths)
    # ONE item per brush as seen: brush tracks in the same view sharing a
    # linkingId draw on the same spot, so they are one brush on screen
    by_brush: dict[tuple, list[str]] = {}
    settled = {b["linking_id"] for b in ((inputs.get("interaction_observed") or {}).get("brush") or {})
               .get("brushes", []) if live.conclusive(b.get("verdict"))}   # the browser used it
    for p, t in tracks.items():
        if t.mark == "brush" and p not in probs and t.linking_id not in settled:
            by_brush.setdefault((t.view_path, t.linking_id), []).append(p)
    for (view, lid), paths in by_brush.items():
        # named by the view it drives, so two brushes in one view are told apart
        def link_of(t):  # own x, or the overlay parent's x it inherits
            if t.linking_id:
                return t.linking_id
            parent = _node(spec, t.overlay_group) if t.overlay_group and t.overlay_group != t.path else {}
            return (parent.get("x") or {}).get("linkingId") if isinstance(parent.get("x"), dict) else None
        driven = [t.view_path for t in ps.tracks
                  if t.mark != "brush" and link_of(t) == lid and t.view_path != view]
        driven += [v.path for v in ps.views if v.linking_id == lid and v.path != view]
        # a brush linked to nothing is told apart by its id instead
        target = (f" for {code_dims._view_name(inputs, driven[0], with_region=False)}"
                  if driven else f" ({lid})" if lid else "")
        add("brush", view, f"brush{target}", paths)
    # a sequence track's letters, where the view starts zoomed in enough to show
    # them; further out their absence is the disclosure working
    for idiom in inputs["spec_declared"]["idioms_built"]:
        if idiom["idiom"] != "sequence_track" or not idiom["complete"]:
            continue
        letters = [t for t in ps.tracks if t.mark == "text" and (t.overlay_group or t.view_path) == idiom["group"]]
        iv = (letters[0].x_domain or {}).get("interval") if letters else None
        width = letters[0].width if letters else None
        if (isinstance(iv, list) and len(iv) == 2 and isinstance(width, (int, float))
                and width / max(iv[1] - iv[0], 1) >= LETTER_PX_PER_BP
                and _zoom_shows(letters[0].visibility, iv[1] - iv[0])):
            add("idiom_layer", letters[0].view_path, "nucleotide letters on the sequence bars",
                [t.path for t in letters])
    return items


# Limitation: sequence letters only; other idioms' fine layers need their own zoom rule
LETTER_PX_PER_BP = 12

_OPS = {"less-than": float.__lt__, "lt": float.__lt__, "greater-than": float.__gt__,
        "gt": float.__gt__, "less-than-or-equal-to": float.__le__, "ltet": float.__le__,
        "greater-than-or-equal-to": float.__ge__, "gtet": float.__ge__}


def _zoom_shows(visibility, span_bp: float) -> bool:
    """Whether every declared zoomLevel condition holds at this span, so the
    layer should be on screen; size conditions are the live check's to judge."""
    for v in visibility or []:
        op = _OPS.get(str(v.get("operation", "")).lower()) if isinstance(v, dict) else None
        if v.get("measure") == "zoomLevel" and op and isinstance(v.get("threshold"), (int, float)):
            if not op(float(span_bp), float(v["threshold"])):
                return False
    return True


def cap_encoding(record: dict | None, items: list[dict], not_seen: list[str]) -> dict | None:
    """Encoding capped at 1 when an idiom's declared layer is not on screen:
    "an idiom is missing a required mark from its layer set"."""
    missing = [it for it in items if it["kind"] == "idiom_layer" and it["id"] in set(not_seen)]
    if not isinstance(record, dict) or not missing:
        return record
    notes = [{"aspect": "mark", "note": f"{it['what']}: declared, not visible"[:100],
              "fact": None, "value": "text", "sign": "-", "by": "image"} for it in missing]
    out = {**record, "evidence": notes + record.get("evidence", [])}
    if isinstance(record.get("level"), int) and record["level"] > 1:
        out.update(level=1, aspect="mark", nature="incomplete")
    return out


def drop_letter_notes(record: dict | None, items: list[dict], not_seen: list[str]) -> dict | None:
    """Styling without the model's own notes on missing letters once encoding
    carries them (cap_encoding): the fault is said once. The level is left as
    the model gave it."""
    if not isinstance(record, dict) or not any(
            it["kind"] == "idiom_layer" and it["id"] in set(not_seen) for it in items):
        return record
    said = lambda e: e.get("sign") == "-" and "letter" in (e.get("note") or "").lower()
    return {**record, "evidence": [e for e in record.get("evidence", []) if not said(e)]}


_STEP = re.compile(r"/(\w+)\[(\d+)\]")


def _node(spec: dict, path: str):
    node = spec
    for key, i in _STEP.findall(path):
        node = node[key][int(i)]
    return node


def _parent(path: str) -> tuple[str, int] | None:
    """`/views[0]/tracks[1]` -> (`/views[0]`, 1): the list holder and index."""
    m = re.match(r"^(.*)/tracks\[(\d+)\]$", path)
    return (m.group(1), int(m.group(2))) if m else None


def without(spec: dict, items: list[dict], tracks_by_path: dict) -> dict:
    """The spec with each item removed, as if it had never been declared."""
    out = copy.deepcopy(spec)

    def channel_owner(path, ch):
        """The node that declares channel `ch` for this track: the track, or
        the overlay parent it inherits from; None when neither has it."""
        node = _node(out, path)
        if isinstance(node.get(ch), dict):
            return node
        group = tracks_by_path[path].overlay_group
        return _node(out, group) if group and group != path else None

    brushes = []
    for it in items:
        for p in it["targets"]:
            if it["kind"] == "genomic_axis":
                owner = channel_owner(p, "x")
                if owner is not None:
                    owner["x"]["axis"] = "none"
            elif it["kind"] == "legend":
                owner = channel_owner(p, "color")
                if owner is not None:
                    owner["color"]["legend"] = False
            elif it["kind"] == "brush":
                brushes.append(p)
    # removals last, highest index first, so earlier paths stay valid
    for p in sorted(brushes, key=lambda p: _parent(p)[1] if _parent(p) else -1, reverse=True):
        holder, i = _parent(p)
        del _node(out, holder)["tracks"][i]
    return out


def _how(it: dict) -> str:
    return "declared" if it.get("declared", True) else "no axis set, so Gosling's default was expected"


def rescore(spec: dict, query: str, task, render_observed, items: list[dict],
            not_seen: list[str], interaction_observed: dict | None = None) -> dict[str, dict]:
    """The CHECKED dimensions rescored with the unseen items removed, each
    carrying a note that the image check removed them. {} when all were seen."""
    missing = [it for it in items if it["id"] in set(not_seen)]
    if not missing:
        return {}
    edited = without(spec, missing, {t.path: t for t in walk(spec).tracks})
    inputs = compute.compute(edited, query, task, render_observed)
    # an unseen brush is missing, but its linkingId still links the views
    inputs["spec_declared"]["interaction"]["linking_ids"] = \
        compute.compute(spec, query, task, render_observed)["spec_declared"]["interaction"]["linking_ids"]
    inputs["interaction_observed"] = interaction_observed
    out = {}
    for dim in CHECKED:
        rec = code_dims.SCORERS[dim](inputs, query)
        notes = [{"aspect": "image_check", "note": f"{it['what']}: {_how(it)}, not visible"[:100],
                  "fact": None, "value": it["kind"], "sign": "-", "by": "image"}
                 for it in missing if it["kind"] in KINDS[dim]]
        if notes:
            out[dim] = {**rec, "evidence": notes + rec.get("evidence", [])}
    return out
