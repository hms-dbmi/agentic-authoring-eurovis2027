"""CLI: score a set of artifacts and store the results.

    # inputs and gates only, no model, no key needed
    python -m analysis.judge_v2.run --data-dir <corpus> --render-dir <corpus>/render --case BAR_sw_1_0_s_1_0_oc --run 0 --dry-run

    # the same artifacts, scored
    python -m analysis.judge_v2.run --data-dir <corpus> --render-dir <corpus>/render --case BAR_sw_1_0_s_1_0_oc --run 0

<corpus> is a folder written by eval.export_corpus (manifest.json + data/).

Writes one JSON per artifact plus a summary, under
`artifacts/judge_v2_runs/<name>/`. Nothing is overwritten: a run whose name
already exists is refused, so a re-run cannot silently replace results you have
already read.
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import re as _re
import json
import os
import sys

import config
from . import judge, live, rubric, schema

DEFAULT_OUT_ROOT = os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "artifacts", "judge_v2_runs")

SCHEME_ORDER = ["one-shot-vanilla", "one-shot", "fixed-pipeline", "single-author", "single-author-pg",
                "multi-author", "multi-author-pg"]


def _rubric_hash() -> str:
    import hashlib
    with open(rubric.RUBRIC_PATH, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


DATE_PREFIX = _re.compile(r"^\d{2}-\d{2}-\d{2}_")


def _dated_name(name: str, out_root: str) -> str:
    """`YY-MM-DD_<name>`, with `_v2`, `_v3` ... when that day already has one.

    The date leads so a directory listing sorts chronologically, and the version
    suffix is only added when it is actually needed — a first run of the day is
    plain `25-09-04_strict-gate`, not `_v1`, because a lone `_v1` implies a `_v2`
    that may never exist.

    A name that already begins with a date is used verbatim, so an explicit name
    is never rewritten.
    """
    if DATE_PREFIX.match(name):
        base = name
    else:
        base = f"{_dt.date.today().strftime('%y-%m-%d')}_{name}"
    if not os.path.exists(os.path.join(out_root, base)):
        return base
    n = 2
    while os.path.exists(os.path.join(out_root, f"{base}_v{n}")):
        n += 1
    return f"{base}_v{n}"


def load_manifest(data_dir: str) -> list[dict]:
    with open(os.path.join(data_dir, "manifest.json")) as f:
        return json.load(f)["records"]


def spec_id_of(rec: dict) -> str:
    """The manifest carries `case_id` as `<scenario>_<spec_id>` and no spec_id of
    its own; recover it."""
    case_id, scenario = rec.get("case_id") or "", rec.get("scenario") or ""
    prefix = f"{scenario}_"
    return case_id[len(prefix):] if scenario and case_id.startswith(prefix) else case_id


def select(records: list[dict], case: str | None, run_idx: int | None,
           ids: list[int] | None, scenarios: list[str] | None,
           tuning: bool = False) -> list[dict]:
    out = records
    if tuning:
        out = [r for r in out if spec_id_of(r) in config.TUNING_SPECS]
    if ids:
        want = set(ids)
        return [r for r in out if r["id"] in want]
    if case:
        out = [r for r in out if case in r.get("case_id", "")]
    if run_idx is not None:
        out = [r for r in out if r.get("run_idx") == run_idx]
    if scenarios:
        out = [r for r in out if r.get("scenario") in scenarios]
    return sorted(out, key=lambda r: (
        r.get("scenario", ""),
        SCHEME_ORDER.index(r["scheme"]) if r["scheme"] in SCHEME_ORDER else 99,
        r.get("run_idx", 0),
    ))


def load_render(render_dir: str | None, rec: dict) -> dict | None:
    """The render metadata for an artifact, if one was produced.

    Returns None when absent, which G2 reports as `unknown` rather than as a
    pass — absence of render evidence is not evidence of rendering.
    """
    if not render_dir:
        return None
    p = os.path.join(render_dir, f"{rec['id']}.render.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return None


def screenshot_for(rec: dict, render_dir: str | None, corpus_png: str | None):
    """The image to score, preferring the render pass over the corpus.

    The corpus screenshots were captured by the ORIGINAL harness: a fixed 5s
    settle, on puppeteer 13.7 whose WebGL was broken. Some are mid-fetch and
    read as an empty chart — id 500's data arrives at ~3s and its corpus image
    shows none of it. Every wait improvement since is worthless if scoring still
    reads those, so a render-dir image wins when present, and which one was used
    is recorded per artifact.
    """
    if render_dir:
        p = os.path.join(render_dir, f"{rec['id']}.png")
        if os.path.exists(p):
            return p, "render_dir"
    return corpus_png, ("corpus" if corpus_png else None)


def load_artifact(data_dir: str, rec: dict) -> tuple[dict | None, str | None]:
    """The generated spec and the screenshot path. Never the ground truth: the
    rubric is reference-free by principle 1, and reading gt_spec here would make
    it available to a future edit by accident."""
    path = os.path.join(data_dir, "data", f"{rec['id']}.json")
    if not os.path.exists(path):
        return None, None
    with open(path) as f:
        spec = json.load(f).get("spec")
    png = rec.get("spec_img")
    png_path = os.path.join(data_dir, png) if png else None
    return spec, (png_path if png_path and os.path.exists(png_path) else None)


def _client(model: str):
    try:
        from dotenv import load_dotenv
    except ImportError as e:  # pragma: no cover
        sys.exit(f"missing dependency: {e}. Use --dry-run to skip the model.")
    load_dotenv(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".env"))
    claude = config.is_claude_model(model)
    if not (config.claude_api_key() if claude else os.getenv("OPENAI_API_KEY")):
        sys.exit(f"{'ANTHROPIC_API_KEY' if claude else 'OPENAI_API_KEY'} not set. "
                 "Use --dry-run to skip the model.")
    return judge.client_for(model)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--case", help="substring of case_id, e.g. BAR_sw_1_0_s_1_0_oc")
    p.add_argument("--run", type=int, dest="run_idx", help="restrict to one run index")
    p.add_argument("--ids", help="comma-separated artifact ids, overrides --case")
    p.add_argument("--scenario", action="append", dest="scenarios",
                   help="restrict to S1/S2/S3; repeatable")
    p.add_argument("--dry-run", action="store_true",
                   help="compute inputs and gates only; no model call, no key")
    p.add_argument("--model", default=judge.DEFAULT_MODEL)
    p.add_argument("--effort", help="reasoning effort for the judge model (none/low/medium/high); default: config.JUDGE_REASONING_EFFORT, else the model's own")
    p.add_argument("--data-dir", required=True,
                   help="corpus folder written by eval.export_corpus (manifest.json + data/)")
    p.add_argument("--name",
                   help="short descriptive name, e.g. strict-gate. Prefixed with "
                        "the date as YY-MM-DD_<name>, and suffixed _v2, _v3 ... "
                        "if that combination already exists. Pass a name that "
                        "already carries a date to use it verbatim.")
    p.add_argument("--purpose", help="one line on why this scoring exists, stored "
                                     "with it and shown in the browser. Without "
                                     "it a scoring is just a name and a date, and "
                                     "six months later that is not enough.")
    p.add_argument("--out-root", default=DEFAULT_OUT_ROOT)
    p.add_argument("--render-dir",
                   help="directory of <id>.render.json metadata files from the "
                        "renderer. Supplies judge_inputs.render_observed, which "
                        "completes G2: without it the render half of the gate is "
                        "reported as unknown and cannot fail.")
    p.add_argument("--max-evidence", type=int,
                   help="cap evidence items per dimension (default "
                        f"{schema.EVIDENCE_MAX_ITEMS}, a runaway guard). 2 is the "
                        "earlier cap, for the ablation measuring whether "
                        "the cap moves levels.")
    p.add_argument("--reasoning", action="store_true",
                   help="add a free-text `reasoning` field before `evidence` in "
                        "every dimension: the prose ablation (does v1-style prose "
                        "move levels, or only transcribe them?)")
    p.add_argument("--deferred", action="store_true",
                   help="add a `deferred` list to every dimension for observations another "
                        "dimension owns: the deferral experiment (do leaked notes move there, "
                        "and do levels stay put?)")
    p.add_argument("--live", action="store_true",
                   help="run the live interaction checks (brush, zoom conditions) in a "
                        "browser; their verdict decides whether those work (~10 s per spec)")
    p.add_argument("--no-screenshot", action="store_true",
                   help="withhold the screenshot, to isolate what it contributes")
    p.add_argument("--claude-per-dimension", action="store_true",
                   help="Claude judges in one strict call per dimension instead of one call "
                        "with the schema in the prompt")
    p.add_argument("--tuning", action="store_true",
                   help="only artifacts of the tuning specs (config.TUNING_SPECS)")
    a = p.parse_args(argv)
    if a.claude_per_dimension:
        config.CLAUDE_JUDGE_ONE_CALL = False
    if a.effort:
        config.JUDGE_REASONING_EFFORT = a.effort
    if a.reasoning:
        schema.REASONING = True
    if a.deferred:
        schema.DEFERRED = True
    if a.max_evidence:
        # module global, read by both the schema and the prompt at call time
        schema.EVIDENCE_MAX_ITEMS = a.max_evidence

    records = load_manifest(a.data_dir)
    ids = [int(x) for x in a.ids.split(",")] if a.ids else None
    chosen = select(records, a.case, a.run_idx, ids, a.scenarios, a.tuning)
    if not chosen:
        sys.exit("no artifacts matched")

    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = a.name or f"{stamp}_{'dry' if a.dry_run else a.model}"
    if a.tuning:
        name = f"{name}_tuning" if a.name is None else name
    name = _dated_name(name, a.out_root)
    out_dir = os.path.abspath(os.path.join(a.out_root, name))
    os.makedirs(out_dir)
    print(f"scoring: {name}")

    client = None if a.dry_run else _client(a.model)
    if a.tuning:
        print(f"tuning specs only ({len({spec_id_of(r) for r in chosen})} specs)")
    print(f"{len(chosen)} artifacts -> {out_dir}"
          f"{'  (dry run)' if a.dry_run else f'  model={a.model}'}")

    rows, n_gate, n_prob = [], 0, 0
    # summed schema.citation_stats: how far each dimension cites outside its
    # own facts, and how many '-' notes cite nothing (see schema.advisories)
    citations: dict[str, dict[str, int]] = {}
    for rec in chosen:
        spec, corpus_png = load_artifact(a.data_dir, rec)
        png, png_source = screenshot_for(rec, a.render_dir, corpus_png)
        if spec is None:
            print(f"  id={rec['id']}: no spec, skipped")
            continue
        res = judge.score(
            spec, rec.get("query") or "",
            png_path=None if a.no_screenshot else png,
            task=None, render_observed=load_render(a.render_dir, rec),
            interaction_observed=live.observe(spec) if a.live else None,
            client=client, model=a.model,
        )
        with open(os.path.join(out_dir, f"{rec['id']}.json"), "w") as f:
            json.dump({
                "id": rec["id"], "case_id": rec.get("case_id"),
                "spec_id": spec_id_of(rec),
                "tuning": spec_id_of(rec) in config.TUNING_SPECS,
                "scenario": rec.get("scenario"), "level": rec.get("level"),
                "scheme": rec.get("scheme"), "run_idx": rec.get("run_idx"),
                "query": rec.get("query"),
                "screenshot_used": bool(png) and not a.no_screenshot,
                "screenshot_source": None if a.no_screenshot else png_source,
                "result": res,
            }, f, indent=1, default=str)

        g = res["gates"]
        n_gate += bool(g["gate"])
        n_prob += bool(res["problems"])
        row = {
            "id": rec["id"], "spec_id": spec_id_of(rec),
            "tuning": spec_id_of(rec) in config.TUNING_SPECS,
            "level": rec.get("level"), "scenario": rec.get("scenario"),
            "scheme": rec.get("scheme"), "run_idx": rec.get("run_idx"),
            "gate": int(bool(g["gate"])),
            "g1": int(bool(g["G1_schema_valid"]["pass"])),
            "g2": int(bool(g["G2_renders_from_provided_data"]["pass"])),
            "evidence_complete": int(bool(g["evidence_complete"])),
            "screenshot_available": int(bool(res.get("screenshot_available"))),
            "screenshot_source": png_source or "",
            "not_scorable_reason": res.get("not_scorable_reason") or "",
            "g2_causes": "|".join(sorted({f.get("cause", "")
                                          for f in g["G2_renders_from_provided_data"]["failures"]})),
            "composite": res["composite"],
            "n_faults": len(res.get("faults") or []),
            "dimension_mean": res.get("dimension_mean"),
            "n_problems": len(res["problems"]),
            "n_advisories": len(res.get("advisories") or []),
        }
        for dim in rubric.dimensions():
            got = (res["dimensions"] or {}).get(dim)
            row[dim] = got["level"] if isinstance(got, dict) else (
                len(got) if isinstance(got, list) else None)
        rows.append(row)
        for dim, c in schema.citation_stats(res.get("dimensions") or {},
                                            rubric.judged_dimensions()).items():
            tot = citations.setdefault(dim, {k: 0 for k in c})
            for k, v in c.items():
                tot[k] += v
        adv = len(res.get("advisories") or [])
        print(f"  id={rec['id']:5d} {rec.get('scenario')} {rec['scheme']:17s} "
              f"gate={'ok ' if g['gate'] else 'FAIL'} "
              f"{'[no screenshot] ' if res.get('not_scorable_reason') == 'no_screenshot' else ''}"
              f"composite={res['composite']} problems={len(res['problems'])}"
              f"{f' advisories={adv}' if adv else ''}")

    with open(os.path.join(out_dir, "summary.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    with open(os.path.join(out_dir, "run.json"), "w") as f:
        json.dump({
            "created": stamp,
            "argv": sys.argv[1:] if argv is None else argv,
            "model": None if a.dry_run else a.model,
            "reasoning_effort": None if a.dry_run else config.JUDGE_REASONING_EFFORT,
            "dry_run": a.dry_run,
            "n_artifacts": len(rows),
            "n_gate_pass": n_gate,
            "n_with_problems": n_prob,
            "screenshot_withheld": a.no_screenshot,
            "max_evidence": schema.EVIDENCE_MAX_ITEMS,
            "reasoning": schema.REASONING,
            "citations": citations,
            "render_dir": os.path.abspath(a.render_dir) if a.render_dir else None,
            # the corpus the artifacts were authored in (manifest.json + data/), so the
            # page can show which authoring run they came from
            "data_dir": os.path.abspath(a.data_dir),
            "purpose": a.purpose,
            "tuning_only": a.tuning,
            "claude_one_call": config.CLAUDE_JUDGE_ONE_CALL,
            "n_specs": len({spec_id_of(r) for r in chosen}),
            # so a later reader knows which rubric produced these numbers
            "dimensions": list(rubric.dimensions()),
            "rubric_path": os.path.abspath(rubric.RUBRIC_PATH),
            # so two runs scored against different rubric versions are
            # distinguishable after the fact
            "rubric_sha256": _rubric_hash(),
        }, f, indent=1)

    print(f"\ngate pass {n_gate}/{len(rows)}   "
          f"responses with problems {n_prob}/{len(rows)}")
    print(f"wrote {out_dir}/summary.csv")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
