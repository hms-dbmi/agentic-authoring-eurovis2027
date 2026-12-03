"""Compute judge_inputs.spec_declared from a parsed spec."""

from __future__ import annotations

import collections
import json
from typing import Any

from . import catalog, rubric
from .spec import GENOMIC_CHANNELS, POSITIONAL_CHANNELS, ParsedSpec, Track, walk

# Named colour schemes by the structure they imply. Property of the schemes
# themselves, not of anything the corpus did.
SEQUENTIAL_SCHEMES = frozenset({
    "viridis", "magma", "inferno", "plasma", "cividis", "warm", "cool",
    "greys", "greens", "blues", "reds", "oranges", "purples",
    "ylgnbu", "ylorrd", "bugn", "gnbu", "orrd", "pubu", "purd", "rdpu",
    "spectral",
})
DIVERGING_SCHEMES = frozenset({
    "rdbu", "brbg", "piyg", "prgn", "puor", "rdgy", "rdylbu", "rdylgn",
})


def _accepts_bin_size(data_type: str | None) -> bool:
    """Tileset types that accept a `binSize`. Setting one is optional: Gosling
    defaults it to 1, and leaving it unset is no fault unless the query asks."""
    return data_type in {"multivec", "vector", "bigwig"}


GOSLING_DATA_TYPES = frozenset({
    "json", "csv", "bed", "bigwig", "multivec", "beddb", "vector", "matrix",
    "bam", "vcf", "gff",
})
NO_DATA_MARKS = frozenset({"brush", "header"})


def schema_valid(spec: Any) -> dict:
    """Structural validity, for G1.

    Deliberately independent of the authoring validator in
    authoring/schemes/shared/tools.py rather than importing it. Two reasons:
    that one couples the analysis package to the authoring package, and its own
    docstring tells agents to treat its findings as suggestions rather than
    requirements — so it is advisory by design, which a gate cannot be.

    It is however a SUPERSET of that validator's structural checks, so G1 can
    never pass a spec the authoring loop would have called malformed. Its CFG
    rules are not reproduced: those catch grammar deviations rather than
    documents that cannot be read, and CFG similarity is a separate metric.

    Note that G1 and G2 are nested — a spec that does not compile cannot render,
    so failing G1 implies failing G2. G1 exists for ATTRIBUTION: it separates
    "malformed" from "compiled but showed nothing", which are different failures
    with different fixes.
    """
    problems: list[str] = []
    if not isinstance(spec, dict):
        return {"valid": False, "problems": ["spec is not an object"]}
    ps = walk(spec)
    if not ps.tracks:
        problems.append("no tracks with a mark")
    for t in ps.tracks:
        if t.mark not in rubric.marks():
            problems.append(f"{t.path}: invalid mark {t.mark!r}")
        if t.data is None and t.mark not in NO_DATA_MARKS:
            problems.append(f"{t.path}: no data block, own or inherited")
        dtype = (t.data or {}).get("type")
        if dtype and dtype not in GOSLING_DATA_TYPES:
            problems.append(f"{t.path}: invalid data type {dtype!r}")
        # link marks need a second genomic endpoint to connect to
        if t.mark in rubric.LINK_MARKS and not (
            "x1" in t.channels or "x1e" in t.channels
        ):
            problems.append(f"{t.path}: {t.mark} requires x1/x1e")
        # a matrix track needs both axes genomic, or it cannot draw a matrix
        if dtype == "matrix" and t.mark == "rect":
            y = t.channels.get("y") or {}
            if y.get("type") and y.get("type") != "genomic":
                problems.append(f"{t.path}: matrix+rect needs y typed genomic")
            if "ye" not in t.channels:
                problems.append(f"{t.path}: matrix+rect missing ye")
    return {"valid": not problems, "problems": problems}


def marks(ps: ParsedSpec) -> list[dict]:
    return [
        {"path": t.path, "view": t.view_path, "mark": t.mark,
         "overlay_group": t.overlay_group}
        for t in ps.tracks
    ]


def channels(ps: ParsedSpec) -> list[dict]:
    out = []
    for t in ps.tracks:
        bound = {
            ch: {"field": d.get("field"), "type": d.get("type")}
            for ch, d in t.channels.items()
        }
        # link marks need a second genomic endpoint; record whether they have one
        x1 = t.channels.get("x1") or {}
        out.append({
            "path": t.path,
            "mark": t.mark,
            "bound": bound,
            "link_endpoint_genomic": x1.get("type") == "genomic",
            # encoding's competing-readings check: one field driving both height
            # and a quantitative colour scale
            "competing_readings": bool(
                (t.channels.get("y") or {}).get("field")
                and (t.channels.get("y") or {}).get("field")
                == (t.channels.get("color") or {}).get("field")
                and (t.channels.get("color") or {}).get("type") == "quantitative"
            ),
            "baseline_cut": _baseline_cut(t),
        })
    return out


