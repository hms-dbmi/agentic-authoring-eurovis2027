"""Export runner experiments (experiments/<name>/) as one corpus the judge can read.

The judge reads a corpus folder: manifest.json (one record per artifact) and
data/<id>.json (its spec). A runner experiment keeps its specs inside per-case
files instead, so this writes the same records from them. The runner does one run
per case and scheme, so repeats are separate experiments: the repeat (run_idx) is
the _r<N> in their names, else the n-th is repeat n. They must share an authoring
model; another model is another corpus.

    python -m eval.export_corpus ../experiments/<rep0> ../experiments/<rep1> ../experiments/<rep2> --name <name>
    node authoring/renderer/gosling-screenshot.js ../artifacts/corpora/<name>/input ../artifacts/corpora/<name>/render
    python -m analysis.judge_v2.run --data-dir ../artifacts/corpora/<name> --render-dir ../artifacts/corpora/<name>/render ...

The spec exported is the run's final spec (after harness repairs), the one a run
delivers. Each artifact also carries its authoring trace (the agents' tool calls,
messages, decisions and the simulated user's answers).
The ground-truth spec is left out: the judge is reference-free.
"""

from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import re

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_OUT = os.path.join(_ROOT, "artifacts", "corpora")
# a tool result or message longer than this is cut in the trace (a data catalog runs to pages)
TEXT_MAX = 1500


def _cut(v) -> str:
    s = v if isinstance(v, str) else json.dumps(v)
    return s if len(s) <= TEXT_MAX else s[:TEXT_MAX] + f" … ({len(s)} characters)"


def trace(run: dict) -> list[dict]:
    """The run's authoring steps in time order: {t, round, agent, kind, tool?, text}. A tool
    result is paired with its call (it records only a call id); fixed-pipeline's clarifying
    questions become user answers like the agentic schemes' (they have no time)."""
    out = []
    for blk in run.get("event_log") or []:
        calls = []  # tool names in call order, so each result gets its call's name
        for e in blk.get("events") or []:
            kind, step = e.get("type"), {"t": e.get("t"), "round": blk.get("round"), "agent": e.get("agent") or blk.get("agent")}
            if kind == "tool_call":
                calls.append(e.get("tool"))
                out.append({**step, "kind": "tool_call", "tool": e.get("tool"), "text": _cut(e.get("arguments") or "")})
            elif kind == "tool_result":
                out.append({**step, "kind": "tool_result", "tool": calls.pop(0) if calls else None, "text": _cut(e.get("content") or "")})
            elif kind == "decision":
                text = " ".join(x for x in (e.get("assessment"), e.get("changes"), e.get("notes")) if x)
                out.append({**step, "kind": "decision", "action": e.get("action"), "faults": e.get("faults") or [],
                            "question": e.get("question") or None, "text": _cut(text)})
            elif kind == "user_response":
                out.append({**step, "agent": e.get("asked_by"), "kind": "user", "question": e.get("question"), "text": e.get("answer")})
            elif kind == "message":
                out.append({**step, "kind": "message", "text": _cut(e.get("content") or "")})
            elif kind in ("screenshot", "repairs"):
                text = ", ".join(e.get("rules") or []) if kind == "repairs" else ("rendered" if e.get("success") else "render failed")
                out.append({**step, "agent": "harness", "kind": kind, "text": text})
    for i, c in enumerate(run.get("clarification_history") or []):
        out.append({"t": None, "round": c.get("step", i + 1), "agent": "pipeline", "kind": "user",
                    "question": c.get("question"), "text": c.get("answer")})
    return sorted(out, key=lambda s: (s["t"] is None, s["t"] or 0))


def counts(steps: list[dict]) -> dict:
    """What a run did, for the tables: rounds, tool calls, questions asked, spec updates."""
    return {"rounds": max((s["round"] or 0 for s in steps), default=0),
            "tool_calls": sum(s["kind"] == "tool_call" for s in steps),
            "questions": sum(s["kind"] == "user" for s in steps),
            "updates": sum(s["kind"] == "tool_call" and s.get("tool") == "update_spec" for s in steps)}


def repeat_numbers(exps: list[str]) -> list[int]:
    """Each experiment's repeat: N from "_r<N>" in every folder name (AWS writes one folder
    per case, <time>_<trial>_r<N>_<case>), else its position."""
    found = [re.search(r"_r(\d+)(?:_|$)", os.path.basename(e.rstrip("/"))) for e in exps]
    return [int(m.group(1)) for m in found] if all(found) else list(range(len(exps)))


