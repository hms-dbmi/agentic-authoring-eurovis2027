"""Live interaction evidence: renderer/gosling-interaction.js drives the render.

The browser is the authority on whether an interaction works when used (a
brush follows its linked track, a zoom condition switches); code stays the
authority on what is expected and declared, and the fallback when the browser
reaches no verdict.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from authoring.schemes.shared.interaction_check import run_interaction_check

from .spec import walk


def needed(spec: dict) -> list[str]:
    ps = walk(spec)
    out = []
    if any(t.mark == "brush" and t.linking_id for t in ps.tracks):
        out.append("brush")
    if any(isinstance(v, dict) and v.get("measure") in ("zoomLevel", "width", "height")
           for t in ps.tracks for v in (t.visibility or [])):
        out.append("disclosure")
    return out


def observe(spec: dict, timeout: int = 90) -> dict:
    """{check: result} for the checks this spec needs; {} when none."""
    checks = needed(spec)
    with ThreadPoolExecutor(len(checks) or 1) as ex:
        return dict(zip(checks, ex.map(lambda c: run_interaction_check(spec, c, timeout), checks)))


def conclusive(verdict: str | None) -> bool:
    return bool(verdict) and not verdict.startswith("could not verify")