def _baseline_cut(t: Track) -> bool:
    """A bar or area whose quantitative y does not start at zero.

    Length is what a bar or area is read by, so a cut baseline misstates every
    ratio between values (from Lexara-RF's Axis Accuracy). Points and lines are
    read by position and are exempt. Base rate on train: 1 of 1149 such tracks.
    """
    y = t.channels.get("y") or {}
    if t.mark not in ("bar", "area") or y.get("type") != "quantitative":
        return False
    dom = y.get("domain")
    return y.get("zeroBaseline") is False or (
        isinstance(dom, list) and bool(dom)
        and isinstance(dom[0], (int, float)) and dom[0] > 0)


def data_types(ps: ParsedSpec) -> list[dict]:
    return [
        {"path": t.path, "declared": (t.data or {}).get("type"),
         "inherited": t.data_inherited}
        for t in ps.tracks
    ]


def data_blocks(ps: ParsedSpec) -> list[dict]:
    out = []
    seen: set[int] = set()
    for t in ps.tracks:
        d = t.data
        if not d or id(d) in seen:
            continue
        seen.add(id(d))
        dtype = d.get("type")
        out.append({
            "path": t.path,
            "type": dtype,
            "url": d.get("url"),
            "has_inline_values": isinstance(d.get("values"), list),
            "inline_row_count": len(d["values"]) if isinstance(d.get("values"), list) else None,
            "declared_fields": _declared_fields(d),
            "bin_size": d.get("binSize"),
            "aggregation": d.get("aggregation"),
            # csv/vcf/gff read at most `sampleLength` rows (Gosling default
            # 1000); a raised cap is the author choosing to draw more marks
            "row_cap": d.get("sampleLength"),
            "row_cap_above_default_1000": isinstance(d.get("sampleLength"), (int, float))
            and d["sampleLength"] > 1000,
            "marks_drawn_from_it": sorted({u.mark for u in ps.tracks if u.data is d and u.mark}),
            "bin_size_settable": _accepts_bin_size(dtype),
            "categories": d.get("categories"),
            # Gosling filters live in the TRACK's `dataTransform`, not in `data`:
            # 7606 dataTransform vs 0 data.transform in the corpus, so reading
            # `data.transform` sent an empty list for every spec. Tracks sharing
            # one block can filter differently, so each filter names its track.
            "filters": [
                {"track": u.path, **tr}
                for u in ps.tracks if u.data is d
                for tr in u.data_transform if tr.get("type") == "filter"
            ],
            "transforms": sorted({
                tr.get("type") for u in ps.tracks if u.data is d
                for tr in u.data_transform
            } - {None}),
        })
    return out


def _declared_fields(data: dict) -> list[str]:
    """Field names the data block itself names, in any of Gosling's shapes."""
    out: list[str] = []
    for key in ("genomicFields", "valueFields"):
        for f in data.get(key) or []:
            if isinstance(f, dict) and f.get("name"):
                out.append(f["name"])
            elif isinstance(f, str):
                out.append(f)
    for key in ("chromosomeField", "column", "value", "row", "start", "end"):
        if isinstance(data.get(key), str):
            out.append(data[key])
    for f in data.get("headerNames") or []:
        if isinstance(f, str):
            out.append(f)
    return sorted(set(out))


# An idiom is a mark set PLUS the data it applies to. Without the data
# condition, single-mark idioms match every track carrying that mark and, scoring
# a perfect 1.0 fit, beat every multi-mark idiom: `contact_matrix` and
# `alignment_pileup` (both just [rect]) were each detected on 3244 corpus tracks
# and suppressed real cytobands. The rubric states these conditions in its
# `note`/`requires` fields; this is them implemented.
IDIOM_DATA_TYPES = {
    "contact_matrix": frozenset({"matrix"}),
    "alignment_pileup": frozenset({"bam"}),
    "sequence_track": frozenset({"multivec", "csv", "bed", "json"}),
    # the format does not decide: gene annotations share it (beddb); the content does (_is_cytobands)
    "cytoband_ideogram": frozenset({"csv", "bed", "beddb", "json"}),
    "gene_annotation": frozenset({"beddb", "gff", "bed", "csv"}),
    "structural_variants": frozenset({"csv", "beddb", "bedpe", "bam", "json"}),
}


