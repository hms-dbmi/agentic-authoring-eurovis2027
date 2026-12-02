"""judge_inputs.catalog_resolved — spec checked against the data catalog."""

from __future__ import annotations

import re

from . import catalog
from .spec import ParsedSpec, is_positional, walk


def url_wellformed(ps: ParsedSpec) -> list[dict]:
    """Per data block, whether `data.url` is a URL. Pure form check.

    json blocks with inline `values` and no url are exempt and reported under
    `inline_values` instead.
    """
    out, seen = [], set()
    for t in ps.tracks:
        d = t.data
        if not d or id(d) in seen:
            continue
        seen.add(id(d))
        url = d.get("url")
        if not url and isinstance(d.get("values"), list):
            continue  # inline, see inline_values
        entry, how = catalog.lookup(url)
        out.append({
            "path": t.path,
            "url": url,
            "wellformed": catalog.looks_like_url(url),
            "resolved_via": how,
            "catalog_name": (entry or {}).get("name"),
            # diagnosis only — never used to resolve, because a spec that names
            # an identifier where a URL belongs cannot load
            "identifier_kind": catalog.identifier_in_url_field(url),
        })
    return out


def _quantitative_fields(track_channels: dict, fields: set[str]) -> set[str]:
    """Inline fields bound as a quantitative value.

    The annotation/fabrication test from gates.G2.inline_values_rule: annotation
    carries positions (optionally with a nominal label), fabrication carries
    measurements. Not a row count.
    """
    return {d.get("field") for ch, d in track_channels.items()
            if not is_positional(ch, d) and d.get("field") in fields
            and d.get("type") == "quantitative"}


def inline_values(ps: ParsedSpec) -> list[dict]:
    out, seen = [], set()
    for t in ps.tracks:
        d = t.data
        if not d or id(d) in seen or not isinstance(d.get("values"), list):
            continue
        seen.add(id(d))
        rows = d["values"]
        fields = {k for row in rows if isinstance(row, dict) for k in row}
        # collect channel bindings across every track sharing this block
        chans: dict = {}
        for other in ps.tracks:
            if other.data is d:
                chans.update(other.channels)
        quant = _quantitative_fields(chans, fields)
        if not rows:
            kind = "empty"
        elif quant:
            kind = "fabricated"
        else:
            kind = "annotation"
        out.append({
            "path": t.path,
            "kind": kind,
            "row_count": len(rows),
            "fields": sorted(fields),
            # the measured values, so derive can tell values the query gave
            "quantitative_values": sorted({row[f] for row in rows if isinstance(row, dict)
                                           for f in quant if isinstance(row.get(f), (int, float))}),
            # the second test — substitution — needs the query, so it is applied
            # in derive.py where requested datasets are known
            "substitution_check_pending": True,
        })
    return out


# Columns gosling.js 1.0.7 adds while parsing a VCF (vcf-data-fetcher.ts); each
# INFO key also becomes a column, but those are per-file and not listed here.
VCF_DERIVED = frozenset({"MUTTYPE", "SUBTYPE", "POSEND", "DISTPREV",
                         "DISTPREVLOGE", "ORIGINALPOS"})


def matrix_fields(data: dict) -> set[str]:
    """The columns gosling.js gives a matrix tile (data-abstraction.ts): value,
    plus <column>, <column>s, <column>e and the same for <row>."""
    col, row = data.get("column") or "x", data.get("row") or "y"
    return {"value", col, f"{col}s", f"{col}e", row, f"{row}s", f"{row}e"}


def transform_fields(transforms: list[dict]) -> set[str]:
    """Fields a track's own `dataTransform` creates: every `newField`, plus the
    coverage transform's defaults (data-transform.ts, aggregateCoverage)."""
    out = {tr["newField"] for tr in transforms if isinstance(tr.get("newField"), str)}
    # exonSplit names its new fields per entry: fields: [{field, newField, ...}]
    out |= {f["newField"] for tr in transforms for f in tr.get("fields") or []
            if isinstance(f, dict) and isinstance(f.get("newField"), str)}
    for tr in transforms:
        if tr.get("type") == "coverage":
            out.add(tr.get("newField") or "coverage")
            out.add(tr.get("groupField") or "group")
    return out


