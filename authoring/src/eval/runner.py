"""Run evaluation experiments: execute schemes on test cases, save results.

Usage:
    # Run all schemes on all cases
    python -m eval.runner '*'

    # All S1 L1 cases
    python -m eval.runner 'S1.L1.*'

    # Specific case
    python -m eval.runner S1.L1.BAR_sw_1_0_s_1_0_oc

    # Multiple patterns, specific schemes, 16 workers
    python -m eval.runner 'S1.L1.*' 'S2.L2.*' --schemes one-shot single-author --workers 16

    # Retry failed case-scheme pairs
    python -m eval.runner --retry experiments/20260329_my_exp

Case patterns use the format: {scenario}.{level}.{spec_id}
  - Each segment supports '*' as wildcard
  - Examples: 'S1.L1.*', 'S1.*.BAR_*', '*.L1.*', '*'
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import config
from config import SCHEMES, MODEL_PRICING, GERANIUM_DIR, DEFAULT_MODEL
from eval.testset import TestCase, load_testset
from authoring.schemes.shared.screenshot import take_screenshot
from authoring.repairs import RULES as REPAIR_RULES, repair as repair_spec


_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_ROOT = os.path.dirname(_SRC)
_PYTHON = os.path.join(_ROOT, ".venv", "bin", "python")
_EXPERIMENTS_DIR = os.path.join(_ROOT, "experiments")

_MAX_RETRIES = 3
_RETRY_DELAYS = [5, 15, 45]  # exponential backoff seconds


def _render_to_data_url(spec: dict) -> str | None:
    """Render a Gosling spec and return as a data URL (base64 PNG), or None on failure."""
    import base64
    import tempfile
    out_dir = tempfile.mkdtemp(prefix="cache_ss_")
    png_path = take_screenshot(spec, out_dir)
    if not png_path:
        return None
    with open(png_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    return f"data:image/png;base64,{b64}"


def log(msg: str = "") -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ── Subprocess code templates ────────────────────────────────────────────────
# Each scheme runs in a subprocess for isolation. The subprocess receives
# a JSON object on argv[1] with keys: queries, data_catalog_path.
# It outputs a JSON array of per-turn result dicts to stdout.

_REDIRECT = """\
import builtins as _bl
_p = _bl.print
_bl.print = lambda *a, **kw: _p(*a, **{**kw, 'file': __import__('sys').stderr})
"""

_SERIALIZE_MESSAGES = """
def _serialize_messages(messages):
    out = []
    for msg in messages:
        source = getattr(msg, 'source', '?')
        content = getattr(msg, 'content', '')
        if isinstance(content, str) and content.strip():
            out.append({'source': source, 'type': 'text', 'content': content})
        elif isinstance(content, list):
            for item in content:
                if hasattr(item, 'name') and hasattr(item, 'arguments'):
                    out.append({'source': source, 'type': 'tool_call', 'name': item.name, 'arguments': item.arguments})
                elif hasattr(item, 'name') and hasattr(item, 'content'):
                    rc = item.content if isinstance(item.content, str) else str(item.content)
                    out.append({'source': source, 'type': 'tool_result', 'name': item.name, 'content': rc})
    return out
"""

# Mode B: UserProxyAgent subprocess helper code.
_USER_PROXY_SETUP = """
from autogen_agentchat.agents import AssistantAgent
from autogen_ext.models.openai import OpenAIChatCompletionClient