NUCLEOTIDES = frozenset({"A", "T", "G", "C", "N"})


def _is_bases(tracks: list[Track]) -> bool:
    """Multivec rows that are nucleotide bases: the sequence idiom is keyed on
    the categories, or every multivec heatmap with labels would count."""
    cats = [c for t in tracks for c in ((t.data or {}).get("categories") or [])]
    return bool(cats) and {str(c).upper() for c in cats} <= NUCLEOTIDES


def _is_stain(v) -> bool:
    """A Giemsa stain class: what an ideogram's bands are labelled with (gneg, gpos25..gpos100,
    acen, gvar, stalk). The idiom's definition, as nucleotides are the sequence track's."""
    return isinstance(v, str) and (v.lower().startswith("gpos") or v.lower() in {"gneg", "acen", "gvar", "stalk"})


def _is_cytobands(tracks: list[Track]) -> bool:
    """Bands with stain classes: named in the spec (a colour domain or a filter), or else among
    the values the catalog lists for the data. A gene track's marks can equal an ideogram's;
    its data cannot."""
    for t in tracks:
        vals = [v for c in t.channels.values() if isinstance(c, dict) and isinstance(c.get("domain"), list)
                for v in c["domain"]]
        vals += [v for f in t.data_transform if isinstance(f.get("oneOf"), list) for v in f["oneOf"]]
        if any(_is_stain(v) for v in vals):
            return True
    for t in tracks:
        entry, _ = catalog.lookup((t.data or {}).get("url"))
        stats = ((entry or {}).get("sampleData") or {}).get("stats") or {}
        if any(sum(map(_is_stain, (s or {}).get("unique") or [])) >= 2 for s in stats.values()):
            return True
    return False


FEATURE_TYPES = frozenset({"gene", "exon"})


def _is_genes(tracks: list[Track]) -> bool:
    """Gene models: features typed gene and exon (as in gene beddb and GFF), named in the spec
    (`exonIntervalFields`, a filter) or among the values the catalog lists for the data. The
    data decides, so a gene track drawn with any marks is still held to the gene idiom."""
    for t in tracks:
        if (t.data or {}).get("exonIntervalFields"):
            return True
        if any(FEATURE_TYPES & {str(v).lower() for v in f.get("oneOf") or []} for f in t.data_transform):
            return True
    for t in tracks:
        entry, _ = catalog.lookup((t.data or {}).get("url"))
        stats = ((entry or {}).get("sampleData") or {}).get("stats") or {}
        if any(FEATURE_TYPES <= {str(v).lower() for v in (s or {}).get("unique") or []} for s in stats.values()):
            return True
    return False


def _idiom_data_ok(name: str, tracks: list[Track]) -> bool:
    allowed = IDIOM_DATA_TYPES.get(name)
    if allowed is None:
        return True  # lollipop, circos: no data-type condition
    types = {(t.data or {}).get("type") for t in tracks}
    # rect + text otherwise matches labelled cytobands and annotation tracks
    # Limitation: base categories only; a csv/json sequence would need a field check
    if name == "sequence_track" and not _is_bases(tracks):
        return False
    if name == "cytoband_ideogram" and not _is_cytobands(tracks):
        return False
    return bool(types & allowed)


def _zero_filtered(t: Track) -> bool:
    """A filter on the data's value field that drops zeros, so a text layer
    labels only the base present at each position."""
    vf = (t.data or {}).get("value")
    for f in t.data_transform:
        if f.get("type") != "filter" or f.get("field") != vf:
            continue
        one, rng, neg = f.get("oneOf"), f.get("inRange"), bool(f.get("not"))
        if isinstance(one, list) and (0 in one) == neg:
            return True
        if isinstance(rng, list) and len(rng) == 2 and not neg and rng[0] > 0:
            return True
    return False


def _sequence_faults(tracks: list[Track]) -> dict:
    """`lanes`: bars split into one row per base, against the one-row sequence
    convention. `letters_unfiltered`: letters drawn for absent bases too."""
    base = {(t.data or {}).get("row") for t in tracks} - {None}
    texts = [t for t in tracks if t.mark == "text"]
    return {
        "lanes": any((t.channels.get("row") or {}).get("field") in base
                     for t in tracks if t.mark in ("rect", "bar")),
        "letters_unfiltered": bool(texts) and not all(_zero_filtered(t) for t in texts),
    }