def field_resolves(ps: ParsedSpec) -> list[dict]:
    """Whether each bound field exists on the dataset it is bound to.

    Reports NA where the dataset has no bindable field list — cooler/matrix,
    where matrix tracks bind no fields anyway. NA means nothing to check, and
    must not be scored as a pass.
    """
    out = []
    for t in ps.tracks:
        d = t.data or {}
        entry, how = catalog.lookup(d.get("url"))
        if entry is None:
            # unresolvable dataset: the fault is url_wellformed's, not this one
            for ch, cd in t.channels.items():
                if cd.get("field"):
                    out.append({"path": t.path, "channel": ch,
                                "field": cd["field"], "resolves": None,
                                "reason": "dataset unresolved"})
            continue
        fields, source = catalog.bindable_fields(entry)
        # tileset types name their fields in the data block, not the catalog
        declared = set(catalog.spec_declared_fields(d))
        # fields gosling.js itself creates exist whatever the catalog lists
        declared |= transform_fields(t.data_transform)
        if d.get("type") == "vcf":
            declared |= VCF_DERIVED
        if d.get("type") == "matrix":
            declared |= matrix_fields(d)
        for ch, cd in t.channels.items():
            name = cd.get("field")
            if not name:
                continue
            if source == "na" and not declared:
                out.append({"path": t.path, "channel": ch, "field": name,
                            "resolves": None, "reason": "no bindable fields (NA)"})
                continue
            ok = name in fields or name in declared
            out.append({"path": t.path, "channel": ch, "field": name,
                        "resolves": ok, "field_source": source,
                        "dataset": entry.get("name")})
    return out


def assembly_match(ps: ParsedSpec) -> list[dict]:
    """The assembly in effect for each track against its dataset's, per view.

    In effect = the track's own, else the nearest enclosing view's, else the
    root's, else hg38 — gosling.js sets `spec.assembly = 'hg38'` when undefined
    (compiler/spec-preprocess.ts), so an unset assembly is checked as hg38.
    A mismatch renders and is legible with every position wrong, which is why
    the rubric calls it `misleading`.

    MIXED BUILDS: when one view loads datasets from different builds, no single
    assembly can be right — often because the query names them together (id 558:
    an hg38 ideogram with hg19 PCAWG copy number). Those entries get
    `match: None` and `mixed_builds`, a warning rather than a fault.
    """
    rows, builds = [], {}
    seen = set()
    for t in ps.tracks:
        url = (t.data or {}).get("url")
        entry, _ = catalog.lookup(url) if url else (None, None)
        expected = (entry or {}).get("assembly")
        if not isinstance(expected, str) or (t.view_path, url) in seen:
            continue                    # unknown or custom assembly: nothing to compare
        seen.add((t.view_path, url))
        effective = t.assembly if isinstance(t.assembly, str) else "hg38"
        builds.setdefault(t.view_path, set()).add(expected)
        rows.append({"view": t.view_path, "dataset": entry.get("name"),
                     "spec_assembly": effective,
                     "declared": isinstance(t.assembly, str),
                     "catalog_assembly": expected})
    for r in rows:
        mixed = len(builds[r["view"]]) > 1
        r["mixed_builds"] = sorted(builds[r["view"]]) if mixed else None
        r["match"] = None if mixed else r["spec_assembly"] == r["catalog_assembly"]
    return rows

def field_canonical(ps: ParsedSpec) -> list[dict]:
    """Canonical form of each field reference, resolved against the catalog.

    So that a spec selecting a dataset's real row identifiers does not read as
    selecting different data from one using the dataset's own placeholder labels
    — they are the same rows under different names.
    """
    out = []
    for t in ps.tracks:
        d = t.data or {}
        entry, _ = catalog.lookup(d.get("url"))
        vocab = catalog.canonical_tokens(entry) if entry else frozenset()
        for ch, cd in t.channels.items():
            name = cd.get("field")
            if not name:
                continue
            s = catalog.stem(name)
            out.append({
                "path": t.path, "channel": ch, "field": name,
                "canonical": s,
                "in_dataset_vocabulary": s in vocab,
            })
        # categories are row selections, and are the case this exists for
        cats = d.get("categories")
        if isinstance(cats, list):
            row_names = [r for r in ((entry or {}).get("rowNames") or [])
                         if isinstance(r, str)]
            out.append({
                "path": t.path, "channel": "categories",
                "field": ",".join(str(c) for c in cats[:4]),
                "canonical": None,
                **category_labels([str(c) for c in cats], row_names),
                # catalog ORDER, not sorted: position is what binds a name to a row
                "dataset_rownames": row_names[:8],
            })
    return out


# a word then a short number ("sample 1", "s_2"); not accessions like GSM2048305
_NUMBERED = re.compile(r"^\D*?[\s_-]?(\d{1,3})\s*$")


