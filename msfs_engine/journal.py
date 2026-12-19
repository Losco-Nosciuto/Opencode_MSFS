"""M4 transactions, lock and recovery journal (skeleton only in M1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import EngineError

MILESTONE = "M4"


def _not_implemented(service: str) -> EngineError:
    return EngineError(
        "E_NOT_IMPLEMENTED",
        f"{service} is not implemented in M1; planned for {MILESTONE}",
        details={"milestone": MILESTONE, "service": service},
        exit_code=3,
    )


class TransactionJournal:
    """Placeholder handle; construction does not touch the filesystem."""

    def __init__(self, journal_dir: str | Path) -> None:
        self.journal_dir = Path(journal_dir)

    def begin(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise _not_implemented("journal.TransactionJournal.begin")

    def recover(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise _not_implemented("journal.TransactionJournal.recover")