def idioms_built(ps: ParsedSpec) -> list[dict]:
    """Which idioms the spec constructs, by matching each overlay group's mark
    set against the idiom mark sets.

    Reports partial matches too, since encoding's level 1 turns on an idiom
    present but missing a required layer, and interaction's `disclosure`
    convention applies to whichever idioms were attempted.
    """
    groups: dict[str, list[Track]] = collections.defaultdict(list)
    for t in ps.tracks:
        # a gene track outside an overlay is its own group, so its view-mates' marks are not its layers
        groups[t.overlay_group or (t.path if _is_genes([t]) else t.view_path)].append(t)

    out = []
    for gid, ts in groups.items():
        present = {t.mark for t in ts}
        genes = _is_genes(ts)
        candidates: list[dict] = []
        for name, required in rubric.idioms().items():
            # gene data is a gene annotation whatever its marks, and nothing else
            if genes and name != "gene_annotation":
                continue
            stand_in = {r for m, r in rubric.idiom_counts_as(name).items() if m in present}
            hit = (present | stand_in) & required
            if not hit and not genes:
                continue
            if not _idiom_data_ok(name, ts):
                continue
            # A single incidental mark is not an attempt at the idiom — one
            # `rect` is not a cytoband — and neither is a small subset: rect+text
            # would otherwise report as a partial gene_annotation (2 of 5) as
            # well as a complete sequence_track.
            if not genes and len(required) > 1 and (len(hit) < 2 or len(hit) / len(required) < 0.5):
                continue
            if name == "contact_matrix" and not any(
                (t.channels.get("y") or {}).get("type") == "genomic" for t in ts
            ):
                continue  # a matrix needs both axes genomic, or it is not one
            candidates.append({
                "group": gid,
                "idiom": name,
                "required": sorted(required),
                "present": sorted(hit),
                "missing": sorted(required - present - stand_in),
                "complete": not (required - present - stand_in),
                **(_sequence_faults(ts) if name == "sequence_track" else {}),
            })
        # Keep only the best-matching idiom(s), so one overlay is not reported as
        # a partial instance of every idiom it partly resembles.
        #
        # Rank by PROPORTION matched, not raw count. Raw count systematically
        # favours idioms with larger mark sets: a cytoband drawn as
        # {rect, triangleLeft, triangleRight} matches 2 of cytoband_ideogram's 3
        # marks but 3 of gene_annotation's 5, so counting overlap picked
        # gene_annotation for an unmistakable ideogram. Proportion gets it right
        # (0.67 vs 0.60).
        if candidates:
            def fit(c):
                return len(c["present"]) / len(c["required"])
            best = max(fit(c) for c in candidates)
            out.extend(c for c in candidates if fit(c) == best)
    return out


def panels(ps: ParsedSpec) -> list[dict]:
    """Regions as drawn: each view's tracks grouped by region, in order. One
    panel per view (the view's path) when its tracks agree, else one per
    region (its first track's path). Region checks compare panels. A brush is
    drawn on its host and has no region of its own, so it never makes a panel."""
    out = []
    for v in ps.views:
        groups: dict[str, list] = {}
        for t in ps.tracks_of(v.path):
            if t.mark == "brush":
                continue
            groups.setdefault(repr(sorted((t.x_domain or {}).items())), []).append(t)
        for ts in groups.values():
            out.append({"path": v.path if len(groups) == 1 else ts[0].path, "view": v.path,
                        "x_domain": ts[0].x_domain, "n_tracks": len(ts)})
    return out


VIEW_SPACING = 10   # Gosling's default spacing between views, in px


def _span(node: dict) -> float | None:
    """Width a view or view group spans: side by side, its views plus the
    spacing between them; stacked, the widest. None when a width is unknown."""
    if isinstance(node.get("views"), list):
        spans = [_span(v) for v in node["views"] if isinstance(v, dict)]
        if not spans or None in spans:
            return None
        if node.get("arrangement") == "horizontal":
            return sum(spans) + node.get("spacing", VIEW_SPACING) * (len(spans) - 1)
        return max(spans)
    widths = [node.get("width")] + [t.get("width") for t in node.get("tracks") or [] if isinstance(t, dict)]
    widths = [w for w in widths if isinstance(w, (int, float))]
    return max(widths) if widths else None


