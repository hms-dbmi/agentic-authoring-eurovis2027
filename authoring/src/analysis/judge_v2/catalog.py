"""The data catalog, and resolution against it.

Everything here is decidable with the query unread, which is what makes it
`data_compliance` territory rather than `query_compliance`.
"""

from __future__ import annotations

import functools
import glob
import json
import os

from config import DATASET_VERSION, DATASET_VERSION_DIR
import re

CATALOG_GLOB = os.path.join(DATASET_VERSION_DIR, f"data_catalog_L*_{DATASET_VERSION}.json")

# Catalog `type` records the SOURCE FILE FORMAT, which is a different level of
# description from what Gosling parses. These are not discrepancies.
CATALOG_TO_GOSLING = {
    "cooler": {"matrix"},
    "bedpe": {"csv", "beddb"},
}

# For these, `sampleData.columns` describes the tileset-info response rather than
# data fields — format, resolution, chromsizes_count. Nothing there is bindable,
# and matrix tracks bind no fields anyway, so field checks report NA.
NO_BINDABLE_FIELDS = frozenset({"cooler"})


@functools.lru_cache(maxsize=1)
def load_catalog() -> list[dict]:
    """Every catalog entry, deduplicated by name across the L1/L2/L3 files."""
    seen: dict[str, dict] = {}
    for path in sorted(glob.glob(CATALOG_GLOB)):
        with open(path) as f:
            doc = json.load(f)
        items = doc if isinstance(doc, list) else next(iter(doc.values()))
        for e in items:
            if isinstance(e, dict) and e.get("name") and e["name"] not in seen:
                seen[e["name"]] = e
    return list(seen.values())


def _tileset_key(url: str) -> str:
    """The `d=` tileset id, or the trailing filename. Verified collision-free
    across the catalog: 60 distinct datasets, no key mapping to two of them."""
    m = re.search(r"[?&]d=([^&]+)", url or "")
    if m:
        return "d=" + m.group(1)
    return (url or "").rstrip("/").split("/")[-1]


@functools.lru_cache(maxsize=1)
def _indexes() -> dict[str, dict[str, dict]]:
    by_url, by_key, by_id, by_name = {}, {}, {}, {}
    for e in load_catalog():
        if e.get("url"):
            by_url[e["url"]] = e
            by_key[_tileset_key(e["url"])] = e
        if e.get("id"):
            by_id[e["id"]] = e
        if e.get("name"):
            by_name[e["name"]] = e
    return {"url": by_url, "key": by_key, "id": by_id, "name": by_name}


def looks_like_url(value: str | None) -> bool:
    """A pure form check — scheme and host. No catalog involved."""
    return bool(re.match(r"^https?://[^/\s]+", value or ""))


def lookup(url: str | None) -> tuple[dict | None, str]:
    """Resolve a spec's `data.url` to a catalog entry.

    Returns (entry, how). `how` is one of "url", "tileset_key", or "unresolved".

    Deliberately does NOT fall back to matching catalog ids or names. A spec that
    writes an identifier where a URL belongs cannot load, and recovering its
    shape would let the instrument grade something the viewer could never see.
    That is a data_compliance fault, reported via `url_wellformed`, not a lookup
    to be completed.
    """
    if not url:
        return None, "unresolved"
    idx = _indexes()
    if url in idx["url"]:
        return idx["url"][url], "url"
    key = _tileset_key(url)
    if key in idx["key"]:
        return idx["key"][key], "tileset_key"
    return None, "unresolved"


def identifier_in_url_field(url: str | None) -> str | None:
    """Whether a non-URL `url` value is a catalog identifier — reported for
    diagnosis, never used to resolve. 801 of 804 such blocks are fixed-pipeline
    writing a catalog `id` where a URL belongs."""
    if not url or looks_like_url(url):
        return None
    idx = _indexes()
    if url in idx["id"]:
        return "catalog_id"
    if url in idx["name"]:
        return "catalog_name"
    for ident in idx["id"]:
        if ident in url:
            return "catalog_id_embedded"
    return "not_an_identifier"


