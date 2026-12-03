"""Compute every judge_input and the gates for one artifact."""

from __future__ import annotations

from . import derive, gates, inputs_catalog, inputs_query, inputs_spec


def compute(spec: dict, query: str, task: str | None = None,
            render_observed: dict | None = None) -> dict:
    """All inputs plus the gate verdict.

    `render_observed` is None until the renderer logs per-track output; the gate
    reports `complete: false` in that case rather than treating absent evidence
    as a pass.
    """
    sd = inputs_spec.compute(spec)
    cr = inputs_catalog.compute(spec)
    qd = inputs_query.compute(query, task)
    dv = derive.compute(sd, cr, qd, render_observed)
    gt = gates.evaluate(sd, cr, dv, render_observed)
    return {
        "spec_declared": sd,
        "catalog_resolved": cr,
        "query_derived": qd,
        "derived": dv,
        "render_observed": render_observed,
        "gates": gt,
    }
