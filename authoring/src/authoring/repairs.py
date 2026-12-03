"""Deterministic spec repairs, applied by the harness to every scheme's final spec.

eval/runner.py applies `repair()` to all schemes alike and records each repair
next to the spec as authored. A rule belongs here only when the fix needs no
guess at intent; the rest stay checks in the validator and the judge.
Each rule has a row in the repair table of judge-redesign-notes.md.
"""

from __future__ import annotations

import copy
import json
import re

from analysis.judge_v2 import catalog, code_dims, inputs_catalog, inputs_spec, spec as spec_walk


def _overlay(node) -> bool:
    return (isinstance(node, dict) and node.get("alignment") == "overlay"
            and isinstance(node.get("tracks"), list))


def overlay_width_views(spec: dict) -> list[tuple[str, dict, object]]:
    """Views with a width whose tracks are ALL overlay tracks without one:
    Gosling draws those 600 wide. Only the view's own width counts, since
    Gosling passes none down from a parent. Returns (path, view, width)."""
    out = []

    def visit(node, where):
        if not isinstance(node, dict):
            return
        for i, v in enumerate(node.get("views") or []):
            visit(v, f"{where}/views[{i}]")
        tracks, width = node.get("tracks"), node.get("width")
        if (width is not None and isinstance(tracks, list) and tracks
                and not node.get("mark") and not _overlay(node)
                and all(_overlay(t) and "width" not in t for t in tracks)):
            out.append((where or "/", node, width))
        for i, t in enumerate(tracks or []):
            visit(t, f"{where}/tracks[{i}]")

    visit(spec, "")
    return out


_STEP = re.compile(r"/(\w+)\[(\d+)\]")


def _node(spec: dict, path: str):
    """The node at a spec.walk path like `/views[0]/tracks[1]`."""
    node = spec
    for key, i in _STEP.findall(path):
        node = node[key][int(i)]
    return node


def _overlay_width(spec: dict) -> list[dict]:
    done = []
    for path, view, width in overlay_width_views(spec):
        for i, t in enumerate(view["tracks"]):
            t["width"] = width
            done.append({"rule": "overlay_width", "path": f"{path.rstrip('/')}/tracks[{i}]",
                         "detail": f"set width {width}, inherited from the view; "
                                   f"otherwise drawn 600 wide"})
    return done


def _brush_self_link(spec: dict) -> list[dict]:
    """Unlink the track a brush is drawn over, so it stays put while the brush
    moves. Only when the id still reaches another track."""
    ps = spec_walk.walk(spec)
    done = []
    for p in inputs_spec.interaction(ps)["brush_problems"]:
        if p["kind"] != "self_linked":
            continue
        k = p["linking_id"]
        group = next(t.overlay_group for t in ps.tracks if t.path == p["brush"])
        carriers = [t for t in ps.tracks if t.mark != "brush" and k in (t.linking_id, t.group_linking_id)]
        if not any(t.overlay_group != group for t in carriers) \
                and not any(v.linking_id == k for v in ps.views):
            continue  # nothing else to drive: not a wiring slip, leave it to the check
        for t in carriers:
            if t.overlay_group != group:
                continue
            for node in (_node(spec, t.path), _node(spec, group) if group else {}):
                if node.get("linkingId") == k:
                    del node["linkingId"]
                x = node.get("x")
                if isinstance(x, dict) and x.get("linkingId") == k:
                    del x["linkingId"]
            done.append({"rule": "brush_self_link", "path": t.path,
                         "detail": f"removed linkingId {k!r}: the brush is drawn over "
                                   f"this track, so it moved with the brush"})
    return done


def _brush_overlay(spec: dict) -> list[dict]:
    """Overlay a stacked brush, which draws nothing on its own, on its view's
    data track. Only when the view holds one other track; with two, the
    overlay would stack those too."""
    done = []

    def visit(node, path):
        if not isinstance(node, dict):
            return
        tracks = node.get("tracks")
        if (isinstance(tracks, list) and not node.get("mark")
                and node.get("alignment") != "overlay"):
            brushes = [i for i, t in enumerate(tracks)
                       if isinstance(t, dict) and t.get("mark") == "brush"]
            others = [t for t in tracks if isinstance(t, dict) and t.get("mark") != "brush"]
            if brushes and len(others) == 1:
                node["alignment"] = "overlay"
                for i in brushes:
                    done.append({"rule": "brush_overlay", "path": f"{path}/tracks[{i}]",
                                 "detail": "overlaid it on the view's data track: as a track "
                                           "of its own it was not drawn"})
        for i, v in enumerate(node.get("views") or []):
            visit(v, f"{path}/views[{i}]")

    visit(spec, "")
    return done


