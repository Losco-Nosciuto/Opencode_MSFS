"""Deterministic dump-ingestion recovery and safe cleanup (M9.07).

Recovery reads only existing persisted state and never creates a parallel
persistence system:

* staged inventory JSON (work items, ``requestRef``/``resultRef``/receipt refs);
* immutable result artifacts in the artifact registry (verified via existing
  registry APIs);
* the cache transaction journal and completed receipt index.

It classifies work items by deterministic evidence (sealed artifacts and
explicit refs), reports already-applied changes and operations still needing
reconciliation, and decides cleanup safety from actual workflow state. Results
are never interpreted semantically and artifact/dump contents are never copied
into the recovery report or modified. Cleanup removes only known transient
extracts/inventory files inside the configured staging area and only when the
computed state proves safety.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

from . import journal, registry, schema, staging, validation, views
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M9.09"

_LEGACY_EXCLUSION_STATUSES = {"cancelled", "canceled", "excluded", "skipped"}
_LEGACY_NO_MUTATION_STATUSES = {
    "dropped",
    "no-mutation",
    "no_mutation",
    "no-mutation-needed",
    "nomutation",
}
_TERMINAL_NO_MUTATION_STATUSES = _LEGACY_EXCLUSION_STATUSES | _LEGACY_NO_MUTATION_STATUSES
_ACTIVE_STATUSES = {"researching", "partial", "in_progress", "in-progress", "active", "running"}
_DISPOSITIONS = {"dropped", "no-mutation"}
_ENGINE_ITEM_KEYS = {
    "id", "requestRef", "status", "resultRefs", "partialResultRefs", "changeSetId",
    "receiptId", "disposition", "dispositionReason", "dispositionResultRefs",
    "candidateViewRef", "candidates", "appliedReceipts", "batchId",
}
_LINK_KEYS = (
    "appliedChangeSetIds",
    "appliedReceiptIds",
    "changeSetIds",
    "receiptIds",
    "changeSetId",
    "receiptId",
)


def _staging_root(config: Any) -> Path:
    return Path(config.paths.staging).expanduser().resolve(strict=False)


def _resolve_inventory_path(config: Any, inventory_path: str | os.PathLike[str] | None = None) -> Path:
    root = _staging_root(config)
    if inventory_path is not None:
        raw = Path(os.path.expanduser(os.fspath(inventory_path)))
        candidate = raw if raw.is_absolute() else root / raw
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(root):
            raise EngineError(
                "E_INGEST_PATH",
                "inventory path must be inside the configured staging root",
                details={"inventoryPath": str(resolved), "staging": str(root)},
                exit_code=2,
            )
        if not resolved.is_file():
            raise EngineError(
                "E_INGEST_INVENTORY_NOT_FOUND",
                "staged dump inventory not found",
                details={"inventoryPath": str(resolved)},
                exit_code=1,
            )
        return resolved
    inventory_dir = root / "inventory"
    candidates = sorted(path for path in inventory_dir.glob("*.json") if path.is_file()) if inventory_dir.is_dir() else []
    if not candidates:
        raise EngineError(
            "E_INGEST_INVENTORY_NOT_FOUND",
            "no staged dump inventory found under configured staging/inventory",
            details={"staging": str(root)},
            exit_code=1,
        )
    if len(candidates) > 1:
        raise EngineError(
            "E_INGEST_INVENTORY_AMBIGUOUS",
            "multiple staged inventories exist; pass an explicit inventory path",
            details={"candidates": [str(path) for path in candidates]},
            exit_code=1,
        )
    return candidates[0].resolve(strict=False)


def _read_inventory(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise EngineError(
            "E_INGEST_INVENTORY_READ",
            f"cannot read staged inventory: {exc}",
            details={"path": str(path), "reason": str(exc)},
            exit_code=1,
        ) from exc
    try:
        data = loads_strict(text)
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_INGEST_INVENTORY_INVALID",
            f"staged inventory is not valid JSON: {exc.msg}",
            details={"path": str(path), "line": exc.lineno, "column": exc.colno},
            exit_code=1,
        ) from exc
    except StrictJSONError as exc:
        raise EngineError(
            "E_INGEST_INVENTORY_INVALID",
            f"staged inventory is not valid strict JSON: {exc}",
            details={"path": str(path)},
            exit_code=1,
        ) from exc
    if not isinstance(data, dict):
        raise EngineError(
            "E_INGEST_INVENTORY_INVALID",
            "staged inventory root must be an object",
            details={"path": str(path)},
            exit_code=1,
        )
    items = data.get("items")
    if not isinstance(items, list):
        raise EngineError(
            "E_INGEST_INVENTORY_INVALID",
            "staged inventory must contain an `items` array",
            details={"path": str(path)},
            exit_code=1,
        )
    seen_ids: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise EngineError(
                "E_INGEST_INVENTORY_INVALID",
                "inventory item must be an object",
                details={"path": str(path), "index": index},
                exit_code=1,
            )
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id.strip():
            raise EngineError(
                "E_INGEST_INVENTORY_INVALID",
                "inventory item requires a non-empty string id",
                details={"path": str(path), "index": index},
                exit_code=1,
            )
        if item_id in seen_ids:
            raise EngineError(
                "E_INGEST_INVENTORY_INVALID",
                "inventory item ids must be unique",
                details={"path": str(path), "id": item_id},
                exit_code=1,
            )
        seen_ids.add(item_id)
    return data


def _first_string(mapping: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = mapping.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise EngineError(
                "E_INGEST_INVENTORY_INVALID",
                f"inventory field `{key}` must be a non-empty string",
                details={"field": key},
                exit_code=1,
            )
        return value.strip()
    return None


def _string_list(mapping: Mapping[str, Any], keys: tuple[str, ...]) -> list[str]:
    values: list[str] = []
    for key in keys:
        if key not in mapping:
            continue
        raw = mapping[key]
        if isinstance(raw, str):
            candidates = [raw]
        elif isinstance(raw, list):
            candidates = raw
        elif raw is None:
            candidates = []
        else:
            raise EngineError(
                "E_INGEST_INVENTORY_INVALID",
                f"inventory field `{key}` must be a string or string list",
                details={"field": key},
                exit_code=1,
            )
        for value in candidates:
            if not isinstance(value, str) or not value.strip():
                raise EngineError(
                    "E_INGEST_INVENTORY_INVALID",
                    f"inventory field `{key}` must contain non-empty strings",
                    details={"field": key},
                    exit_code=1,
                )
            item = value.strip()
            if item not in values:
                values.append(item)
    return values


def _receipt_summary(record: Mapping[str, Any], receipt: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    return {
        "changeSetId": record.get("changeSetId"),
        "receiptId": receipt.get("receiptId"),
        "state": receipt.get("state"),
        "newEntryIds": list(receipt.get("newEntryIds") or []),
        "modifiedEntryIds": list(receipt.get("modifiedEntryIds") or []),
        "counts": copy.deepcopy(receipt.get("counts") or {}),
        "flags": list(receipt.get("flags") or []),
        "completedAt": record.get("completedAt"),
        "source": source,
    }


def _load_journal_state(config: Any) -> dict[str, Any]:
    """Read current/completed journal records without mutating them."""
    applied: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    by_change_set: dict[str, dict[str, Any]] = {}
    by_receipt: dict[str, dict[str, Any]] = {}

    def add_record(record: Mapping[str, Any], source: str, path: Path) -> None:
        receipt = record.get("receipt")
        change_set_id = record.get("changeSetId")
        if not isinstance(change_set_id, str) or not isinstance(receipt, dict):
            pending.append(
                {
                    "kind": "receipt-invalid",
                    "path": str(path),
                    "message": "completed journal record is missing changeSetId or receipt",
                }
            )
            return
        report = schema.validate_payload(receipt, mode="receipt")
        if not report.get("ok") or receipt.get("state") != "completed":
            pending.append(
                {
                    "kind": "receipt-invalid",
                    "path": str(path),
                    "changeSetId": change_set_id,
                    "message": "journal receipt is not a valid completed operation receipt",
                }
            )
            return
        summary = _receipt_summary(record, receipt, source=source)
        if change_set_id not in by_change_set:
            applied.append(summary)
            by_change_set[change_set_id] = summary
            receipt_id = receipt.get("receiptId")
            if isinstance(receipt_id, str) and receipt_id:
                by_receipt[receipt_id] = summary

    completed_dir = Path(config.paths.journal) / "completed"
    if completed_dir.is_dir():
        for path in sorted(completed_dir.glob("cs_*.json")):
            try:
                raw = path.read_text(encoding="utf-8-sig")
                record = loads_strict(raw)
            except (OSError, json.JSONDecodeError, StrictJSONError) as exc:
                pending.append(
                    {
                        "kind": "journal-corrupt",
                        "path": str(path),
                        "message": f"cannot read completed receipt record: {exc}",
                    }
                )
                continue
            if not isinstance(record, dict) or record.get("journalVersion") != journal.JOURNAL_VERSION:
                pending.append(
                    {
                        "kind": "journal-corrupt",
                        "path": str(path),
                        "message": "completed receipt record has unsupported structure/version",
                    }
                )
                continue
            add_record(record, "completed-journal", path)

    current_record: dict[str, Any] | None = None
    current_state: str | None = None
    current_path = Path(config.paths.journal) / "current.json"
    if current_path.is_file():
        try:
            current_record = journal.JournalStore(config).load_current()
        except EngineError as exc:
            pending.append(
                {
                    "kind": "journal-corrupt",
                    "path": str(current_path),
                    "message": exc.message,
                    "code": exc.code,
                }
            )
            current_record = None
        if current_record is not None:
            current_state = current_record.get("state")
            if current_state == "completed":
                add_record(current_record, "current-journal", current_path)
            elif current_state in ("ready", "applying", "applied", "validated"):
                pending.append(
                    {
                        "kind": "transaction-pending",
                        "state": current_state,
                        "changeSetId": current_record.get("changeSetId"),
                        "next": "cache-recover",
                    }
                )
            elif current_state == "escalated":
                pending.append(
                    {
                        "kind": "transaction-escalated",
                        "state": current_state,
                        "changeSetId": current_record.get("changeSetId"),
                        "reason": current_record.get("reason"),
                        "next": "human-inspection",
                    }
                )
            elif current_state == "rolled_back":
                pending.append(
                    {
                        "kind": "transaction-rolled-back",
                        "state": current_state,
                        "changeSetId": current_record.get("changeSetId"),
                        "reason": current_record.get("reason"),
                    }
                )
            elif current_state is not None:
                pending.append(
                    {
                        "kind": "journal-state-unknown",
                        "state": current_state,
                        "changeSetId": current_record.get("changeSetId"),
                    }
                )

    return {
        "appliedChanges": applied,
        "pending": pending,
        "byChangeSet": by_change_set,
        "byReceipt": by_receipt,
        "currentState": current_state,
    }


def _artifact_metadata(
    *,
    contract: str,
    result_ref: str,
    envelope: Mapping[str, Any],
) -> dict[str, Any]:
    findings = envelope.get("findings")
    limitations = envelope.get("limitations")
    return {
        "resultRef": result_ref,
        "contract": contract,
        "requestRef": envelope.get("requestRef"),
        "outcome": envelope.get("outcome") if contract == "scout-result" else None,
        "findingCount": len(findings) if isinstance(findings, list) else 0,
        "limitationCount": len(limitations) if isinstance(limitations, list) else 0,
        "sealedAt": envelope.get("sealedAt"),
        "payloadSha256": envelope.get("payloadSha256"),
    }


def _collect_artifacts(
    store: registry.ArtifactRegistry,
    request_ref: str | None,
    explicit_refs: list[str],
    explicit_partial_refs: list[str],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    artifacts: dict[str, dict[str, Any]] = {}
    pending: list[dict[str, Any]] = []
    explicit_partial_set = set(explicit_partial_refs)

    for ref in explicit_refs + [r for r in explicit_partial_refs if r not in explicit_refs]:
        try:
            envelope = store.get_result(ref, summary=False)
        except EngineError as exc:
            pending.append(
                {
                    "kind": "artifact-missing",
                    "resultRef": ref,
                    "code": exc.code,
                    "message": exc.message,
                }
            )
            continue
        wrapper_path = store.results_dir / f"{ref}.json"
        try:
            wrapper = loads_strict(wrapper_path.read_text(encoding="utf-8-sig"))
            contract = str(wrapper.get("contract"))
        except Exception as exc:  # pragma: no cover - get_result already verified file
            pending.append(
                {
                    "kind": "artifact-invalid",
                    "resultRef": ref,
                    "message": str(exc),
                }
            )
            continue
        envelope_request_ref = envelope.get("requestRef")
        if not request_ref or envelope_request_ref != request_ref:
            # Foreign artifacts (or artifacts referenced by an item with no
            # requestRef) are never treated as this item's final result.
            pending.append(
                {
                    "kind": "artifact-request-mismatch",
                    "resultRef": ref,
                    "expectedRequestRef": request_ref,
                    "actualRequestRef": envelope_request_ref,
                }
            )
            continue
        artifacts[ref] = _artifact_metadata(contract=contract, result_ref=ref, envelope=envelope)

    if request_ref:
        try:
            found = store.find_results_by_request_ref(request_ref)
        except EngineError as exc:
            pending.append(
                {
                    "kind": "artifact-registry-error",
                    "requestRef": request_ref,
                    "code": exc.code,
                    "message": exc.message,
                }
            )
        else:
            for summary in found.get("results", []):
                result_ref = summary.get("resultRef")
                if not isinstance(result_ref, str) or result_ref in artifacts:
                    continue
                # find_results_by_request_ref verifies integrity and returns
                # metadata only; no findings/claims are copied into recovery state.
                artifacts[result_ref] = {
                    "resultRef": result_ref,
                    "contract": summary.get("contract"),
                    "requestRef": summary.get("requestRef"),
                    "outcome": summary.get("outcome") if summary.get("contract") == "scout-result" else None,
                    "findingCount": summary.get("findingCount", 0),
                    "limitationCount": len(summary.get("limitations") or []),
                    "sealedAt": summary.get("sealedAt"),
                    "payloadSha256": summary.get("payloadSha256"),
                }
    # Mark explicit partial refs so classification does not reinterpret them semantically.
    for ref in explicit_partial_set:
        if ref in artifacts:
            artifacts[ref]["declaredPartial"] = True
    return artifacts, pending


def _research_required(raw_item: Mapping[str, Any]) -> bool:
    """Items are research-required unless explicitly marked false at consolidation.

    Missing, malformed or non-boolean legacy metadata is treated conservatively as
    research-required; the flag cannot be toggled retroactively by resolve.
    """
    return raw_item.get("researchRequired") is not False


def _verified_result_refs(
    artifacts: Mapping[str, Mapping[str, Any]],
    partial_ids: set[str],
    request_ref: str | None,
) -> list[str]:
    """Return verified final result refs matching the item's exact requestRef."""
    if not isinstance(request_ref, str) or not request_ref:
        return []
    refs: list[str] = []
    for ref, meta in artifacts.items():
        if not isinstance(ref, str) or ref in partial_ids:
            continue
        if meta.get("contract") not in registry.RESULT_CONTRACTS:
            continue
        if meta.get("requestRef") != request_ref:
            continue
        refs.append(ref)
    return sorted(set(refs))


