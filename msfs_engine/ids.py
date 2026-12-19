"""Canonical entry-id helpers (foundation used by baseline fixtures).

The full ID/registry service belongs to later milestones; M1 keeps the shared
namespace and deterministic UUIDv5 calculation here so the legacy utility and
baseline manifest agree.
"""

from __future__ import annotations

import uuid

MILESTONE = "M1"

# Canonical namespace shared with utilities/get_entry_id.py and the historic
# md_to_cache_json.py conversion.
ID_NAMESPACE = uuid.UUID("7c4f6e2a-9d61-4f31-b2c8-3e5a9d0f1c35")


def canonical_entry_id(title: str) -> str:
    """Return the UUIDv5 for a verbatim entry title."""
    return str(uuid.uuid5(ID_NAMESPACE, title))
