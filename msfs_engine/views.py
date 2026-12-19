"""M3 read-only cache views and lookup service (skeleton only in M1)."""

from __future__ import annotations

from typing import Any

from .errors import EngineError

MILESTONE = "M3"


def _not_implemented(service: str) -> EngineError:
    return EngineError(
        "E_NOT_IMPLEMENTED",
        f"{service} is not implemented in M1; planned for {MILESTONE}",
        details={"milestone": MILESTONE, "service": service},
        exit_code=3,
    )


def build_cache_view(cache_path: Any = None, **options: Any) -> dict[str, Any]:
    raise _not_implemented("views.build_cache_view")


def cache_lookup(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise _not_implemented("views.cache_lookup")


def get_entry(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise _not_implemented("views.get_entry")