def _declared_disposition_refs(raw_item: Mapping[str, Any]) -> list[str] | None:
    raw = raw_item.get("dispositionResultRefs")
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    refs: list[str] = []
    for ref in raw:
        if not isinstance(ref, str) or not ref.strip():
            return None
        refs.append(ref)
    return refs


def _string_mapping_bool(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _collect_candidates(
    config: Any,
    inventory: Mapping[str, Any],
    inventory_path: Path,
    source_dump: Path | None,
) -> tuple[list[str], dict[str, Path]]:
    root = _staging_root(config)
    protected_roots: list[Path] = []
    for raw in (
        config.paths.artifact,
        config.paths.state,
        config.paths.journal,
        config.paths.backup,
        config.paths.log,
        config.paths.cache,
    ):
        protected_roots.append(Path(raw).expanduser().resolve(strict=False))
    if source_dump is not None:
        protected_roots.append(source_dump.resolve(strict=False))

    candidates: dict[str, Path] = {}

    def protected(path: Path) -> bool:
        for item in protected_roots:
            if path == item or path.is_relative_to(item):
                return True
        return False

    def add(path_value: str | Path) -> None:
        raw = Path(os.path.expanduser(os.fspath(path_value)))
        candidate = raw if raw.is_absolute() else root / raw
        try:
            resolved = candidate.resolve(strict=False)
        except OSError:
            return
        if not resolved.is_relative_to(root) or resolved == root:
            return
        if protected(resolved) or not resolved.is_file():
            return
        rel = resolved.relative_to(root).as_posix()
        candidates[rel] = resolved

    add(inventory_path)
    digest_raw = _first_string(inventory, ("digestPath", "digest_path"))
    if digest_raw:
        digest_path = Path(os.path.expanduser(digest_raw))
        if not digest_path.is_absolute():
            digest_path = root / digest_path
        add(digest_path)
        # A bare basename is conventionally under staging/extracts.
        if not digest_raw.startswith(("/", "\\")) and "/" not in digest_raw and "\\" not in digest_raw:
            add(root / "extracts" / digest_raw)

    extracts: list[str] = []
    shaping = inventory.get("shaping")
    if isinstance(shaping, dict):
        extracts.extend(_string_list(shaping, ("extracts", "extractFiles", "files")))
        shaping_digest = _first_string(shaping, ("digestPath", "digest_path"))
        if shaping_digest:
            add(Path(shaping_digest) if Path(shaping_digest).is_absolute() else root / shaping_digest)
    extracts.extend(_string_list(inventory, ("extracts", "extractFiles")))
    for entry in extracts:
        path = Path(entry)
        if path.is_absolute():
            add(path)
        else:
            add(root / "extracts" / path)
            if entry.replace("\\", "/").startswith("extracts/"):
                add(root / path)

    relative = sorted(str(path.relative_to(root)).replace(os.sep, "/") for path in candidates.values())
    return relative, candidates


def _source_dump_info(inventory: Mapping[str, Any], inventory_path: Path) -> tuple[dict[str, Any], Path | None, list[dict[str, Any]]]:
    raw_path = _first_string(inventory, ("sourceDump", "source_dump", "dumpPath", "dump_path"))
    pending: list[dict[str, Any]] = []
    result: dict[str, Any] = {"path": None, "exists": False, "sha256": None, "matchesInventory": None}
    if raw_path is None:
        return result, None, pending
    path = Path(os.path.expanduser(raw_path))
    if not path.is_absolute():
        path = (inventory_path.parent / path).resolve(strict=False)
    else:
        path = path.resolve(strict=False)
    result["path"] = str(path)
    result["exists"] = path.is_file()
    if path.is_file():
        try:
            digest = staging.sha256_file(path)
        except EngineError:
            digest = None
        result["sha256"] = digest
        declared = _first_string(inventory, ("sourceDumpSha256", "source_dump_sha256", "dumpSha256"))
        if declared is not None:
            matches = digest is not None and digest.lower() == declared.lower()
            result["matchesInventory"] = matches
            if not matches:
                pending.append(
                    {
                        "kind": "source-dump-hash-mismatch",
                        "path": str(path),
                        "expectedSha256": declared,
                        "actualSha256": digest,
                    }
                )
    return result, path, pending


def _inventory_extract_info(inventory: Mapping[str, Any], inventory_path: Path) -> dict[str, Any]:
    stem = _first_string(inventory, ("stem", "dumpStem"))
    if stem is None:
        name = inventory_path.name
        stem = name[: -len("_inventory.json")] if name.endswith("_inventory.json") else inventory_path.stem
    return {
        "stem": stem,
        "sourceDump": None,
        "requestedExtracts": _string_list(inventory, ("extracts", "extractFiles")),
        "shapingExtracts": _string_list(inventory.get("shaping"), ("extracts", "extractFiles", "files"))
        if isinstance(inventory.get("shaping"), dict)
        else [],
    }


def recover_state(
    config: Any,
    *,
    inventory_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Build the deterministic interrupted-ingestion recovery state (read-only)."""
    resolved_inventory = _resolve_inventory_path(config, inventory_path)
    inventory = _read_inventory(resolved_inventory)
    inventory_info = _inventory_extract_info(inventory, resolved_inventory)
    source_dump, source_dump_path, pending = _source_dump_info(inventory, resolved_inventory)
    inventory_info["sourceDump"] = source_dump.get("path")
    journal_state = _load_journal_state(config)
    pending.extend(journal_state["pending"])
    by_change_set: dict[str, dict[str, Any]] = journal_state["byChangeSet"]
    by_receipt: dict[str, dict[str, Any]] = journal_state["byReceipt"]
    applied_changes: list[dict[str, Any]] = journal_state["appliedChanges"]

    top_links = _string_list(inventory, _LINK_KEYS)
    store = registry.ArtifactRegistry(config)
    items_out: list[dict[str, Any]] = []
    categories: dict[str, list[str]] = {
        "notStarted": [],
        "partial": [],
        "completed": [],
        "terminalNoMutation": [],
    }

    for raw_item in inventory["items"]:
        item_id = str(raw_item["id"])
        item_pending_before = len(pending)
        request_ref = _first_string(raw_item, ("requestRef", "request_ref"))
        item_links = _string_list(raw_item, _LINK_KEYS)
        explicit_refs = _string_list(raw_item, ("resultRefs", "result_refs", "resultRef", "result_ref"))
        explicit_partial_refs = _string_list(raw_item, ("partialResultRefs", "partial_result_refs"))
        status_raw = raw_item.get("status", raw_item.get("state"))
        status_lower = _string_mapping_bool(status_raw)
        artifacts, artifact_pending = _collect_artifacts(
            store, request_ref, explicit_refs, explicit_partial_refs
        )
        pending.extend(artifact_pending)

        partial_artifacts = [
            meta
            for meta in artifacts.values()
            if meta.get("declaredPartial")
            or (meta.get("contract") == "scout-result" and meta.get("outcome") == "incomplete")
        ]
        partial_ids = {meta["resultRef"] for meta in partial_artifacts}
        final_artifacts = [meta for meta in artifacts.values() if meta["resultRef"] not in partial_ids]
        final_ids = {meta["resultRef"] for meta in final_artifacts}

        # Final artifacts alone never prove a no-mutation/DROP decision.  The
        # engine must not infer DROP from unknown/silent/incomplete/experimental
        # findings; only an explicit disposition backed by a verified sealed
        # result for a research-required item (or an explicit pre-research
        # exclusion) can become terminal.
        no_mutation_artifact_proof = False
        research_required = _research_required(raw_item)
        verified_result_refs = _verified_result_refs(artifacts, partial_ids, request_ref)

        raw_disposition = raw_item.get("disposition")
        disposition_reason = raw_item.get("dispositionReason", raw_item.get("disposition_reason"))
        valid_disposition = (
            raw_disposition in _DISPOSITIONS
            and isinstance(disposition_reason, str)
            and bool(disposition_reason.strip())
        )
        declared_disposition_refs = _declared_disposition_refs(raw_item)
        disposition_proof_ok = False
        disposition_proof_error: str | None = None
        if valid_disposition:
            if declared_disposition_refs is None:
                disposition_proof_error = "disposition-result-refs-invalid"
            elif research_required:
                if not verified_result_refs:
                    disposition_proof_error = "research-result-missing"
                elif not declared_disposition_refs:
                    disposition_proof_error = "disposition-result-ref-missing"
                elif any(ref not in verified_result_refs for ref in declared_disposition_refs):
                    disposition_proof_error = "disposition-result-ref-invalid"
                else:
                    disposition_proof_ok = True
            else:
                if declared_disposition_refs and any(ref not in verified_result_refs for ref in declared_disposition_refs):
                    disposition_proof_error = "disposition-result-ref-invalid"
                else:
                    disposition_proof_ok = True

        if valid_disposition and disposition_proof_ok:
            category = "completed" if final_artifacts else "terminalNoMutation"
            no_mutation_proof = True
        elif valid_disposition and not disposition_proof_ok:
            # Legacy/inconsistent inventory with a disposition but no verifiable
            # sealed result (or foreign/missing refs): stay non-terminal and
            # keep staging preserved for resume. New resolve calls fail earlier.
            category = "partial"
            no_mutation_proof = False
            pending.append(
                {
                    "kind": disposition_proof_error or "disposition-proof-invalid",
                    "itemId": item_id,
                    "requestRef": request_ref,
                    "disposition": raw_disposition,
                    "declaredResultRefs": list(declared_disposition_refs or []),
                    "verifiedResultRefs": list(verified_result_refs),
                    "message": "disposition is not terminal without a verified sealed result artifact",
                }
            )
        elif final_artifacts:
            category = "completed"
            no_mutation_proof = no_mutation_artifact_proof
        elif partial_artifacts or status_lower in _ACTIVE_STATUSES:
            category = "partial"
            no_mutation_proof = False
        elif status_lower in _LEGACY_EXCLUSION_STATUSES and (
            "researchRequired" not in raw_item or raw_item.get("researchRequired") is False
        ):
            # Legacy pre-research administrative exclusions (cancelled/excluded/
            # skipped) remain terminal only for old inventories lacking the
            # researchRequired marker or explicitly marked pre-research false.
            category = "terminalNoMutation"
            no_mutation_proof = True
        elif status_lower in _LEGACY_EXCLUSION_STATUSES:
            category = "partial"
            no_mutation_proof = False
            pending.append(
                {
                    "kind": "research-result-missing",
                    "itemId": item_id,
                    "requestRef": request_ref,
                    "legacyStatus": status_raw,
                    "message": "research-required item cannot terminate via a legacy exclusion status",
                }
            )
        elif status_lower in _LEGACY_NO_MUTATION_STATUSES:
            if research_required and not verified_result_refs:
                category = "partial"
                no_mutation_proof = False
                pending.append(
                    {
                        "kind": "research-result-missing",
                        "itemId": item_id,
                        "requestRef": request_ref,
                        "legacyStatus": status_raw,
                        "message": "legacy no-mutation/dropped status lacks a verified sealed result artifact",
                    }
                )
            else:
                category = "terminalNoMutation"
                no_mutation_proof = True
        else:
            category = "notStarted"
            no_mutation_proof = False

        categories[category].append(item_id)

        resolved_receipts: list[dict[str, Any]] = []
        missing_links: list[str] = []
        coverage = "none"
        if category in ("completed", "terminalNoMutation"):
            links = item_links
            if links:
                for ref in links:
                    found = by_receipt.get(ref) or by_change_set.get(ref)
                    if found is not None:
                        if all(found["changeSetId"] != existing["changeSetId"] for existing in resolved_receipts):
                            resolved_receipts.append(found)
                    else:
                        missing_links.append(ref)
                if missing_links:
                    pending.append(
                        {
                            "kind": "receipt-missing",
                            "itemId": item_id,
                            "missingRefs": missing_links,
                        }
                    )
                    coverage = "missing-receipt"
                else:
                    coverage = "explicit-receipt"
            elif category == "completed" and not no_mutation_proof:
                pending.append(
                    {
                        "kind": "item-not-applied",
                        "itemId": item_id,
                        "resultRefs": sorted(final_ids),
                    }
                )
                coverage = "unapplied"
            elif category == "terminalNoMutation" or no_mutation_proof:
                coverage = "terminal-no-mutation"

        covered = (
            category == "terminalNoMutation"
            or (category == "completed" and coverage == "explicit-receipt")
            or (category == "completed" and no_mutation_proof)
        )
        applied = category == "completed" and coverage == "explicit-receipt"
        item_pending = pending[item_pending_before:]
        items_out.append(
            {
                "id": item_id,
                "requestRef": request_ref,
                "inventoryStatus": status_raw if isinstance(status_raw, str) else None,
                "category": category,
                "applied": applied,
                "appliedReceipts": resolved_receipts,
                "disposition": raw_disposition if valid_disposition else None,
                "dispositionReason": disposition_reason if valid_disposition else None,
                "dispositionResultRefs": list(declared_disposition_refs or []) if valid_disposition else [],
                "dispositionAccepted": bool(valid_disposition and disposition_proof_ok),
                "researchRequired": research_required,
                "verifiedResultRefs": list(verified_result_refs),
                "noMutationProof": no_mutation_proof,
                "coverage": coverage,
                "artifactCount": len(artifacts),
                "partialResultRefs": sorted(partial_ids),
                "resultRefs": sorted(final_ids),
                "artifacts": sorted(artifacts.values(), key=lambda item: item["resultRef"]),
                "pendingRefs": item_pending,
            }
        )

    candidates, candidate_paths = _collect_candidates(config, inventory, resolved_inventory, source_dump_path)
    cleanup_reasons: list[str] = []
    if not items_out:
        cleanup_reasons.append("no-work-items")
    if categories["notStarted"]:
        cleanup_reasons.append("work-items-not-started:" + ",".join(categories["notStarted"]))
    if categories["partial"]:
        cleanup_reasons.append("work-items-partial:" + ",".join(categories["partial"]))
    unapplied = [
        item["id"]
        for item in items_out
        if item["category"] == "completed" and not item["applied"] and not item["noMutationProof"]
    ]
    if unapplied:
        cleanup_reasons.append("work-items-not-applied:" + ",".join(unapplied))
    if pending:
        kinds = sorted({str(entry.get("kind")) for entry in pending})
        cleanup_reasons.append("pending-reconciliation:" + ",".join(kinds))

    cache_validation: dict[str, Any] = {"ok": None, "status": "not-checked"}
    try:
        report = validation.validate_cache_file(config.paths.cache)
        cache_validation = {
            "ok": bool(report.get("ok")),
            "status": "valid" if report.get("ok") else "invalid",
            "errorCodes": sorted(
                {str(item.get("code")) for item in report.get("errors", []) if isinstance(item, dict)}
            ),
        }
        if not report.get("ok"):
            cleanup_reasons.append("cache-invalid")
    except EngineError as exc:
        cache_validation = {
            "ok": False,
            "status": "invalid",
            "errorCodes": [exc.code],
            "message": exc.message,
        }
        cleanup_reasons.append("cache-invalid")

    cleanup_safe = not cleanup_reasons
    item_pending_ids = sorted({str(entry.get("itemId")) for entry in pending if entry.get("itemId")})
    return {
        "inventoryPath": str(resolved_inventory),
        "stagingRoot": str(_staging_root(config)),
        "inventory": inventory_info,
        "sourceDump": source_dump,
        "items": items_out,
        "notStarted": list(categories["notStarted"]),
        "partial": list(categories["partial"]),
        "completed": list(categories["completed"]),
        "terminalNoMutation": list(categories["terminalNoMutation"]),
        "appliedChanges": applied_changes,
        "pendingReconciliation": pending,
        "resume": {
            "notStartedItemIds": list(categories["notStarted"]),
            "partialItemIds": list(categories["partial"]),
            "completedItemIds": list(categories["completed"]),
            "terminalNoMutationItemIds": list(categories["terminalNoMutation"]),
            "pendingItemIds": item_pending_ids,
            "reuseResultRefs": sorted({ref for item in items_out for ref in item["resultRefs"]}),
            "preservePartialResultRefs": sorted({ref for item in items_out for ref in item["partialResultRefs"]}),
            "appliedChangeSetIds": [entry["changeSetId"] for entry in applied_changes],
            "appliedReceiptIds": [entry["receiptId"] for entry in applied_changes if entry.get("receiptId")],
            "pendingReconciliation": copy.deepcopy(pending),
        },
        "cacheValidation": cache_validation,
        "cleanup": {
            "safe": cleanup_safe,
            "reasons": cleanup_reasons,
            "candidates": candidates,
            "candidateCount": len(candidates),
            "cleaned": False,
            "removedFiles": [],
            "removedDirs": [],
        },
        "_candidatePaths": {key: str(value) for key, value in candidate_paths.items()},
    }


def _strip_internal_paths(state: dict[str, Any]) -> dict[str, Any]:
    state.pop("_candidatePaths", None)
    return state


def recover_ingest(
    config: Any,
    *,
    inventory_path: str | os.PathLike[str] | None = None,
    cleanup: bool = False,
) -> dict[str, Any]:
    """Return deterministic recovery state and optionally apply safe cleanup."""
    state = recover_state(config, inventory_path=inventory_path)
    if not cleanup:
        return _strip_internal_paths(state)

    cleanup_info = state["cleanup"]
    if not cleanup_info["safe"]:
        return _strip_internal_paths(state)

    root = _staging_root(config)
    candidate_paths: dict[str, Path] = {key: Path(value) for key, value in state.pop("_candidatePaths").items()}
    removed_files: list[str] = []
    removed_dirs: list[str] = []
    try:
        for rel in sorted(candidate_paths):
            path = candidate_paths[rel]
            if not path.is_file():
                continue
            path.unlink()
            removed_files.append(rel)
        parent_dirs: set[Path] = set()
        for rel in removed_files:
            parent = (root / rel).parent
            while parent != root and parent.is_relative_to(root):
                parent_dirs.add(parent)
                parent = parent.parent
        for directory in sorted(parent_dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                directory.rmdir()
                removed_dirs.append(directory.relative_to(root).as_posix())
            except OSError:
                pass
    except OSError as exc:
        cleanup_info["error"] = str(exc)
        cleanup_info["removedFiles"] = removed_files
        cleanup_info["removedDirs"] = removed_dirs
        raise EngineError(
            "E_INGEST_CLEANUP",
            f"safe staging cleanup failed: {exc}",
            details={"removedFiles": removed_files, "removedDirs": removed_dirs},
            exit_code=1,
        ) from exc
    cleanup_info["cleaned"] = True
    cleanup_info["removedFiles"] = removed_files
    cleanup_info["removedDirs"] = removed_dirs
    cleanup_info["candidates"] = []
    cleanup_info["candidateCount"] = 0
    return _strip_internal_paths(state)

# ---------------------------------------------------------------------------
# Engine-owned ingestion workflow (M9.09): preparation, inventory lifecycle,
# batching, receipt/disposition reconciliation. The inventory JSON remains the
# single persistent representation; writes are atomic through staging helpers.

_UTILITY_NAMES = ("declog_chat.py", "split_extracts.py")


def _utilities_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "utilities"


def _validate_stem(raw: str | None, dump_path: Path) -> str:
    stem = (raw if raw is not None else dump_path.stem).strip()
    if not stem or stem in (".", "..") or "/" in stem or "\\" in stem or "\x00" in stem:
        raise EngineError(
            "E_INGEST_STEM",
            "dump stem must be a non-empty single path segment",
            details={"stem": stem},
            exit_code=2,
        )
    if len(stem) > 96:
        raise EngineError("E_INGEST_STEM", "dump stem is too long", details={"stem": stem}, exit_code=2)
    return stem


def _inventory_path_for_stem(config: Any, stem: str) -> Path:
    return _staging_root(config) / "inventory" / f"{stem}_inventory.json"


def _write_inventory_atomic(path: Path, inventory: Mapping[str, Any]) -> None:
    try:
        staging.write_json_atomic(path, inventory)
    except EngineError:
        raise
    except Exception as exc:
        raise EngineError(
            "E_INGEST_INVENTORY_WRITE",
            f"cannot atomically write staged inventory: {exc}",
            details={"path": str(path), "reason": str(exc)},
            exit_code=1,
        ) from exc


def _summarize_prepared(inventory: Mapping[str, Any], inventory_path: Path) -> dict[str, Any]:
    return {
        "operation": "prepare",
        "inventoryPath": str(inventory_path),
        "stagingRoot": str(_staging_root_path_from_inventory(inventory_path)),
        "stem": inventory.get("stem"),
        "sourceDump": inventory.get("sourceDump"),
        "sourceDumpSha256": inventory.get("sourceDumpSha256"),
        "digestPath": inventory.get("digestPath"),
        "extracts": list(inventory.get("extracts") or []),
        "items": list(inventory.get("items") or []),
    }


def _staging_root_path_from_inventory(inventory_path: Path) -> Path:
    # inventory lives at <staging>/inventory/<file>.json
    return inventory_path.parent.parent


def prepare_dump(
    config: Any,
    dump_path: str | os.PathLike[str],
    *,
    stem: str | None = None,
) -> dict[str, Any]:
    """Run canonical shaping utilities and create/return the staged inventory."""
    raw_dump = Path(os.path.expanduser(os.fspath(dump_path)))
    dump = raw_dump if raw_dump.is_absolute() else (Path.cwd() / raw_dump)
    dump = dump.resolve(strict=False)
    if not dump.is_file():
        raise EngineError(
            "E_INGEST_DUMP_NOT_FOUND",
            "dump file not found",
            details={"dumpPath": str(dump)},
            exit_code=1,
        )
    safe_stem = _validate_stem(stem, dump)
    root = _staging_root(config)
    inventory_path = _inventory_path_for_stem(config, safe_stem)
    dump_sha = staging.sha256_file(dump)
    if inventory_path.is_file():
        existing = _read_inventory(inventory_path)
        existing_sha = existing.get("sourceDumpSha256")
        existing_source = existing.get("sourceDump")
        try:
            existing_source_resolved = Path(str(existing_source)).resolve(strict=False) if existing_source else None
        except Exception:
            existing_source_resolved = None
        digest_path = Path(str(existing.get("digestPath"))).resolve(strict=False) if existing.get("digestPath") else None
        extracts = [Path(str(p)) for p in (existing.get("extracts") or []) if isinstance(p, str)]
        if (
            (existing_sha == dump_sha or (existing_sha is None and existing_source_resolved == dump))
            and digest_path is not None
            and digest_path.is_file()
            and all(path.is_file() for path in extracts)
        ):
            result = _summarize_prepared(existing, inventory_path)
            result["reused"] = True
            result["operation"] = "prepare"
            return result
        raise EngineError(
            "E_INGEST_INVENTORY_EXISTS",
            "an inventory already exists for this stem with different source data; refusing to overwrite",
            details={"inventoryPath": str(inventory_path), "sourceDump": str(dump), "stem": safe_stem},
            exit_code=1,
        )

    utilities = _utilities_dir()
    for name in _UTILITY_NAMES:
        script = utilities / name
        if not script.is_file():
            raise EngineError(
                "E_INGEST_UTILITY_MISSING",
                f"canonical shaping utility not found: {script}",
                details={"path": str(script)},
                exit_code=1,
            )
    extracts_dir = root / "extracts"
    inventory_dir = root / "inventory"
    try:
        extracts_dir.mkdir(parents=True, exist_ok=True)
        inventory_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EngineError(
            "E_INGEST_PREPARE",
            f"cannot create staging directories: {exc}",
            details={"staging": str(root), "reason": str(exc)},
            exit_code=1,
        ) from exc
    digest_path = extracts_dir / f"{safe_stem}_declog.txt"
    prefix = f"{safe_stem}_extract"
    # If a previous preparation for this stem was interrupted before the
    # inventory was committed, no inventory exists yet: remove only orphan
    # transient extracts belonging to this stem before re-running shaping.
    for stale in extracts_dir.glob(f"{prefix}_*.md"):
        try:
            if stale.is_file():
                stale.unlink()
        except OSError as exc:
            raise EngineError(
                "E_INGEST_PREPARE",
                f"cannot remove orphan staged extract: {exc}",
                details={"path": str(stale), "reason": str(exc)},
                exit_code=1,
            ) from exc
    declog_cmd = [sys.executable, "-B", str(utilities / "declog_chat.py"), str(dump), "-o", str(digest_path)]
    split_cmd = [
        sys.executable, "-B", str(utilities / "split_extracts.py"), str(digest_path),
        "-o", str(extracts_dir), "--prefix", prefix, "--force",
    ]
    try:
        declog_proc = subprocess.run(declog_cmd, capture_output=True, text=True, timeout=120)
    except Exception as exc:
        raise EngineError("E_INGEST_PREPARE", f"declog utility failed to start: {exc}", details={"dumpPath": str(dump)}, exit_code=1) from exc
    if declog_proc.returncode != 0:
        raise EngineError(
            "E_INGEST_PREPARE",
            "declog utility failed",
            details={"stage": "declog", "returncode": declog_proc.returncode, "stderr": declog_proc.stderr[-1000:], "stdout": declog_proc.stdout[-1000:]},
            exit_code=1,
        )
    try:
        split_proc = subprocess.run(split_cmd, capture_output=True, text=True, timeout=120)
    except Exception as exc:
        raise EngineError("E_INGEST_PREPARE", f"split utility failed to start: {exc}", details={"digestPath": str(digest_path)}, exit_code=1) from exc
    if split_proc.returncode != 0:
        raise EngineError(
            "E_INGEST_PREPARE",
            "split utility failed",
            details={"stage": "split", "returncode": split_proc.returncode, "stderr": split_proc.stderr[-1000:], "stdout": split_proc.stdout[-1000:]},
            exit_code=1,
        )
    extract_paths = sorted(str(path.resolve(strict=False)) for path in extracts_dir.glob(f"{prefix}_*.md") if path.is_file())
    if not extract_paths:
        raise EngineError(
            "E_INGEST_PREPARE",
            "split utility produced no extract files",
            details={"extractsDir": str(extracts_dir), "prefix": prefix},
            exit_code=1,
        )
    inventory = {
        "stem": safe_stem,
        "sourceDump": str(dump),
        "sourceDumpSha256": dump_sha,
        "digestPath": str(digest_path.resolve(strict=False)),
        "extracts": extract_paths,
        "shaping": {
            "extracts": extract_paths,
            "declog": {
                "messagesRead": None,
                "kept": None,
                "dropped": None,
                "summary": declog_proc.stdout.strip().splitlines()[-8:],
            },
            "split": {
                "extractCount": len(extract_paths),
                "summary": split_proc.stdout.strip().splitlines()[-8:],
            },
        },
        "items": [],
        "activeBatch": None,
        "appliedChangeSetIds": [],
        "appliedReceiptIds": [],
    }
    _write_inventory_atomic(inventory_path, inventory)
    result = _summarize_prepared(inventory, inventory_path)
    result["reused"] = False
    result["shaping"] = copy.deepcopy(inventory["shaping"])
    return result


def _candidate_query(item: Mapping[str, Any]) -> str:
    for key in ("claimExcerpt", "snippet", "label", "title"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:400]
    return ""


def _candidate_snapshot(view: Any, item: Mapping[str, Any], *, limit: int = 5) -> tuple[str, list[dict[str, Any]]]:
    query = _candidate_query(item)
    result = view.lookup(query=query, limit=limit)
    candidates: list[dict[str, Any]] = []
    for entry in result.get("results", []):
        candidates.append(
            {
                "entryId": entry.get("entryId"),
                "title": entry.get("title"),
                "category": entry.get("category"),
                "citation": entry.get("citation"),
                "kind": entry.get("kind"),
                "statusValues": entry.get("statusValues"),
                "matchReason": entry.get("matchReason"),
                "snippet": entry.get("snippet"),
            }
        )
    return view.view_ref, candidates


def consolidate_inventory(
    config: Any,
    *,
    inventory_path: str | os.PathLike[str] | None = None,
    items: Any,
) -> dict[str, Any]:
    """Atomically write Updater-selected semantic items with engine ids/refs/candidates."""
    resolved = _resolve_inventory_path(config, inventory_path)
    inventory = _read_inventory(resolved)
    if inventory.get("items"):
        raise EngineError(
            "E_INGEST_INVENTORY_EXISTS",
            "inventory already has consolidated items; refusing to overwrite them",
            details={"inventoryPath": str(resolved)},
            exit_code=1,
        )
    if not isinstance(items, list) or not items:
        raise EngineError(
            "E_INGEST_ITEMS_INVALID",
            "consolidate requires a non-empty items list",
            details={"items": type(items).__name__},
            exit_code=2,
        )
    view = views.build_cache_view(config.paths.cache, config=config)
    stem = str(inventory.get("stem") or resolved.name.removesuffix("_inventory.json"))
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            raise EngineError("E_INGEST_ITEMS_INVALID", "each item must be an object", details={"index": index}, exit_code=2)
        reserved = sorted(set(raw) & _ENGINE_ITEM_KEYS)
        if reserved:
            raise EngineError(
                "E_INGEST_ITEMS_INVALID",
                "item contains engine-managed fields; provide only semantic item metadata",
                details={"index": index, "reserved": reserved},
                exit_code=2,
            )
        label = raw.get("label")
        if not isinstance(label, str) or not label.strip():
            raise EngineError("E_INGEST_ITEMS_INVALID", "each item requires a non-empty string label", details={"index": index}, exit_code=2)
        if "researchRequired" in raw and not isinstance(raw.get("researchRequired"), bool):
            raise EngineError(
                "E_INGEST_ITEMS_INVALID",
                "researchRequired must be a boolean when supplied",
                details={"index": index, "field": "researchRequired"},
                exit_code=2,
            )
        item = copy.deepcopy(raw)
        item["researchRequired"] = bool(raw.get("researchRequired", True))
        item_id = f"m{index}"
        request_ref = f"{stem}-{item_id}"
        candidate_view_ref, candidates = _candidate_snapshot(view, item)
        item.update(
            {
                "id": item_id,
                "requestRef": request_ref,
                "status": "pending",
                "resultRefs": [],
                "partialResultRefs": [],
                "changeSetId": None,
                "receiptId": None,
                "disposition": None,
                "dispositionReason": None,
                "dispositionResultRefs": [],
                "candidateViewRef": candidate_view_ref,
                "candidates": candidates,
            }
        )
        normalized.append(item)
    inventory["items"] = normalized
    inventory["cacheViewRef"] = view.view_ref
    inventory["activeBatch"] = None
    inventory.setdefault("appliedChangeSetIds", [])
    inventory.setdefault("appliedReceiptIds", [])
    _write_inventory_atomic(resolved, inventory)
    return {
        "operation": "consolidate",
        "inventoryPath": str(resolved),
        "cacheViewRef": view.view_ref,
        "itemCount": len(normalized),
        "items": [
            {
                "id": item["id"],
                "requestRef": item["requestRef"],
                "label": item.get("label"),
                "status": item["status"],
                "researchRequired": bool(item.get("researchRequired", True)),
                "candidateViewRef": item.get("candidateViewRef"),
                "candidates": copy.deepcopy(item.get("candidates") or []),
            }
            for item in normalized
        ],
    }


def _batch_id(item_ids: list[str], result_refs: list[str]) -> str:
    digest = hashlib.sha256(
        ("msfs_engine.ingest.batch.v1|" + "|".join(item_ids) + "|" + "|".join(result_refs)).encode("utf-8")
    ).hexdigest()
    return "batch_" + digest[:16]


def _sync_from_state(
    config: Any,
    resolved: Path,
    inventory: dict[str, Any],
    state: dict[str, Any],
    view: Any,
) -> dict[str, Any]:
    current_view_ref = view.view_ref
    state_by_id = {str(item["id"]): item for item in state.get("items", [])}
    active_batch = inventory.get("activeBatch") if isinstance(inventory.get("activeBatch"), dict) else None
    ready_items: list[dict[str, Any]] = []
    for raw in inventory["items"]:
        item_id = str(raw["id"])
        derived = state_by_id.get(item_id)
        if derived is None:
            continue
        raw_disposition = derived.get("disposition")
        accepted_disposition = raw_disposition if derived.get("dispositionAccepted") else None
        if derived.get("applied"):
            status = "done"
        elif accepted_disposition == "dropped":
            status = "dropped"
        elif accepted_disposition == "no-mutation" or derived.get("noMutationProof"):
            status = "done"
        elif derived.get("category") == "completed":
            status = "ready"
        elif derived.get("category") == "partial":
            status = "partial"
        else:
            status = "pending"
        raw["status"] = status
        raw["resultRefs"] = list(derived.get("resultRefs") or [])
        raw["partialResultRefs"] = list(derived.get("partialResultRefs") or [])
        if derived.get("applied"):
            receipts = derived.get("appliedReceipts") or []
            if receipts:
                raw["changeSetId"] = receipts[-1].get("changeSetId")
                raw["receiptId"] = receipts[-1].get("receiptId")
        # Engine-owned candidate snapshot is refreshed only for legacy items
        # missing it; existing snapshots remain bound to their original view
        # and are never silently rebased on cache changes.
        if not isinstance(raw.get("candidates"), list) or not isinstance(raw.get("candidateViewRef"), str):
            candidate_view_ref, candidates = _candidate_snapshot(view, raw)
            raw["candidateViewRef"] = candidate_view_ref
            raw["candidates"] = candidates
        if status == "ready":
            item_view_ref = raw.get("candidateViewRef")
            ready_items.append(
                {
                    "id": item_id,
                    "requestRef": derived.get("requestRef") or raw.get("requestRef"),
                    "resultRefs": list(derived.get("resultRefs") or []),
                    "candidateViewRef": item_view_ref,
                    "viewStale": item_view_ref != current_view_ref,
                }
            )
        derived["inventoryStatus"] = status

    # Top-level applied refs are only those associated with this workflow's items,
    # never unrelated completed receipts from other ingestions in the same cache.
    inventory["appliedChangeSetIds"] = sorted(
        {str(raw.get("changeSetId")) for raw in inventory["items"] if isinstance(raw.get("changeSetId"), str) and raw.get("changeSetId")}
    )
    inventory["appliedReceiptIds"] = sorted(
        {str(raw.get("receiptId")) for raw in inventory["items"] if isinstance(raw.get("receiptId"), str) and raw.get("receiptId")}
    )

    if ready_items:
        item_ids = [item["id"] for item in ready_items]
        result_refs = sorted({ref for item in ready_items for ref in item["resultRefs"]})
        batch_id = _batch_id(item_ids, result_refs)
        candidate_refs = {item["candidateViewRef"] for item in ready_items if isinstance(item["candidateViewRef"], str)}
        batch_view_ref = next(iter(candidate_refs)) if len(candidate_refs) == 1 else None
        view_stale = len(candidate_refs) != 1 or any(ref != current_view_ref for ref in candidate_refs)
        previous = active_batch if isinstance(active_batch, dict) and active_batch.get("itemIds") == item_ids else {}
        candidates_by_item = {
            str(raw["id"]): copy.deepcopy(raw.get("candidates") or [])
            for raw in inventory["items"]
            if str(raw["id"]) in set(item_ids)
        }
        new_batch = {
            "batchId": batch_id,
            "itemIds": item_ids,
            "resultRefs": result_refs,
            "status": previous.get("status") if previous.get("batchId") == batch_id else "ready",
            "cacheViewRef": batch_view_ref,
            "candidateViewRefs": sorted(candidate_refs),
            "currentViewRef": current_view_ref,
            "viewStale": view_stale,
            "candidates": candidates_by_item,
            "appliedItemIds": list(previous.get("appliedItemIds") or []) if previous.get("batchId") == batch_id else [],
        }
        inventory["activeBatch"] = new_batch
        active_batch = new_batch
    else:
        inventory["activeBatch"] = None
        active_batch = None
    inventory["lastSyncedViewRef"] = current_view_ref
    _write_inventory_atomic(resolved, inventory)
    result = _strip_internal_paths(state)
    result.update(
        {
            "operation": "sync",
            "inventoryPath": str(resolved),
            "currentViewRef": current_view_ref,
            "readyItemIds": [item["id"] for item in ready_items],
            "readyItems": ready_items,
            "flushReady": bool(ready_items),
            "batch": copy.deepcopy(active_batch) if ready_items else None,
            "viewStale": any(item["viewStale"] for item in ready_items),
            "statuses": {str(raw["id"]): raw.get("status") for raw in inventory["items"]},
        }
    )
    return result


def sync_inventory(
    config: Any,
    *,
    inventory_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Reconcile inventory atomically with artifacts/journal/receipts; return ready batch."""
    resolved = _resolve_inventory_path(config, inventory_path)
    inventory = _read_inventory(resolved)
    state = recover_state(config, inventory_path=resolved)
    view = views.build_cache_view(config.paths.cache, config=config)
    return _sync_from_state(config, resolved, inventory, state, view)


def record_disposition(
    config: Any,
    *,
    inventory_path: str | os.PathLike[str] | None = None,
    item_id: str,
    disposition: str,
    reason: str,
    result_refs: list[str] | None = None,
) -> dict[str, Any]:
    """Record an explicit, traceable semantic DROP/no-mutation decision."""
    if not isinstance(item_id, str) or not item_id.strip():
        raise EngineError("E_INGEST_ITEM_ID", "itemId is required", exit_code=2)
    if disposition not in _DISPOSITIONS:
        raise EngineError(
            "E_INGEST_DISPOSITION",
            "disposition must be `dropped` or `no-mutation`",
            details={"disposition": disposition, "allowed": sorted(_DISPOSITIONS)},
            exit_code=2,
        )
    if not isinstance(reason, str) or not reason.strip():
        raise EngineError(
            "E_INGEST_DISPOSITION_REASON",
            "a semantic drop/no-mutation decision requires a non-empty reason",
            details={"itemId": item_id},
            exit_code=2,
        )
    resolved = _resolve_inventory_path(config, inventory_path)
    inventory = _read_inventory(resolved)
    raw_item = next((item for item in inventory["items"] if item.get("id") == item_id), None)
    if raw_item is None:
        raise EngineError("E_INGEST_ITEM_NOT_FOUND", f"inventory item not found: {item_id}", details={"itemId": item_id}, exit_code=1)
    state = recover_state(config, inventory_path=resolved)
    derived = next((item for item in state.get("items", []) if str(item.get("id")) == item_id), None)
    if derived is None:
        raise EngineError("E_INGEST_ITEM_NOT_FOUND", f"inventory item not found: {item_id}", details={"itemId": item_id}, exit_code=1)
    if derived.get("applied"):
        raise EngineError(
            "E_INGEST_ITEM_ALREADY_APPLIED",
            "cannot record a drop/no-mutation disposition for an applied item",
            details={"itemId": item_id},
            exit_code=1,
        )
    if result_refs is not None and not isinstance(result_refs, list):
        raise EngineError(
            "E_INGEST_RESULT_REF",
            "resultRefs must be a list of non-empty strings",
            details={"itemId": item_id},
            exit_code=2,
        )
    research_required = _research_required(raw_item)
    item_request_ref = _first_string(raw_item, ("requestRef", "request_ref"))
    store = registry.ArtifactRegistry(config)
    partial_refs = set(derived.get("partialResultRefs") or [])
    declared_result_refs = list(result_refs) if result_refs else []
    candidate_refs = declared_result_refs if declared_result_refs else list(derived.get("verifiedResultRefs") or [])
    validated_refs: list[str] = []
    for ref in candidate_refs:
        if not isinstance(ref, str) or not ref.strip():
            raise EngineError(
                "E_INGEST_RESULT_REF",
                "resultRefs must contain non-empty strings",
                details={"itemId": item_id},
                exit_code=2,
            )
        try:
            envelope = store.get_result(ref, summary=False)
        except EngineError as exc:
            raise EngineError(
                "E_INGEST_ARTIFACT_INVALID",
                f"resultRef {ref!r} is not a verified sealed result artifact",
                details={"itemId": item_id, "resultRef": ref, "reason": exc.code, "message": exc.message},
                exit_code=1,
            ) from exc
        contract = envelope.get("contract")
        if contract not in registry.RESULT_CONTRACTS:
            raise EngineError(
                "E_INGEST_ARTIFACT_INVALID",
                f"resultRef {ref!r} has unsupported contract {contract!r}",
                details={"itemId": item_id, "resultRef": ref, "contract": contract},
                exit_code=1,
            )
        if not item_request_ref or envelope.get("requestRef") != item_request_ref:
            raise EngineError(
                "E_INGEST_ARTIFACT_INVALID",
                f"resultRef {ref!r} does not belong to item requestRef {item_request_ref!r}",
                details={
                    "itemId": item_id,
                    "resultRef": ref,
                    "expectedRequestRef": item_request_ref,
                    "actualRequestRef": envelope.get("requestRef"),
                },
                exit_code=1,
            )
        if ref in partial_refs or (contract == "scout-result" and envelope.get("outcome") == "incomplete"):
            raise EngineError(
                "E_INGEST_ARTIFACT_INVALID",
                f"resultRef {ref!r} is a partial/incomplete artifact and cannot prove a terminal disposition",
                details={"itemId": item_id, "resultRef": ref},
                exit_code=1,
            )
        validated_refs.append(ref)
    refs = sorted(set(validated_refs))
    if research_required and not refs:
        raise EngineError(
            "E_INGEST_RESEARCH_RESULT_REQUIRED",
            "a research-required item cannot become terminal without a verified sealed result artifact",
            details={
                "itemId": item_id,
                "requestRef": item_request_ref,
                "disposition": disposition,
                "researchRequired": True,
            },
            exit_code=1,
        )
    if raw_item.get("disposition") == disposition and raw_item.get("dispositionReason") == reason.strip() and sorted(raw_item.get("dispositionResultRefs") or []) == refs:
        return sync_inventory(config, inventory_path=resolved)
    raw_item["disposition"] = disposition
    raw_item["dispositionReason"] = reason.strip()
    raw_item["dispositionResultRefs"] = refs
    raw_item["status"] = "dropped" if disposition == "dropped" else "done"
    _write_inventory_atomic(resolved, inventory)
    synced = sync_inventory(config, inventory_path=resolved)
    synced["recordedDisposition"] = {
        "itemId": item_id,
        "disposition": disposition,
        "reason": reason.strip(),
        "resultRefs": refs,
        "researchRequired": research_required,
    }
    return synced


def record_receipt(
    config: Any,
    *,
    inventory_path: str | os.PathLike[str] | None = None,
    batch_id: str | None = None,
    change_set_id: str | None = None,
    receipt_id: str | None = None,
    item_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Associate a verified completed Writer receipt with one engine batch."""
    if not isinstance(batch_id, str) or not batch_id.strip():
        raise EngineError("E_INGEST_BATCH_ID", "batchId is required", exit_code=2)
    if not (change_set_id or receipt_id):
        raise EngineError("E_INGEST_RECEIPT_REF", "changeSetId or receiptId is required", exit_code=2)
    resolved = _resolve_inventory_path(config, inventory_path)
    inventory = _read_inventory(resolved)
    active_batch = inventory.get("activeBatch")
    if not isinstance(active_batch, dict) or active_batch.get("batchId") != batch_id:
        sync_inventory(config, inventory_path=resolved)
        # Re-read after sync for the current batch metadata.
        inventory = _read_inventory(resolved)
        active_batch = inventory.get("activeBatch")
        if not isinstance(active_batch, dict) or active_batch.get("batchId") != batch_id:
            # Check if batch was already applied and re-linked on prior call.
            prior = next((item for item in inventory["items"] if item.get("batchId") == batch_id), None)
            if prior is not None:
                return sync_inventory(config, inventory_path=resolved)
            raise EngineError(
                "E_INGEST_BATCH_NOT_FOUND",
                "active batch id does not match the current engine batch",
                details={"batchId": batch_id, "activeBatchId": active_batch.get("batchId") if isinstance(active_batch, dict) else None},
                exit_code=1,
            )
    desired_items = set(active_batch.get("itemIds") or [])
    if item_ids is not None:
        if not isinstance(item_ids, list) or not all(isinstance(item, str) and item for item in item_ids):
            raise EngineError("E_INGEST_ITEM_ID", "itemIds must be a list of non-empty item ids", exit_code=2)
        target_ids = list(dict.fromkeys(item_ids))
        if any(item_id not in desired_items for item_id in target_ids):
            raise EngineError(
                "E_INGEST_BATCH_ITEM",
                "itemIds must belong to the active batch",
                details={"itemIds": target_ids, "batchItemIds": sorted(desired_items)},
                exit_code=1,
            )
    else:
        target_ids = sorted(desired_items)
    journal_state = _load_journal_state(config)
    receipt = None
    if receipt_id:
        receipt = journal_state["byReceipt"].get(receipt_id)
    if receipt is None and change_set_id:
        receipt = journal_state["byChangeSet"].get(change_set_id)
    if receipt is None:
        raise EngineError(
            "E_INGEST_RECEIPT_UNRESOLVED",
            "completed Writer receipt not found in the cache journal",
            details={"batchId": batch_id, "changeSetId": change_set_id, "receiptId": receipt_id},
            exit_code=1,
        )
    if change_set_id and receipt.get("changeSetId") != change_set_id:
        raise EngineError(
            "E_INGEST_RECEIPT_CONFLICT",
            "changeSetId does not match the completed receipt",
            details={"changeSetId": change_set_id, "receiptChangeSetId": receipt.get("changeSetId")},
            exit_code=1,
        )
    if receipt_id and receipt.get("receiptId") != receipt_id:
        raise EngineError(
            "E_INGEST_RECEIPT_CONFLICT",
            "receiptId does not match the completed receipt",
            details={"receiptId": receipt_id, "receiptReceiptId": receipt.get("receiptId")},
            exit_code=1,
        )
    actual_change_set = receipt.get("changeSetId")
    actual_receipt = receipt.get("receiptId")
    raw_by_id = {str(item["id"]): item for item in inventory["items"]}
    for item_id in target_ids:
        raw = raw_by_id.get(item_id)
        if raw is None:
            raise EngineError("E_INGEST_ITEM_NOT_FOUND", f"inventory item not found: {item_id}", details={"itemId": item_id}, exit_code=1)
        if raw.get("disposition") in _DISPOSITIONS:
            raise EngineError(
                "E_INGEST_ITEM_DISPOSITIONED",
                "cannot record an apply receipt for an item already resolved without mutation",
                details={"itemId": item_id, "disposition": raw.get("disposition")},
                exit_code=1,
            )
        if raw.get("changeSetId") not in (None, actual_change_set) or raw.get("receiptId") not in (None, actual_receipt):
            raise EngineError(
                "E_INGEST_RECEIPT_CONFLICT",
                "item is already linked to a different change-set/receipt",
                details={"itemId": item_id, "existingChangeSetId": raw.get("changeSetId"), "existingReceiptId": raw.get("receiptId")},
                exit_code=1,
            )
        raw["changeSetId"] = actual_change_set
        raw["receiptId"] = actual_receipt
        raw["status"] = "done"
        raw["batchId"] = batch_id
    active_batch["appliedItemIds"] = sorted(set(active_batch.get("appliedItemIds") or []) | set(target_ids))
    active_batch["receiptId"] = actual_receipt
    active_batch["changeSetId"] = actual_change_set
    remaining = [item_id for item_id in sorted(desired_items) if item_id not in set(active_batch["appliedItemIds"]) and raw_by_id.get(item_id, {}).get("disposition") not in _DISPOSITIONS]
    active_batch["status"] = "ready" if remaining else "applied"
    _write_inventory_atomic(resolved, inventory)
    synced = sync_inventory(config, inventory_path=resolved)
    synced["recordedReceipt"] = {
        "batchId": batch_id,
        "itemIds": target_ids,
        "changeSetId": actual_change_set,
        "receiptId": actual_receipt,
        "remainingItemIds": remaining,
    }
    return synced

