"""Local explicit structural consent store (M4, simplified CP04.00 model)."""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from . import journal, staging
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M4"
APPROVAL_VERSION = 1
_PENDING_ID_RE_PREFIX = "apr_"


def _epoch(clock: Callable[[], Any] | None) -> float:
    value: Any = time.time() if clock is None else (clock() if callable(clock) else clock)
    if isinstance(value, _dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=_dt.timezone.utc)
        return value.timestamp()
    return float(value)


def _iso(epoch: float) -> str:
    return (
        _dt.datetime.fromtimestamp(epoch, tz=_dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


class LocalApprovalStore:
    """Single-use local approval records bound to digest + base hash."""

    def __init__(self, config: Any, *, clock: Callable[[], Any] | None = None) -> None:
        self.config = config
        self.directory = Path(config.paths.state) / "approvals"
        self.clock = clock or time.time

    def _now(self) -> float:
        return _epoch(self.clock)

    def _lock(self) -> "journal.CacheFileLock":
        return journal.CacheFileLock(
            Path(self.config.paths.state) / "approval.lock",
            timeout_seconds=self.config.runtime.lock_timeout_seconds,
        )

    def _path(self, pending_id: str) -> Path:
        if not isinstance(pending_id, str) or not pending_id.startswith(_PENDING_ID_RE_PREFIX):
            raise EngineError(
                "E_APPROVAL_NOT_FOUND",
                f"approval record not found: {pending_id!r}",
                details={"pendingId": pending_id},
                exit_code=1,
            )
        suffix = pending_id[len(_PENDING_ID_RE_PREFIX) :]
        if len(suffix) != 16 or any(ch not in "0123456789abcdef" for ch in suffix):
            raise EngineError(
                "E_APPROVAL_NOT_FOUND",
                f"approval record not found: {pending_id!r}",
                details={"pendingId": pending_id},
                exit_code=1,
            )
        return self.directory / f"{pending_id}.json"

    def _load(self, pending_id: str) -> dict[str, Any] | None:
        path = self._path(pending_id)
        if not path.exists():
            return None
        try:
            record = loads_strict(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError, StrictJSONError) as exc:
            raise EngineError(
                "E_APPROVAL_STATE_CORRUPT",
                f"cannot read approval record: {exc}",
                details={"path": str(path), "reason": str(exc)},
                exit_code=1,
            ) from exc
        if not isinstance(record, dict) or record.get("approvalVersion") != APPROVAL_VERSION:
            raise EngineError(
                "E_APPROVAL_STATE_CORRUPT",
                "invalid approval record",
                details={"path": str(path)},
                exit_code=1,
            )
        if record.get("pendingId") != pending_id:
            raise EngineError(
                "E_APPROVAL_STATE_CORRUPT",
                "approval record id mismatch",
                details={"path": str(path)},
                exit_code=1,
            )
        return record

    def _write(self, record: Mapping[str, Any]) -> None:
        pending_id = record.get("pendingId")
        if not isinstance(pending_id, str):
            raise EngineError("E_APPROVAL_STATE_CORRUPT", "approval record missing pendingId", exit_code=1)
        journal.ensure_layout_owner(
            Path(self.config.paths.state),
            self.config.paths.cache,
            create=True,
        )
        staging.write_json_atomic(self._path(pending_id), record)

    def create_pending(
        self,
        digest: str,
        base_sha256: str,
        *,
        summary: Mapping[str, Any] | None = None,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(digest, str) or len(digest) != 64:
            raise EngineError("E_APPROVAL_ARGUMENT", "digest must be 64 hex chars", exit_code=2)
        if not isinstance(base_sha256, str) or len(base_sha256) != 64:
            raise EngineError("E_APPROVAL_ARGUMENT", "base sha256 must be 64 hex chars", exit_code=2)
        ttl = self.config.runtime.approval_ttl_seconds if ttl_seconds is None else ttl_seconds
        if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < 0:
            raise EngineError("E_APPROVAL_ARGUMENT", "ttl_seconds must be non-negative", exit_code=2)
        with self._lock():
            now = self._now()
            # Reuse an existing unexpired pending/approved record for the exact
            # same digest+base only if it has not been denied/consumed.
            if self.directory.is_dir():
                for path in sorted(self.directory.glob("apr_*.json")):
                    existing = self._load(path.stem)
                    if (
                        existing is not None
                        and existing.get("approvalDigest") == digest
                        and existing.get("baseSha256") == base_sha256
                        and existing.get("status") == "pending"
                        and now < float(existing.get("expiresAtEpoch", 0))
                    ):
                        return copy.deepcopy(existing)
            pending_id = _PENDING_ID_RE_PREFIX + uuid.uuid4().hex[:16]
            expires = now + float(ttl)
            record = {
                "approvalVersion": APPROVAL_VERSION,
                "pendingId": pending_id,
                "mode": "structural",
                "approvalDigest": digest,
                "baseSha256": base_sha256,
                "summary": copy.deepcopy(dict(summary or {})),
                "status": "pending",
                "createdAt": _iso(now),
                "createdAtEpoch": now,
                "expiresAt": _iso(expires),
                "expiresAtEpoch": expires,
                "approvedAt": None,
                "approvedAtEpoch": None,
                "consumedBy": None,
                "consumedAt": None,
                "audit": [
                    {
                        "event": "requested",
                        "at": _iso(now),
                        "approvalDigest": digest,
                        "baseSha256": base_sha256,
                    }
                ],
            }
            self._write(record)
            return copy.deepcopy(record)

    def get(self, pending_id: str) -> dict[str, Any] | None:
        return self._load(pending_id)

    def _audit_event(self, record: dict[str, Any], event: str, at: float, **extra: Any) -> None:
        events = record.get("audit")
        if not isinstance(events, list):
            events = []
            record["audit"] = events
        item: dict[str, Any] = {"event": event, "at": _iso(at)}
        item.update(extra)
        events.append(item)

    def approve(self, pending_id: str, *, confirmed: bool) -> dict[str, Any]:
        with self._lock():
            record = self._load(pending_id)
            if record is None:
                raise EngineError("E_APPROVAL_NOT_FOUND", "approval record not found", details={"pendingId": pending_id}, exit_code=1)
            now = self._now()
            status = record.get("status")
            if status == "consumed":
                raise EngineError("E_APPROVAL_CONSUMED", "approval record already consumed", details={"pendingId": pending_id}, exit_code=1)
            if status == "denied":
                raise EngineError("E_APPROVAL_DENIED", "approval record was denied", details={"pendingId": pending_id}, exit_code=1)
            if status == "approved":
                if confirmed:
                    return copy.deepcopy(record)
                # A later denial or stale prompt must never overwrite an already
                # granted approval.
                raise EngineError(
                    "E_APPROVAL_ALREADY_APPROVED",
                    "approval record was already approved; denial cannot overwrite it",
                    details={"pendingId": pending_id},
                    exit_code=1,
                )
            if status != "pending":
                raise EngineError("E_APPROVAL_STATE_CORRUPT", "invalid approval status", details={"pendingId": pending_id}, exit_code=1)
            if now >= float(record.get("expiresAtEpoch", 0)):
                raise EngineError("E_APPROVAL_EXPIRED", "approval request expired", details={"pendingId": pending_id}, exit_code=1)
            if not confirmed:
                record["status"] = "denied"
                record["deniedAt"] = _iso(now)
                self._audit_event(record, "denied", now)
                self._write(record)
                raise EngineError("E_APPROVAL_DENIED", "structural operation was not confirmed", details={"pendingId": pending_id}, exit_code=1)
            record["status"] = "approved"
            record["approvedAt"] = _iso(now)
            record["approvedAtEpoch"] = now
            self._audit_event(
                record,
                "approved",
                now,
                approvalDigest=record.get("approvalDigest"),
                baseSha256=record.get("baseSha256"),
            )
            self._write(record)
            return copy.deepcopy(record)

    def verify_for_apply(self, pending_id: str, *, digest: str, base_sha256: str) -> dict[str, Any]:
        with self._lock():
            record = self._load(pending_id)
            if record is None:
                raise EngineError("E_APPROVAL_NOT_FOUND", "approval record not found", details={"pendingId": pending_id}, exit_code=1)
            now = self._now()
            status = record.get("status")
            if status == "consumed" or record.get("consumedBy"):
                raise EngineError("E_APPROVAL_CONSUMED", "approval record already consumed", details={"pendingId": pending_id}, exit_code=1)
            if status == "denied":
                raise EngineError("E_APPROVAL_DENIED", "structural operation was denied", details={"pendingId": pending_id}, exit_code=1)
            if now >= float(record.get("expiresAtEpoch", 0)):
                raise EngineError("E_APPROVAL_EXPIRED", "approval record expired", details={"pendingId": pending_id}, exit_code=1)
            if status != "approved":
                raise EngineError(
                    "E_APPROVAL_REQUIRED",
                    "explicit human approval has not been granted for this structure request",
                    details={"pendingId": pending_id, "status": status, "approvalDigest": record.get("approvalDigest")},
                    exit_code=1,
                )
            if record.get("approvalDigest") != digest:
                raise EngineError(
                    "E_APPROVAL_MISMATCH",
                    "approval is bound to a different exact operation digest",
                    details={"pendingId": pending_id},
                    exit_code=1,
                )
            if record.get("baseSha256") != base_sha256:
                raise EngineError(
                    "E_APPROVAL_MISMATCH",
                    "approval is bound to a different cache base",
                    details={"pendingId": pending_id},
                    exit_code=1,
                )
            return copy.deepcopy(record)

    def deny(self, pending_id: str) -> dict[str, Any]:
        with self._lock():
            record = self._load(pending_id)
            if record is None:
                raise EngineError("E_APPROVAL_NOT_FOUND", "approval record not found", details={"pendingId": pending_id}, exit_code=1)
            if record.get("status") == "consumed":
                raise EngineError("E_APPROVAL_CONSUMED", "approval record already consumed", details={"pendingId": pending_id}, exit_code=1)
            if record.get("status") == "denied":
                return copy.deepcopy(record)
            if record.get("status") != "pending":
                raise EngineError("E_APPROVAL_STATE_CORRUPT", "approval record cannot be denied from this status", details={"pendingId": pending_id}, exit_code=1)
            now = self._now()
            record["status"] = "denied"
            record["deniedAt"] = _iso(now)
            self._audit_event(record, "denied", now)
            self._write(record)
            return copy.deepcopy(record)

    def consume(self, pending_id: str, change_set_id: str) -> dict[str, Any]:
        with self._lock():
            record = self._load(pending_id)
            if record is None:
                raise EngineError("E_APPROVAL_NOT_FOUND", "approval record not found", details={"pendingId": pending_id}, exit_code=1)
            if record.get("consumedBy") == change_set_id:
                return copy.deepcopy(record)
            if record.get("consumedBy"):
                raise EngineError("E_APPROVAL_CONSUMED", "approval record already consumed", details={"pendingId": pending_id}, exit_code=1)
            if record.get("status") != "approved":
                raise EngineError("E_APPROVAL_REQUIRED", "approval record is not approved", details={"pendingId": pending_id}, exit_code=1)
            now = self._now()
            record["status"] = "consumed"
            record["consumedBy"] = change_set_id
            record["consumedAt"] = _iso(now)
            self._audit_event(record, "consumed", now, changeSetId=change_set_id)
            self._write(record)
            return copy.deepcopy(record)
