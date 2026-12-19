"""M2/M4 extended document validation (skeleton only in M1)."""

from __future__ import annotations

from typing import Any

from .errors import EngineError

MILESTONE = "M2"


def _not_implemented(service: str) -> EngineError:
    return EngineError(
        "E_NOT_IMPLEMENTED",
        f"{service} is not implemented in M1; planned for {MILESTONE}",
        details={"milestone": MILESTONE, "service": service},
        exit_code=3,
    )


def validate_document(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise _not_implemented("validation.validate_document")
