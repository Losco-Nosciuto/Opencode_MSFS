"""M2 contracts and payload schemas (skeleton only in M1).

Extended validation, contract envelopes and hypothesis/experiment semantics
are implemented in M2. This module exists so clients can discover the service
boundary without anticipating M2 behavior.
"""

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


def validate_payload(payload: Any = None, *, contract: str | None = None) -> dict[str, Any]:
    raise _not_implemented("schema.validate_payload")


def schema_summary() -> dict[str, Any]:
    raise _not_implemented("schema.schema_summary")