_user_proxy_prompt = inp.get("user_proxy_prompt", "")
_user_proxy_client = OpenAIChatCompletionClient(
    model=_rm._MODEL,
    api_key=os.environ.get("OPENAI_API_KEY", ""),
    model_info={"vision": False, "function_calling": True, "json_output": True, "family": "o1"},
)
_user_proxy_agent = AssistantAgent(
    "User",
    description="A genomics researcher who wants a visualization. Ask them questions to clarify what they need. They answer in natural language, not in code or JSON.",
    model_client=_user_proxy_client,
    system_message=_user_proxy_prompt,
)
"""

_AGENTIC_SCHEME_CODE = _REDIRECT + _SERIALIZE_MESSAGES + """
import sys, json, time, asyncio, os
sys.path.insert(0, '.')
sys.path.insert(0, os.path.join('..', '..'))
sys.path.insert(0, os.path.join('..', '..', '..'))
_cm = os.environ.get("EVAL_MODEL")
import run as _rm
if _cm: _rm._MODEL = _cm
from run import run_agents
from schemes.shared.state import PipelineState

async def main():
    inp = json.loads(sys.stdin.read())
    state = PipelineState()
    _pe = os.environ.get("EVAL_PARTIAL_EDIT", "").lower() in ("1", "true", "yes")
    import inspect as _insp
    _accepts_pe = "partial_edit" in _insp.signature(run_agents).parameters
    turns = []
    for query in inp["queries"]:
        t0 = time.time()
        turn = {"type": "spec"}
        try:
            _kwargs = {"query": query, "state": state}
            if _pe and _accepts_pe:
                _kwargs["partial_edit"] = True
            r = await run_agents(**_kwargs)
            turn["spec"] = r.get("gosling_spec")
            turn["messages"] = r.get("messages", [])
            turn["event_log"] = r.get("event_log", [])
            u = r.get("usage", {})
            turn["usage"] = {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0), "calls": u.get("calls", 0), "cached_input_tokens": u.get("cached_input_tokens", 0), "service_tiers": u.get("service_tiers", [])}
        except Exception as e:
            turn["error"] = str(e)
            turn["usage"] = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
        turn["elapsed_seconds"] = round(time.time() - t0, 2)
        turns.append(turn)
    _p(json.dumps(turns))

asyncio.run(main())
"""

_SCHEME_CODE = {
    "one-shot": _REDIRECT + """
import sys, json, time, os
sys.path.insert(0, '.')
sys.path.insert(0, os.path.join('..', '..'))
sys.path.insert(0, os.path.join('..', '..', '..'))
_cm = os.environ.get("EVAL_MODEL")
import run as _rm
if _cm: _rm._MODEL = _cm
from run import run_one_shot, run_one_shot_interactive, reset_usage, get_usage
from schemes.shared.tools import load_catalog

inp = json.loads(sys.stdin.read())
catalog = load_catalog()
_upp = inp.get("user_proxy_prompt")

turns = []
for query in inp["queries"]:
    reset_usage()
    t0 = time.time()
    turn = {"type": "spec"}
    try:
        if _upp:
            r = run_one_shot_interactive(query, catalog, _upp)
        else:
            r = run_one_shot(query, catalog)
        turn["spec"] = r.get("gosling_spec")
        u = r.get("usage", {})
        turn["usage"] = {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0), "calls": u.get("calls", 0), "cached_input_tokens": u.get("cached_input_tokens", 0), "service_tiers": u.get("service_tiers", [])}
        if r.get("clarification_history"):
            turn["clarification_history"] = r["clarification_history"]
    except Exception as e:
        turn["error"] = str(e)
        turn["usage"] = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
    turn["elapsed_seconds"] = round(time.time() - t0, 2)
    turns.append(turn)

_p(json.dumps(turns))
""",

    "fixed-pipeline": _REDIRECT + """
import sys, json, time, os
sys.path.insert(0, '.')
sys.path.insert(0, os.path.join('..', '..'))
sys.path.insert(0, os.path.join('..', '..', '..'))
from config import GERANIUM_DIR
import run as _rm
_cm = os.environ.get("EVAL_MODEL")
if _cm: _rm._MODEL = _cm

from run import run_step1, run_step2, run_step3, run_fixed_pipeline_interactive, _load_catalog, get_usage, reset_usage

