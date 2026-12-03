"""judge_inputs.derived — comparisons over the other groups. No new source.

Also applies the two checks that need more than one group: the substitution half
of the inline-values test (needs the query's datasets), and which conventions
apply to this artifact (needs the spec's own content).
"""

from __future__ import annotations

from . import rubric


def elements_missing(requested: dict, spec_declared: dict,
                     catalog_resolved: dict) -> dict:
    """Which named data elements are absent from the spec.

    Datasets compared through `field_canonical`'s vocabulary check; regions
    against the interval the QUERY names, never against another spec.
    """
    missing: list[str] = []
    present: list[str] = []

    # region: does any view's domain name the chromosome the query named
    domains = [v.get("x_domain") or {} for v in spec_declared["layout"]["panels"]]
    chroms_in_spec = {
        str(d.get("chromosome")).lower() for d in domains if d.get("chromosome")
    }
    for c in requested.get("chromosomes") or []:
        (present if c.lower() in chroms_in_spec or not chroms_in_spec
         else missing).append(f"region:{c}")

    # interval: only checkable when the query gave one and a domain declares one
    if requested.get("intervals"):
        spec_intervals = [tuple(d["interval"]) for d in domains
                          if isinstance(d.get("interval"), list)
                          and len(d["interval"]) == 2]
        want = requested["intervals"][0]
        if not spec_intervals:
            missing.append(f"interval:{want[0]}-{want[1]}")
        else:
            # any declared interval overlapping the requested one counts as
            # present; exact equality is not required and was never asked for
            hit = any(not (b < want[0] or a > want[1]) for a, b in spec_intervals)
            (present if hit else missing).append(f"interval:{want[0]}-{want[1]}")

    # named files: is a dataset with that name loaded
    loaded = {u.get("catalog_name") for u in catalog_resolved["url_wellformed"]
              if u.get("catalog_name")}
    for f in requested.get("files_named") or []:
        (present if any(f.split(".")[0].lower() in (n or "").lower()
                        for n in loaded) else missing).append(f"file:{f}")

    return {"missing": missing, "present": present,
            "any_missing": bool(missing)}


def y_range_rows(rows_shown: list[dict]) -> dict:
    """Tracks whose shared y range is set by rows nobody sees: more rows loaded
    than drawn, a quantitative y, and no y domain of its own. Whether the drawn
    rows actually flatten depends on the data, so this is a fact for the judge
    to confirm on the screenshot, not a defect by itself: 4 loaded samples with
    similar values read fine; 228 loaded flattened sample 1 to a line."""
    tracks = [
        {"path": r["path"], "rows_loaded": len(r["positions_loaded"]),
         "rows_drawn": len(r["positions"])}
        for r in rows_shown
        if r.get("positions") is not None and r.get("positions_loaded") is not None
        and r.get("y_quantitative") and not r.get("y_domain_set")
        and len(r["positions_loaded"]) > len(r["positions"])
    ]
    return {"tracks": tracks, "any": bool(tracks)}


def sample_selection(requested: dict, rows_shown: list[dict]) -> dict:
    """The sample rows the query asks for against the rows the spec DRAWS.

    Names never select in Gosling (see inputs_catalog.rows_shown), so showing
    "samples 5-8" needs names for rows 1-8 plus a filter; four names labelled
    5-8 draw rows 1-4. Positions are 1-based and unioned over tracks.
    """
    want = requested.get("samples_requested") or {}
    tracks = [r for r in rows_shown if r.get("positions") is not None]
    if not rows_shown or not (want.get("positions") or want.get("names")
                              or want.get("all")):
        return {"applies": False}
    names = next((r["row_names"] for r in rows_shown if r.get("row_names")), [])
    req = set(want.get("positions") or [])
    req |= {names.index(n) + 1 for n in want.get("names") or [] if n in names}
    if want.get("all"):
        n = next((r["n_rows_in_dataset"] for r in rows_shown
                  if r.get("n_rows_in_dataset")), None)
        req |= set(range(1, n + 1)) if n else set()
    if not req or len(tracks) < len(rows_shown):
        return {"applies": True, "requested": sorted(req) or None,
                "verdict": "unknown",
                "reason": "row count unknown for a track (no categories, no catalog rowNames)"}
    shown = set().union(*(r["positions"] for r in tracks))
    missing, extra = sorted(req - shown), sorted(shown - req)
    return {
        "applies": True,
        "requested": sorted(req),
        "shown": sorted(shown),
        "shown_by_track": {r["path"]: r["positions"] for r in tracks},
        "missing": missing,
        "extra": extra,
        "verdict": ("none_shown" if not req & shown
                    else "partial" if missing else "complete"),
    }


