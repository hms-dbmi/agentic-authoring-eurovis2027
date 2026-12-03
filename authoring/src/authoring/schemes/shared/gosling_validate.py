"""Gosling's own validateGoslingSpec, run in node without a browser.

The same verdict the judge's G1 gate and the UI canvas use, so authors are
told exactly what those will reject. See renderer/gosling-validate.js.
"""

from __future__ import annotations

import json
import os
import tempfile

from schemes.shared.node_run import run_node

_SCRIPT = os.path.join(os.path.dirname(__file__), "..", "..", "renderer", "gosling-validate.js")


def gosling_problems(spec: dict, timeout: float = 30) -> list[str]:
    """Gosling's validation errors for `spec`, condensed; [] when it is valid."""
    from analysis.judge_v2.gates import condense
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(spec, f)
        path = f.name
    try:
        out = json.loads(run_node(["node", _SCRIPT, path], timeout).stdout)
    except (ValueError, OSError) as exc:
        return [f"Gosling's validator could not run: {exc}"]
    finally:
        os.unlink(path)
    if out.get("state") == "success":
        return []
    return [line for line in condense(out.get("details"), n=5).split("; ") if line]


def track_problems(track: dict) -> list[str]:
    """A single track checked as a one-track spec, which Gosling accepts as a view."""
    return gosling_problems({"tracks": [track]})