def bindable_fields(entry: dict) -> tuple[frozenset[str], str]:
    """Field names bindable on a dataset, and where they came from.

    Returns (fields, source) where source is "declared", "sampleData", or "na".

    23 of 60 catalog entries declare none of `fields`/`rowNames`/`genomicFields`/
    `valueFields`, but all 23 carry `sampleData.columns`, which for 20 of them IS
    the bindable field list. The exception is cooler/matrix, where those columns
    describe the tileset-info response instead — NA there, since matrix tracks
    bind no fields at all.
    """
    declared: set[str] = set()
    for f in entry.get("fields") or []:
        if isinstance(f, (list, tuple)) and f:
            declared.add(f[0])
        elif isinstance(f, str):
            declared.add(f)
    # `rowNames` DELIBERATELY EXCLUDED. They are the category VALUES of the row
    # field, not field names: on H3K27ac-resgen.multivec they are the four GSM
    # accessions, while the bindable fields are in sampleData.columns
    # (sample/peak/position/start/end/peak_min/peak_max). Treating them as
    # declared fields meant `declared` was non-empty, so the real field list was
    # never consulted and EVERY field on such a dataset failed to resolve.
    #
    # Caught by the ground truth: ids 948 and 668 bind y=peak_min/ye=peak_max and
    # were reported unresolved, but the GT spec binds the same fields. An earlier
    # "verified by hand" of this was circular — it checked the catalog, which is
    # the buggy source. The GT is independent evidence.
    for key in ("genomicFields", "valueFields"):
        for f in entry.get(key) or []:
            if isinstance(f, dict) and f.get("name"):
                declared.add(f["name"])
    if entry.get("type") in NO_BINDABLE_FIELDS:
        return frozenset(declared), ("declared" if declared else "na")
    # `fields` is a hand-picked SUBSET, not the header: rearrangement.PD35930a.csv
    # lists 7 of its 46 columns, so `brass_score` and `readpair count` failed to
    # resolve while being real columns. sampleData.columns is the file's header.
    cols = {c for c in (entry.get("sampleData") or {}).get("columns") or []
            if isinstance(c, str)}
    if declared or cols:
        return frozenset(declared | cols), ("declared" if declared else "sampleData")
    return frozenset(), "na"


# Gosling's implicit field names per data type, from the Data doc's property
# tables — bigwig and vector default `value` to "value", `column` to "position",
# and provide start/end. A spec need not declare them to bind them.
IMPLICIT_FIELDS = {
    "bigwig": frozenset({"start", "end", "position", "value"}),
    "vector": frozenset({"start", "end", "position", "value"}),
    "multivec": frozenset({"start", "end", "position", "value"}),
    "matrix": frozenset(),
    "bam": frozenset({"start", "end", "id", "name", "mapq", "strand", "cigar"}),
}


def spec_declared_fields(data: dict) -> frozenset[str]:
    """Field names the DATA BLOCK itself names.

    Tileset types carry their field names here rather than in the catalog: a
    multivec declares row/column/value ("sample"/"position"/"peak") while the
    catalog's rowNames are the category VALUES. Without this, every tileset field
    reference reads as unresolvable.
    """
    out: set[str] = set()
    for key in ("row", "column", "value", "start", "end", "chromosomeField"):
        if isinstance(data.get(key), str):
            out.add(data[key])
    for key in ("genomicFields", "valueFields"):
        for f in data.get(key) or []:
            if isinstance(f, dict) and f.get("name"):
                out.add(f["name"])
            elif isinstance(f, str):
                out.add(f)
    for f in data.get("headerNames") or []:
        if isinstance(f, str):
            out.add(f)
    for conv in data.get("genomicFieldsToConvert") or []:
        if isinstance(conv, dict):
            for f in conv.get("genomicFields") or []:
                if isinstance(f, str):
                    out.add(f)
            if isinstance(conv.get("chromosomeField"), str):
                out.add(conv["chromosomeField"])
    out |= IMPLICIT_FIELDS.get(data.get("type"), frozenset())
    return frozenset(out)


_STEM_SUFFIXES = ("ations", "ation", "ings", "ing", "ies", "es", "s")


def stem(token: str) -> str:
    t = token.lower().strip()
    for suf in _STEM_SUFFIXES:
        if len(t) > len(suf) + 2 and t.endswith(suf):
            return t[: -len(suf)]
    return t


def canonical_tokens(entry: dict) -> frozenset[str]:
    """The dataset's own vocabulary — name, id, rowNames and tag values —
    stemmed and lowercased. Used to compare two names that index the same rows,
    and as the candidate document for dataset-scope ambiguity.

    Resolved against the CATALOG only. Comparing against another spec would make
    this a reference comparison.
    """
    toks: set[str] = set()
    for value in (entry.get("name"), entry.get("id")):
        if isinstance(value, str):
            toks.update(re.split(r"[\s._\-/]+", value))
    for r in entry.get("rowNames") or []:
        if isinstance(r, str):
            toks.add(r)
    for pair in entry.get("tags") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            toks.update(re.split(r"[\s,&/]+", str(pair[1])))
    return frozenset(stem(t) for t in toks if t and len(t) > 2)


@functools.lru_cache(maxsize=1)
def token_idf() -> dict[str, float]:
    """Inverse document frequency over catalog vocabularies.

    A token in many datasets carries little information about which one is meant
    — `data`, `seq`, `hg38`, `genome` — while a rare one nearly identifies it.
    Without this weighting, a query mentioning "data" and "genome" scores every
    dataset alike and the top match is arbitrary.

    Derived from the catalog, not tuned: it is a property of how the metadata is
    distributed, and it changes only when datasets are added.
    """
    import math
    entries = load_catalog()
    n = len(entries)
    df: dict[str, int] = {}
    for e in entries:
        for tok in canonical_tokens(e):
            df[tok] = df.get(tok, 0) + 1
    return {t: math.log(n / c) for t, c in df.items()}