def substitution_check(inline: list[dict], requested: dict,
                       catalog_resolved: dict, ambiguity: dict) -> list[dict]:
    """The second inline-values test: an inline block standing where a named
    dataset should have loaded is fabrication regardless of payload.

    Catches invented nominal categories, which the quantitative-payload test
    misses.

    Deliberately narrow about what counts as "named". Using the loose
    `dataset_terms` hits — every catalog token appearing anywhere in the query —
    reclassified 218 legitimate annotation blocks and drifted the count back
    toward the discredited row-count proxy. The admissible evidence is an
    explicitly named FILE, or the tied set from dataset-scope ambiguity
    resolution, which is IDF-weighted and therefore distinctive.
    """
    loaded = {(u.get("catalog_name") or "").lower()
              for u in catalog_resolved["url_wellformed"]}

    def _is_loaded(name: str) -> bool:
        stem = name.split(".")[0].lower()
        return any(stem and stem in l for l in loaded)

    unloaded_but_named: set[str] = set()
    # an explicitly named file must itself be loaded
    for f in requested.get("files_named") or []:
        if not _is_loaded(f):
            unloaded_but_named.add(f)
    # a TIED set is satisfied when ANY member is loaded. Requiring all of them
    # would contradict ambiguity tolerance: the query did not distinguish them,
    # so resolving to either is correct. Treating the unchosen member as
    # "named but unloaded" reclassified 186 legitimate annotation blocks.
    tied = list(ambiguity.get("tied") or [])
    if tied and not any(_is_loaded(t) for t in tied):
        unloaded_but_named.update(tied[:2])
    out = []
    for block in inline:
        b = dict(block)
        b.pop("substitution_check_pending", None)
        given = requested.get("numbers") or []
        vals = block.get("quantitative_values") or []
        if block["kind"] == "fabricated" and vals and all(any(abs(v - g) <= 1e-9 * max(1.0, abs(g)) for g in given) for v in vals):
            # every measured value is one the query states (reference lines at given thresholds)
            b["kind"] = "annotation"
            b["reclassified_by"] = "query_values"
        if block["kind"] == "annotation" and unloaded_but_named:
            # a region-only inline block while a named dataset went unloaded
            b["kind"] = "fabricated"
            b["reclassified_by"] = "substitution"
            b["unloaded_named_datasets"] = sorted(unloaded_but_named)[:4]
        out.append(b)
    return out


def _scope(x_domain: dict | None) -> tuple:
    """(chromosome, (start, end) or None) — the input `_contains` compares."""
    d = x_domain or {}
    iv = d.get("interval")
    return (d.get("chromosome"),
            tuple(iv) if isinstance(iv, list) and len(iv) == 2 else None)


def _contains(a: tuple, b: tuple) -> bool:
    """Whether scope `a` strictly contains scope `b`, by position. A scope is
    (chromosome, interval); None means the whole genome / whole chromosome."""
    (ca, ia), (cb, ib) = a, b
    if ca is None:
        return cb is not None                  # genome contains any chromosome scope
    if ca != cb:
        return False
    if ia is None:
        return ib is not None                  # whole chromosome contains its intervals
    return (ib is not None and ia[0] <= ib[0] and ia[1] >= ib[1]
            and ia[1] - ia[0] > ib[1] - ib[0])


