"""Read-only diagnostics and module status (M1 foundation)."""

from __future__ import annotations

from importlib import import_module
from typing import Any

from . import __version__

MILESTONE = "M1"

MODULE_NAMES = (
    "errors",
    "receipts",
    "config",
    "baseline",
    "ids",
    "jsonutil",
    "schema",
    "validation",
    "views",
    "version_gate",
    "registry",
    "patch",
    "journal",
    "staging",
    "approval",
    "authority",
    "apply",
    "ledger",
    "tooling",
    "installer",
    "batch",
    "diagnostics",
    "cli",
)


def module_status() -> dict[str, dict[str, Any]]:
    """Return import/load status and planned milestone for each module."""
    status: dict[str, dict[str, Any]] = {}
    for name in MODULE_NAMES:
        module = import_module(f"msfs_engine.{name}")
        status[name] = {
            "loaded": True,
            "milestone": getattr(module, "MILESTONE", "M1"),
        }
    return status


def engine_info() -> dict[str, Any]:
    return {
        "name": "msfs_engine",
        "version": __version__,
        "milestone": MILESTONE,
    }