# the builds Gosling knows by name; a catalog value outside this would fail G1
_GOSLING_ASSEMBLIES = {"hg38", "hg19", "hg18", "hg17", "hg16", "mm10", "mm9"}


def _assembly(spec: dict) -> list[dict]:
    """Set the catalog build on a view with no assembly (Gosling assumes hg38).
    Only when all its data is catalogued and agrees on one build."""
    ps = spec_walk.walk(spec)
    wrong = {a["view"]: a["catalog_assembly"] for a in inputs_catalog.assembly_match(ps)
             if not a["declared"] and a["match"] is False
             and a["catalog_assembly"] in _GOSLING_ASSEMBLIES}
    done = []
    for view, build in wrong.items():
        urls = [(t.data or {}).get("url") for t in ps.tracks_of(view) if t.data]
        if not all(u and isinstance((catalog.lookup(u)[0] or {}).get("assembly"), str)
                   for u in urls):
            continue
        _node(spec, view)["assembly"] = build
        done.append({"rule": "assembly", "path": view,
                     "detail": f"set assembly {build}, the dataset's build; "
                               f"otherwise read as hg38"})
    return done


def _x_axis_side(spec: dict) -> list[dict]:
    """Put every top/bottom genomic axis on the side of the first one drawn.
    Undeclared counts: Gosling draws the first track of each view with a top
    axis, and an overlay group uses its first layer's axis."""
    # Limitation: vertical orientation swaps the sides; skipped rather than mapped
    if re.search(r'"orientation":\s*"vertical"', json.dumps(spec)):
        return []
    ps = spec_walk.walk(spec)
    drawn = []                                    # (track path, x dicts, side) per drawn track
    for v in ps.views:
        if v.layout == "circular":
            continue
        groups: dict[str, list] = {}
        for t in ps.tracks_of(v.path):
            groups.setdefault(t.overlay_group or t.path, []).append(t)
        for i, layers in enumerate(groups.values()):
            xs = [t.channels["x"] for t in layers if isinstance(t.channels.get("x"), dict)]
            side = next((x["axis"] for x in xs if x.get("axis")), "top" if i == 0 and xs else None)
            if side in ("top", "bottom"):
                drawn.append((layers[0].path, xs, side))
    if not drawn:
        return []
    want = drawn[0][2]
    done = []
    for path, xs, side in drawn:
        if side == want:
            continue
        for x in xs:
            if x.get("axis") != "none":
                x["axis"] = want
        done.append({"rule": "x_axis_side", "path": path,
                     "detail": f"moved the genomic axis to the {want}, where the "
                               f"first one is drawn; it was on the {side}"})
    return done


# _brush_overlay first: whether a brush is overlaid decides which view the
# self-link rule treats as the brush's own
# a chromosome written without its prefix ("1", "X", "MT"); Gosling's human and mouse builds name them chr1.., chrM
_BARE_CHROMOSOME = re.compile(r"^(\d{1,2}|X|Y|M|MT)$")


def _chromosome_prefix(spec: dict) -> list[dict]:
    """Write a domain's bare chromosome ("1") as Gosling's builds name it ("chr1"); Gosling does
    not resolve "1" and draws the whole genome. Only on Gosling's human and mouse builds, where
    every chromosome is named chr..; a custom assembly is left alone."""
    done = []

    def visit(node, path, assembly):
        if isinstance(node, list):
            for i, v in enumerate(node):
                visit(v, f"{path}[{i}]", assembly)
            return
        if not isinstance(node, dict):
            return
        assembly = node.get("assembly", assembly)
        for key in ("xDomain", "yDomain"):
            d = node.get(key)
            c = d.get("chromosome") if isinstance(d, dict) else None
            if isinstance(c, str) and _BARE_CHROMOSOME.match(c) and isinstance(assembly, str) and assembly in _GOSLING_ASSEMBLIES:
                d["chromosome"] = "chrM" if c == "MT" else f"chr{c}"
                done.append({"rule": "chromosome_prefix", "path": path or "/",
                             "detail": f"{key} chromosome {c!r} written {d['chromosome']!r}; "
                                       f"otherwise not found and the whole genome drawn"})
        for k, v in node.items():
            if k in ("views", "tracks"):
                visit(v, f"{path}/{k}", assembly)

    visit(spec, "", "hg38")  # Gosling's default build
    return done


