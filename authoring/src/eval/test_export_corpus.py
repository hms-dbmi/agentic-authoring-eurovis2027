"""Runner experiments exported as a corpus read back through the judge's own loaders.
Run: python -m eval.test_export_corpus"""

import json
import os
import tempfile

from analysis.judge_v2.run import load_artifact, load_manifest
from eval.export_corpus import export

SPEC = {"tracks": [{"mark": "bar"}]}
LOG = [{"agent": "GoslingAuthor", "round": 1, "events": [
    {"t": 1.0, "type": "tool_call", "agent": "GoslingAuthor", "tool": "get_data_catalog", "arguments": "{}"},
    {"t": 1.5, "type": "tool_result", "agent": "GoslingAuthor", "tool": "call_x", "content": "x" * 5000},
    {"t": 2.0, "type": "decision", "agent": "GoslingAuthor", "assessment": "samples unclear", "action": "ASK_USER",
     "question": "Which samples?"}]},
    {"agent": "User", "round": 2, "events": [
        {"t": 3.0, "type": "user_response", "question": "Which samples?", "answer": "All four.", "asked_by": "GoslingAuthor"}]},
    {"agent": "GoslingAuthor", "round": 2, "events": [
        {"t": 4.0, "type": "tool_call", "agent": "GoslingAuthor", "tool": "update_spec", "arguments": "{}"}]}]


def experiment(tmp, name, model="gpt-6.1-sol"):
    exp = os.path.join(tmp, name)
    os.makedirs(os.path.join(exp, "cases"))
    with open(os.path.join(exp, "config.json"), "w") as f:
        json.dump({"name": name, "model": model, "created": "2026-10-23", "dataset": {"version": "v3"}}, f)
    case = {"case_id": "S1_BAR_x", "scenario": "S1", "level": "L1", "mode": "A", "query": "a bar chart",
            "ground_truth_spec": {"must": "not be exported"},
            "schemes": {"single-author": [{"spec": SPEC, "event_log": LOG, "elapsed_seconds": 3.5,
                                           "usage": {"input_tokens": 10, "output_tokens": 2, "calls": 1}}],
                        "fixed-pipeline": [{"spec": SPEC, "clarification_history": [{"step": 1, "question": "Which file?", "answer": "Resgen."}]}],
                        "one-shot": [{"spec": None}]}}  # a failed run: skipped
    with open(os.path.join(exp, "cases", "S1_BAR_x.json"), "w") as f:
        json.dump(case, f)
    return exp


def test_export_reads_back():
    with tempfile.TemporaryDirectory() as tmp:
        exps = [experiment(tmp, f"rep{i}") for i in range(3)]
        out = export(exps, os.path.join(tmp, "corpora"), "tiny")
        recs = load_manifest(out)
        # three experiments are repeats 0, 1, 2 of each scheme that delivered a spec
        assert sorted((r["scheme"], r["run_idx"]) for r in recs) == [(s, i) for s in ("fixed-pipeline", "single-author") for i in range(3)], recs
        r = next(x for x in recs if x["scheme"] == "single-author" and x["run_idx"] == 1)
        assert (r["case_id"], r["level"], r["elapsed"], r["source_experiment"]) == ("S1_BAR_x", "L1", 3.5, "rep1"), r
        assert r["trace_counts"] == {"rounds": 2, "tool_calls": 2, "questions": 1, "updates": 1}, r["trace_counts"]
        got, _ = load_artifact(out, r)
        assert got == SPEC
        with open(os.path.join(out, "data", f"{r['id']}.json")) as f:
            steps = json.load(f)["trace"]
        # the result is named after its call, cut, and the steps are in time order
        assert [s["kind"] for s in steps] == ["tool_call", "tool_result", "decision", "user", "tool_call"], steps
        assert steps[1]["tool"] == "get_data_catalog" and steps[1]["text"].endswith("(5000 characters)")
        fp = next(x for x in recs if x["scheme"] == "fixed-pipeline")
        assert fp["trace_counts"]["questions"] == 1
        with open(os.path.join(out, "manifest.json")) as f:
            m = json.load(f)
        assert m["dataset_version"] == "v3" and m["source_experiments"] == ["rep0", "rep1", "rep2"]
        assert "not be exported" not in open(os.path.join(out, "data", f"{r['id']}.json")).read()
        # another authoring model is another corpus
        try:
            export([exps[0], experiment(tmp, "luna", "gpt-6-luna")], os.path.join(tmp, "corpora"), "mixed")
            raise AssertionError("mixed models exported")
        except ValueError:
            pass


if __name__ == "__main__":
    test_export_reads_back()
    print("ok")
