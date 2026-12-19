"""Strict JSON reading shared by engine components.

Python's standard decoder accepts duplicate object keys (last wins) and the
non-standard constants NaN/Infinity/-Infinity, and can turn huge exponent
literals into non-finite floats. Engine parsers must reject all of them with a
structured JSON error instead of silently normalizing data.
"""

from __future__ import annotations

import json
import math
from typing import Any

MILESTONE = "M2"


class StrictJSONError(ValueError):
    """Raised for duplicate keys or non-standard numeric JSON values."""


def _object_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise StrictJSONError(f"duplicate object key: {key!r}")
        obj[key] = value
    return obj


def _reject_constant(token: str) -> Any:
    raise StrictJSONError(f"non-standard JSON numeric constant: {token}")


def _parse_float(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise StrictJSONError(f"non-finite JSON number: {raw}")
    return value


def loads_strict(text: str) -> Any:
    """Parse strict JSON; raises ``json.JSONDecodeError`` or ``StrictJSONError``."""
    return json.loads(
        text,
        object_pairs_hook=_object_pairs_hook,
        parse_constant=_reject_constant,
        parse_float=_parse_float,
    )
