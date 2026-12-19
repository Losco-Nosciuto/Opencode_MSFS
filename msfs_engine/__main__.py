"""Canonical CLI entry point for ``python -m msfs_engine``."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
