"""Shared screenshot infrastructure and termination constants for all schemes."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time as _time

from autogen_agentchat.messages import MultiModalMessage
from autogen_core import Image
from pathlib import Path

from .node_run import run_node


# ── Termination ──────────────────────────────────────────────────────────────
# Agents just say TERMINATE. The run.py infrastructure handles screenshot
# review automatically: first TERMINATE triggers screenshot, second TERMINATE
# is final acceptance.
TERMINATE_KEYWORD = "TERMINATE"


# ── Custom termination condition ──────────────────────────────────────────────

class PITermination:
    """Custom termination: only triggers when the PI agent's message is
    EXCLUSIVELY "TERMINATE" (possibly with whitespace). Does NOT trigger when
    TERMINATE is embedded in a longer message with other instructions.

    This prevents premature termination when the PI directs another agent
    and mentions TERMINATE as part of its workflow instructions.
    """

    def __init__(self, pi_name: str = "PI"):
        self._pi_name = pi_name
        self._terminated = False

    @property
    def terminated(self) -> bool:
        return self._terminated

    async def __call__(self, messages):
        from autogen_agentchat.messages import StopMessage
        if not messages:
            return None
        last = messages[-1]
        source = getattr(last, "source", None)
        content = getattr(last, "content", "")
        if source == self._pi_name and isinstance(content, str):
            stripped = content.strip()
            if stripped == TERMINATE_KEYWORD:
                self._terminated = True
                return StopMessage(
                    content=f"PI said {TERMINATE_KEYWORD}",
                    source="PITermination",
                )
        return None

    async def reset(self):
        self._terminated = False


_SCREENSHOT_JS = os.path.join(
    os.path.dirname(__file__), "..", "..", "renderer", "gosling-screenshot.js",
)

_SCREENSHOT_LOCK = os.path.join(tempfile.gettempdir(), "gosling_screenshot.lock")

SCREENSHOT_MESSAGE = (
    "I rendered your Gosling spec. Examine the screenshot carefully.\n\n"
    "Check:\n"
    "1. Are data marks (bars, lines, points, arcs, rects) visible? Or just blank axes?\n"
    "2. Does the visualization match what was requested?\n\n"
    "If you see problems, revise the spec and say TERMINATE.\n"
    "If everything looks correct, say TERMINATE.\n\n"
    "Hint: empty axes \u2192 check data URL and field names in data_info.\n\n"
)

# Screenshot message for new agentic schemes (no TERMINATE keyword to avoid
# triggering TextMentionTermination on the task message itself).
SCREENSHOT_TASK_MESSAGE = (
    "Here is the rendered screenshot of the current Gosling spec. "
    "Examine it carefully and compare against the original query.\n\n"
    "Check:\n"
    "1. Are data marks (bars, lines, points, arcs, rects) visible? Or just blank axes?\n"
    "2. Does the visualization match what was requested?\n"
    "3. Are visual elements correct (mark types, colors, overlays)?\n"
    "4. Is the layout appropriate (view arrangement, axes, linking)?\n\n"
    "Hint: empty axes → check data URL and field names.\n\n"
)


def take_screenshot(spec: dict, output_dir: str, max_retries: int = 3) -> str | None:
    """Render a Gosling spec via Puppeteer and return the PNG path, or None on failure.

    Retries up to max_retries times with increasing timeout (60s, 90s, 120s).
    Uses a file lock to serialize Puppeteer across parallel subprocesses.
    """
    os.makedirs(output_dir, exist_ok=True)
    timeouts = [60, 90, 120]

    for attempt in range(max_retries):
        t_start = _time.time()
        print(f"  [screenshot-timing] START attempt={attempt+1}/{max_retries} ts={_time.strftime('%H:%M:%S')} output_dir={output_dir}", file=sys.stderr, flush=True)

        tmpdir = tempfile.mkdtemp(prefix="gosling_ss_")
        input_dir = os.path.join(tmpdir, "input")
        os.makedirs(input_dir)

        spec_path = os.path.join(input_dir, "spec.json")
        with open(spec_path, "w") as f:
            json.dump(spec, f)

        timeout = timeouts[min(attempt, len(timeouts) - 1)]
        try:
            with open(_SCREENSHOT_LOCK, "w") as lock_file:
                t_wait = _time.time()
                fcntl.flock(lock_file, fcntl.LOCK_EX)
                wait_elapsed = _time.time() - t_wait
                if wait_elapsed > 0.1:
                    print(f"  [screenshot-timing] WAITED {wait_elapsed:.1f}s for lock ts={_time.strftime('%H:%M:%S')}", file=sys.stderr, flush=True)
                proc = run_node(["node", _SCREENSHOT_JS, input_dir, output_dir, "png"], timeout)
        except subprocess.TimeoutExpired:
            elapsed = _time.time() - t_start
            print(f"  [screenshot-timing] TIMEOUT attempt={attempt+1}/{max_retries} elapsed={elapsed:.1f}s ts={_time.strftime('%H:%M:%S')}", file=sys.stderr, flush=True)
            if attempt < max_retries - 1:
                _time.sleep(2)
                continue
            return None

        elapsed = _time.time() - t_start
        png_path = os.path.join(output_dir, "spec.png")
        if os.path.exists(png_path):
            print(f"  [screenshot-timing] OK elapsed={elapsed:.1f}s ts={_time.strftime('%H:%M:%S')}", file=sys.stderr, flush=True)
            return png_path

        print(f"  [screenshot-timing] FAIL (no output) attempt={attempt+1}/{max_retries} elapsed={elapsed:.1f}s ts={_time.strftime('%H:%M:%S')}", file=sys.stderr, flush=True)
        # node's own error, so a crash says why
        print(f"  [screenshot-timing] node exit={proc.returncode}: {(proc.stderr or proc.stdout).strip()[-800:]}", file=sys.stderr, flush=True)
        if attempt < max_retries - 1:
            _time.sleep(2)

    return None


def read_render_log(png_path: str | None) -> dict | None:
    """The per-track render log the renderer writes next to the PNG.

    Supplies judge_inputs.render_observed: which tracks mounted, how many rows
    each received, which drew nothing, and any console or request failures.
    Returns None when the metadata file is absent, which is what artifacts rendered
    before the renderer was instrumented will do — the judge's G2 reports
    `complete: false` in that case rather than treating absent evidence as a
    pass.
    """
    if not png_path:
        return None
    meta_path = os.path.splitext(png_path)[0] + ".render.json"
    if not os.path.exists(meta_path):
        return None
    try:
        with open(meta_path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def build_screenshot_message(png_path: str, source: str = "screenshot") -> MultiModalMessage:
    """Build a MultiModalMessage with a rendered screenshot (legacy, contains TERMINATE)."""
    return MultiModalMessage(
        content=[SCREENSHOT_MESSAGE, Image.from_file(Path(png_path))],
        source=source,
    )


def build_screenshot_task(png_path: str, query: str = "",
                          iteration: int = 0, source: str = "screenshot") -> MultiModalMessage:
    """Build a screenshot task message for agentic schemes.

    Does NOT contain TERMINATE keyword (avoids triggering TextMentionTermination
    on the task message itself).
    """
    parts = []
    if iteration == 0 and query:
        parts.append(f"Original query: {query}\n\n")
        parts.append("An initial Gosling spec has been generated and rendered. ")
    else:
        parts.append(f"Screenshot after revision (iteration {iteration + 1}). ")
    parts.append(SCREENSHOT_TASK_MESSAGE)
    text = "".join(parts)
    return MultiModalMessage(
        content=[text, Image.from_file(Path(png_path))],
        source=source,
    )
