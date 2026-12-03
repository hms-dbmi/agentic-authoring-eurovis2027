"""Testset preparation: load evaluation datasets into a unified format.

Supports:
- Scenario A (unambiguous): f(Q) vs V — use mode="A"
- Scenario B (ambiguous): f(q + UserProxy(V)) vs V — use mode="B"
- All scenarios (S1, S2, S3) and levels (L1, L2, L3)

Usage:
    from eval.testset import load_testset

    cases = load_testset(level="L1", mode="A")       # S1 queries for Scenario A
    cases = load_testset(level="L1", mode="B")        # S2+S3 queries for Scenario B
    cases = load_testset(scenario="S2", level="L1")   # S2 only
    cases = load_testset()                             # all available
"""

from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass, field
from glob import glob

import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from config import DATASETS_DIR, DATASET_VERSION, GERANIUM_DIR


# ── Data types ───────────────────────────────────────────────────────────────


@dataclass
class ExpectedOutput:
    """What the correct response should be for a turn."""
    type: str  # "spec" | "clarification" | "modification"
    spec: dict | None = None
    soft_eval: bool = False
    eval_note: str | None = None


@dataclass
class Turn:
    """A single turn in an evaluation case."""
    query: str                              # The query to give the agent
    expected: ExpectedOutput
    history: list[dict] | None = None       # For multi-turn: prior (query, spec) pairs


@dataclass
class TestCase:
    """One evaluation case."""
    id: str
    scenario: str       # "S1", "S2", "S3"
    level: str          # "L1", "L2", "L3"
    mode: str           # "A" (unambiguous) or "B" (ambiguous)
    turns: list[Turn]
    data_catalog: str   # filename of the data catalog for this level
    metadata: dict = field(default_factory=dict)


# ── Loader ───────────────────────────────────────────────────────────────────


def _find_query_files(version: str = DATASET_VERSION) -> list[dict]:
    """Discover available Geranium query files and parse their scenario/level.

    Args:
        version: Dataset version to use, e.g. "v1" or "v3". Defaults to config.DATASET_VERSION.
    """
    pattern = os.path.join(DATASETS_DIR, version, f"nli_queries_S*_L*_{version}.json")
    results = []
    for path in sorted(glob(pattern)):
        fname = os.path.basename(path)
        if "data_catalog" in fname:
            continue
        # e.g. nli_queries_S1_L1_v2.json or nli_queries_S2_L2_v2.json
        parts = fname.replace("nli_queries_", "").replace(".json", "").split("_")
        # parts: ['S1', 'L1', 'v2'] or ['S2', 'L2', 'v2']
        scenario = parts[0]  # S1, S2, S3
        level = parts[1]     # L1, L2, L3
        results.append({
            "path": path,
            "scenario": scenario,
            "level": level,
        })
    return results


def _catalog_for_level(level: str, version: str = DATASET_VERSION) -> str:
    """Return the data catalog filename for a given level.

    Args:
        level: "L1", "L2", or "L3".
        version: Dataset version, e.g. "v1" or "v3". Defaults to config.DATASET_VERSION.
    """
    return os.path.join(DATASETS_DIR, version, f"data_catalog_{level}_{version}.json")