# rows a few pixels apart (side-by-side spacing, padding, borders) read as one width
ROW_WIDTH_TOLERANCE = 0.05


# chromosome lengths, copied from gosling.js 1.0.7 (CHROM_SIZE_HG38 / CHROM_SIZE_HG19),
# so a view declaring a whole chromosome or genome can be set against what it draws
CHROM_SIZES = {
    "hg38": {"chr1": 248956422, "chr2": 242193529, "chr3": 198295559, "chr4": 190214555,
             "chr5": 181538259, "chr6": 170805979, "chr7": 159345973, "chr8": 145138636,
             "chr9": 138394717, "chr10": 133797422, "chr11": 135086622, "chr12": 133275309,
             "chr13": 114364328, "chr14": 107043718, "chr15": 101991189, "chr16": 90338345,
             "chr17": 83257441, "chr18": 80373285, "chr19": 58617616, "chr20": 64444167,
             "chr21": 46709983, "chr22": 50818468, "chrX": 156040895, "chrY": 57227415},
    "hg19": {"chr1": 249250621, "chr2": 243199373, "chr3": 198022430, "chr4": 191154276,
             "chr5": 180915260, "chr6": 171115067, "chr7": 159138663, "chr8": 146364022,
             "chr9": 141213431, "chr10": 135534747, "chr11": 135006516, "chr12": 133851895,
             "chr13": 115169878, "chr14": 107349540, "chr15": 102531392, "chr16": 90354753,
             "chr17": 81195210, "chr18": 78077248, "chr19": 59128983, "chr20": 63025520,
             "chr21": 48129895, "chr22": 51304566, "chrX": 155270560, "chrY": 59373566},
}
# a drawn range this much narrower than the declared one is a different region, not rounding
DRAWN_RANGE_SHARE = 0.9


def _bp(chrom: str, pos: float, sizes: dict) -> float | None:
    """A chromosome position as an offset along the whole genome, in Gosling's order."""
    off = 0
    for c, n in sizes.items():
        if c == chrom:
            return off + pos
        off += n
    return None


def _span(x_domain, sizes: dict) -> tuple[float, float] | None:
    """The genome offsets a declared xDomain covers."""
    if not isinstance(x_domain, dict) or not isinstance(x_domain.get("chromosome"), str):
        return None
    c = x_domain["chromosome"] if x_domain["chromosome"].startswith("chr") else "chr" + x_domain["chromosome"]
    if c not in sizes:
        return None
    iv = x_domain.get("interval")
    s_, e_ = (iv if isinstance(iv, list) and len(iv) == 2 else (0, sizes[c]))
    return _bp(c, float(s_), sizes), _bp(c, float(e_), sizes)


def _position(offset: float, sizes: dict) -> str:
    """A genome offset as chromosome:position."""
    for c, n in sizes.items():
        if offset <= n:
            return f"{c}:{max(1, round(offset)):,}"
        offset -= n
    return f"{c}:{n:,}"


def drawn_ranges(render_observed: dict | None) -> dict:
    """Tracks the render shows over a narrower range than their view declares: a view
    pulled to another range by linking (a brush on a view carrying its own linkingId)
    shows that range, not its own. Ranges as genome offsets, from HiGlass at shot time.
    `comparable: false` without a render, or when the renderer did not report ranges."""
    by_index = ((render_observed or {}).get("renders") or {}).get("tracks_by_index") or []
    reported = [t for t in by_index if t.get("drawn_x_domain")]
    if not reported:
        return {"comparable": False, "narrower": []}
    out = []
    for t in reported:
        # a custom assembly (a list of chromosome sizes) has no table here; skipped
        asm = t.get("assembly") or "hg38"
        sizes = CHROM_SIZES.get(asm) if isinstance(asm, str) else None
        # only an explicit xDomain is compared: without one the region may be set on the
        # x channel (2167, 805), or the track is an overlay group Gosling did not hand its
        # view's xDomain (678), so its declared range is unknown
        if t.get("pseudo") or not sizes or not isinstance(t.get("x_domain"), dict):
            continue
        declared = _span(t.get("x_domain"), sizes)
        a, b = (float(v) for v in t["drawn_x_domain"])
        if declared is None or declared[1] <= declared[0]:
            continue
        if (b - a) < DRAWN_RANGE_SHARE * (declared[1] - declared[0]):
            out.append({"track": t.get("title"), "declared": t["x_domain"],
                        # part of the declared region, not a different one
                        "within_declared": declared[0] - 1 <= a and b <= declared[1] + 1,
                        "drawn": f"{_position(a, sizes)}–{_position(b, sizes).split(':')[-1]}"
                                 if _position(a, sizes).split(':')[0] == _position(b, sizes).split(':')[0]
                                 else f"{_position(a, sizes)}–{_position(b, sizes)}"})
    return {"comparable": True, "narrower": out}