def _overlay_view_width(spec: dict) -> list[dict]:
    """Give an overlaid view with no width of its own the width its tracks all declare: Gosling
    sizes an overlay by its view and draws it 600 wide otherwise. The reverse of
    `overlay_width` (width on the view, overlay tracks without one)."""
    done = []
    for v in spec_walk.walk(spec).views:
        node = _node(spec, v.path)
        tracks = node.get("tracks")
        if not _overlay(node) or "width" in node or not tracks:
            continue
        widths = {t.get("width") for t in tracks if isinstance(t, dict)}
        if len(widths) == 1 and isinstance(w := next(iter(widths)), (int, float)):
            node["width"] = w
            done.append({"rule": "overlay_view_width", "path": v.path,
                         "detail": f"set width {w}, the width its overlaid tracks declare; "
                                   f"otherwise drawn 600 wide"})
    return done


RULES = (_chromosome_prefix, _overlay_width, _overlay_view_width, _brush_overlay, _brush_self_link,
         _assembly, _x_axis_side)


def where(spec: dict, path: str) -> str:
    """A repaired node as a reader finds it ("the line track in view 1 (chr1)"),
    named like the judge's notes."""
    node = _node(spec, path)
    views = [v for v in spec_walk.walk(spec).views if v.track_paths]
    for i, v in enumerate(views):
        if v.path == path:  # a repair to a view, not a track
            name = "the view" if len(views) == 1 else f"view {i + 1}"
            return f"{name} ({code_dims.region(v.x_domain)})"
    if node.get("title"):
        label = f'"{node['title']}"'
    elif node.get("mark"):
        label = f"the {node['mark']} track"
    else:
        label = "the overlaid tracks"
    # the innermost view holding this node; "/" (the root) holds everything
    inside = [(i, v) for i, v in enumerate(views)
              if v.path == "/" or path == v.path or path.startswith(v.path + "/")]
    if not inside:
        return label
    i, v = max(inside, key=lambda iv: len(iv[1].path))
    name = "the view" if len(views) == 1 else f"view {i + 1}"
    return f"{label} in {name} ({code_dims.region(v.x_domain)})"


def base_rates(argv: list[str] | None = None) -> dict:
    """How often each rule fires per split, for the repair table.

        python -m authoring.repairs --split train_all
    """
    import argparse
    from collections import Counter, defaultdict
    from analysis.judge_v2 import run, split

    p = argparse.ArgumentParser(description=base_rates.__doc__)
    p.add_argument("--split", default="train", choices=list(split.GROUPS_SELECTABLE))
    p.add_argument("--data-dir", default=run.DEFAULT_DATA_DIR)
    a = p.parse_args(argv)
    recs = run.select(run.load_manifest(a.data_dir), None, None, None, None, a.split)
    n, specs = 0, {run.spec_id_of(r) for r in recs}
    fired: dict[str, dict] = defaultdict(lambda: {"artifacts": 0, "specs": set(),
                                                  "schemes": Counter()})
    for r in recs:
        spec, _ = run.load_artifact(a.data_dir, r)
        if not isinstance(spec, dict):
            continue
        n += 1
        for rule in {d["rule"] for d in repair(spec)[1]}:
            f = fired[rule]
            f["artifacts"] += 1
            f["specs"].add(run.spec_id_of(r))
            f["schemes"][r["scheme"]] += 1
    print(f"split {a.split}: {n} artifacts, {len(specs)} specs")
    for rule in RULES:
        name = rule.__name__.lstrip("_")
        f = fired.get(name, {"artifacts": 0, "specs": set(), "schemes": Counter()})
        print(f"  {name:16} {f['artifacts']:5}/{n} artifacts  {len(f['specs']):3}/{len(specs)} specs  "
              + "  ".join(f"{s} {c}" for s, c in sorted(f["schemes"].items())))
    return dict(fired)


def repair(spec: dict) -> tuple[dict, list[dict]]:
    """The repaired spec (a copy) and one record per repair made."""
    if not isinstance(spec, dict):
        return spec, []
    out = copy.deepcopy(spec)
    done = []
    for rule in RULES:
        done.extend(rule(out))
    for d in done:
        # `path` stays for logs and analysis; `where` is what the UI shows
        d["where"] = where(out, d["path"])
    return out, done


if __name__ == "__main__":
    base_rates()
