"""Python side of gosling-interaction.js — drives a live render and reports
whether an interactive affordance (brush, disclosure) actually works, not just
whether it's declared. See that file's module docstring for the mechanism.

Same subprocess shape as screenshot.py's take_screenshot(): write the spec to
a temp file, run the node script, parse its JSON stdout.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time

from .node_run import run_node

_INTERACTION_JS = os.path.join(
    os.path.dirname(__file__), "..", "..", "renderer", "gosling-interaction.js",
)

CHECKS = ("brush", "disclosure")


def run_interaction_check(spec: dict, check: str, timeout: int = 90) -> dict:
    """Runs one check against `spec`. Returns the tool's JSON result — always
    has a `verdict` on success, or `error` on failure — never raises for a
    spec the tool itself rejects (no brush/no visibility condition etc.);
    only for infrastructure failures (bad JSON, timeout, node crash)."""
    if check not in CHECKS:
        return {"error": f"unknown check {check!r}, expected one of {CHECKS}"}

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", delete=False) as f:
        json.dump(spec, f)
        spec_path = f.name

    t0 = time.time()
    try:
        proc = run_node(["node", _INTERACTION_JS, check, spec_path], timeout)
        _log_timing(check, "DONE", t0)
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            return {"error": f"gosling-interaction.js produced no JSON "
                              f"(exit {proc.returncode}): {proc.stderr[-500:]}"}
    except subprocess.TimeoutExpired:
        _log_timing(check, "TIMEOUT", t0)
        return {"error": f"interaction check timed out after {timeout}s"}
    finally:
        os.unlink(spec_path)


def _log_timing(check: str, outcome: str, t0: float) -> None:
    # Same shape as screenshot.py's [screenshot-timing] lines in run.log
    print(f"  [check-timing] {check} {outcome} elapsed={time.time() - t0:.1f}s "
          f"ts={time.strftime('%H:%M:%S')}", file=sys.stderr, flush=True)
