"""Central configuration for dataset paths and scheme registry."""

import os

_SRC = os.path.dirname(os.path.abspath(__file__))

# ── Dataset registry ─────────────────────────────────────────────────────────

DATASETS_DIR = os.path.join(_SRC, "eval", "datasets")
GERANIUM_DIR = os.path.join(DATASETS_DIR, "geranium")
# Active query/catalog set: src/eval/datasets/<version>/*_<version>.json.
DATASET_VERSION = "v3"
DATASET_VERSION_DIR = os.path.join(DATASETS_DIR, DATASET_VERSION)
# No formal train/test split: tuning is qualitative human-in-the-loop review, kept
# minimal and to these specs, whose judge results are labeled "tuning".
TUNING_SPECS = (
    "BRUSH_sw_1_0_s_1_0_oc",
    "EX_SPEC_SEQUENCE_TRACK_sw_1_2_s_1_0_oc",
    "EX_SPEC_CIRCULAR_OVERVIEW_LINEAR_DETAIL_sw_1_0_s_1_0_oc",
    # judge calibration (Trial 3): BAM + mixed builds, VCF, cooler matrix
    "EX_SPEC_CANCER_VARIANT_PROTOTYPE_sw_1_0_s_1_0",
    "VCF_POINT_MUTATIONS_sw_1_0_s_1_0_oc",
    "gray_heatmap_sw_1_0_s_1_0_oc_sw_1_0_s_1_0_oc",
)



def bare() -> bool:
    """The bare condition, for every scheme: no tuning rules (kb/genomics_tuning.md), no harness repairs.
    Set by `eval.runner --bare` through AUTHORING_BARE=1, which the scheme subprocesses inherit."""
    return os.environ.get("AUTHORING_BARE") == "1"


# ── Scheme registry ──────────────────────────────────────────────────────────

SCHEMES = {
    "one-shot": {
        "cwd": os.path.join(_SRC, "authoring", "schemes", "one-shot"),
        "async": False,
    },
    # Baseline: the one-shot code with the Gosling docs only, no shared knowledge, no repairs.
    "one-shot-vanilla": {
        "cwd": os.path.join(_SRC, "authoring", "schemes", "one-shot"),
        "async": False,
        "vanilla": True,
    },
    "single-author": {
        "cwd": os.path.join(_SRC, "authoring", "schemes", "single-author"),
        "async": True,
    },
    "single-author-pg": {
        "cwd": os.path.join(_SRC, "authoring", "schemes", "single-author-pg"),
        "async": True,
    },
    "multi-author": {
        "cwd": os.path.join(_SRC, "authoring", "schemes", "multi-author"),
        "async": True,
    },
    "multi-author-pg": {
        "cwd": os.path.join(_SRC, "authoring", "schemes", "multi-author-pg"),
        "async": True,
    },
    "fixed-pipeline": {
        "cwd": os.path.join(_SRC, "authoring", "schemes", "fixed-pipeline"),
        "async": False,
    },
}

# ── Model pricing (per 1M tokens) ────────────────────────────────────────────

MODEL_PRICING = {
    "gpt-5.1": {"input": 1.25, "output": 10.00},
    "gpt-5.2": {"input": 1.75, "output": 14.00},
    "gpt-5.4": {"input": 2.50, "output": 15.00},
    "gpt-6-astra": {"input": 10.00, "output": 50.00},
    "gpt-6-sol": {"input": 2.00, "output": 10.00},
    "gpt-6-luna": {"input": 0.10, "output": 0.50},
    "gpt-6.1-sol": {"input": 2.00, "output": 10.00},
    "claude-opus-5": {"input": 5.00, "output": 25.00},
    "claude-sonnet-5": {"input": 2.00, "output": 10.00},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00},
    "claude-opus-4-6": {"input": 15.00, "output": 75.00},
}


# Authoring and user-proxy default when no --model is given: the cheapest model.
# The judge v2 keeps its own default (judge.DEFAULT_MODEL).
DEFAULT_MODEL = "gpt-6-luna"


def is_claude_model(model: str) -> bool:
    """Return True if the model string refers to a Claude/Anthropic model."""
    return model.startswith("claude-")


# OpenAI reasoning effort ("none", "low", "medium", "high"; which ones a model
# accepts varies). None keeps the model's own default: gpt-5.x default to
# "none", gpt-6 to "medium", so a model switch also changes reasoning unless
# this is set. Authoring applies to every scheme alike.
AUTHORING_REASONING_EFFORT: str | None = None
JUDGE_REASONING_EFFORT: str | None = "medium"
# Claude judges in one call with the schema in the prompt (checked in code), like the other
# judges; False makes one strict call per dimension
CLAUDE_JUDGE_ONE_CALL = True


def claude_api_key() -> str | None:
    """The Anthropic key: ANTHROPIC_API_KEY (the SDK's name), else CLAUDE_API_KEY."""
    import os
    return os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY")


def reasoning_args(effort: str | None) -> dict:
    """Responses API kwargs for an effort; {} leaves the model default."""
    return {"reasoning": {"effort": effort}} if effort else {}