def category_labels(cats: list[str], row_names: list[str]) -> dict:
    """How multivec `categories` bind to rows.

    Gosling only NAMES rows, by position: the i-th name labels row i of the
    tile (gosling.js 1.0.7, data-abstraction.ts, multivec branch). Names never
    select rows, so a name is wrong only when it claims a different row than
    the one at its position:
      match_rows         real row names in catalog order
      numbered_in_order  `sample 1..N` with number == position
      free_labels        any other names; rows 1..N, labelled
      misassigned        a real row name at another position, or `sample k`
                         at position != k (e.g. "samples 5-8" relabelling 1-4)
    """
    rows = [catalog.stem(r) for r in row_names]
    wrong = []
    numbered = True
    for i, c in enumerate(cats):
        s = catalog.stem(c)
        if s in rows:
            if rows.index(s) != i:
                wrong.append(f"{c!r} at position {i + 1} is row {rows.index(s) + 1}")
            numbered = False
            continue
        m = _NUMBERED.search(c)
        if m is None:
            numbered = False
        elif int(m.group(1)) != i + 1:
            wrong.append(f"{c!r} at position {i + 1}")
    if wrong:
        state = "misassigned"
    elif rows and all(catalog.stem(c) in rows for c in cats):
        state = "match_rows"
    elif numbered and cats:
        state = "numbered_in_order"
    else:
        state = "free_labels"
    out = {"labels": state, "misassigned": wrong[:4]}
    if rows and len(cats) > len(rows):
        out["more_names_than_rows"] = f"{len(cats)} names, {len(rows)} rows"
    return out


def _passes(name, tr: dict) -> bool:
    """One Gosling filter transform applied to one row name."""
    if "oneOf" in tr:
        hit = name in (tr.get("oneOf") or [])
    elif "include" in tr:
        hit = str(tr.get("include")) in str(name)
    else:
        return True   # inRange on a row name: not a row selection
    return hit != bool(tr.get("not"))


def rows_shown(ps: ParsedSpec) -> list[dict]:
    """Which multivec rows each track DRAWS, as 1-based positions.

    `categories` names rows 1..N by position (or, absent, rows are named by
    their 0-based index); a `dataTransform` filter on the row field then drops
    rows by NAME, and so does a `domain` on the `row` channel — only the rows it
    lists get a lane (checked by rendering: four categories with
    `row.domain: ["GSM2048305"]` draw one line). So the drawn rows are the
    positions whose name survives every filter and the row domain. `positions`
    is None when the row count is unknown (no categories and no catalog rowNames).
    """
    out = []
    for t in ps.tracks:
        d = t.data or {}
        if d.get("type") != "multivec":
            continue
        entry, _ = catalog.lookup(d.get("url"))
        row_names = [r for r in ((entry or {}).get("rowNames") or [])
                     if isinstance(r, str)]
        cats = d.get("categories")
        # the dataset's real row count: the `n_samples` tag where the catalog
        # lists only some rowNames (H3K27ac: 4 names, 228 rows), else the names
        tags = dict(t for t in (entry or {}).get("tags") or []
                    if isinstance(t, list) and len(t) == 2)
        n_rows = int(tags["n_samples"]) if str(tags.get("n_samples", "")).isdigit() \
            else len(row_names)
        names = (list(cats) if isinstance(cats, list)
                 else list(range(n_rows)) if n_rows else None)
        row_field = d.get("row") or "category"
        filters = [tr for tr in t.data_transform
                   if tr.get("type") == "filter" and tr.get("field") == row_field]
        row_ch = t.channels.get("row") or {}
        row_domain = (row_ch.get("domain") if row_ch.get("field") == row_field
                      and isinstance(row_ch.get("domain"), list) else None)
        # rows LOADED: what categories and filters let through. The row domain
        # then decides which get a lane, but the shared y range is computed over
        # every loaded row (as rendered: sample 1 alone, y up to 0.0025
        # with 4 categories, 0.035 with all 228 loaded — the line goes flat)
        loaded = None if names is None else [
            (i + 1, n) for i, n in enumerate(names)
            # a name past the dataset's last row loads nothing real
            if (not n_rows or i < n_rows) and all(_passes(n, tr) for tr in filters)]
        y = t.channels.get("y") or {}
        out.append({
            "path": t.path,
            "dataset": (entry or {}).get("name"),
            "positions_loaded": None if loaded is None else [i for i, _ in loaded],
            "positions": None if loaded is None else [
                i for i, n in loaded
                # as text: without categories rows are named by index, and a
                # domain lists those as "0", "1", ... (as rendered)
                if row_domain is None or str(n) in map(str, row_domain)],
            "y_quantitative": y.get("type") == "quantitative",
            "y_domain_set": isinstance(y.get("domain"), list),
            "n_rows_in_dataset": n_rows or None,
            "row_names": row_names[:12],
            "filtered_by_row": bool(filters) or row_domain is not None,
        })
    return out


def compute(spec: dict) -> dict:
    ps = walk(spec)
    return {
        "url_wellformed": url_wellformed(ps),
        "inline_values": inline_values(ps),
        "field_resolves": field_resolves(ps),
        "assembly_match": assembly_match(ps),
        "field_canonical": field_canonical(ps),
        "rows_shown": rows_shown(ps),
    }
