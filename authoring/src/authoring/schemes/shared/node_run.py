"""Run a node renderer script with a timeout that does not orphan its Chrome."""

from __future__ import annotations

import os
import signal
import subprocess

# Seconds node gets after SIGTERM before SIGKILL.
GRACE = 5


def run_node(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    """subprocess.run(..., capture_output=True, text=True, timeout=timeout) for node renderers.

    Node runs in its own process group, so a timeout stops node and the Chrome it
    started together: SIGTERM, wait GRACE, then SIGKILL. Raises subprocess.TimeoutExpired.
    """
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _signal_group(p, signal.SIGTERM)
        try:
            p.communicate(timeout=GRACE)
        except subprocess.TimeoutExpired:
            _signal_group(p, signal.SIGKILL)
            try:
                p.communicate(timeout=GRACE)
            except subprocess.TimeoutExpired:
                pass  # a survivor still holds the pipes: give up on its output
        raise
    return subprocess.CompletedProcess(args, p.returncode, out, err)


def _signal_group(p: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(p.pid, sig)
    except ProcessLookupError:
        pass