inp = json.loads(sys.stdin.read())
catalog_path = inp.get("data_catalog", os.path.join(GERANIUM_DIR, "v1", "data_catalog_L1_v1.json"))
with open(catalog_path) as f:
    catalog = json.load(f)
_upp = inp.get("user_proxy_prompt")

turns = []
for query in inp["queries"]:
    reset_usage()
    t0 = time.time()
    turn = {"type": "spec"}
    try:
        if _upp:
            r = run_fixed_pipeline_interactive(query, catalog, _upp)
            turn["spec"] = r.get("gosling_spec")
            if r.get("clarification_history"):
                turn["clarification_history"] = r["clarification_history"]
        else:
            s1 = run_step1(query, catalog)
            if s1.error:
                turn["error"] = s1.error
            else:
                tracks, errs = [], []
                for i in range(len(s1.fragments)):
                    s2, e = run_step2(query, s1, i, catalog)
                    tracks.append(json.loads(s2.track_spec_json))
                    errs.extend(e)
                if not errs:
                    s3, e = run_step3(query, s1, tracks)
                    turn["spec"] = json.loads(s3.gosling_spec_json)
                    if e: turn["validation_errors"] = e
                else:
                    turn["validation_errors"] = errs
    except Exception as e:
        turn["error"] = str(e)
    u = get_usage()
    turn["usage"] = {"input_tokens": u["input_tokens"], "output_tokens": u["output_tokens"], "calls": u["calls"],
                     "cached_input_tokens": u["cached_input_tokens"], "service_tiers": u["service_tiers"]}
    turn["elapsed_seconds"] = round(time.time() - t0, 2)
    turns.append(turn)

_p(json.dumps(turns))
""",

    # All agentic schemes share the same subprocess template
    "single-author": _AGENTIC_SCHEME_CODE,
    "single-author-pg": _AGENTIC_SCHEME_CODE,
    "multi-author": _AGENTIC_SCHEME_CODE,
    "multi-author-pg": _AGENTIC_SCHEME_CODE,
}

# Mode B: interactive subprocess code (uses eval.interactive_runner)
_INTERACTIVE_CODE_TEMPLATE = _REDIRECT + """
import sys, json, time, asyncio, os
sys.path.insert(0, '.')
sys.path.insert(0, os.path.join('..', '..'))
sys.path.insert(0, os.path.join('..', '..', '..'))

inp = json.loads(sys.stdin.read())
_scheme_type = inp.get("scheme_type", "single-author")
_user_proxy_prompt = inp.get("user_proxy_prompt", "")

_cm = os.environ.get("EVAL_MODEL")
import run as _rm
if _cm: _rm._MODEL = _cm

from eval.interactive_runner import run_interactive_single, run_interactive_multi

async def main():
    turns = []
    for query in inp["queries"]:
        t0 = time.time()
        turn = {"type": "spec"}
        try:
            if _scheme_type in ("single-author", "single-author-pg"):
                r = await run_interactive_single(query, _user_proxy_prompt, model=_rm._MODEL)
            elif _scheme_type in ("multi-author", "multi-author-pg"):
                r = await run_interactive_multi(query, _user_proxy_prompt, model=_rm._MODEL, scheme_type=_scheme_type)
            else:
                raise ValueError(f"Unknown scheme_type for interactive mode: {_scheme_type}")
            turn["spec"] = r.get("gosling_spec")
            turn["messages"] = r.get("messages", [])
            turn["event_log"] = r.get("event_log", [])
            u = r.get("usage", {})
            turn["usage"] = {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0), "calls": u.get("calls", 0), "cached_input_tokens": u.get("cached_input_tokens", 0), "service_tiers": u.get("service_tiers", [])}
        except Exception as e:
            turn["error"] = str(e)
            turn["usage"] = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
        turn["elapsed_seconds"] = round(time.time() - t0, 2)
        turns.append(turn)
    _p(json.dumps(turns))

