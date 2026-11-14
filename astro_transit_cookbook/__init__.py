"""Grounded transit/natal/synastry snapshot + interpretation cookbook.

Public API:
- snapshot(person=..., when=...)  -> TransitSnapshot (json-able dict)
- rows(snapshot, top=N)           -> position, glyph, priority and phrase (one array)
- cookbook(snapshot, corpus_db=...) -> dict of grounded interpretive phrases
- render_text(snapshot, cookbook) -> plain-English block (agent-facing)
- natal_snapshot(person=...)      -> NatalSnapshot
- natal_cookbook(snapshot, ...)   -> dict of grounded natal phrases
- render_natal_text(...)          -> plain-English natal block
- synastry_snapshot(a, b, ...)    -> SynastrySnapshot
- synastry_cookbook(snapshot, ...)-> dict of grounded synastry phrases
- render_synastry_text(...)       -> plain-English synastry block
"""

from .core import (
    TransitSnapshot,
    NatalSnapshot,
    SynastrySnapshot,
    build_snapshot,
    build_cookbook,
    build_rows,
    rank_transits,
    build_natal_snapshot,
    build_natal_cookbook,
    build_synastry_snapshot,
    build_synastry_cookbook,
    render_text,
    render_natal_text,
    render_synastry_text,
)

__all__ = [
    "TransitSnapshot",
    "NatalSnapshot",
    "SynastrySnapshot",
    "build_snapshot",
    "build_cookbook",
    "build_rows",
    "rank_transits",
    "build_natal_snapshot",
    "build_natal_cookbook",
    "build_synastry_snapshot",
    "build_synastry_cookbook",
    "render_text",
    "render_natal_text",
    "render_synastry_text",
]
