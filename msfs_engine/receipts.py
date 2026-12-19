"""Small JSON receipt helpers shared by the CLI and future clients."""

from __future__ import annotations

import json
from typing import Any, Mapping

from .errors import EngineError


def success_receipt(**fields: Any) -> dict[str, Any]:
    """Return a concise successful receipt with ``ok: true`` first."""
    payload: dict[str, Any] = {"ok": True}
    payload.update(fields)
    return payload


def error_receipt(error: EngineError) -> dict[str, Any]:
    """Return the structured error envelope for an EngineError."""
    return error.to_dict()


def dumps(payload: Mapping[str, Any]) -> str:
    """Serialize deterministic, concise JSON (UTF-8 text)."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
