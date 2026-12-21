"""OpenCode MSFS V3 — deterministic knowledge store foundation (V3-1).

The V3 package is intentionally separate from the legacy V2 modules. V3-1
provides only the SQLite-backed knowledge store, lossless JSON import/export,
read-only lookup services and the administrative CLI. No OpenCode tool or
agent write path is exposed in this phase.
"""

from __future__ import annotations

V3_PHASE = "V3-1"
V3_SCHEMA_VERSION = 1

__all__ = ["V3_PHASE", "V3_SCHEMA_VERSION"]
