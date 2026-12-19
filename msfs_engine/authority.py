"""Local immutable authority-A request registry (M4.01 Contract-A).

The Updater registers one ``update-request`` draft containing the exact
maintainer claim once; change-sets reference it by ``authorityRef``. The
registry stores the request immutably under the configured state directory
and never stores any cryptographic identity claim: it records only the local
authority declaration used by the deterministic apply path.
"""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import os
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from . import journal, schema, staging
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M4.01"
AUTHORITY_VERSION = 1


def _iso(epoch: float) -> str:
    return (
        _dt.datetime.fromtimestamp(epoch, tz=_dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _epoch(clock: Callable[[], Any] | float | None) -> float:
    value: Any = time.time() if clock is None else (clock() if callable(clock) else clock)
    if hasattr(value, "timestamp"):
        return float(value.timestamp())
    return float(value)


class AuthorityStore:
    """Immutable local store of contract-A update requests keyed by authorityRef."""

    def __init__(self, config: Any, *, clock: Callable[[], Any] | float | None = None) -> None:
        self.config = config
        self.clock = clock
        self.directory = Path(config.paths.state) / "authorities"

    def _now(self) -> float:
        return _epoch(self.clock)

    def _lock(self) -> journal.CacheFileLock:
        return journal.CacheFileLock(
            Path(self.config.paths.state) / "authority.lock",
            timeout_seconds=self.config.runtime.lock_timeout_seconds,
        )

    @staticmethod
    def _filename(authority_ref: str) -> str:
        if not isinstance(authority_ref, str) or not authority_ref.strip():
            raise EngineError(
                "E_AUTHORITY_INVALID",
                "authorityRef must be a non-empty string",
                exit_code=2,
            )
        digest = hashlib.sha256(authority_ref.encode("utf-8")).hexdigest()[:32]
        return f"auth_{digest}.json"

    def _path(self, authority_ref: str) -> Path:
        return self.directory / self._filename(authority_ref)

    def _load(self, authority_ref: str) -> dict[str, Any] | None:
        path = self._path(authority_ref)
        if not path.exists():
            return None
        try:
            record = loads_strict(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, StrictJSONError) as exc:
            raise EngineError(
                "E_AUTHORITY_STATE_CORRUPT",
                f"cannot read authority record: {exc}",
                details={"authorityRef": authority_ref, "path": str(path)},
                exit_code=1,
            ) from exc
        if not isinstance(record, dict) or record.get("authorityVersion") != AUTHORITY_VERSION:
            raise EngineError(
                "E_AUTHORITY_STATE_CORRUPT",
                "invalid authority record",
                details={"authorityRef": authority_ref, "path": str(path)},
                exit_code=1,
            )
        if (
            record.get("authorityRef") != authority_ref
            or record.get("requestedContract") != "A"
            or not isinstance(record.get("exactClaim"), str)
            or not record["exactClaim"].strip()
        ):
            raise EngineError(
                "E_AUTHORITY_STATE_CORRUPT",
                "authority record content does not match its reference",
                details={"authorityRef": authority_ref, "path": str(path)},
                exit_code=1,
            )
        return record

    def register(self, update_request: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(update_request, Mapping):
            raise EngineError("E_AUTHORITY_INVALID", "update-request must be an object", exit_code=2)
        draft = copy.deepcopy(dict(update_request))
        report = schema.validate_draft(draft, "update-request")
        if not report["ok"]:
            raise EngineError(
                "E_AUTHORITY_INVALID",
                "update-request draft is invalid",
                details={"report": report},
                exit_code=1,
            )
        if draft.get("requestedContract") != "A":
            raise EngineError(
                "E_AUTHORITY_INVALID",
                "authority registration supports only requestedContract A",
                details={"requestedContract": draft.get("requestedContract")},
                exit_code=1,
            )
        authority = draft.get("authority")
        if not isinstance(authority, dict):
            raise EngineError(
                "E_AUTHORITY_INVALID",
                "contract-A update-request requires an authority object",
                exit_code=1,
            )
        authority_ref = authority.get("authorityRef")
        exact_claim = authority.get("exactClaim")
        if not isinstance(authority_ref, str) or not authority_ref.strip() or not isinstance(exact_claim, str):
            raise EngineError("E_AUTHORITY_INVALID", "authorityRef and exactClaim are required", exit_code=1)
        digest = schema.draft_payload_sha256(draft)
        now = self._now()
        cache_path = Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(self.config.paths.cache)))))
        with journal.CacheFileLock(
            journal.cache_lock_path_for(cache_path),
            timeout_seconds=self.config.runtime.lock_timeout_seconds,
        ):
            journal.ensure_cache_binding(
                self.config,
                cache_path,
                created_at=_iso(now),
            )
            with self._lock():
                existing = self._load(authority_ref)
                if existing is not None:
                    if (
                        existing.get("payloadDigest") != digest
                        or existing.get("exactClaim") != exact_claim
                    ):
                        raise EngineError(
                            "E_AUTHORITY_CONFLICT",
                            "authorityRef is already registered with different content",
                            details={
                                "authorityRef": authority_ref,
                                "existingPayloadDigest": existing.get("payloadDigest"),
                                "incomingPayloadDigest": digest,
                            },
                            exit_code=1,
                        )
                    return copy.deepcopy(existing)
                record = {
                    "authorityVersion": AUTHORITY_VERSION,
                    "authorityRef": authority_ref,
                    "contract": "update-request",
                    "requestedContract": "A",
                    "scope": draft.get("scope"),
                    "objective": draft.get("objective"),
                    "inputSources": copy.deepcopy(draft.get("inputSources")),
                    "exactClaim": exact_claim,
                    "flaggedConflicts": copy.deepcopy(authority.get("flaggedConflicts", [])),
                    "payloadDigest": digest,
                    "registeredAt": _iso(now),
                    "audit": [
                        {
                            "event": "registered",
                            "at": _iso(now),
                            "payloadDigest": digest,
                        }
                    ],
                }
                journal.ensure_layout_owner(
                    Path(self.config.paths.state),
                    cache_path,
                    create=True,
                )
                staging.write_json_atomic(self._path(authority_ref), record)
                return copy.deepcopy(record)

    def get(self, authority_ref: str) -> dict[str, Any] | None:
        return self._load(authority_ref)

    def require(self, authority_ref: str) -> dict[str, Any]:
        record = self._load(authority_ref)
        if record is None:
            raise EngineError(
                "E_AUTHORITY_NOT_REGISTERED",
                "authorityRef is not registered as a verified contract-A update request",
                details={"authorityRef": authority_ref},
                exit_code=1,
            )
        return record


def register_authority(
    config: Any,
    update_request: Mapping[str, Any],
    *,
    clock: Callable[[], Any] | float | None = None,
) -> dict[str, Any]:
    return AuthorityStore(config, clock=clock).register(update_request)
