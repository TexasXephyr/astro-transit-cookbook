"""Grounded transit snapshot + interpretation cookbook.

Public API:
- snapshot(person=..., when=...)  -> TransitSnapshot (json-able dict)
- cookbook(snapshot, corpus_db=...) -> dict of grounded interpretive phrases
- render_text(snapshot, cookbook) -> plain-English block (agent-facing)
"""

from .core import (
    TransitSnapshot,
    build_snapshot,
    build_cookbook,
    render_text,
)

__all__ = [
    "TransitSnapshot",
    "build_snapshot",
    "build_cookbook",
    "render_text",
]
