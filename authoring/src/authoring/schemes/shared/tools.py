"""Shared tool factory for all agent-based schemes.

New architecture: all agents edit a single Gosling spec.
The screenshot is the primary feedback; validate_spec runs Gosling's own validator.

Usage:
    from schemes.shared.tools import make_tools, T_AUTHOR, T_QDA, ...
    tools = make_tools(state, tool_set=T_AUTHOR)
"""

from __future__ import annotations

import json
import os
import sys

from autogen_core.tools import FunctionTool

from schemes.shared.state import PipelineState

# ── Path setup ───────────────────────────────────────────────────────────────

_AUTHORING = os.path.join(os.path.dirname(__file__), "..", "..")
_SRC = os.path.join(_AUTHORING, "..")
sys.path.insert(0, _AUTHORING)  # for schemes., data_inspector.
sys.path.insert(0, _SRC)  # for config, eval., analysis.
from config import GERANIUM_DIR

from config import DATASET_VERSION, DATASET_VERSION_DIR
_CATALOG_PATH = os.environ.get(
    "EVAL_DATA_CATALOG",
    os.path.join(DATASET_VERSION_DIR, f"data_catalog_L2_{DATASET_VERSION}.json"),
)


# ── Tool set constants ──────────────────────────────────────────────────────

# Single-author: all tools
T_AUTHOR = {
    "get_data_catalog", "update_spec",
    "validate_spec", "inspect_data", "query_data",
}

# Multi-author: per-agent tool sets
T_QDA = {
    "get_data_catalog", "update_spec",
    "inspect_data", "query_data", "validate_spec",
}
T_VEC = {"update_spec", "validate_spec"}
T_LSI = {"update_spec", "validate_spec"}
T_PG = {"update_spec", "validate_spec", "get_data_catalog", "inspect_data"}



# ── Catalog helpers ──────────────────────────────────────────────────────────

def load_catalog() -> list[dict]:
    with open(_CATALOG_PATH) as f:
        return json.load(f)


def catalog_summary(catalog: list[dict]) -> str:
    """Build a compact catalog summary for prompts."""
    summaries = []
    for e in catalog:
        s: dict = {
            "id": e.get("id"), "name": e.get("name"),
            "type": e.get("type"), "url": e.get("url"),
            "assembly": e.get("assembly"),
        }
        if e.get("tags"):
            s["tags"] = {k: v for k, v in e["tags"]}
        if e.get("fields"):
            s["fields"] = [
                f"{f[0]} ({f[1]})" if len(f) == 2 else f"{f[0]} ({f[1]}) — {f[2]}"
                for f in e["fields"]
            ]
        if e.get("rowNames"):
            rows = e["rowNames"]
            s["rows"] = rows[:5] + (["..."] if len(rows) > 5 else [])
        for key in (
            "indexURL", "separator", "categories", "sampleLength",
            "genomicFields", "valueFields", "exonIntervalFields",
            "headerNames", "chromosomeField", "chromosomePrefix", "longToWideId",
        ):
            if e.get(key) is not None:
                s[key] = e[key]
        if e.get("header") is False:
            s["header"] = False
        if e.get("optionalFields"):
            s["optionalFields"] = [
                f"{f[0]} ({f[1]}){': ' + f[2] if len(f) > 2 else ''}"
                for f in e["optionalFields"]
            ]
        # Stats come from a ~100-row sample, so genomic min/max is not the file's range
        if e.get("sampleData"):
            sd = e["sampleData"]
            if "error" not in sd:
                s["sampleStats"] = sd.get("stats", {})
                s["sampleStatsNote"] = ("from about 100 sampled rows (the first reads for BAM); "
                                        "min/max is not the file's range")
        summaries.append(s)
    return json.dumps(summaries, indent=2)


# ── Standalone inspect_dataset (for use outside the tool factory) ─────────────

def inspect_dataset(catalog_id: str) -> str:
    """Return the full inspect_data output for a single dataset.

    Same output as the inspect_data agent tool: live schema, query instructions,
    sample rows, and statistics. Used by fixed-pipeline to inject rich dataset
    info into step2 prompts without requiring an agentic tool-calling loop.
    """
    catalog = load_catalog()
    entry = next(
        (e for e in catalog
         if e.get("id") == catalog_id or e.get("name") == catalog_id),
        None,
    )
    if not entry:
        return f"Error: no dataset with id '{catalog_id}' in catalog."

    parts = [
        f"=== {entry.get('name', catalog_id)} ===",
        f"Catalog ID: {entry.get('id')}",
        f"Type: {entry['type']}",
        "",
    ]

    live_ok = False
    try:
        from data_inspector.handlers import get_handler
        handler = get_handler(entry["type"])
        parts.append(handler.get_instructions(entry))
        parts.append("=== Data sample (live) ===")
        parts.append(handler.sample(entry))
        live_ok = True
    except Exception as e:
        parts.append(f"(Live inspection failed: {e})")

    if not live_ok:
        sd = entry.get("sampleData")
        if sd and "error" not in sd:
            parts.append("")
            parts.append("=== Data sample (cached, may differ from live data) ===")
            if sd.get("columns"):
                parts.append(f"Columns: {sd['columns']}")
            if sd.get("rows"):
                parts.append(f"Sample rows ({len(sd['rows'])} rows):")
                parts.append(json.dumps(sd["rows"][:5], indent=2))
            if sd.get("stats"):
                parts.append(f"Stats (from ~100 rows):")
                parts.append(json.dumps(sd["stats"], indent=2))
        else:
            parts.append("(No cached sample data available either.)")

    return "\n".join(parts)