def _row_widths(root: dict) -> list | None:
    """The width of each stacked row when one row holds views side by side: the
    width an overview should match is the whole row's, not each detail's."""
    rows = root.get("views")
    if (not isinstance(rows, list) or root.get("arrangement", "vertical") != "vertical"
            or not any(isinstance(r, dict) and r.get("arrangement") == "horizontal" for r in rows)):
        return None
    return [_span(r) for r in rows if isinstance(r, dict)]


def duplicated_tracks(ps: ParsedSpec) -> list[list[str]]:
    """Tracks (or overlay groups) drawn twice: the same data, filters, region, marks and
    channel fields, where one copy is all its view shows and sits beside the other in the
    same container, so the view adds nothing. A track repeated beside other content (two
    ideograms to link between) or in each of several compared panels is not counted. A brush layer does not make a copy different; it only hosts the
    brush. Inline data is left out: repeated separators and labels are decoration."""
    layout_of = {v.path: v.layout for v in ps.views}
    groups: dict[str, list[Track]] = collections.defaultdict(list)
    for t in ps.tracks:
        if t.mark != "brush" and "values" not in (t.data or {}):
            groups[t.overlay_group or t.path].append(t)
    view_of = {gid: ts[0].view_path for gid, ts in groups.items()}
    per_view = collections.Counter(view_of.values())
    alone = {gid for gid, v in view_of.items() if per_view[v] == 1}
    parent = lambda v: v.rsplit("/views[", 1)[0] or "/"
    seen: dict[str, str] = {}
    out = []
    for gid, ts in groups.items():
        # a ring and a strip of the same data are two forms, not a copy
        key = json.dumps([sorted(json.dumps([layout_of.get(t.view_path), t.mark, t.data, t.data_transform, t.x_domain,
                                             {c: d.get("field") for c, d in t.channels.items()}],
                                            sort_keys=True) for t in ts)])
        # siblings only: copies in different compared panels are each panel's context
        if (key in seen and (gid in alone or seen[key] in alone)
                and parent(view_of[gid]) == parent(view_of[seen[key]])):
            out.append([seen[key], gid])
        else:
            seen.setdefault(key, gid)
    return out


def layout(ps: ParsedSpec) -> dict:
    split = panels(ps)
    agreed = {p["view"]: p["x_domain"] for p in split if p["path"] == p["view"]}
    views = [{
        "path": v.path,
        "layout": v.layout,
        "arrangement": v.arrangement,
        "alignment": v.alignment,
        "static": v.static,
        "x_domain": agreed.get(v.path, v.x_domain),   # as drawn when its tracks agree
        "width": v.width,
        "height": v.height,
        "depth": v.depth,
        "n_tracks": len(v.track_paths),
    } for v in ps.views]
    leaf = [v for v in views if v["n_tracks"] > 0]
    widths = [v["width"] for v in leaf if v["width"] is not None]
    rows = _row_widths(ps.root)
    compared = rows if rows and None not in rows else widths
    return {
        "views": views,
        "panels": split,
        "n_views_with_tracks": len(leaf),
        "n_tracks": len(ps.tracks),
        "view_widths": widths,
        # stacked rows with views side by side: each row's full span
        "row_widths": rows,
        # equal_width convention: comparable only when two or more are known
        "widths_comparable": len(compared) >= 2,
        "widths_equal": (max(compared) - min(compared) <= 0.02 * max(compared))
        if len(compared) >= 2 else None,
        "track_widths": [t.width for t in ps.tracks],
        # pairs of paths drawing the same thing; caps layout at 1 in code
        "duplicated_tracks": duplicated_tracks(ps),
    }


def interaction(ps: ParsedSpec) -> dict:
    counts = collections.Counter(
        t.linking_id for t in ps.tracks if t.linking_id
    )
    counts.update(v.linking_id for v in ps.views if v.linking_id)
    return {
        "linking_ids": dict(counts),
        # a linkingId used once links nothing — the count is the check
        "orphan_linking_ids": sorted(k for k, n in counts.items() if n == 1),
        "has_brush": any(t.mark == "brush" for t in ps.tracks),
        "brush_linking_ids": sorted(
            {t.linking_id for t in ps.tracks if t.mark == "brush" and t.linking_id}
        ),
        "has_tooltip": any(t.tooltip for t in ps.tracks),
        "tooltip_tracks": [t.path for t in ps.tracks if t.tooltip],
        "tooltip_gaps": _tooltip_gaps(ps),
        "static_views": [v.path for v in ps.views if v.static],
        "visibility_tracks": [t.path for t in ps.tracks if t.visibility],
        "brush_problems": _brush_problems(ps),
    }