asyncio.run(main())
"""

# Same code; the scheme's `vanilla` flag sets ONE_SHOT_VANILLA for its prompt.
_SCHEME_CODE["one-shot-vanilla"] = _SCHEME_CODE["one-shot"]


# ── Runner ───────────────────────────────────────────────────────────────────

# Agent-based schemes use the AutoGen interactive runner for Mode B

_AGENT_SCHEMES = {"single-author", "single-author-pg", "multi-author", "multi-author-pg"}


def _without_user(cases: list[TestCase]) -> list[TestCase]:
    """With --no-user, every case runs in Mode A: the author gets the query and no one to ask."""
    if os.environ.get("AUTHORING_NO_USER") != "1":
        return cases
    import dataclasses
    return [dataclasses.replace(c, mode="A") for c in cases]


def _run_scheme(scheme_name: str, case: TestCase, model: str | None = None,
                partial_edit: bool = False) -> list[dict]:
    """Run a scheme on a test case. Returns list of per-turn result dicts."""
    scheme = SCHEMES[scheme_name]

    queries = [turn.query for turn in case.turns]
    inp = {"queries": queries, "data_catalog": case.data_catalog}

    # the vanilla baseline never asks: one call from the query, in every scenario
    if case.mode == "B" and not scheme.get("vanilla"):
        from eval.user_proxy import make_user_proxy_prompt
        gt_spec = case.turns[0].expected.spec
        inp["user_proxy_prompt"] = make_user_proxy_prompt(
            case.metadata, scenario=case.scenario, gt_spec=gt_spec,
        )

        if scheme_name in _AGENT_SCHEMES:
            code = _INTERACTIVE_CODE_TEMPLATE
            inp["scheme_type"] = scheme_name
        else:
            code = _SCHEME_CODE[scheme_name]
    else:
        code = _SCHEME_CODE[scheme_name]

    env = os.environ.copy()
    if model:
        env["EVAL_MODEL"] = model
    env["EVAL_DATA_CATALOG"] = case.data_catalog
    if partial_edit:
        env["EVAL_PARTIAL_EDIT"] = "1"
    if scheme.get("vanilla"):
        env["ONE_SHOT_VANILLA"] = "1"

    try:
        inp_json = json.dumps(inp)
        proc = subprocess.run(
            [_PYTHON, "-c", code],
            cwd=scheme["cwd"],
            capture_output=True, text=True,
            env=env,
            input=inp_json,
        )
        # Renderer timing lines from inside the scheme go to the run log, tagged with the scheme
        for line in (proc.stderr or "").splitlines():
            if "-timing]" in line:
                print(f"  [{scheme_name}]{line}", file=sys.stderr, flush=True)
        if proc.returncode != 0:
            err = proc.stderr[-500:] if proc.stderr else "unknown"
            return [{"type": "spec", "error": f"process failed: {err}",
                     "usage": {"input_tokens": 0, "output_tokens": 0, "calls": 0},
                     "elapsed_seconds": 0}]
        return json.loads(proc.stdout.strip())
    except Exception as e:
        return [{"type": "spec", "error": str(e),
                 "usage": {"input_tokens": 0, "output_tokens": 0, "calls": 0},
                 "elapsed_seconds": 0}]


def _run_scheme_with_retry(scheme_name: str, case: TestCase,
                           model: str | None = None,
                           max_retries: int = _MAX_RETRIES,
                           partial_edit: bool = False) -> list[dict]:
    """Run a scheme with auto-retry on transient failures, then apply the
    harness repairs to its final spec (see _apply_repairs); a vanilla baseline or a bare run gets none."""
    results = _run_scheme_attempts(scheme_name, case, model, max_retries, partial_edit)
    return results if SCHEMES[scheme_name].get("vanilla") or config.bare() else _apply_repairs(results)


def _apply_repairs(turn_results: list[dict] | None) -> list[dict] | None:
    """Deterministic repairs (authoring/repairs.py), applied to EVERY scheme's
    final spec alike, so they are part of the harness rather than of a scheme.
    The spec as authored is kept as `spec_authored` and each repair is logged
    in `repairs`, so which scheme needed what stays measurable."""
    for tr in turn_results or []:
        if isinstance(tr.get("spec"), dict):
            tr["spec_authored"] = tr["spec"]
            tr["spec"], tr["repairs"] = repair_spec(tr["spec"])
    return turn_results


def _run_scheme_attempts(scheme_name: str, case: TestCase, model: str | None,
                         max_retries: int, partial_edit: bool) -> list[dict]:
    last_result = None
    for attempt in range(max_retries):
        result = _run_scheme(scheme_name, case, model, partial_edit=partial_edit)
        last_result = result

        # Success: got a spec or no error
        if result and result[0].get("spec") is not None:
            return result
        if result and not result[0].get("error"):
            return result

        # Don't retry on last attempt
        if attempt >= max_retries - 1:
            break

        delay = _RETRY_DELAYS[min(attempt, len(_RETRY_DELAYS) - 1)]
        err_msg = result[0].get("error", "unknown")[:80] if result else "unknown"
        log(f"    {scheme_name} x {case.id}: attempt {attempt + 1}/{max_retries} failed ({err_msg}), retrying in {delay}s...")
        time.sleep(delay)

    return last_result


def compute_cost(usage: dict, model: str) -> float:
    pricing = MODEL_PRICING.get(model, {"input": 0, "output": 0})
    return (
        usage.get("input_tokens", 0) * pricing["input"] / 1_000_000
        + usage.get("output_tokens", 0) * pricing["output"] / 1_000_000
    )


# ── Experiment ───────────────────────────────────────────────────────────────


def run_experiment(
    cases: list[TestCase],
    scheme_names: list[str],
    model: str = DEFAULT_MODEL,
    name: str | None = None,
    workers: int = 8,
    partial_edit: bool = False,
) -> str:
    """Run an experiment and save results. Returns experiment directory path.

    All (case, scheme) pairs run in parallel up to `workers` concurrency.
    Results are saved incrementally per-case for crash recovery.
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    exp_name = f"{timestamp}_{name}" if name else timestamp
    exp_dir = os.path.join(_EXPERIMENTS_DIR, exp_name)
    cases_dir = os.path.join(exp_dir, "cases")
    os.makedirs(cases_dir, exist_ok=True)

    # Get git hash; an AMI has no .git, so study_ami.py writes it to src/GIT_COMMIT
    try:
        git_hash = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=_ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        try:
            with open(os.path.join(_ROOT, "src", "GIT_COMMIT")) as f:
                git_hash = f.read().strip()
        except OSError:
            git_hash = "unknown"

    # Save config
    exp_config = {
        "name": name or exp_name,
        "created": datetime.now().isoformat(),
        "git_hash": git_hash,
        "model": model,
        "reasoning_effort": config.AUTHORING_REASONING_EFFORT,
        # multi-author schemes run partial edit by default; the flag adds single-author-pg
        "partial_edit": {s: partial_edit or s.startswith("multi-author")
                         for s in scheme_names if s in ("single-author-pg", "multi-author", "multi-author-pg")},
        "schemes": scheme_names,
        # bare: no tuning rules and no repairs (config.bare)
        "bare": config.bare(),
        # no_user: S2/S3 run without the simulated user (--no-user)
        "no_user": os.environ.get("AUTHORING_NO_USER") == "1",
        # harness repairs applied to every scheme's final spec (authoring/repairs.py)
        "harness_repairs": [] if config.bare() else [r.__name__.lstrip("_") for r in REPAIR_RULES],
        "dataset": {
            # v1 and v2 are frozen; v3 is editable, so a v3 query can change between runs
            "version": config.DATASET_VERSION,
            "scenarios": sorted(set(c.scenario for c in cases)),
            "levels": sorted(set(c.level for c in cases)),
            "modes": sorted(set(c.mode for c in cases)),
            "n_cases": len(cases),
        },
    }
    with open(os.path.join(exp_dir, "config.json"), "w") as f:
        json.dump(exp_config, f, indent=2)

    # Pre-create all case files for crash recovery
    for case in cases:
        case_result = {
            "case_id": case.id,
            "scenario": case.scenario,
            "level": case.level,
            "mode": case.mode,
            "query": case.turns[0].query,
            "ground_truth_spec": case.turns[0].expected.spec,
            "soft_eval": case.turns[0].expected.soft_eval,
            "eval_note": case.turns[0].expected.eval_note,
            "metadata": case.metadata,
            "schemes": {},
        }
        case_path = os.path.join(cases_dir, f"{case.id}.json")
        with open(case_path, "w") as f:
            json.dump(case_result, f, indent=2)

    # Build work grid
    work = [(case, sn) for case in cases for sn in scheme_names]
    total = len(work)
    completed = [0]  # mutable for closure
    lock = threading.Lock()
    case_locks = {case.id: threading.Lock() for case in cases}

    log(f"Experiment: {exp_name}")
    pe_str = " | partial_edit=ON" if partial_edit else ""
    log(f"  {len(cases)} cases x {len(scheme_names)} schemes = {total} jobs | {workers} workers | Model: {model}{pe_str}")
    log()

    def run_and_save(case: TestCase, scheme_name: str):
        turn_results = _run_scheme_with_retry(scheme_name, case, model, partial_edit=partial_edit)
        gt_spec = case.turns[0].expected.spec

        # Pre-render final spec and GT spec as data URLs
        for tr in turn_results:
            final_spec = tr.get("spec")
            if final_spec:
                tr["spec_img"] = _render_to_data_url(final_spec)
            if gt_spec and "gt_img" not in tr:
                tr["gt_img"] = _render_to_data_url(gt_spec)

        # Save incrementally (thread-safe per case)
        with case_locks[case.id]:
            case_path = os.path.join(cases_dir, f"{case.id}.json")
            with open(case_path) as f:
                case_result = json.load(f)
            case_result["schemes"][scheme_name] = turn_results
            with open(case_path, "w") as f:
                json.dump(case_result, f, indent=2)

        # Log progress
        with lock:
            completed[0] += 1
            tr0 = turn_results[0] if turn_results else {}
            has_spec = tr0.get("spec") is not None
            has_err = tr0.get("error") is not None
            status = "OK" if has_spec else ("ERR" if has_err else "NO_SPEC")
            usage = tr0.get("usage", {})
            cost = compute_cost(usage, model)
            elapsed = tr0.get("elapsed_seconds", 0)
            sim = tr0.get("metrics", {}).get("cfg_similarity")
            sim_str = f"sim={sim:.3f}" if sim is not None else "sim=---"
            log(f"  [{completed[0]:>{len(str(total))}}/{total}] "
                f"{case.id} x {scheme_name:20s} {status} | "
                f"{usage.get('calls', 0):>2} calls | "
                f"${cost:.4f} | {elapsed:.1f}s | {sim_str}")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_and_save, case, sn): (case, sn)
                   for case, sn in work}
        for future in as_completed(futures):
            exc = future.exception()
            if exc:
                case, sn = futures[future]
                log(f"  UNEXPECTED ERROR: {case.id} x {sn}: {exc}")

    log()

    # Report failures
    failures = _collect_failures(cases_dir, cases, scheme_names)
    if failures:
        log(f"{'='*60}")
        log(f"FAILED: {len(failures)} case-scheme pairs")
        log(f"{'='*60}")
        for case_id, scheme, error in failures:
            log(f"  {case_id} x {scheme}: {error[:80]}")
        log(f"\nTo retry:")
        log(f"  python -m eval.runner --retry {exp_dir}")
        log()

    log(f"Experiment saved: {exp_dir}")
    return exp_dir


