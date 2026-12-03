"""judge_inputs.query_derived — extraction from the query text.

The least reliable group in the file, and the only one with no ground truth to
check against. Every other group can be verified by re-deriving the same fact a
different way; here the only check is reading the output. Treat coverage numbers
from this module as estimates.

Vocabulary is doc-derived: the mark enum and synonyms come from
`marks`/`mark_synonyms` in the rubric, which come from the Gosling grammar
reference. Nothing here is tuned against what the systems produced.
"""

from __future__ import annotations

import re

from . import catalog, rubric

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
}

# Value patterns match the normalised query (`_norm`), so "chr-1" or "1-to-3 Mb"
# read as their spaced forms.
_CHROM = re.compile(r"\bchr(?:omosome)?[\s_:-]*([0-9]{1,2}|[xym])(?![0-9a-z])")
_INTERVAL = re.compile(r"([\d,]{4,})\s*(?:-|–|—|to|through)\s*([\d,]{4,})")
# "1 to 3 Mb", "200-220 mb", "50–60kb": an interval in units
_INTERVAL_UNITS = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to|through)\s*(\d+(?:\.\d+)?)\s*(mb|kb|bp)\b")
_UNIT = {"mb": 1_000_000, "kb": 1_000, "bp": 1}
_FILE = re.compile(
    r"\b[\w.\-]+\.(?:multivec|csv|bed|bigwig|bw|vcf|gff3?|bam|cooler|txt|bedpe)\b", re.I
)


def _norm(q: str) -> str:
    q = re.sub(r"(?<=[a-z])[-_](?=[a-z])", " ", q.lower())
    return " " + re.sub(r"\s+", " ", q) + " "


_N = r"(\d+|one|two|three|four|five|six)"


def _num(tok: str) -> int:
    return int(tok) if tok.isdigit() else _NUMBER_WORDS[tok.lower()]


def samples_requested(query: str) -> dict:
    """Which sample POSITIONS the query asks for, 1-based.

    Forms in the corpus: "sample 1", "samples 1-4", "the first four samples",
    "samples 1, 2, 3, and 4" (per-track lists are unioned). "all/every
    sample(s)" is every row, unless explicit positions are given. "each sample",
    "per sample" and "multiple/several samples" name no particular rows — they
    say how to lay out whichever samples are shown — so `positions` stays None
    and nothing can be missing. GSM accessions are
    returned as names, resolved to positions against the catalog in derive.
    """
    pos: set[int] = set()
    for m in re.finditer(rf"\bfirst {_N} (?:\w+ )?samples?\b", query, re.I):
        pos |= set(range(1, _num(m.group(1)) + 1))
    for m in re.finditer(r"\bsamples? (\d+)\s*(?:-|–|to|through)\s*(\d+)", query, re.I):
        pos |= set(range(int(m.group(1)), int(m.group(2)) + 1))
    for m in re.finditer(r"\bsamples? (\d+(?:\s*(?:,|and|&)\s*(?:and\s+)?\d+)*)\b",
                         query, re.I):
        pos |= {int(x) for x in re.findall(r"\d+", m.group(1))}
    names = sorted(set(re.findall(r"\bGSM\d+\b", query)))
    return {
        "positions": sorted(pos) or None,
        "names": names,
        "all": not pos and bool(re.search(r"\b(?:every|all) samples?\b", query, re.I)),
    }


def requested_elements(query: str) -> dict:
    """Values the query writes out: chromosomes, intervals, file names, samples."""
    q = _norm(query)
    chroms = sorted({f"chr{m.group(1).upper() if m.group(1).isalpha() else m.group(1)}"
                     for m in _CHROM.finditer(q)})
    intervals = [
        (int(a.replace(",", "")), int(b.replace(",", "")))
        for a, b in _INTERVAL.findall(q)
    ] + [
        (round(float(a) * _UNIT[u]), round(float(b) * _UNIT[u]))
        for a, b, u in _INTERVAL_UNITS.findall(q)
    ]
    files = sorted({m.group(0) for m in _FILE.finditer(query)})

    # datasets by catalog vocabulary: a query term matching a dataset's tags or
    # name counts, so "my Hi-C data" and "H3K27ac" resolve with no file named
    hits: dict[str, list[str]] = {}
    for entry in catalog.load_catalog():
        for tok in catalog.canonical_tokens(entry):
            if len(tok) < 3:
                continue
            if re.search(rf"\b{re.escape(tok)}", q):
                hits.setdefault(tok, []).append(entry["name"])

    return {
        "chromosomes": chroms,
        "intervals": intervals,
        # every number written in the query, for values a spec may write inline
        "numbers": sorted({float(n.replace(",", "")) for n in
                           re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?:e-?\d+)?", query)}),
        "files_named": files,
        "dataset_terms": {k: sorted(set(v)) for k, v in hits.items()},
        "samples_requested": samples_requested(query),
        # concrete elements only. Loose dataset-term hits are reported above but
        # excluded here: almost every query mentions SOME catalog token, so
        # including them made this flag true everywhere and therefore useless.
        "any": bool(chroms or intervals or files),
    }


def reference_ambiguous(query: str, delta: float = 0.10) -> dict:
    """Whether the query distinguishes which dataset is meant.

    Lexical implementation: score each catalog entry by how much of its
    vocabulary the query mentions, then compare the top two. Ambiguous when they
    fall within `delta`.

    A MARGIN, not a floor — ambiguity is about whether the top match is
    distinguishable, not about absolute similarity. Substituting an embedding
    for the scoring keeps this shape: only `_score` changes.

    `delta` must be set against which queries you would call ambiguous and then
    left alone. Never tune it against scores.
    """
    q = _norm(query)
    idf = catalog.token_idf()
    scored: list[tuple[float, str]] = []
    for entry in catalog.load_catalog():
        vocab = catalog.canonical_tokens(entry)
        if not vocab:
            continue
        # IDF-weighted: a query mentioning "data" and "genome" must not score
        # every dataset alike. Rare tokens nearly identify a dataset; common ones
        # carry almost nothing.
        score = sum(
            idf.get(tok, 0.0)
            for tok in vocab
            if len(tok) > 2 and re.search(rf"\b{re.escape(tok)}", q)
        )
        if score > 0:
            scored.append((score, entry["name"]))
    scored.sort(reverse=True)
    if not scored:
        return {"scope": "dataset", "ambiguous": None, "tied": [],
                "reason": "no catalog dataset matched the query"}
    if len(scored) == 1:
        return {"scope": "dataset", "ambiguous": False, "tied": [scored[0][1]]}
    top = scored[0][0]
    # delta is a RELATIVE margin now that scores are IDF sums rather than in
    # [0,1]: a candidate ties when it reaches (1 - delta) of the top score.
    tied = [name for s, name in scored if s >= top * (1 - delta)]
    return {
        "scope": "dataset",
        "ambiguous": len(tied) > 1,
        "tied": tied,
        "top_score": round(top, 3),
        "runner_up": round(scored[1][0], 3),
        "delta": delta,
    }


def compute(query: str, task: str | None = None) -> dict:
    return {
        "requested_elements": requested_elements(query),
        "task": task,
        "reference_ambiguous": reference_ambiguous(query),
    }
