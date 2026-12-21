"""OpenCode MSFS V3 — deterministic knowledge store foundation.

The V3 package is intentionally separate from the legacy V2 modules. V3-1
provides the SQLite-backed knowledge store, lossless JSON import/export,
read-only lookup services and the administrative CLI; V3-2 adds the
proposal/approval transactional write path. No OpenCode tool or agent write
path is exposed yet (V3-4).
"""

from __future__ import annotations

V3_PHASE = "V3-2"
V3_SCHEMA_VERSION = 1

__all__ = ["V3_PHASE", "V3_SCHEMA_VERSION"]
