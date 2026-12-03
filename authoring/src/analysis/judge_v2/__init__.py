"""Scoring machinery for rubrics_v2.yaml.

The rubric is the source of truth; this package computes the `judge_inputs` it
declares and evaluates the gates. Plain code, no model — a model is called only
for the judgments that survive `compute_inputs`.

Layout mirrors the rubric's judge_inputs groups:
    spec.py     -> spec_declared      (a spec parser; no catalog, no query)
    catalog.py  -> catalog_resolved   (spec + catalog)
    query.py    -> query_derived      (query text)
    derive.py   -> derived            (comparisons over the above)
    gates.py    -> G1, G2
    schema.py   -> JSON Schema generated from the rubric
"""

from .rubric import load_rubric  # noqa: F401
