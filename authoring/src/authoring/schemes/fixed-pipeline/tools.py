"""Validation tools for the fixed pipeline.

Re-exports Gosling's own validator. The fixed pipeline calls these
directly from Python (not via agent tool calls).
"""

from __future__ import annotations

import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))  # authoring/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # src/

# Gosling's own validator, as for every scheme (see shared/gosling_validate.py)
from schemes.shared.gosling_validate import track_problems as validate_track_spec
from schemes.shared.gosling_validate import gosling_problems as validate_gosling_spec