def _brush_problems(ps: ParsedSpec) -> list[dict]:
    """Brushes that cannot work as drawn. `host` and `view` are panel paths.

    `not_overlaid`: a track of its own, so nothing is drawn (checked first).
    `self_linked`: the track it is drawn over carries its id, so it moves with it.
    `outside`: a linked region not inside the brush's: it starts off-view.
    `covers_whole`: a linked region equal to or wider than the brush's.
    """
    def bounds(d):  # (chromosome, start, end); None = the whole genome / chromosome
        d = d or {}
        iv = d.get("interval")
        ok = isinstance(iv, list) and len(iv) == 2
        return (d.get("chromosome"), iv[0] if ok else None, iv[1] if ok else None)

    def covers(outer, inner):  # by position, not span length
        (co, so, eo), (ci, si, ei) = bounds(outer), bounds(inner)
        if co is None:
            return True
        if ci is None or co != ci:
            return False
        return so is None or (si is not None and so <= si and eo >= ei)

    key = lambda view, d: (view, repr(sorted((d or {}).items())))
    pan = panels(ps)
    panel_of = {key(p["view"], p["x_domain"]): p["path"] for p in pan}
    domain_of = {p["path"]: p["x_domain"] for p in pan}
    views = {v.path: v for v in ps.views}
    out = []
    for b in ps.tracks:
        if b.mark != "brush" or not b.linking_id:
            continue
        # a brush with no region of its own (overlaid on a view) takes its view's panel and region
        host = panel_of.get(key(b.view_path, b.x_domain)) \
            or next((p["path"] for p in pan if p["view"] == b.view_path), b.view_path)
        k, b_dom = b.linking_id, b.x_domain or domain_of.get(host)
        if b.overlay_group is None:
            out.append({"kind": "not_overlaid", "brush": b.path, "linking_id": k, "host": host})
            continue
        carriers = [t for t in ps.tracks if t.mark != "brush" and k in (t.linking_id, t.group_linking_id)]
        if any(t.overlay_group == b.overlay_group for t in carriers) \
                or getattr(views.get(b.view_path), "linking_id", None) == k:
            out.append({"kind": "self_linked", "brush": b.path, "linking_id": k})
        linked = {panel_of[key(t.view_path, t.x_domain)] for t in carriers
                  if t.overlay_group != b.overlay_group}
        linked |= {p["path"] for p in pan
                   if p["view"] != b.view_path and getattr(views.get(p["view"]), "linking_id", None) == k}
        for p in sorted(linked - {host}):
            same = bounds(domain_of[p]) == bounds(b_dom)
            wider = not same and covers(domain_of[p], b_dom)
            if not (same or wider) and not covers(b_dom, domain_of[p]):
                out.append({"kind": "outside", "brush": b.path, "linking_id": k,
                            "view": p, "host": host})
            elif same or wider:
                out.append({"kind": "covers_whole", "brush": b.path, "linking_id": k,
                            "view": p, "host": host, "wider": wider})
    return out


def _tooltip_gaps(ps: ParsedSpec) -> list[dict]:
    """Tooltips that exist but cannot recover what the track shows: the
    quantitative field bound to y, or any genomic position (from Lexara-RF's
    Interactivity coverage). Presence alone is `tooltip_tracks`. Base rate on
    train: 61 of 1143 tooltips miss the y field, 150 of 2775 lack a position.
    """
    out = []
    for t in ps.tracks:
        if not t.tooltip_items:
            continue
        fields = {i.get("field") for i in t.tooltip_items}
        missing = []
        y = t.channels.get("y") or {}
        if y.get("type") == "quantitative" and y.get("field") not in fields:
            missing.append(f"value field {y.get('field')!r}")
        if not any(i.get("type") == "genomic" for i in t.tooltip_items):
            missing.append("genomic position")
        if missing:
            out.append({"path": t.path, "missing": missing})
    return out


# Idioms whose palette IS the domain convention, so a legend is redundant: a
# Giemsa-stained ideogram, nucleotide colours, and a gene annotation's strand colour,
# which repeats what the arrow direction already shows.
# Limitation: per idiom, so a gene track coloured by another field is exempt too; check the field if that occurs
CONVENTIONAL_PALETTE_IDIOMS = frozenset({"cytoband_ideogram", "sequence_track", "gene_annotation"})


_Y_VALUE_MARKS = {"bar", "line", "area", "point"}