def _collect_failures(cases_dir: str, cases: list[TestCase], scheme_names: list[str]):
    """Collect (case_id, scheme, error) tuples for all failed case-scheme pairs."""
    failures = []
    for case in cases:
        path = os.path.join(cases_dir, f"{case.id}.json")
        if not os.path.exists(path):
            for sn in scheme_names:
                failures.append((case.id, sn, "case file missing"))
            continue
        with open(path) as f:
            data = json.load(f)
        for sn in scheme_names:
            turns = data.get("schemes", {}).get(sn, [])
            if not turns:
                failures.append((case.id, sn, "no results"))
                continue
            for tr in turns:
                if tr.get("error"):
                    failures.append((case.id, sn, tr["error"]))
                elif tr.get("spec") is None:
                    failures.append((case.id, sn, "no spec produced"))
    return failures


def retry_experiment(exp_dir: str, model: str = DEFAULT_MODEL, workers: int = 8):
    """Re-run only failed case-scheme pairs in an existing experiment."""
    config_path = os.path.join(exp_dir, "config.json")
    with open(config_path) as f:
        config = json.load(f)

    scheme_names = config["schemes"]
    if config.get("bare"):
        os.environ["AUTHORING_BARE"] = "1"
    if config.get("no_user"):
        os.environ["AUTHORING_NO_USER"] = "1"
    cases_dir = os.path.join(exp_dir, "cases")

    # Load all test cases and filter to ones in this experiment
    all_cases = load_testset()
    case_ids_in_exp = {
        os.path.splitext(f)[0] for f in os.listdir(cases_dir) if f.endswith(".json")
    }
    cases = _without_user([c for c in all_cases if c.id in case_ids_in_exp])

    failures = _collect_failures(cases_dir, cases, scheme_names)
    if not failures:
        log("No failures to retry.")
        return

    # Build work list from failures
    case_map = {c.id: c for c in cases}
    work = []
    for case_id, scheme, error in failures:
        case = case_map.get(case_id)
        if case and (case, scheme) not in work:
            work.append((case, scheme))

    total = len(work)
    completed = [0]
    lock = threading.Lock()
    case_locks = {case_id: threading.Lock() for case_id in case_ids_in_exp}

    log(f"Retrying {total} failed case-scheme pairs with {workers} workers")
    log()

    def run_and_save(case: TestCase, scheme_name: str):
        turn_results = _run_scheme_with_retry(scheme_name, case, model)
        gt_spec = case.turns[0].expected.spec

        # Pre-render final spec and GT spec as data URLs
        for tr in turn_results:
            final_spec = tr.get("spec")
            if final_spec:
                tr["spec_img"] = _render_to_data_url(final_spec)
            if gt_spec and "gt_img" not in tr:
                tr["gt_img"] = _render_to_data_url(gt_spec)

        with case_locks[case.id]:
            case_path = os.path.join(cases_dir, f"{case.id}.json")
            with open(case_path) as f:
                case_result = json.load(f)
            case_result["schemes"][scheme_name] = turn_results
            with open(case_path, "w") as f:
                json.dump(case_result, f, indent=2)

        with lock:
            completed[0] += 1
            tr0 = turn_results[0] if turn_results else {}
            status = "OK" if tr0.get("spec") else ("ERR" if tr0.get("error") else "NO_SPEC")
            cost = compute_cost(tr0.get("usage", {}), model)
            log(f"  [{completed[0]}/{total}] {case.id} x {scheme_name:20s} {status} | ${cost:.4f}")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_and_save, case, sn): (case, sn)
                   for case, sn in work}
        for future in as_completed(futures):
            exc = future.exception()
            if exc:
                case, sn = futures[future]
                log(f"  UNEXPECTED ERROR: {case.id} x {sn}: {exc}")

    # Check remaining failures
    remaining = _collect_failures(cases_dir, cases, scheme_names)
    if remaining:
        log(f"\nStill {len(remaining)} failures remaining. Run --retry again if needed.")
    else:
        log(f"\nAll failures resolved!")