def export(exp_dirs: str | list[str], out_root: str = DEFAULT_OUT, name: str | None = None) -> str:
    """Write <out_root>/<name>/ from the experiments and return its path. The repeat of
    each comes from repeat_numbers."""
    exps = [os.path.abspath(d) for d in ([exp_dirs] if isinstance(exp_dirs, str) else exp_dirs)]
    configs = []
    for d in exps:
        with open(os.path.join(d, "config.json")) as f:
            configs.append(json.load(f))
    models = {c.get("model") for c in configs}
    if len(models) > 1:
        raise ValueError(f"repeats need one authoring model, got {sorted(map(str, models))}: export each model as its own corpus")
    if len(exps) > 1 and not name:
        raise ValueError("several experiments: give the corpus a --name")
    name = name or os.path.basename(exps[0].rstrip("/"))
    out = os.path.join(out_root, name)
    for sub in ("data", "screenshots", "input"):  # input: bare specs, for the renderer
        os.makedirs(os.path.join(out, sub), exist_ok=True)

    records, next_id = [], 1
    for run_idx, exp in zip(repeat_numbers(exps), exps):
        exp_name = os.path.basename(exp.rstrip("/"))
        for case_path in sorted(glob.glob(os.path.join(exp, "cases", "*.json"))):
            with open(case_path) as f:
                case = json.load(f)
            for scheme, turns in (case.get("schemes") or {}).items():
                turns = [t for t in turns or [] if isinstance(t, dict)]
                final = next((t for t in reversed(turns) if isinstance(t.get("spec"), dict)), None)
                if final is None:
                    continue  # the run failed: nothing to judge
                art_id, next_id = next_id, next_id + 1
                steps = trace(final)
                with open(os.path.join(out, "data", f"{art_id}.json"), "w") as f:
                    json.dump({"spec": final["spec"], "trace": steps}, f)
                with open(os.path.join(out, "input", f"{art_id}.json"), "w") as f:
                    json.dump(final["spec"], f)
                img = final.get("spec_img")
                shot = None
                if isinstance(img, str) and img.startswith("data:image/png;base64,"):
                    shot = f"screenshots/{art_id}.png"
                    with open(os.path.join(out, shot), "wb") as f:
                        f.write(base64.b64decode(img.split(",", 1)[1]))
                # tokens and time over every turn of the run
                usage = {k: sum((t.get("usage") or {}).get(k) or 0 for t in turns)
                         for k in ("input_tokens", "output_tokens", "calls", "cached_input_tokens")}
                records.append({
                    "id": art_id,
                    "key": f"{case['case_id']} (repeat {run_idx})",
                    "case_id": case["case_id"], "scheme": scheme, "run_idx": run_idx,
                    "source_experiment": exp_name,
                    "scenario": case.get("scenario"), "level": case.get("level"), "mode": case.get("mode"),
                    "query": case.get("query"),
                    "usage": usage,
                    "elapsed": round(sum(t.get("elapsed_seconds") or 0 for t in turns), 2),
                    "repairs": [r.get("rule") for r in final.get("repairs") or [] if isinstance(r, dict)],
                    "trace_counts": counts(steps),
                    "spec_img": shot, "has_spec": True,
                })
    first = configs[0]
    manifest = {"exp_name": name, "source_experiments": [os.path.basename(e.rstrip("/")) for e in exps],
                "model": first.get("model"), "created": first.get("created"),
                "git_hash": first.get("git_hash"), "harness_repairs": first.get("harness_repairs"),
                "dataset_version": (first.get("dataset") or {}).get("version"),
                "schemes": first.get("schemes"), "n_records": len(records), "records": records}
    with open(os.path.join(out, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("experiments", nargs="+", help="experiments/<name> folders written by eval/runner.py; repeat N from _r<N> in the names, else the n-th")
    p.add_argument("--name", help="corpus name (needed with several experiments; default the experiment's)")
    p.add_argument("--out", default=DEFAULT_OUT, help=f"corpora folder (default {DEFAULT_OUT})")
    a = p.parse_args()
    out = export(a.experiments, a.out, a.name)
    with open(os.path.join(out, "manifest.json")) as f:
        n = len(json.load(f)["records"])
    print(f"{n} artifacts -> {out}")


if __name__ == "__main__":
    main()