def _drawn_rows(by_index: list) -> list[float]:
    """The drawn span of each row of linear tracks: tracks that overlap vertically
    sit side by side in one row, which spans from its leftmost to its rightmost edge."""
    rows = []                                     # [top, bottom, left, right]
    for t in by_index:
        s = t.get("shape")
        if (t.get("pseudo") or not isinstance(s, dict) or "innerRadius" in s
                or not isinstance(s.get("width"), (int, float))):
            continue
        x, y, h = s.get("x") or 0, s.get("y"), s.get("height") or 0
        for r in rows:
            if y is not None and r[0] is not None and y < r[1] and y + h > r[0]:
                r[:] = [min(r[0], y), max(r[1], y + h), min(r[2], x), max(r[3], x + s["width"])]
                break
        else:
            rows.append([y, None if y is None else y + h, x, x + s["width"]])
    return [r[3] - r[2] for r in rows]


def drawn_widths(spec_declared: dict, render_observed: dict | None) -> dict:
    """Drawn widths of the linear rows, against each other.

    Judged as drawn: an overlay track with nested `tracks` can lose its view's
    width (two views at 900, the top one drawn at 600), and a view with no width
    gets Gosling's 600 beside one declared at 900. Side-by-side views count as one
    row. `mismatched`: the rows narrower than the widest, when rows differ.
    `comparable: false` without a render or linear tracks.
    """
    # Limitation: circular views are left out; their shape is a bounding box
    by_index = ((render_observed or {}).get("renders") or {}).get("tracks_by_index")
    declared = sorted({float(w) for w in spec_declared["layout"]["track_widths"]
                       if isinstance(w, (int, float))})
    drawn = _drawn_rows(by_index or [])
    if not drawn:
        return {"comparable": False, "declared": declared, "drawn": [], "mismatched": []}
    # one view drawn at 600 instead of 900 is smaller than asked, but nothing is unequal
    hi = max(drawn)
    off = sorted({round(w) for w in drawn if hi - w > ROW_WIDTH_TOLERANCE * hi})
    return {"comparable": True, "declared": declared, "drawn": drawn, "mismatched": off}


def view_order(spec_declared: dict) -> dict:
    """Whether nested panels follow one direction in reading order: widest to
    narrowest or the reverse, not back and forth. Checked per group of panels
    that contain one another; two panels are in order either way.
    `out_of_order`: one group as (path, depth), depth = panels containing it."""
    scopes = [(p["path"], _scope(p["x_domain"])) for p in spec_declared["layout"]["panels"]]
    group = list(range(len(scopes)))   # union-find over containment
    def root(i):
        while group[i] != i:
            i = group[i]
        return i
    for i, (_, a) in enumerate(scopes):
        for j, (_, b) in enumerate(scopes):
            if _contains(a, b):
                group[root(i)] = root(j)
    groups: dict[int, list] = {}
    for i, (path, s) in enumerate(scopes):
        groups.setdefault(root(i), []).append((path, sum(_contains(o, s) for _, o in scopes)))
    nested = [g for g in groups.values() if len({d for _, d in g}) > 1]
    def monotone(g):
        d = [x for _, x in g]
        return all(x <= y for x, y in zip(d, d[1:])) or all(x >= y for x, y in zip(d, d[1:]))
    bad = next((g for g in nested if not monotone(g)), None)
    return {"applicable": bool(nested), "in_order": not bad if nested else None,
            "out_of_order": bad}


