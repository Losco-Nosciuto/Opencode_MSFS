"""Deterministic batch coordination helpers (M4).

The preferred batch path is one atomic change-set containing multiple
compatible operations. Independent change-sets on the same base are not
rebased or merged automatically: the second one fails with ``E_BASE_CONFLICT``
from the apply engine. These helpers summarize and reconcile batches without
duplicating the transaction engine.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import schema, staging, views
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M4"


def plan_batch(
    payloads: Iterable[Mapping[str, Any]],
    *,
    base_view_ref: str | None = None,
) -> dict[str, Any]:
    """Return a deterministic, read-only summary of a proposed batch."""
    items: list[Mapping[str, Any]] = list(payloads)
    operations = 0
    per_contract: dict[str, int] = {}
    digests: list[str] = []
    for index, payload in enumerate(items):
        if not isinstance(payload, Mapping):
            raise EngineError(
                "E_PAYLOAD_INVALID",
                "batch item must be an object",
                details={"index": index},
                exit_code=2,
            )
        contract = payload.get("contract")
        if contract not in ("change-set", "structural-request"):
            raise EngineError(
                "E_CONTRACT_UNKNOWN",
                "batch items must be change-set or structural-request drafts",
                details={"index": index, "contract": contract},
                exit_code=2,
            )
        report = schema.validate_draft(dict(payload), contract)
        if not report["ok"]:
            raise EngineError(
                "E_PAYLOAD_INVALID",
                "batch item failed draft validation",
                details={"index": index, "report": report},
                exit_code=1,
            )
        ops = payload.get("operations", [])
        if isinstance(ops, list):
            operations += len(ops)
        per_contract[contract] = per_contract.get(contract, 0) + 1
        digests.append(schema.draft_payload_sha256(dict(payload)))
    unique_views = sorted(
        {str(p.get("viewRef")) for p in items if isinstance(p, Mapping) and p.get("viewRef") is not None}
    )
    same_base = len(unique_views) <= 1 and (
        base_view_ref is None or not unique_views or unique_views[0] == base_view_ref
    )
    return {
        "mode": "single-atomic-change-set-per-apply" if len(items) > 1 else "single-change-set",
        "items": len(items),
        "operations": operations,
        "contracts": per_contract,
        "payloadDigests": digests,
        "viewRefs": unique_views,
        "independentChangeSetsOnSameBaseConflict": len(items) > 1 and same_base,
        "note": "Independent change-sets on the same base are not merged; the first apply advances the base and later ones fail E_BASE_CONFLICT.",
    }


def reconcile_batch(
    config: Any,
    *,
    plan: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize completed receipts and current journal state deterministically.

    Any incomplete, corrupt or escalated transaction is reported as blocking
    new writes; this helper is read-only and never reconciles state itself.
    """
    from . import journal as journal_mod

    journal_dir = Path(config.paths.journal)
    completed_dir = journal_dir / "completed"
    completed_ids: list[str] = []
    completed_corrupt = False
    store = journal_mod.JournalStore(config)
    if completed_dir.is_dir():
        for path in sorted(completed_dir.glob("cs_*.json")):
            try:
                loaded = store.load_completed(path.stem)
            except EngineError:
                completed_corrupt = True
                continue
            if loaded is not None:
                completed_ids.append(path.stem)
    current_state: str | None = None
    current_error: str | None = None
    current_change_set_id: str | None = None
    try:
        record = store.load_current()
        if record is not None:
            current_state = record.get("state")
            current_change_set_id = record.get("changeSetId")
    except EngineError as exc:
        current_state = "corrupt"
        current_error = exc.code
    blocked_states = {"ready", "applying", "applied", "validated", "escalated", "corrupt"}
    return {
        "plannedItems": plan.get("items") if isinstance(plan, Mapping) else None,
        "completedCount": len(completed_ids),
        "completedChangeSetIds": completed_ids,
        "completedCorrupt": completed_corrupt,
        "currentJournalState": current_state,
        "currentErrorCode": current_error,
        "currentChangeSetId": current_change_set_id,
        "blocked": bool(
            current_state in blocked_states
            or current_error is not None
            or completed_corrupt
        ),
        "cacheSha256": (
            staging.sha256_file(config.paths.cache)
            if Path(config.paths.cache).is_file()
            else None
        ),
    }
