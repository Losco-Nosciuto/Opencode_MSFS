"""Canonical JSON helpers for V3 knowledge contracts.

The V3 store hashes and digests only canonical JSON: sorted object keys,
compact separators and UTF-8. User-facing JSON export keeps the original
semantic field order where possible; hashing never depends on formatting.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(value: Any) -> str:
    """Return canonical compact JSON for hashing and deterministic digests."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def content_hash(value: Any) -> str:
    return sha256_text(canonical_json(value))


def batch_digest(payload: Any) -> str:
    """Digest used to bind a write grant to an exact future batch payload.

    V3-1 defines the canonical function and schema hooks only; the write path
    that consumes it is implemented in V3-2.
    """
    return content_hash(payload)