def _y_axis_hidden(ts: list[Track], seq_groups: set) -> list[str]:
    """Data tracks whose quantitative y-axis is switched off, with no layer of the
    same overlay group showing it. Sequence bars are exempt: the height is not read."""
    group = lambda t: t.overlay_group or t.path
    shown = {group(t) for t in ts
             if (t.channels.get("y") or {}).get("axis") not in (None, "none")}
    return [t.path for t in ts
            if t.mark in _Y_VALUE_MARKS
            and (t.channels.get("y") or {}).get("type") == "quantitative"
            and (t.channels.get("y") or {}).get("axis") == "none"
            and group(t) not in shown
            and (t.overlay_group or t.view_path) not in seq_groups]


def axes_legends(ps: ParsedSpec) -> dict:
    per_view: dict[str, dict] = {}
    seq_groups = {i["group"] for i in idioms_built(ps) if i["idiom"] == "sequence_track"}
    for v in ps.views:
        ts = ps.tracks_of(v.path)
        if not ts:
            continue
        # a brush draws no axis of its own, so its unset `axis` promises none
        axes = [t.axis for t in ts if t.mark != "brush"] or [t.axis for t in ts]
        per_view[v.path] = {
            "axes_declared": axes,
            # the convention is per view: at least one track shows an axis.
            # UNDECLARED IS NOT THE SAME AS "none", and the Gosling docs do not
            # state a default for `axis` — the enum is documented without one,
            # while neighbouring properties in the same tables do give defaults.
            # So the three cases are reported separately rather than collapsed,
            # and whether `undeclared` counts as visible is a decision the
            # scoring policy has to make, not one this input can settle.
            "n_axis_visible": sum(1 for a in axes if a and a != "none"),
            "n_axis_none": sum(1 for a in axes if a == "none"),
            "n_axis_undeclared": sum(1 for a in axes if a is None),
            # RENAMED from `any_visible_axis`, which was read as a claim about
            # the RENDER. It only ever meant "some track declares an axis", and
            # a view whose tracks all leave `axis` undeclared came out False —
            # so id 103 drew a level 0, "no visible genomic axis in the circular
            # overview view", on a view whose five tracks are simply undeclared
            # and which does show an axis. The name did the damage.
            "any_axis_explicitly_declared": any(a and a != "none" for a in axes),
            "all_axes_undeclared": bool(axes) and all(a is None for a in axes),
            "any_explicitly_suppressed": any(a == "none" for a in axes),
            # a quantitative value on some channel (colour, size, ...) with no y
            # axis to read it from. Was `y quantitative AND no y`, which can never
            # hold, so value_reference could not fire.
            # A y axis switched off is reported separately, in y_axis_hidden.
            "y_axis_hidden": _y_axis_hidden(ts, seq_groups),
            "quantitative_tracks_without_y": [
                t.path for t in ts
                if not t.has_y and any(
                    c.get("type") == "quantitative" for c in t.channels.values())
            ],
        }
    # which overlay groups built a conventional-palette idiom
    conv_groups = {
        i["group"] for i in idioms_built(ps)
        if i["idiom"] in CONVENTIONAL_PALETTE_IDIOMS
    }
    legends = []
    for t in ps.tracks:
        c = t.channels.get("color")
        if not isinstance(c, dict) or not c.get("field"):
            continue
        legends.append({
            # the exemption, supplied as a fact: a cytoband encoding Stain
            # without a legend is correct, not incomplete
            "conventional_palette_idiom": (t.overlay_group or t.view_path) in conv_groups,
            "path": t.path,
            "field": c.get("field"),
            "type": c.get("type"),
            "legend": bool(c.get("legend")),
            "n_categories": len(c["domain"]) if isinstance(c.get("domain"), list) else None,
            # the already-labelled exemption: the same field drives text, or rows
            # with their labels shown (Gosling leaves rows unlabelled by default)
            "labelled_elsewhere": (t.channels.get("text") or {}).get("field") == c.get("field")
            or ((t.channels.get("row") or {}).get("field") == c.get("field")
                and bool((t.channels.get("row") or {}).get("legend"))),
        })
    return {"per_view": per_view, "colour_channels": legends,
            "tracks_with_y": [t.path for t in ps.tracks if t.has_y]}


