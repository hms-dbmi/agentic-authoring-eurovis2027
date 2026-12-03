"""Check that every agent in every scheme gets the same shared knowledge.

Each prompt must start with KNOWLEDGE and contain none of the old per-role
convention blocks. Run: python src/authoring/schemes/verify_prompts.py
"""

from __future__ import annotations

import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))        # authoring/
sys.path.insert(0, os.path.join(_HERE, "..", ".."))  # src/

from schemes.shared.prompt_blocks import (  # noqa: E402
    DIMENSIONS, KNOWLEDGE, get_review_protocol_multi, get_review_protocol_solo,
)

OLD_BLOCKS = ("## Mandatory conventions", "## Genomics visualization conventions",
              "## Composition best practices", "Knowledge base", "## Layout best practices",
              "## Common data issues")


def load(rel: str):
    spec = importlib.util.spec_from_file_location(rel.replace("/", "_"), os.path.join(_HERE, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


one_shot = load("one-shot/prompt.py")
sa = load("single-author/prompt.py")
sapg = load("single-author-pg/prompt.py")
ma = load("multi-author/prompt.py")
mapg = load("multi-author-pg/prompt.py")
step1 = load("fixed-pipeline/step1_data.py")
step2 = load("fixed-pipeline/step2_encoding.py")
step3 = load("fixed-pipeline/step3_composition.py")

prompts = {
    "one-shot": one_shot.SYSTEM_PROMPT,
    "single-author author": sa.AUTHOR_PROMPT,
    "single-author-pg author": sapg.AUTHOR_PROMPT,
    "single-author-pg reviewer": sapg.PG_REVIEWER_PROMPT,
    "multi-author QDA": ma.QDA_PROMPT,
    "multi-author VEC": ma.VEC_PROMPT,
    "multi-author LSI": ma.LSI_PROMPT,
    "multi-author-pg QDA": mapg.QDA_PROMPT,
    "multi-author-pg VEC": mapg.VEC_PROMPT,
    "multi-author-pg LSI": mapg.LSI_PROMPT,
    "multi-author-pg reviewer": mapg.PG_REVIEWER_PROMPT,
    # format() also proves the knowledge is brace-escaped in the templates
    "fixed-pipeline step 1": step1.SYSTEM_PROMPT.format(existing_state="", catalog_json="[]"),
    "fixed-pipeline step 2": step2.SYSTEM_PROMPT.format(
        fragment_id="f", fragment_description="d", fragment_count=1, data_summary="s",
        existing_track_spec="{}"),
    "fixed-pipeline step 3": step3.SYSTEM_PROMPT.format(
        track_count=1, track_specs="[]", existing_gosling_spec="{}"),
}

failures = []
for name, text in prompts.items():
    if not text.startswith(KNOWLEDGE):
        failures.append(f"{name}: does not start with the shared knowledge")
    failures += [f"{name}: still contains {b!r}" for b in OLD_BLOCKS if b in text]

# run.py swaps the non-interactive protocol for the interactive one by string replace
for name, text, proto in [("single-author author", sa.AUTHOR_PROMPT, get_review_protocol_solo),
                          ("multi-author QDA", ma.QDA_PROMPT, get_review_protocol_multi),
                          ("multi-author-pg reviewer", mapg.PG_REVIEWER_PROMPT, get_review_protocol_multi)]:
    if proto(False) not in text:
        failures.append(f"{name}: review protocol not found for the interactive swap")

# every dimension has an owner among the authors, so a -pg scheme only adds a reviewer
authors = {
    "single-author": [sa.AUTHOR_PROMPT],
    "single-author-pg": [sapg.AUTHOR_PROMPT],
    "multi-author": [ma.QDA_PROMPT, ma.VEC_PROMPT, ma.LSI_PROMPT],
    "multi-author-pg": [mapg.QDA_PROMPT, mapg.VEC_PROMPT, mapg.LSI_PROMPT],
}
failures += [f"genomics KB: no section {d!r}" for d in DIMENSIONS if f"\n## {d}\n" not in KNOWLEDGE]
from schemes.shared.prompt_blocks import SPEC_PARTS  # noqa: E402
if set(SPEC_PARTS) != set(DIMENSIONS):
    failures.append("prompt_blocks: SPEC_PARTS and DIMENSIONS name different dimensions")
for scheme, texts in authors.items():
    roles = "".join(t[len(KNOWLEDGE):] for t in texts)
    failures += [f"{scheme}: no author owns {d!r}" for d in DIMENSIONS if f"- **{d}**:" not in roles]

# one-shot-vanilla: the docs only, none of the shared knowledge
os.environ["ONE_SHOT_VANILLA"] = "1"
vanilla = load("one-shot/prompt.py").SYSTEM_PROMPT
del os.environ["ONE_SHOT_VANILLA"]
if any(h in vanilla for h in ("# Genomics Visualization Design Rules", "# Gosling Conventions",
                              "General Visualization Design")):
    failures.append("one-shot-vanilla: contains shared knowledge")
if "Gosling.js Documentation" not in vanilla and "Gosling Spec Reference" not in vanilla:
    failures.append("one-shot-vanilla: missing the Gosling docs")

# asking: one-shot with a user asks in the agents' own words, and is never told to answer with the spec only
from schemes.shared.prompt_blocks import ASK_INTENT, ask_early, ask_one_question, get_review_protocol_solo  # noqa: E402
asking = load("one-shot/prompt.py").INTERACTIVE_SYSTEM_PROMPT
for part in (ask_early(later=False), ask_one_question(), ASK_INTENT):
    if part not in asking:
        failures.append(f"one-shot asking: missing the shared wording {part[:40]!r}")
    if part.split(" Later,")[0] not in get_review_protocol_solo(True):
        failures.append(f"agents' asking: missing the shared wording {part[:40]!r}")
if "ONLY the JSON spec" in asking:
    failures.append("one-shot asking: still told to answer with the spec only")

# bare condition: the Kim et al. rules without the tuning rules
import importlib  # noqa: E402
from schemes.shared import prompt_blocks  # noqa: E402
os.environ["AUTHORING_BARE"] = "1"
bare = importlib.reload(prompt_blocks).KNOWLEDGE
del os.environ["AUTHORING_BARE"]
importlib.reload(prompt_blocks)
if "# Gosling Conventions" in bare or "# Genomics Visualization Design Rules" not in bare:
    failures.append("bare: should hold the Kim et al. rules and not the tuning rules")
failures += [f"bare: no section {d!r}" for d in DIMENSIONS if f"\n## {d}\n" not in bare]

for f in failures:
    print("FAIL", f)
print(f"{len(prompts)} prompts checked, {len(failures)} failures")
sys.exit(1 if failures else 0)