def _view_domains(spec_declared: dict) -> list[dict]:
    """Per panel: its chromosome and interval span, where declared."""
    out = []
    for v in spec_declared["layout"]["panels"]:
        d = v.get("x_domain") or {}
        iv = d.get("interval")
        out.append({
            "path": v["path"],
            "chromosome": d.get("chromosome"),
            "span": (iv[1] - iv[0]) if isinstance(iv, list) and len(iv) == 2 else None,
        })
    return out


def _coordination_applies(domains: list[dict]) -> bool:
    """Two or more views over OVERLAPPING genomic space.

    Not merely two views: the convention is about views a reader would expect to
    move together. Views on different chromosomes have nothing to coordinate.
    A view with no declared domain covers the whole genome, so it overlaps
    everything.
    """
    if len(domains) < 2:
        return False
    for i in range(len(domains)):
        for j in range(i + 1, len(domains)):
            a, b = domains[i], domains[j]
            if a["chromosome"] is None or b["chromosome"] is None:
                return True  # undeclared domain spans the genome
            if a["chromosome"] == b["chromosome"]:
                return True
    return False


def _brush_applies(scopes: list[tuple]) -> bool:
    """A panel inside a wider one: a brush is expected. Same ranking as
    `view_order`; equal extents have nothing to brush between."""
    return any(_contains(a, b) or _contains(b, a)
               for i, a in enumerate(scopes) for b in scopes[i + 1:])


def conventions_applicable(spec_declared: dict) -> dict:
    """Which conventions apply to this artifact, from its own content.

    A convention that does not apply is NOT a pass — it is simply not among the
    expectations for this artifact. Reporting one as applicable when it is not is
    worse than omitting it: the judge is handed an expectation the artifact cannot
    meet, and marks it down for the absence of something meaningless.
    """
    L = spec_declared["layout"]
    A = spec_declared["axes_legends"]
    views = [v for v in L["views"] if v["n_tracks"]]
    domains = _view_domains(spec_declared)

    # quantitative marks anywhere: value_reference becomes expected
    quantitative = any(
        (c.get("type") == "quantitative")
        for ch in spec_declared["channels"]
        for c in ch["bound"].values()
    )
    # an idiom spanning coarse and fine marks: disclosure becomes expected
    disclosure_idioms = {"sequence_track", "cytoband_ideogram", "gene_annotation"}
    built = {i["idiom"] for i in spec_declared["idioms_built"]}

    return {
        "coordination": _coordination_applies(domains),
        "brush": _brush_applies([_scope(p["x_domain"]) for p in L["panels"]]),
        "value_reference": quantitative,
        "disclosure": sorted(built & disclosure_idioms),
        "equal_width": L["widths_comparable"],
        "genomic_axis": bool(views),
        "legend": bool(A["colour_channels"]),
        "note": "not applicable is not a pass",
    }


def compute(spec_declared: dict, catalog_resolved: dict,
            query_derived: dict, render_observed: dict | None = None) -> dict:
    return {
        "drawn_widths": drawn_widths(spec_declared, render_observed),
        "drawn_ranges": drawn_ranges(render_observed),
        "elements_missing": elements_missing(
            query_derived["requested_elements"], spec_declared, catalog_resolved),
        "inline_values_final": substitution_check(
            catalog_resolved["inline_values"],
            query_derived["requested_elements"], catalog_resolved,
            query_derived["reference_ambiguous"]),
        "sample_selection": sample_selection(
            query_derived["requested_elements"], catalog_resolved["rows_shown"]),
        "y_range_rows": y_range_rows(catalog_resolved["rows_shown"]),
        "view_order": view_order(spec_declared),
        "conventions_applicable": conventions_applicable(spec_declared),
    }
