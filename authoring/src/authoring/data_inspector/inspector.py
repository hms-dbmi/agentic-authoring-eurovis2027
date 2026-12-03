"""Unified tool1/tool2 interface for data inspection.

tool1 = inspect_dataset(catalog_id)
    -> Returns instructions on how to query the dataset + auto-sample

tool2 = query_dataset(code)
    -> Runs Python code in a throwaway Docker container (sandbox.py), with a timeout
"""

from __future__ import annotations

import json
import os
import subprocess

from config import DATASET_VERSION, DATASET_VERSION_DIR
from data_inspector import sandbox
from data_inspector.handlers import get_handler

_MAX_OUTPUT = 20_000

# ---------------------------------------------------------------------------
# Catalog loading
# ---------------------------------------------------------------------------

def load_level_catalog(level: str = "L3") -> list[dict]:
    """Load the data catalog for a level. Default L3 (superset of all datasets)."""
    path = os.path.join(DATASET_VERSION_DIR, f"data_catalog_{level}_{DATASET_VERSION}.json")
    with open(path) as f:
        return json.load(f)


def _find_entry(catalog_id: str, catalog: list[dict] | None = None) -> dict:
    """Find a catalog entry by id or name."""
    if catalog is None:
        catalog = load_level_catalog()
    for entry in catalog:
        if entry.get("id") == catalog_id or entry.get("name") == catalog_id:
            return entry
    raise KeyError(f"No dataset with id or name '{catalog_id}' in catalog.")


# ---------------------------------------------------------------------------
# tool1: inspect_dataset
# ---------------------------------------------------------------------------

def inspect_dataset(catalog_id: str, auto_sample: bool = True) -> str:
    """tool1: Given a catalog ID (or name), return instructions for querying
    the dataset + optionally an auto-generated data sample.

    Returns a string with:
    1. Dataset metadata
    2. Instructions for using query_dataset (tool2)
    3. (if auto_sample) A quick sample of actual data
    """
    entry = _find_entry(catalog_id)
    handler = get_handler(entry["type"])

    parts = []

    # Header
    parts.append(f"=== {entry.get('name', catalog_id)} ===")
    parts.append(f"Catalog ID: {entry.get('id')}")
    parts.append(f"Type: {entry['type']}")
    parts.append("")

    # Instructions
    parts.append(handler.get_instructions(entry))

    # Auto-sample
    if auto_sample:
        parts.append("=== Auto-sample (actual data) ===")
        parts.append(handler.sample(entry))

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# tool2: query_dataset
# ---------------------------------------------------------------------------

def query_dataset(code: str, timeout: int = 30) -> str:
    """tool2: run Python code against the data in a throwaway container (sandbox.py,
    query_runner.py) and return its stdout + stderr. Pre-imported: pd, np, requests,
    json, base64, io, pyBigWig, pysam. Killed after `timeout` seconds; it reaches only
    the catalog's data hosts and cannot run programs, install packages or keep files."""
    try:
        done = sandbox.run(code, timeout)
    except subprocess.TimeoutExpired:
        return f"(Stopped after {timeout} s. Query a smaller part of the data.)"
    result = done.stdout + (f"\n--- STDERR ---\n{done.stderr}" if done.stderr else "")
    if not result.strip():
        return "(No output. Make sure your code uses print() to display results.)"
    if len(result) > _MAX_OUTPUT:
        return result[:_MAX_OUTPUT] + f"\n(Output cut at {_MAX_OUTPUT:,} characters.)"
    return result