# ── Tool factory ─────────────────────────────────────────────────────────────

def make_tools(state: PipelineState, tool_set: set[str] | None = None) -> list[FunctionTool]:
    """Create FunctionTools bound to a shared PipelineState.

    Args:
        state: The shared pipeline state (single gosling_spec).
        tool_set: Set of tool names to include. Defaults to T_AUTHOR.
                  Use T_AUTHOR, T_QDA, T_VEC, T_LSI, T_PG.
    """
    if tool_set is None:
        tool_set = T_AUTHOR

    all_tools = {}

    # ── Spec tools (all agents) ─────────────────────────────────────────

    def update_spec(gosling_spec: dict) -> str:
        """Replace the whole spec. The spec is passed as a JSON object, not a string,
        so the model need not escape it (escaping errors used to cost a full rewrite)."""
        if not isinstance(gosling_spec, dict) or not gosling_spec:
            return "Error: pass the complete spec as a JSON object."
        state.gosling_spec = gosling_spec
        return "Spec updated."
    all_tools["update_spec"] = FunctionTool(
        # not strict: a Gosling spec has no fixed schema; Gosling's validator checks it
        update_spec, description="Replace the complete spec; pass it as a JSON object", strict=False)


    # ── Data catalog tool ───────────────────────────────────────────────

    def get_data_catalog() -> str:
        """Read the available genomics datasets from the catalog."""
        return catalog_summary(load_catalog())
    all_tools["get_data_catalog"] = FunctionTool(
        get_data_catalog, description="Read the available genomics datasets from the catalog", strict=True)

    # ── Validation tool (reference only) ────────────────────────────────

    def validate_spec() -> str:
        """Check the current Gosling spec with Gosling's own validator, the same
        check the renderer and the judge apply: a spec it rejects is not drawn."""
        if state.gosling_spec is None:
            return "Error: no spec set yet."
        from schemes.shared.gosling_validate import gosling_problems
        problems = gosling_problems(state.gosling_spec)
        if not problems:
            return "Valid: Gosling's validator accepts the spec."
        return ("Gosling's validator rejects the spec, so it would not be drawn:\n"
                + "\n".join(f"- {p}" for p in problems))
    all_tools["validate_spec"] = FunctionTool(
        validate_spec,
        description="Check the spec with Gosling's own validator (what the renderer and the judge reject)", strict=True)

    # ── Data exploration tools ──────────────────────────────────────────

    def inspect_data(catalog_id: str) -> str:
        """Inspect a dataset: schema, field descriptions, how to query it,
        sample rows, and statistics. Call this BEFORE modifying data-related
        parts of the spec to verify field names, sample/category values, etc.

        Args:
            catalog_id: The dataset ID or name from the data catalog.

        Returns: metadata, query instructions (for query_data tool),
        live data sample, and pre-computed statistics (if available)."""
        catalog = load_catalog()
        entry = next(
            (e for e in catalog
             if e.get("id") == catalog_id or e.get("name") == catalog_id),
            None,
        )
        if not entry:
            return f"Error: no dataset with id '{catalog_id}' in catalog."

        parts = [
            f"=== {entry.get('name', catalog_id)} ===",
            f"Catalog ID: {entry.get('id')}",
            f"Type: {entry['type']}",
            "",
        ]

        # Live inspection (primary): schema + query guide + real data
        live_ok = False
        try:
            from data_inspector.handlers import get_handler
            handler = get_handler(entry["type"])
            parts.append(handler.get_instructions(entry))
            parts.append("=== Data sample (live) ===")
            parts.append(handler.sample(entry))
            live_ok = True
        except Exception as e:
            parts.append(f"(Live inspection failed: {e})")

        # Fallback: cached sample from enriched catalog (if live failed)
        if not live_ok:
            sd = entry.get("sampleData")
            if sd and "error" not in sd:
                parts.append("")
                parts.append("=== Data sample (cached, may differ from live data) ===")
                if sd.get("columns"):
                    parts.append(f"Columns: {sd['columns']}")
                if sd.get("rows"):
                    parts.append(f"Sample rows ({len(sd['rows'])} rows):")
                    parts.append(json.dumps(sd["rows"][:5], indent=2))
                if sd.get("stats"):
                    parts.append(f"Stats (from ~100 rows):")
                    parts.append(json.dumps(sd["stats"], indent=2))
            else:
                parts.append("(No cached sample data available either.)")

        return "\n".join(parts)
    all_tools["inspect_data"] = FunctionTool(
        inspect_data,
        description="Inspect a dataset: schema, fields, query guide, sample data, and statistics", strict=True)

    def query_data(code: str) -> str:
        """Execute Python code to query genomic data. Returns stdout + stderr.

        The execution environment has pre-imported:
        - pandas as pd, numpy as np, requests, json, base64, io
        - pyBigWig (if available), pysam (if available)

        For reading the data only: do not install packages or convert coordinates
        between assemblies (Gosling can only load the hosted files as they are).

        Use print() to display results. Example:
            import pandas as pd
            df = pd.read_csv('https://...', sep='\\t')
            print(df.head())
            print(df.columns.tolist())
        """
        try:
            from data_inspector import query_dataset
            return query_dataset(code, timeout=30)
        except Exception as e:
            return f"Error executing query: {e}"
    all_tools["query_data"] = FunctionTool(
        query_data,
        description="Execute Python code to read and query genomic data (pandas/numpy/requests pre-imported); not for installing packages or converting coordinates between assemblies", strict=True)

    # ── Filter to requested tool set ─────────────────────────────────────

    return [all_tools[name] for name in tool_set if name in all_tools]
