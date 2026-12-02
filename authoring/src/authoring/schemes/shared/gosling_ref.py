"""Gosling reference loader: toggle between raw docs and curated prompt modules.

Control via environment variable GOSLING_REF:
  - "rawdocs" (default): Full official Gosling.js documentation
  - "curated": Compact curated reference from prompt_modules.py

Raw docs are more complete but consume more tokens.
Curated reference is cheaper but may miss edge cases.
"""

from __future__ import annotations

import glob
import os

_KB_DOCS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "kb", "gosling_docs"
)


def _load_gosling_rawdocs() -> str:
    """Load all Gosling doc markdown files and concatenate them."""
    doc_files = sorted(glob.glob(os.path.join(_KB_DOCS_DIR, "*.md")))
    parts = []
    for fpath in doc_files:
        name = os.path.splitext(os.path.basename(fpath))[0]
        with open(fpath, "r") as f:
            content = f.read()
        parts.append(f"# {name}\n\n{content}")
    return "\n\n---\n\n".join(parts)


def load_gosling_reference() -> str:
    """Load Gosling reference based on GOSLING_REF env var.

    Returns the reference text to include in prompts.
    """
    mode = os.environ.get("GOSLING_REF", "rawdocs").lower()

    if mode == "curated":
        from schemes.prompt_modules import GOSLING_SPEC_REFERENCE
        return "\n\n## Gosling Spec Reference\n\n" + GOSLING_SPEC_REFERENCE

    # Default: rawdocs
    return "\n\n## Gosling.js Documentation\n\n" + _load_gosling_rawdocs()