# ── CLI ──────────────────────────────────────────────────────────────────────


def _match_case(case: TestCase, pattern: str) -> bool:
    """Check if a case matches a pattern like 'S1.L1.*' or 'S1.L1.BAR_sw_1_0_s_1_0_oc'."""
    import fnmatch
    if pattern == "*":
        return True
    parts = pattern.split(".")
    if len(parts) == 1:
        return fnmatch.fnmatch(case.metadata.get("spec_id", ""), parts[0])
    if len(parts) == 2:
        s_pat, l_pat = parts
        return (fnmatch.fnmatch(case.scenario, s_pat)
                and fnmatch.fnmatch(case.level, l_pat))
    if len(parts) == 3:
        s_pat, l_pat, spec_pat = parts
        return (fnmatch.fnmatch(case.scenario, s_pat)
                and fnmatch.fnmatch(case.level, l_pat)
                and fnmatch.fnmatch(case.metadata.get("spec_id", ""), spec_pat))
    return False


def _filter_cases(cases: list[TestCase], patterns: list[str]) -> list[TestCase]:
    """Filter cases by one or more patterns. A case is included if it matches ANY pattern."""
    return [c for c in cases if any(_match_case(c, p) for p in patterns)]


def main():
    parser = argparse.ArgumentParser(
        description="Run evaluation experiment",
        epilog=(
            "Case patterns: {scenario}.{level}.{spec_id}, each segment supports '*' wildcard.\n"
            "  Examples: 'S1.L1.*'  'S1.*.BAR_*'  '*.L1.*'  '*' (all cases)\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("cases", nargs="*", default=["*"],
                        help="Case patterns (default: '*' = all)")
    parser.add_argument("--schemes", nargs="*", default=None,
                        help="Schemes to run (default: all). Available: " + ", ".join(SCHEMES.keys()))
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help=f"Model to use (default: {DEFAULT_MODEL})")
    parser.add_argument("--name", default=None, help="Experiment name")
    parser.add_argument("--workers", type=int, default=8,
                        help="Max parallel workers (default: 8)")
    parser.add_argument("--partial-edit", action="store_true", default=False,
                        help="Enable partial edit mode (agents edit only their domain)")
    parser.add_argument("--bare", action="store_true", default=False,
                        help="Bare condition: no tuning rules (kb/genomics_tuning.md) and no harness repairs")
    parser.add_argument("--no-user", action="store_true", default=False,
                        help="No simulated user: S2/S3 cases run in Mode A, from the query alone (the value of clarifying)")
    parser.add_argument("--retry", default=None, metavar="EXP_DIR",
                        help="Retry failed case-scheme pairs in an existing experiment")
    args = parser.parse_args()
    if args.bare:
        os.environ["AUTHORING_BARE"] = "1"  # read by config.bare(), here and in the scheme subprocesses
    if args.no_user:
        os.environ["AUTHORING_NO_USER"] = "1"  # recorded in config.json, applied by _without_user

    if args.retry:
        retry_experiment(args.retry, model=args.model, workers=args.workers)
        return

    all_cases = load_testset()
    cases = _without_user(_filter_cases(all_cases, args.cases))
    if not cases:
        print(f"No cases matching patterns: {args.cases}")
        print(f"Total available cases: {len(all_cases)}")
        sys.exit(1)

    scheme_names = args.schemes if args.schemes else list(SCHEMES.keys())
    invalid = [s for s in scheme_names if s not in SCHEMES]
    if invalid:
        print(f"Unknown schemes: {invalid}")
        print(f"Available: {', '.join(SCHEMES.keys())}")
        sys.exit(1)

    run_experiment(
        cases=cases,
        scheme_names=scheme_names,
        model=args.model,
        name=args.name,
        workers=args.workers,
        partial_edit=args.partial_edit,
    )


if __name__ == "__main__":
    main()