def _load_query_file(info: dict, version: str = DATASET_VERSION) -> list[TestCase]:
    """Load one query file into TestCase objects."""
    scenario = info["scenario"]
    level = info["level"]
    _SPECS_DIRS = [
        # corrected references for this version, read before the shared originals
        os.path.join(DATASETS_DIR, version, "specs"),
        os.path.join(DATASETS_DIR, "geranium", "specs"),
        os.path.join(DATASETS_DIR, "gosling-pairs", "specs"),
        os.path.join(DATASETS_DIR, "comparative", "specs"),
    ]
    catalog_name = _catalog_for_level(level, version)

    with open(info["path"]) as f:
        data = json.load(f)

    cases = []
    for spec_id, entries in data.items():
        if not isinstance(entries, list):
            entries = [entries]

        # Load ground truth spec — search across all spec directories
        ground_truth = None
        for specs_dir in _SPECS_DIRS:
            spec_path = os.path.join(specs_dir, f"{spec_id}.json")
            if os.path.exists(spec_path):
                with open(spec_path) as f:
                    ground_truth = json.load(f)
                break

        for i, q_entry in enumerate(entries):
            # Determine mode and query
            if scenario == "S1":
                # S1: query is already unambiguous (= Q)
                mode = "A"
                query = q_entry["query"]
                q_ambiguous = None
                q_unambiguous = q_entry["query"]
            else:
                # S2/S3: query is ambiguous, Q is unambiguous
                mode = "B"
                query = q_entry["query"]  # ambiguous q
                q_ambiguous = q_entry["query"]
                q_unambiguous = q_entry.get("Q", q_entry["query"])

            soft_eval = q_entry.get("soft_eval", False)
            eval_note = q_entry.get("eval_note")

            turn = Turn(
                query=query,
                expected=ExpectedOutput(
                    type="spec",
                    spec=ground_truth,
                    soft_eval=soft_eval,
                    eval_note=eval_note,
                ),
            )

            base_id = f"{spec_id}_q{i}" if len(entries) > 1 else spec_id
            case_id = f"{scenario}_{base_id}"
            case = TestCase(
                id=case_id,
                scenario=scenario,
                level=level,
                mode=mode,
                turns=[turn],
                data_catalog=catalog_name,
                metadata={
                    "spec_id": spec_id,
                    "task": q_entry.get("task"),
                    "authoring_difficulty": q_entry.get("authoring_difficulty"),
                    "datasets": q_entry.get("datasets", []),
                    "q_ambiguous": q_ambiguous,
                    "q_unambiguous": q_unambiguous,
                },
            )
            cases.append(case)

    return cases


# ── Public API ───────────────────────────────────────────────────────────────


def load_testset(
    scenario: str | None = None,
    level: str | None = None,
    mode: str | None = None,
    version: str = DATASET_VERSION,
) -> list[TestCase]:
    """Load evaluation cases, optionally filtering.

    Args:
        scenario: "S1", "S2", "S3" or None for all
        level: "L1", "L2", "L3" or None for all
        mode: "A" (unambiguous, f(Q)) or "B" (ambiguous, f(q+UserProxy)) or None for all
        version: Dataset version, e.g. "v1" or "v3". Defaults to config.DATASET_VERSION.
    """
    files = _find_query_files(version)
    if scenario:
        files = [f for f in files if f["scenario"] == scenario]
    if level:
        files = [f for f in files if f["level"] == level]

    cases = []
    for info in files:
        cases.extend(_load_query_file(info, version))

    if mode:
        cases = [c for c in cases if c.mode == mode]

    return cases


def sample(cases: list[TestCase], n: int, seed: int | None = None) -> list[TestCase]:
    """Randomly sample n cases. Returns all if n >= len(cases)."""
    if n >= len(cases):
        return list(cases)
    rng = random.Random(seed)
    return rng.sample(cases, n)


# ── CLI preview ──────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Preview testset")
    parser.add_argument("--scenario", default=None)
    parser.add_argument("--level", default=None)
    parser.add_argument("--mode", default=None, choices=["A", "B"])
    parser.add_argument("--n", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()

    cases = load_testset(scenario=args.scenario, level=args.level, mode=args.mode)
    if args.n:
        cases = sample(cases, args.n, args.seed)

    print(f"Loaded {len(cases)} cases")
    for c in cases[:10]:
        q = c.turns[0].query
        has_spec = c.turns[0].expected.spec is not None
        soft = " [soft]" if c.turns[0].expected.soft_eval else ""
        print(f"  [{c.mode}|{c.scenario}/{c.level}] {c.id}: {q[:70]}... (spec: {has_spec}{soft})")
    if len(cases) > 10:
        print(f"  ... and {len(cases) - 10} more")