def _colour_consistency(ps: ParsedSpec) -> list[dict]:
    """The same variable drawn in different colours in different views.

    "Same variable" = same data source, y field, categories AND mark: a gene
    annotation's black text beside its strand-coloured arrows is an idiom, not
    an inconsistency, so only the same mark in different views is compared. The
    colour is the constant `color.value`, or the field and range of a colour
    scale. Brushes are skipped: their colour is the selection's, not the data's.
    Id 36: one multivec sample as a blue overview line and a red detail line.
    """
    groups: dict[tuple, list] = {}
    for t in ps.tracks:
        if t.mark == "brush" or not t.data:
            continue
        key = (t.data.get("url") or id(t.data),
               (t.channels.get("y") or {}).get("field"),
               tuple(t.data.get("categories") or ()), t.mark)
        c = t.channels.get("color") or {}
        colour = c.get("value") or (c.get("field") and f"{c['field']} {c.get('range')}")
        groups.setdefault(key, []).append((t.view_path, t.path, colour))
    out = []
    for (url, field, _, mark), members in groups.items():
        views = {v for v, _, _ in members}
        colours = {c for _, _, c in members}
        if len(views) > 1 and len(colours) > 1:
            out.append({"data": url if isinstance(url, str) else None,
                        "field": field, "mark": mark,
                        "colours_by_track": {p: c for _, p, c in members}})
    return out


def _title_axis_overlap(ps: ParsedSpec) -> list[dict]:
    """Titled tracks whose y-axis overprints the title. The default theme draws
    titles top-left; a quantitative y draws its axis unless `none`, on the left
    unless `right`. One entry per drawn track (an overlay group counts once)."""
    out: dict[str, dict] = {}
    for t in ps.tracks:
        y = t.channels.get("y")
        if (t.title and t.mark != "brush" and isinstance(y, dict)
                and y.get("type") == "quantitative" and y.get("axis", "left") == "left"):
            out.setdefault(t.overlay_group or t.path,
                           {"path": t.overlay_group or t.path, "title": t.title})
    return list(out.values())


def styling(ps: ParsedSpec) -> dict:
    scales = []
    for t in ps.tracks:
        c = t.channels.get("color")
        if not isinstance(c, dict) or not c.get("field"):
            continue
        rng = c.get("range")
        if isinstance(rng, list):
            form, scheme = "array", None
        elif isinstance(rng, str):
            scheme = rng.lower()
            form = ("diverging" if scheme in DIVERGING_SCHEMES
                    else "sequential" if scheme in SEQUENTIAL_SCHEMES
                    else "named-unknown")
        else:
            form, scheme = "default", None
        ftype = c.get("type")
        # a colour list on a quantitative field is not a mismatch: Gosling interpolates it in order
        mismatch = None
        if ftype == "nominal" and form in ("sequential", "diverging"):
            mismatch = "ordered-scale-on-nominal"
        elif form == "diverging":
            mismatch = "diverging-needs-midpoint-check"
        scales.append({
            "path": t.path, "field": c.get("field"), "field_type": ftype,
            "range_form": form, "scheme": scheme,
            "n_colours": len(rng) if isinstance(rng, list) else None,
            "n_categories": len(c["domain"]) if isinstance(c.get("domain"), list) else None,
            "structure_mismatch": mismatch,
        })
    titled = [t.path for t in ps.tracks if t.title]
    return {
        "colour_scales": scales,
        "colour_consistency": _colour_consistency(ps),
        "tracks_with_title": titled,
        "n_tracks": len(ps.tracks),
        "root_title": ps.root.get("title"),
        "any_title": bool(titled or ps.root.get("title")),
        "title_axis_overlap": _title_axis_overlap(ps),
        "subtitle_cut": _subtitle_cut(ps),
    }


# Limitation: a fixed width per character, not measured text: 149 characters
# showed at 1,100 px in the root subtitle's default font (7.38 px each)
SUBTITLE_PX_PER_CHAR = 7.4


def _subtitle_cut(ps: ParsedSpec) -> dict | None:
    """The root subtitle when it is longer than one line at the drawn width:
    Gosling does not wrap it, so the end is cut off."""
    text, width = ps.root.get("subtitle"), _span(ps.root)
    if not isinstance(text, str) or not isinstance(width, (int, float)) or width <= 0:
        return None
    fits = int(width // SUBTITLE_PX_PER_CHAR)
    return {"chars": len(text), "fits": fits} if len(text) > fits else None


def compute(spec: dict) -> dict:
    """All of judge_inputs.spec_declared for one spec."""
    ps = walk(spec)
    return {
        "schema_valid": schema_valid(spec),
        "marks": marks(ps),
        "channels": channels(ps),
        "data_types": data_types(ps),
        "data_blocks": data_blocks(ps),
        "idioms_built": idioms_built(ps),
        "layout": layout(ps),
        "interaction": interaction(ps),
        "axes_legends": axes_legends(ps),
        "styling": styling(ps),
    }
