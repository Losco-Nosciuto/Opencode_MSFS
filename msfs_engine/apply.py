"""Atomic cache application, durable journal recovery and structural consent (M4).

One ordinary or structural invocation performs the complete transaction:
validation, OS lock, recovery of any prior incomplete transaction, view/base
check, interval patch in memory, pre-validation, durable backup and expected
result hash, same-filesystem atomic swap, post-validation, legacy exception
retirement reconciliation, optional one-use approval consumption, durable
completion receipt and cleanup of the transaction's own transient files.

All crash points are recoverable from the journal; recovery never overwrites
unknown live cache or legacy state and blocks new writes while a transaction
remains escalated.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import socket
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from . import approval, authority, journal, patch, schema, staging, validation, views
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M4"
APPROVAL_DIGEST_DOMAIN = "msfs_engine.structural_approval.v1"
CHANGESET_ID_DOMAIN = "msfs_engine.change_set.v1"
RECEIPT_ID_DOMAIN = "msfs_engine.receipt.v1"
_CS_RE = re.compile(r"^cs_[A-Za-z0-9_-]{1,64}$")
TEMP_SUFFIX = ".tmp-"


def _iso_from_epoch(epoch: float) -> str:
    import datetime as _dt

    return (
        _dt.datetime.fromtimestamp(epoch, tz=_dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _clock_epoch(clock: Callable[[], Any] | float | None) -> float:
    value: Any = time.time() if clock is None else (clock() if callable(clock) else clock)
    if hasattr(value, "timestamp"):
        return float(value.timestamp())
    return float(value)


def deterministic_change_set_id(payload_digest: str) -> str:
    digest = hashlib.sha256((CHANGESET_ID_DOMAIN + "|" + payload_digest).encode("utf-8")).hexdigest()
    return "cs_" + digest[:24]


def deterministic_receipt_id(change_set_id: str, expected_sha256: str) -> str:
    digest = hashlib.sha256(
        (RECEIPT_ID_DOMAIN + "|" + change_set_id + "|" + expected_sha256).encode("utf-8")
    ).hexdigest()
    return "rcpt_" + digest[:24]


def structural_approval_digest(
    payload: Mapping[str, Any],
    *,
    base_sha256: str,
    cache_path: str | Path,
) -> str:
    """Canonical digest binding structural mode, target, base and operation body.

    ``approvalRef`` identifies the local approval record and is deliberately
    excluded: replacing its placeholder with the issued pending/approval id
    must not alter the approved operation.
    """
    normalized = copy.deepcopy(dict(payload))
    normalized.pop("approvalRef", None)
    return schema.canonical_digest(
        {
            "domain": APPROVAL_DIGEST_DOMAIN,
            "version": 1,
            "mode": "structural",
            "target": str(Path(cache_path).resolve(strict=False)),
            "baseSha256": base_sha256,
            "request": normalized,
        }
    )


def _parse_cache_bytes(raw: bytes, *, path: str | Path | None = None) -> Any:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid UTF-8: {exc}",
            details={"path": str(path) if path is not None else None, "reason": str(exc)},
            exit_code=1,
        ) from exc
    try:
        return loads_strict(text)
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid JSON: {exc.msg}",
            details={"path": str(path) if path is not None else None, "line": exc.lineno, "column": exc.colno},
            exit_code=1,
        ) from exc
    except StrictJSONError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid JSON: {exc}",
            details={"path": str(path) if path is not None else None, "reason": str(exc)},
            exit_code=1,
        ) from exc


def _entry_ids_by_category(data: Mapping[str, Any]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for category in data.get("categories", []):
        if not isinstance(category, dict):
            continue
        result[str(category.get("title", ""))] = [
            entry.get("id")
            for entry in category.get("entries", [])
            if isinstance(entry, dict) and isinstance(entry.get("id"), str)
        ]
    return result


def _all_entry_ids(data: Mapping[str, Any]) -> set[str]:
    ids: set[str] = set()
    for category in data.get("categories", []):
        if not isinstance(category, dict):
            continue
        for entry in category.get("entries", []):
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                ids.add(entry["id"])
    return ids


def _trail_rows(data: Mapping[str, Any]) -> list[Any]:
    trail = data.get("editionTrail")
    if isinstance(trail, dict) and isinstance(trail.get("rows"), list):
        return trail["rows"]
    return []


class CacheApplyEngine:
    """Single-invocation atomic application engine for a configured cache."""

    def __init__(
        self,
        config: Any,
        *,
        guide: Mapping[str, Any] | str | Path | None = None,
        frozen_registry: Mapping[str, Any] | None = None,
        clock: Callable[[], Any] | float | None = None,
        fault_hook: Callable[[str, Mapping[str, Any]], Any] | None = None,
    ) -> None:
        self.config = config
        self.guide = schema.load_guide(guide) if not isinstance(guide, Mapping) else guide
        self.frozen_registry = (
            copy.deepcopy(dict(frozen_registry))
            if isinstance(frozen_registry, Mapping)
            else validation.load_legacy_registry()
        )
        self.clock = clock
        self.fault_hook = fault_hook
        self.cache_path = Path(
            os.path.realpath(os.path.abspath(os.path.expanduser(str(config.paths.cache))))
        )
        self.journal = journal.JournalStore(config)
        self.approvals = approval.LocalApprovalStore(config, clock=clock)
        self.authorities = authority.AuthorityStore(config, clock=clock)
        self.lock_path = journal.cache_lock_path_for(self.cache_path)
        self.binding_path = journal.cache_binding_path_for(self.cache_path)

    # ------------------------------------------------------------------ utils
    def _now_epoch(self) -> float:
        return _clock_epoch(self.clock)

    def _now_iso(self) -> str:
        return _iso_from_epoch(self._now_epoch())

    def _fault(
        self,
        stage: str,
        record: Mapping[str, Any] | None,
        hook: Callable[[str, Mapping[str, Any]], Any] | None,
    ) -> None:
        callback = hook if hook is not None else self.fault_hook
        if callback is not None:
            callback(stage, copy.deepcopy(dict(record or {})))

    def _temp_path_for(self, change_set_id: str) -> Path:
        if not _CS_RE.match(change_set_id):
            raise EngineError("E_JOURNAL_CORRUPT", "invalid changeSetId in transaction record", exit_code=1)
        return self.cache_path.parent / f".{self.cache_path.name}{TEMP_SUFFIX}{change_set_id}"

    def _backup_path_for(self, change_set_id: str) -> Path:
        if not _CS_RE.match(change_set_id):
            raise EngineError("E_JOURNAL_CORRUPT", "invalid changeSetId in transaction record", exit_code=1)
        return Path(self.config.paths.backup) / f"{change_set_id}.backup.json"

    def _rollback_temp_path_for(self, change_set_id: str) -> Path:
        if not _CS_RE.match(change_set_id):
            raise EngineError("E_JOURNAL_CORRUPT", "invalid changeSetId in transaction record", exit_code=1)
        return self.cache_path.parent / f".{self.cache_path.name}.rollback-{change_set_id}"

    def _cleanup_own_temp(self, change_set_id: str) -> None:
        staging.cleanup_file(self._temp_path_for(change_set_id))
        staging.cleanup_file(self._rollback_temp_path_for(change_set_id))

    def _require_feature(self, contract: str) -> None:
        features = getattr(self.config, "features", {})
        if contract == "change-set":
            if not features.get("cache_apply_ordinary", False):
                raise EngineError(
                    "E_FEATURE_DISABLED",
                    "ordinary cache apply is disabled by configuration feature flag",
                    details={"feature": "cache_apply_ordinary"},
                    exit_code=1,
                )
        elif contract == "structural-request":
            if not features.get("cache_apply_structural", False):
                raise EngineError(
                    "E_FEATURE_DISABLED",
                    "structural cache apply is disabled by configuration feature flag",
                    details={"feature": "cache_apply_structural"},
                    exit_code=1,
                )

    def _load_active_state(self, *, missing_ok: bool = True) -> dict[str, Any]:
        return journal.load_active_legacy_state(
            self.config,
            frozen_registry=self.frozen_registry,
            missing_ok=missing_ok,
        )

    def _legacy_state_initialized(self) -> bool:
        if journal.active_state_path(self.config).exists():
            return True
        if self.journal.current_path.exists():
            return True
        if self.journal.completed_dir.is_dir():
            if any(self.journal.completed_dir.glob("cs_*.json")):
                return True
        return False

    def _load_active_state_for_planning(self) -> dict[str, Any]:
        return self._load_active_state(missing_ok=not self._legacy_state_initialized())

    def _effective_registry(self, active_state: Mapping[str, Any]) -> dict[str, Any]:
        return journal.effective_legacy_registry(self.frozen_registry, active_state)

    def _adapted(self, registry: Mapping[str, Any], data: Mapping[str, Any]) -> dict[str, Any]:
        return journal.adapt_registry_for_layout(registry, data)

    def _read_live(self) -> bytes:
        try:
            return self.cache_path.read_bytes()
        except FileNotFoundError as exc:
            raise EngineError(
                "E_CACHE_READ",
                f"cache file not found: {self.cache_path}",
                details={"path": str(self.cache_path), "reason": "file not found"},
                exit_code=1,
            ) from exc
        except OSError as exc:
            raise EngineError(
                "E_CACHE_READ",
                f"cannot read cache file: {exc}",
                details={"path": str(self.cache_path), "reason": str(exc)},
                exit_code=1,
            ) from exc

    def _validate_proposed(
        self,
        proposed_raw: bytes,
        *,
        registry: Mapping[str, Any],
    ) -> tuple[Any, dict[str, Any]]:
        proposed_data = _parse_cache_bytes(proposed_raw, path="<proposed>")
        report = validation.validate_cache_document(
            proposed_data,
            guide=self.guide,
            legacy_registry=self._adapted(registry, proposed_data),
        )
        return proposed_data, report

    # ------------------------------------------------------------------ apply
    def apply(
        self,
        payload: Mapping[str, Any],
        *,
        auto: bool = False,
        fault_hook: Callable[[str, Mapping[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise EngineError("E_PAYLOAD_INVALID", "payload must be a JSON object", exit_code=2)
        payload = copy.deepcopy(dict(payload))
        contract = payload.get("contract")
        if contract not in ("change-set", "structural-request"):
            raise EngineError(
                "E_CONTRACT_UNKNOWN",
                "apply supports change-set and structural-request",
                details={"contract": contract},
                exit_code=2,
            )
        draft_report = schema.validate_draft(payload, contract, guide=self.guide)
        if not draft_report["ok"]:
            raise EngineError(
                "E_PAYLOAD_INVALID",
                "payload validation failed",
                details={"report": draft_report},
                exit_code=1,
            )
        self._require_feature(contract)
        payload_digest = schema.draft_payload_sha256(payload)
        change_set_id = deterministic_change_set_id(payload_digest)

        with journal.CacheFileLock(
            self.lock_path,
            timeout_seconds=self.config.runtime.lock_timeout_seconds,
        ):
            # Validate or establish the single authoritative state binding for
            # this cache before recovery or any state/cache mutation.
            journal.ensure_cache_binding(
                self.config,
                self.cache_path,
                created_at=self._now_iso(),
            )
            # Recover any incomplete prior transaction before any new write.
            recovered = self._recover_locked(fault_hook=fault_hook)
            if recovered is not None and recovered.get("state") == "escalated":
                raise self._escalated_error(recovered)
            if recovered is not None and recovered.get("state") == "completed":
                # completed is terminal; a new apply may start a new edition.
                pass

            # Idempotent replay of a completed payload bound to the same ID.
            completed = self.journal.load_completed(change_set_id)
            if completed is not None:
                if completed.get("payloadDigest") != payload_digest:
                    raise EngineError(
                        "E_JOURNAL_CONFLICT",
                        "completed transaction exists with a different payload digest",
                        details={"changeSetId": change_set_id},
                        exit_code=1,
                    )
                receipt = completed.get("receipt")
                if not isinstance(receipt, dict):
                    raise EngineError(
                        "E_JOURNAL_CORRUPT",
                        "completed transaction record missing receipt",
                        details={"changeSetId": change_set_id},
                        exit_code=1,
                    )
                return copy.deepcopy(receipt)

            base_raw = self._read_live()
            base_sha = staging.sha256_bytes(base_raw)
            current_view_ref = views._make_view_ref(base_sha)
            # change-set binds a read viewRef; structural-request has no
            # viewRef field and is bound to the base through its consent digest.
            if contract == "change-set" and payload.get("viewRef") != current_view_ref:
                raise EngineError(
                    "E_BASE_CONFLICT",
                    "cache changed since the selected view; nothing was applied",
                    details={
                        "providedViewRef": payload.get("viewRef"),
                        "currentViewRef": current_view_ref,
                        "baseSha256": base_sha,
                        "next": "semantic-decision",
                    },
                    exit_code=1,
                )

            active_state = self._load_active_state_for_planning()
            effective_registry = self._effective_registry(active_state)
            base_data = _parse_cache_bytes(base_raw, path=self.cache_path)
            base_report = validation.validate_cache_document(
                base_data,
                guide=self.guide,
                legacy_registry=self._adapted(effective_registry, base_data),
            )
            if not base_report["ok"]:
                raise EngineError(
                    "E_CACHE_INVALID",
                    "base cache failed extended validation; nothing was applied",
                    details={"report": base_report},
                    exit_code=1,
                )
            pre_report = validation.validate_change_preconditions(
                base_data,
                payload,
                guide=self.guide,
                legacy_registry=self._adapted(effective_registry, base_data),
            )
            if not pre_report["ok"]:
                raise EngineError(
                    "E_PRECONDITIONS_FAILED",
                    "change preconditions failed; nothing was applied",
                    details={"report": pre_report},
                    exit_code=1,
                )

            effective_payload, authority_used = self._resolve_authority_payload(
                payload, contract, base_data=base_data
            )

            proposal = patch.build_proposed_cache(base_raw, effective_payload, guide=self.guide)
            proposed_raw = proposal["bytes"]
            expected_sha = staging.sha256_bytes(proposed_raw)
            if proposed_raw == base_raw or expected_sha == base_sha:
                raise EngineError(
                    "E_NO_OP",
                    "change-set produces no cache byte change",
                    details={"baseSha256": base_sha},
                    exit_code=1,
                )
            proposed_data, proposed_report = self._validate_proposed(
                proposed_raw,
                registry=effective_registry,
            )
            if not proposed_report["ok"]:
                raise EngineError(
                    "E_PROPOSED_INVALID",
                    "proposed cache failed pre-swap validation; nothing was applied",
                    details={"report": proposed_report},
                    exit_code=1,
                )

            # Explicit invariant checks beyond the generic validator.
            base_ids = _all_entry_ids(base_data)
            proposed_ids = _all_entry_ids(proposed_data)
            missing_ids = sorted(base_ids - proposed_ids)
            if missing_ids:
                raise EngineError(
                    "E_ENTRY_DELETION",
                    "proposed cache would remove existing entry ids",
                    details={"missingEntryIds": missing_ids},
                    exit_code=1,
                )
            trail_rows_new = list(payload.get("editionTrail", []))
            base_trail = _trail_rows(base_data)
            proposed_trail = _trail_rows(proposed_data)
            if proposed_trail[len(trail_rows_new):] != base_trail:
                raise EngineError(
                    "E_TRAIL_MUTATION",
                    "proposed cache altered historical edition trail rows",
                    details={"historicalRows": len(base_trail)},
                    exit_code=1,
                )
            if proposed_trail[: len(trail_rows_new)] != trail_rows_new:
                raise EngineError(
                    "E_TRAIL_MUTATION",
                    "new edition trail rows were not inserted atomically at the head",
                    exit_code=1,
                )

            # Legacy retirements are driven by validation of the proposed cache.
            retired_at = self._now_iso()
            after_state, newly_retired = journal.compute_new_retirements(
                proposed_report,
                self.frozen_registry,
                active_state,
                change_set_id=change_set_id,
                retired_at=retired_at,
            )
            after_effective_registry = self._effective_registry(after_state)
            after_report = validation.validate_cache_document(
                proposed_data,
                guide=self.guide,
                legacy_registry=self._adapted(after_effective_registry, proposed_data),
            )
            if not after_report["ok"]:
                raise EngineError(
                    "E_PROPOSED_INVALID",
                    "proposed cache failed validation under post-retirement legacy state",
                    details={"report": after_report},
                    exit_code=1,
                )
            legacy_before_sha = schema.canonical_digest(active_state)
            legacy_after_sha = schema.canonical_digest(after_state)

            approval_digest: str | None = None
            approval_id: str | None = None
            if contract == "structural-request":
                approval_digest, approval_id = self._check_structural_approval(
                    payload,
                    base_sha256=base_sha,
                    auto=auto,
                    summary={
                        "contract": contract,
                        "mode": "structural",
                        "cache": str(self.cache_path.resolve(strict=False)),
                        "baseSha256": base_sha,
                        "viewRef": current_view_ref,
                        "operationTypes": [op.get("type") for op in payload.get("operations", [])],
                        "operationCount": len(payload.get("operations", [])),
                        "editionTrailRows": len(payload.get("editionTrail", [])),
                        "counts": proposal["counts"],
                        "newEntryIds": proposal["newEntryIds"],
                    },
                )

            counts = copy.deepcopy(proposal["counts"])
            flags: list[str] = []
            if contract == "structural-request":
                flags.append("structural")
            if authority_used:
                flags.append("authority-a")
            if newly_retired:
                flags.append("legacy-retired")
            receipt_id = deterministic_receipt_id(change_set_id, expected_sha)
            receipt: dict[str, Any] = {
                "contract": "operation-receipt",
                "ok": True,
                "state": "completed",
                "receiptId": receipt_id,
                "changeSetId": change_set_id,
                "newEntryIds": list(proposal["newEntryIds"]),
                "modifiedEntryIds": list(proposal["modifiedEntryIds"]),
                "counts": counts,
            }
            if flags:
                receipt["flags"] = flags
            receipt_validation = schema.validate_payload(receipt, "operation-receipt")
            if not receipt_validation["ok"]:
                raise EngineError(
                    "E_RECEIPT_INVALID",
                    "generated receipt failed contract validation",
                    details={"report": receipt_validation},
                    exit_code=1,
                )

            now = self._now_iso()
            record: dict[str, Any] = {
                "journalVersion": journal.JOURNAL_VERSION,
                "state": "ready",
                "changeSetId": change_set_id,
                "receiptId": receipt_id,
                "contract": contract,
                "payloadDigest": payload_digest,
                "viewRef": current_view_ref,
                "baseSha256": base_sha,
                "expectedSha256": expected_sha,
                "cachePath": str(self.cache_path.resolve(strict=False)),
                "tempPath": str(self._temp_path_for(change_set_id)),
                "backupPath": str(self._backup_path_for(change_set_id)),
                "approvalId": approval_id,
                "approvalDigest": approval_digest,
                "legacyBeforeSha": legacy_before_sha,
                "legacyAfterSha": legacy_after_sha,
                "legacyAfter": after_state,
                "newlyRetired": newly_retired,
                "newEntryIds": list(proposal["newEntryIds"]),
                "modifiedEntryIds": list(proposal["modifiedEntryIds"]),
                "counts": counts,
                "receipt": receipt,
                "createdAt": now,
                "updatedAt": now,
                "pid": os.getpid(),
                "host": socket.gethostname(),
            }

            # Initialize the persistent legacy active state exactly once, before
            # any journal staging, so later deletion/corruption is fail-closed.
            ensured_state = journal.ensure_active_legacy_state(
                self.config,
                frozen_registry=self.frozen_registry,
                expected_state=active_state,
            )
            if schema.canonical_digest(ensured_state) != legacy_before_sha:
                raise EngineError(
                    "E_LEGACY_STATE_CONFLICT",
                    "persistent legacy active state changed during transaction planning",
                    details={"path": str(journal.active_state_path(self.config))},
                    exit_code=1,
                )

            # Durable staging: ready journal -> backup -> temp -> applying ->
            # expected hash already durable -> atomic swap -> applied.
            self.journal.write_current(record)
            self._fault("after_journal_ready", record, fault_hook)
            try:
                journal.ensure_layout_owner(
                    Path(self.config.paths.backup),
                    self.cache_path,
                    create=True,
                )
            except EngineError as exc:
                if exc.code == "E_IO":
                    raise EngineError(
                        "E_BACKUP_FAILED",
                        exc.message,
                        details=exc.details,
                        exit_code=1,
                    ) from exc
                raise
            staging.create_backup(self.cache_path, self.config.paths.backup, change_set_id, base_raw)
            self._fault("after_backup", record, fault_hook)
            staging.write_temp_cache(self.cache_path, proposed_raw, change_set_id)
            self._fault("after_temp_write", record, fault_hook)
            record["state"] = "applying"
            record["updatedAt"] = self._now_iso()
            self.journal.write_current(record)
            self._fault("after_journal_applying", record, fault_hook)
            self._fault("before_swap", record, fault_hook)
            # Recheck live bytes immediately before the atomic swap; never
            # overwrite a foreign cache modification.
            try:
                live_before_swap = self._read_live()
                live_before_sha = staging.sha256_bytes(live_before_swap)
            except EngineError:
                live_before_sha = None
            if live_before_sha != base_sha:
                self._cleanup_own_temp(change_set_id)
                self._record_state(
                    record,
                    "rolled_back",
                    reason="live-cache-changed-before-swap",
                    rolledBackAt=self._now_iso(),
                    observedCacheSha256=live_before_sha,
                )
                self.journal.write_current(record)
                self._fault("after_journal_rolled_back", record, fault_hook)
                raise EngineError(
                    "E_BASE_CONFLICT",
                    "live cache changed before atomic swap; nothing was overwritten",
                    details={
                        "expectedBaseSha256": base_sha,
                        "observedCacheSha256": live_before_sha,
                        "next": "semantic-decision",
                    },
                    exit_code=1,
                )
            staging.atomic_replace(self._temp_path_for(change_set_id), self.cache_path)
            self._fault("after_swap", record, fault_hook)
            record["state"] = "applied"
            record["updatedAt"] = self._now_iso()
            self.journal.write_current(record)
            self._fault("after_journal_applied", record, fault_hook)

            final = self._complete_post_swap_locked(record, fault_hook=fault_hook)
            self._raise_if_not_completed(final)
            return copy.deepcopy(final["receipt"])

    def _resolve_authority_payload(
        self,
        payload: Mapping[str, Any],
        contract: str,
        *,
        base_data: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Verify registered contract-A authority records and materialize exact claims.

        Draft semantic references are never trusted on their own: an
        ``authorityRef`` is valid only if it matches a locally registered
        update-request and the specific operation preserves the exact
        registered claim with the authoritative status. This applies per
        operation (``entry.insert`` and ``entry.update``); a batch-level
        authorityRef never authorizes an operation that lacks its own
        verified reference. Placeholder ``{"fromAuthority": ref}`` claims are
        replaced before patching; final cache claims are always exact strings.
        """
        effective = copy.deepcopy(dict(payload))
        if contract != "change-set":
            return effective, False
        operations = effective.get("operations", [])
        top_refs = effective.get("authorityRef", [])
        if not isinstance(top_refs, list):
            top_refs = []
        authority_used = False
        base_entries: dict[str, dict[str, Any]] = {}
        if isinstance(base_data, Mapping):
            for category in base_data.get("categories", []):
                if not isinstance(category, Mapping):
                    continue
                for entry in category.get("entries", []):
                    if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                        base_entries[entry["id"]] = entry

        # Any operation that introduces/alters an authoritative claim or status
        # without its own verified operation authorityRef is rejected; status
        # strings or batch references alone carry no epistemic value.
        for index, op in enumerate(operations):
            if not isinstance(op, Mapping):
                continue
            op_type = op.get("type")
            op_path = f"$.operations[{index}]"
            has_ref = isinstance(op.get("authorityRef"), str)
            if op_type == "entry.insert" and isinstance(op.get("entry"), Mapping):
                if self._status_values_include_authoritative(op["entry"].get("statusValues")) and not has_ref:
                    raise EngineError(
                        "E_AUTHORITY_REQUIRED",
                        "user-typed (authoritative) requires a verified registered authorityRef",
                        details={"path": f"{op_path}.entry.statusValues"},
                        exit_code=1,
                    )
            elif op_type == "entry.merge" and isinstance(op.get("newEntry"), Mapping):
                if self._status_values_include_authoritative(op["newEntry"].get("statusValues")):
                    raise EngineError(
                        "E_AUTHORITY_REQUIRED",
                        "user-typed (authoritative) is not allowed without a contract-A authority operation",
                        details={"path": f"{op_path}.newEntry.statusValues"},
                        exit_code=1,
                    )
            elif op_type == "entry.update" and isinstance(op.get("changes"), Mapping):
                changes = op["changes"]
                if self._status_values_include_authoritative(changes.get("statusValues")) and not has_ref:
                    raise EngineError(
                        "E_AUTHORITY_REQUIRED",
                        "user-typed (authoritative) cannot be written by an ordinary update without contract-A verification",
                        details={"path": f"{op_path}.changes.statusValues"},
                        exit_code=1,
                    )
                if not has_ref:
                    existing = base_entries.get(op.get("entryId"))
                    if isinstance(existing, Mapping) and self._status_values_include_authoritative(
                        existing.get("statusValues")
                    ):
                        touched_fields = [
                            field for field in ("claim", "status", "statusValues") if field in changes
                        ]
                        if touched_fields:
                            raise EngineError(
                                "E_AUTHORITY_REQUIRED",
                                "an existing authoritative claim/status can only be changed with a verified authorityRef on this entry.update operation",
                                details={
                                    "path": f"{op_path}.changes",
                                    "fields": touched_fields,
                                    "entryId": op.get("entryId"),
                                },
                                exit_code=1,
                            )
            elif op_type == "openQuestion.resolve":
                resolution = op.get("resolution")
                if isinstance(resolution, Mapping) and self._status_values_include_authoritative(
                    resolution.get("statusValues")
                ):
                    raise EngineError(
                        "E_AUTHORITY_REQUIRED",
                        "user-typed (authoritative) requires a verified registered authorityRef",
                        details={"path": f"{op_path}.resolution.statusValues"},
                        exit_code=1,
                    )
                question_existing = base_entries.get(op.get("questionId"))
                if (
                    isinstance(question_existing, Mapping)
                    and self._status_values_include_authoritative(question_existing.get("statusValues"))
                    and isinstance(resolution, Mapping)
                    and any(field in resolution for field in ("status", "statusValues"))
                ):
                    raise EngineError(
                        "E_AUTHORITY_REQUIRED",
                        "an existing authoritative question status can only be changed with a verified authorityRef on an entry.update operation",
                        details={"path": f"{op_path}.resolution", "entryId": op.get("questionId")},
                        exit_code=1,
                    )
                owner_update = op.get("owningEntryUpdate")
                if isinstance(owner_update, Mapping) and isinstance(owner_update.get("changes"), Mapping):
                    owner_changes = owner_update["changes"]
                    if self._status_values_include_authoritative(
                        owner_changes.get("statusValues")
                    ):
                        raise EngineError(
                            "E_AUTHORITY_REQUIRED",
                            "user-typed (authoritative) cannot be written by an ordinary update without contract-A verification",
                            details={"path": f"{op_path}.owningEntryUpdate.changes.statusValues"},
                            exit_code=1,
                        )
                    owner_existing = base_entries.get(owner_update.get("entryId"))
                    if isinstance(owner_existing, Mapping) and self._status_values_include_authoritative(
                        owner_existing.get("statusValues")
                    ):
                        touched_fields = [
                            field
                            for field in ("claim", "status", "statusValues")
                            if field in owner_changes
                        ]
                        if touched_fields:
                            raise EngineError(
                                "E_AUTHORITY_REQUIRED",
                                "an existing authoritative claim/status can only be changed with a verified authorityRef on an entry.update operation",
                                details={
                                    "path": f"{op_path}.owningEntryUpdate.changes",
                                    "fields": touched_fields,
                                    "entryId": owner_update.get("entryId"),
                                },
                                exit_code=1,
                            )

        if not top_refs:
            return effective, False
        if "A" not in effective.get("sourceContracts", []):
            raise EngineError(
                "E_AUTHORITY_CONTRACT",
                "authorityRef requires sourceContracts to include contract A",
                details={"sourceContracts": effective.get("sourceContracts")},
                exit_code=1,
            )
        records: dict[str, dict[str, Any]] = {}
        for ref in top_refs:
            if not isinstance(ref, str):
                raise EngineError(
                    "E_AUTHORITY_INVALID",
                    "authorityRef must contain only non-empty strings",
                    exit_code=1,
                )
            records[ref] = self.authorities.require(ref)
        for index, op in enumerate(operations):
            if not isinstance(op, dict):
                continue
            op_ref = op.get("authorityRef")
            if op_ref is None:
                continue
            op_path = f"$.operations[{index}]"
            if not isinstance(op_ref, str) or op_ref not in records:
                raise EngineError(
                    "E_AUTHORITY_REQUIRED",
                    "operation authorityRef is not declared in change-set authorityRef",
                    details={"path": f"{op_path}.authorityRef"},
                    exit_code=1,
                )
            record = records[op_ref]
            if record.get("requestedContract") != "A":
                raise EngineError(
                    "E_AUTHORITY_CONTRACT",
                    "authorityRef does not reference a contract-A request",
                    details={"authorityRef": op_ref},
                    exit_code=1,
                )
            op_type = op.get("type")
            if op_type == "entry.insert":
                if not isinstance(op.get("entry"), Mapping):
                    raise EngineError(
                        "E_AUTHORITY_NOT_APPLICABLE",
                        "contract-A entry.insert is missing its entry object",
                        details={"path": op_path, "authorityRef": op_ref},
                        exit_code=1,
                    )
                target = op["entry"]
                target_path = f"{op_path}.entry"
            elif op_type == "entry.update":
                changes = op.get("changes")
                if not isinstance(changes, Mapping):
                    raise EngineError(
                        "E_AUTHORITY_NOT_APPLICABLE",
                        "contract-A entry.update is missing its changes object",
                        details={"path": op_path, "authorityRef": op_ref},
                        exit_code=1,
                    )
                if "claim" not in changes:
                    raise EngineError(
                        "E_AUTHORITY_CLAIM_MISMATCH",
                        "authoritative entry.update must materialize the registered exactClaim in changes.claim",
                        details={"path": f"{op_path}.changes.claim", "authorityRef": op_ref},
                        exit_code=1,
                    )
                target = changes
                target_path = f"{op_path}.changes"
            else:
                raise EngineError(
                    "E_AUTHORITY_NOT_APPLICABLE",
                    "registered contract-A authority is supported only on entry.insert and entry.update",
                    details={"path": op_path, "authorityRef": op_ref},
                    exit_code=1,
                )
            exact_claim = record.get("exactClaim")
            claim = target.get("claim")
            if isinstance(claim, dict):
                from_ref = claim.get("fromAuthority")
                if not isinstance(from_ref, str) or from_ref != op_ref:
                    raise EngineError(
                        "E_AUTHORITY_REF",
                        "claim.fromAuthority must match the operation authorityRef",
                        details={"path": f"{target_path}.claim.fromAuthority"},
                        exit_code=1,
                    )
            elif isinstance(claim, str):
                if claim != exact_claim:
                    raise EngineError(
                        "E_AUTHORITY_CLAIM_MISMATCH",
                        "authoritative claim must match the registered exactClaim verbatim",
                        details={"path": f"{target_path}.claim", "authorityRef": op_ref},
                        exit_code=1,
                    )
            else:
                raise EngineError(
                    "E_AUTHORITY_CLAIM_MISMATCH",
                    "authoritative entry must reference or preserve the registered exactClaim",
                    details={"path": f"{target_path}.claim", "authorityRef": op_ref},
                    exit_code=1,
                )
            status_values = target.get("statusValues")
            if not isinstance(status_values, list) or status_values != ["user-typed (authoritative)"]:
                raise EngineError(
                    "E_AUTHORITY_STATUS",
                    "contract-A entry must carry exactly the authoritative status",
                    details={"path": f"{target_path}.statusValues", "authorityRef": op_ref},
                    exit_code=1,
                )
            # Materialize the registered text verbatim; the Writer's placeholder
            # or copied string is never trusted over the registered request.
            target["claim"] = exact_claim
            authority_used = True
        return effective, authority_used

    @staticmethod
    def _status_values_include_authoritative(value: Any) -> bool:
        return isinstance(value, list) and "user-typed (authoritative)" in value

    def _check_structural_approval(
        self,
        payload: Mapping[str, Any],
        *,
        base_sha256: str,
        auto: bool,
        summary: Mapping[str, Any],
    ) -> tuple[str, str]:
        digest = structural_approval_digest(
            payload, base_sha256=base_sha256, cache_path=self.cache_path
        )
        approval_ref = payload.get("approvalRef")
        if isinstance(approval_ref, str) and approval_ref.startswith("apr_"):
            try:
                self.approvals.verify_for_apply(
                    approval_ref, digest=digest, base_sha256=base_sha256
                )
            except EngineError as exc:
                details = dict(exc.details)
                details.update(
                    {
                        "approvalRef": approval_ref,
                        "approvalDigest": digest,
                        "digest": digest,
                        "baseSha256": base_sha256,
                        "summary": copy.deepcopy(dict(summary)),
                        "autoIgnored": bool(auto),
                    }
                )
                if exc.code == "E_APPROVAL_REQUIRED":
                    details.setdefault("next", "consent-approve")
                raise EngineError(exc.code, exc.message, details=details, exit_code=exc.exit_code) from exc
            return digest, approval_ref
        # A placeholder reference creates/reuses a pending local approval
        # request; no mutation of cache/journal occurs until human approval.
        pending = self.approvals.create_pending(
            digest, base_sha256, summary=summary
        )
        raise EngineError(
            "E_APPROVAL_REQUIRED",
            "explicit interactive approval is required for structural operations",
            details={
                "pendingId": pending["pendingId"],
                "approvalDigest": digest,
                "digest": digest,
                "baseSha256": base_sha256,
                "viewRef": summary.get("viewRef"),
                "summary": copy.deepcopy(dict(summary)),
                "next": "consent-approve",
                "auto": bool(auto),
                "autoIgnored": bool(auto),
                "autoCreatesConsent": False,
            },
            exit_code=1,
        )

    # --------------------------------------------------------------- recovery
    def _escalated_error(self, record: Mapping[str, Any]) -> EngineError:
        return EngineError(
            "E_TRANSACTION_ESCALATED",
            "an unresolved cache transaction requires human inspection; new writes are blocked",
            details={
                "state": "escalated",
                "changeSetId": record.get("changeSetId"),
                "reason": record.get("reason"),
                "cacheSha256": record.get("observedCacheSha256"),
                "journalPath": str(self.journal.current_path),
                "next": "human-inspection",
            },
            exit_code=1,
        )

    def _raise_if_not_completed(self, record: Mapping[str, Any]) -> None:
        state = record.get("state")
        if state == "completed":
            return
        if state == "escalated":
            raise self._escalated_error(record)
        if state == "rolled_back":
            raise EngineError(
                "E_POST_VALIDATION_FAILED",
                "transaction was rolled back to the backup; nothing was committed",
                details={
                    "state": "rolled_back",
                    "changeSetId": record.get("changeSetId"),
                    "reason": record.get("reason"),
                },
                exit_code=1,
            )
        raise EngineError(
            "E_TRANSACTION_UNRESOLVED",
            "transaction did not reach completed state",
            details={"state": state, "changeSetId": record.get("changeSetId")},
            exit_code=1,
        )

    def _record_state(self, record: dict[str, Any], state: str, **extra: Any) -> dict[str, Any]:
        record["state"] = state
        record["updatedAt"] = self._now_iso()
        for key, value in extra.items():
            record[key] = value
        return record

    def _write_escalated(
        self,
        record: dict[str, Any],
        *,
        reason: str,
        observed_cache_sha: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        extra: dict[str, Any] = {
            "reason": reason,
            "escalatedAt": self._now_iso(),
        }
        if observed_cache_sha is not None:
            extra["observedCacheSha256"] = observed_cache_sha
        if details:
            extra["escalationDetails"] = copy.deepcopy(dict(details))
        self._record_state(record, "escalated", **extra)
        self.journal.write_current(record)
        return record

    def _complete_post_swap_locked(
        self,
        record: dict[str, Any],
        *,
        fault_hook: Callable[[str, Mapping[str, Any]], Any] | None,
    ) -> dict[str, Any]:
        change_set_id = record["changeSetId"]
        expected_sha = record["expectedSha256"]
        base_sha = record["baseSha256"]
        receipt = record["receipt"]

        try:
            live_raw = self._read_live()
        except EngineError as exc:
            return self._write_escalated(
                record,
                reason="cache-missing-after-swap",
                details={"error": exc.code},
            )
        live_sha = staging.sha256_bytes(live_raw)
        if live_sha != expected_sha:
            return self._write_escalated(
                record,
                reason="cache-state-unknown",
                observed_cache_sha=live_sha,
            )

        # Post-validation under the post-retirement legacy registry.
        post_ok = True
        post_report: dict[str, Any] | None = None
        try:
            live_data = _parse_cache_bytes(live_raw, path=self.cache_path)
            legacy_after = record.get("legacyAfter")
            if not isinstance(legacy_after, dict):
                raise EngineError("E_JOURNAL_CORRUPT", "journal missing legacyAfter state", exit_code=1)
            after_registry = self._effective_registry(legacy_after)
            post_report = validation.validate_cache_document(
                live_data,
                guide=self.guide,
                legacy_registry=self._adapted(after_registry, live_data),
            )
            post_ok = bool(post_report["ok"])
        except EngineError as exc:
            post_ok = False
            post_report = {"ok": False, "errors": [{"code": exc.code, "message": exc.message}]}
        if not post_ok:
            validation_error_codes = [
                item.get("code")
                for item in (post_report or {}).get("errors", [])
                if isinstance(item, dict)
            ][:10]
            if record.get("state") == "validated":
                # In validated state legacy/approval effects may already be
                # committed; do not silently roll the cache back under them.
                return self._write_escalated(
                    record,
                    reason="post-validation-failed-after-validation",
                    observed_cache_sha=live_sha,
                    details={"validationErrorCodes": validation_error_codes},
                )
            # Restore the verified base backup only if live bytes are still the
            # expected transaction result; never overwrite foreign live state.
            try:
                current_live_sha = staging.sha256_file(self.cache_path)
            except EngineError:
                current_live_sha = None
            if current_live_sha != expected_sha:
                return self._write_escalated(
                    record,
                    reason="cache-state-changed-before-restore",
                    observed_cache_sha=current_live_sha,
                    details={"validationErrorCodes": validation_error_codes},
                )
            # Persist explicit rollback intent before touching live bytes so a
            # crash during/after restore is deterministically recoverable.
            self._record_state(
                record,
                "applied",
                rollbackTarget="base",
                rollbackReason="post-validation-failed",
                validationErrorCodes=validation_error_codes,
            )
            self.journal.write_current(record)
            self._fault("after_rollback_intent", record, fault_hook)
            self._fault("before_restore", record, fault_hook)
            backup_path = self._backup_path_for(change_set_id)
            try:
                staging.restore_from_backup(
                    backup_path,
                    self.cache_path,
                    base_sha,
                    temp_path=self._rollback_temp_path_for(change_set_id),
                )
            except EngineError as exc:
                return self._write_escalated(
                    record,
                    reason="post-validation-failed-restore-failed",
                    observed_cache_sha=live_sha,
                    details={
                        "restoreError": exc.code,
                        "validationErrorCodes": validation_error_codes,
                    },
                )
            self._fault("after_restore", record, fault_hook)
            try:
                restored_sha = staging.sha256_file(self.cache_path)
            except EngineError:
                restored_sha = None
            if restored_sha != base_sha:
                return self._write_escalated(
                    record,
                    reason="post-validation-restore-mismatch",
                    observed_cache_sha=restored_sha,
                )
            self._cleanup_own_temp(change_set_id)
            self._record_state(
                record,
                "rolled_back",
                reason="post-validation-failed",
                rolledBackAt=self._now_iso(),
                validationErrorCodes=validation_error_codes,
            )
            self.journal.write_current(record)
            self._fault("after_journal_rolled_back", record, fault_hook)
            return record
        self._fault("after_post_validate", record, fault_hook)

        # Re-check live cache immediately before persisting validation state.
        try:
            recheck_raw = self._read_live()
            recheck_sha = staging.sha256_bytes(recheck_raw)
        except EngineError:
            recheck_sha = None
        if recheck_sha != expected_sha:
            return self._write_escalated(
                record,
                reason="cache-state-changed-during-validation",
                observed_cache_sha=recheck_sha,
            )

        # Reconcile persistent active legacy retirement state idempotently.
        try:
            current_legacy = self._load_active_state(missing_ok=False)
        except EngineError as exc:
            return self._write_escalated(
                record,
                reason="legacy-state-corrupt",
                observed_cache_sha=live_sha,
                details={"error": exc.code},
            )
        current_legacy_sha = schema.canonical_digest(current_legacy)
        before_sha = record.get("legacyBeforeSha")
        after_sha = record.get("legacyAfterSha")
        legacy_after = record.get("legacyAfter")
        if not isinstance(legacy_after, dict):
            return self._write_escalated(
                record, reason="legacy-state-unknown", observed_cache_sha=live_sha
            )
        if current_legacy_sha == before_sha:
            if after_sha != before_sha:
                try:
                    journal.write_active_legacy_state(self.config, legacy_after)
                    persisted = self._load_active_state(missing_ok=False)
                except EngineError as exc:
                    return self._write_escalated(
                        record,
                        reason="legacy-state-write-failed",
                        observed_cache_sha=live_sha,
                        details={"error": exc.code},
                    )
                if schema.canonical_digest(persisted) != after_sha:
                    return self._write_escalated(
                        record,
                        reason="legacy-state-persist-mismatch",
                        observed_cache_sha=live_sha,
                    )
                self._fault("after_legacy_write", record, fault_hook)
        elif current_legacy_sha == after_sha:
            # Idempotent replay after an interrupted recovery.
            pass
        else:
            return self._write_escalated(
                record,
                reason="legacy-state-unknown",
                observed_cache_sha=live_sha,
                details={"expectedBefore": before_sha, "expectedAfter": after_sha},
            )

        if record.get("state") != "validated":
            self._record_state(record, "validated", validatedAt=self._now_iso())
            self.journal.write_current(record)
            self._fault("after_journal_validated", record, fault_hook)

        approval_id = record.get("approvalId")
        if approval_id:
            try:
                approval_record = self.approvals.get(approval_id)
                if approval_record is None:
                    raise EngineError("E_APPROVAL_NOT_FOUND", "approval record not found", exit_code=1)
                if (
                    approval_record.get("approvalDigest") != record.get("approvalDigest")
                    or approval_record.get("baseSha256") != record.get("baseSha256")
                ):
                    raise EngineError(
                        "E_APPROVAL_MISMATCH",
                        "approval record no longer matches the journal binding",
                        exit_code=1,
                    )
                self.approvals.consume(approval_id, change_set_id)
            except EngineError as exc:
                return self._write_escalated(
                    record,
                    reason="approval-state-invalid",
                    observed_cache_sha=live_sha,
                    details={"error": exc.code, "approvalId": approval_id},
                )
            self._fault("after_approval_consume", record, fault_hook)

        # Final live bytes check before committing the completed receipt.
        try:
            final_live_sha = staging.sha256_file(self.cache_path)
        except EngineError:
            final_live_sha = None
        if final_live_sha != expected_sha:
            return self._write_escalated(
                record,
                reason="cache-state-changed-before-receipt",
                observed_cache_sha=final_live_sha,
            )

        completed_internal = {
            "journalVersion": journal.JOURNAL_VERSION,
            "changeSetId": change_set_id,
            "payloadDigest": record.get("payloadDigest"),
            "baseSha256": base_sha,
            "expectedSha256": expected_sha,
            "backupPath": str(self._backup_path_for(change_set_id)),
            "legacyRetiredKeys": sorted((record.get("legacyAfter") or {}).get("retired", {}).keys()),
            "receipt": receipt,
        }
        self.journal.write_completed(
            change_set_id,
            str(record.get("payloadDigest")),
            receipt,
            self._now_iso(),
            extra=completed_internal,
        )
        self._fault("after_completed_receipt", record, fault_hook)
        self._record_state(
            record,
            "completed",
            completedAt=self._now_iso(),
            backupPath=str(self._backup_path_for(change_set_id)),
        )
        self.journal.write_current(record)
        self._fault("after_journal_completed", record, fault_hook)
        self._cleanup_own_temp(change_set_id)
        return record

    def _recover_locked(
        self,
        *,
        fault_hook: Callable[[str, Mapping[str, Any]], Any] | None,
    ) -> dict[str, Any] | None:
        record = self.journal.load_current()
        if record is None:
            return None
        recorded_cache = record.get("cachePath")
        if (
            isinstance(recorded_cache, str)
            and journal.canonical_identity_key(recorded_cache)
            != journal.canonical_identity_key(self.cache_path)
        ):
            raise EngineError(
                "E_CACHE_CONFIG_CONFLICT",
                "journal belongs to a different cache; refusing to ignore or reuse it",
                details={
                    "journalCachePath": recorded_cache,
                    "configuredCachePath": str(self.cache_path),
                    "journalPath": str(self.journal.current_path),
                },
                exit_code=1,
            )
        state = record.get("state")
        if state in ("completed", "rolled_back", "escalated"):
            # Ensure a completed record has its durable index entry even if an
            # earlier process stopped between index write and state update.
            if state == "completed":
                self._ensure_completed_index(record, fault_hook=fault_hook)
            return record
        if state not in ("ready", "applying", "applied", "validated"):
            raise EngineError(
                "E_JOURNAL_CORRUPT",
                f"unknown journal state: {state!r}",
                details={"path": str(self.journal.current_path)},
                exit_code=1,
            )
        change_set_id = record.get("changeSetId")
        if not isinstance(change_set_id, str) or not _CS_RE.match(change_set_id):
            raise EngineError(
                "E_JOURNAL_CORRUPT",
                "journal changeSetId is invalid",
                details={"path": str(self.journal.current_path)},
                exit_code=1,
            )

        try:
            live_raw = self._read_live()
            live_sha: str | None = staging.sha256_bytes(live_raw)
        except EngineError:
            live_sha = None

        base_sha = record.get("baseSha256")
        expected_sha = record.get("expectedSha256")
        if state in ("ready", "applying"):
            if live_sha == base_sha:
                # Swap never occurred: cleanup our temporary file and roll back;
                # legacy state and approval are untouched.
                self._cleanup_own_temp(change_set_id)
                self._record_state(
                    record,
                    "rolled_back",
                    reason="base-unchanged",
                    rolledBackAt=self._now_iso(),
                )
                self.journal.write_current(record)
                self._fault("after_journal_rolled_back", record, fault_hook)
                return record
            if live_sha == expected_sha:
                # Atomic swap completed before journal state transitioned.
                self._record_state(record, "applied", appliedAt=self._now_iso())
                self.journal.write_current(record)
                self._fault("after_journal_applied", record, fault_hook)
                return self._complete_post_swap_locked(record, fault_hook=fault_hook)
            return self._write_escalated(
                record,
                reason="cache-state-unknown",
                observed_cache_sha=live_sha,
            )
        if (
            state == "applied"
            and record.get("rollbackTarget") == "base"
            and live_sha == base_sha
        ):
            # A post-validation rollback completed its atomic restore before
            # the journal state was updated to rolled_back.
            self._cleanup_own_temp(change_set_id)
            self._record_state(
                record,
                "rolled_back",
                reason=record.get("rollbackReason") or "post-validation-failed",
                rolledBackAt=self._now_iso(),
            )
            self.journal.write_current(record)
            self._fault("after_journal_rolled_back", record, fault_hook)
            return record
        # applied / validated states require exact expected live bytes.
        if live_sha != expected_sha:
            return self._write_escalated(
                record,
                reason="cache-state-unknown",
                observed_cache_sha=live_sha,
            )
        return self._complete_post_swap_locked(record, fault_hook=fault_hook)

    def _ensure_completed_index(
        self,
        record: dict[str, Any],
        *,
        fault_hook: Callable[[str, Mapping[str, Any]], Any] | None,
    ) -> None:
        change_set_id = record.get("changeSetId")
        if not isinstance(change_set_id, str) or not record.get("payloadDigest"):
            return
        existing = self.journal.load_completed(change_set_id)
        if existing is not None:
            return
        receipt = record.get("receipt")
        if not isinstance(receipt, dict):
            return
        self.journal.write_completed(
            change_set_id,
            str(record["payloadDigest"]),
            receipt,
            str(record.get("completedAt") or self._now_iso()),
            extra={
                "journalVersion": journal.JOURNAL_VERSION,
                "changeSetId": change_set_id,
                "payloadDigest": record.get("payloadDigest"),
                "baseSha256": record.get("baseSha256"),
                "expectedSha256": record.get("expectedSha256"),
                "backupPath": record.get("backupPath"),
                "receipt": receipt,
            },
        )
        self._fault("after_completed_receipt", record, fault_hook)

    # --------------------------------------------------------------- public recovery
    def recover(
        self,
        *,
        fault_hook: Callable[[str, Mapping[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        with journal.CacheFileLock(
            self.lock_path,
            timeout_seconds=self.config.runtime.lock_timeout_seconds,
        ):
            journal.ensure_cache_binding(
                self.config,
                self.cache_path,
                created_at=self._now_iso(),
            )
            record = self._recover_locked(fault_hook=fault_hook)
            if record is None:
                return {"recovered": False, "state": "none"}
            state = record.get("state")
            if state == "escalated":
                raise self._escalated_error(record)
            result: dict[str, Any] = {
                "recovered": True,
                "state": state,
                "changeSetId": record.get("changeSetId"),
            }
            if state == "completed" and isinstance(record.get("receipt"), dict):
                result["receipt"] = copy.deepcopy(record["receipt"])
            if state == "rolled_back":
                result["reason"] = record.get("reason")
            return result

    def status(self) -> dict[str, Any]:
        """Read-only status of the current journal and active legacy state."""
        record = self.journal.load_current()
        if record is not None:
            state = record.get("state")
            if state not in journal.JOURNAL_STATES:
                raise EngineError(
                    "E_JOURNAL_CORRUPT",
                    "unknown journal state",
                    details={"path": str(self.journal.current_path)},
                    exit_code=1,
                )
        active = self._load_active_state_for_planning()
        return {
            "journal": copy.deepcopy(record),
            "legacy": {
                "retiredCount": len(active.get("retired", {})),
                "retiredKeys": sorted(active.get("retired", {})),
            },
            "lockPath": str(self.lock_path),
            "identity": journal.inspect_cache_binding(self.config, self.cache_path),
            "cacheSha256": staging.sha256_file(self.cache_path) if self.cache_path.exists() else None,
        }


def apply_change_set(
    config: Any,
    payload: Mapping[str, Any],
    *,
    auto: bool = False,
    guide: Mapping[str, Any] | str | Path | None = None,
    frozen_registry: Mapping[str, Any] | None = None,
    fault_hook: Callable[[str, Mapping[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    engine = CacheApplyEngine(
        config,
        guide=guide,
        frozen_registry=frozen_registry,
        fault_hook=fault_hook,
    )
    return engine.apply(payload, auto=auto, fault_hook=fault_hook)


def recover_cache(
    config: Any,
    *,
    fault_hook: Callable[[str, Mapping[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    engine = CacheApplyEngine(config, fault_hook=fault_hook)
    return engine.recover(fault_hook=fault_hook)
