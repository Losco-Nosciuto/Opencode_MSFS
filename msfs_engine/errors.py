"""Structured errors for the MSFS engine.

The public services always raise or return a stable error code in `details`
and a short message, so CLI clients and future OpenCode plugin adapters never
need to parse free-form tracebacks.
"""

from __future__ import annotations

from typing import Any


class EngineError(Exception):
    """Base structured error with a stable code and optional details."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        exit_code: int = 1,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})
        self.exit_code = int(exit_code)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


class ConfigError(EngineError):
    """Configuration file/path/value error (CLI exit code 2)."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        field: str | None = None,
        reason: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged: dict[str, Any] = {}
        if field is not None:
            merged["field"] = field
        if reason is not None:
            merged["reason"] = reason
        if details:
            merged.update(details)
        super().__init__(code, message, details=merged, exit_code=2)
