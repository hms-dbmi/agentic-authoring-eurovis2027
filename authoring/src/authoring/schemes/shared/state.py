"""Pipeline state shared across all agent schemes.

New architecture: single full Gosling spec that all agents edit collaboratively.
No pipeline-level separation between data/track/view.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class PipelineState:
    """Shared mutable state that tools read from and write to.

    The single gosling_spec is the only intermediate artifact.
    All agents (QDA, VEC, L&S, P&G, or single author) edit it directly.
    """

    gosling_spec: dict | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "gosling_spec": self.gosling_spec,
            "error": self.error,
        }
