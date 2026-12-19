"""OS lock, transaction journal and legacy-exception active state (M4)."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Iterator, Mapping

from . import schema, staging, validation
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M4"
JOURNAL_VERSION = 1
LEGACY_STATE_VERSION = 1
JOURNAL_STATES = ("ready", "applying", "applied", "validated", "completed", "rolled_back", "escalated")
TERMINAL_STATES = ("completed", "rolled_back", "escalated")
_CS_ID_RE = re.compile(r"^cs_[A-Za-z0-9_-]{1,64}$")
_RETIRABLE_KINDS = (
    ("legacy_confidence", "legacy_confidence"),
    ("legacy_cross_reference_titles", "legacy_cross_reference_title"),
    ("legacy_related_empty_notes", "legacy_related_empty_note"),
)


class CacheFileLock:
    """Cross-platform OS file lock on a stable resource distinct from cache."""

    def __init__(self, path: str | Path, *, timeout_seconds: float = 30.0) -> None:
        self.path = Path(path)
        self.timeout_seconds = float(timeout_seconds)
        self._fd: int | None = None
        self._mode: str | None = None

    def _try_lock(self, fd: int) -> bool:
        if os.name == "nt":
            import msvcrt

            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                return False
        import fcntl

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(self, fd: int) -> None:
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass

    def acquire(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise EngineError(
                "E_LOCK_FAILED",
                f"cannot create lock directory: {exc}",
                details={"path": str(self.path.parent)},
                exit_code=1,
            ) from exc
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_RDWR, 0o600)
            # Windows byte-range locking requires at least one byte.
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"0")
                os.fsync(fd)
        except OSError as exc:
            raise EngineError(
                "E_LOCK_FAILED",
                f"cannot open cache lock: {exc}",
                details={"path": str(self.path), "reason": str(exc)},
                exit_code=1,
            ) from exc
        deadline = time.monotonic() + max(0.0, self.timeout_seconds)
        while True:
            if self._try_lock(fd):
                self._fd = fd
                self._mode = "locked"
                return
            if time.monotonic() >= deadline:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise EngineError(
                    "E_CACHE_LOCK_TIMEOUT",
                    "timed out waiting for cache apply lock",
                    details={"path": str(self.path), "timeoutSeconds": self.timeout_seconds},
                    exit_code=1,
                )
            time.sleep(0.02)

    def release(self) -> None:
        if self._fd is not None:
            self._unlock(self._fd)
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
            self._mode = None

    def __enter__(self) -> "CacheFileLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def _read_json(path: Path, *, missing_code: str, corrupt_code: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        raw = path.read_text(encoding="utf-8-sig")
        value = loads_strict(raw)
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError, StrictJSONError) as exc:
        raise EngineError(
            corrupt_code,
            f"cannot read persisted JSON state: {exc}",
            details={"path": str(path), "reason": str(exc)},
            exit_code=1,
        ) from exc
    if not isinstance(value, dict):
        raise EngineError(
            corrupt_code,
            "persisted JSON state root must be an object",
            details={"path": str(path)},
            exit_code=1,
        )
    return value


def cache_sidecar_dir(cache_path: str | Path) -> Path:
    """Cache-anchored hidden directory for authoritative lock/binding state.

    Derived from the canonical cache path (absolute + symlinks resolved,
    normcase on Windows), so relative/absolute/symlink aliases of the same
    cache share one transactional identity and independent caches stay apart.
    """
    canonical = Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(cache_path)))))
    return canonical.parent / f".{canonical.name}.msfs_engine"


def canonical_identity_key(path: str | Path) -> str:
    real = os.path.realpath(os.path.abspath(os.path.expanduser(str(path))))
    return os.path.normcase(real)


def cache_lock_path_for(cache_path: str | Path) -> Path:
    return cache_sidecar_dir(cache_path) / "apply.lock"


def cache_binding_path_for(cache_path: str | Path) -> Path:
    return cache_sidecar_dir(cache_path) / "identity.json"


def configured_cache_layout(config: Any) -> dict[str, Path]:
    return {
        "state": Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(config.paths.state))))),
        "journal": Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(config.paths.journal))))),
        "backup": Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(config.paths.backup))))),
    }


def ensure_cache_binding(
    config: Any,
    cache_path: str | Path,
    *,
    created_at: str,
    create_if_missing: bool = True,
) -> dict[str, Any]:
    """Validate or create the single authoritative state binding for a cache.

    Must be called with the cache-anchored lock held, before any recovery,
    approval request, journal write or cache swap. Read-only inspection uses
    ``create_if_missing=False``.
    """
    canonical_cache = Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(cache_path)))))
    binding_path = cache_binding_path_for(canonical_cache)
    layout = configured_cache_layout(config)
    expected_paths = {key: str(value) for key, value in layout.items()}
    expected_keys = {key: canonical_identity_key(value) for key, value in layout.items()}
    if binding_path.exists():
        record = _read_json(
            binding_path,
            missing_code="E_CACHE_BINDING_MISSING",
            corrupt_code="E_CACHE_BINDING_CORRUPT",
        )
        if record is None:
            if not create_if_missing:
                raise EngineError(
                    "E_CACHE_BINDING_MISSING",
                    "cache identity binding not found",
                    details={"path": str(binding_path)},
                    exit_code=1,
                )
            record = None
        if record is not None:
            if record.get("bindingVersion") != 1:
                raise EngineError(
                    "E_CACHE_BINDING_CORRUPT",
                    "unsupported cache identity binding version",
                    details={"path": str(binding_path)},
                    exit_code=1,
                )
            stored_cache = record.get("cachePath")
            stored_paths = record.get("paths")
            if (
                not isinstance(stored_cache, str)
                or canonical_identity_key(stored_cache) != canonical_identity_key(canonical_cache)
                or not isinstance(stored_paths, dict)
                or set(stored_paths) != {"state", "journal", "backup"}
                or any(not isinstance(v, str) for v in stored_paths.values())
            ):
                raise EngineError(
                    "E_CACHE_BINDING_CORRUPT",
                    "cache identity binding is malformed",
                    details={"path": str(binding_path)},
                    exit_code=1,
                )
            mismatches = [
                key
                for key in ("state", "journal", "backup")
                if canonical_identity_key(stored_paths[key]) != expected_keys[key]
            ]
            if mismatches:
                raise EngineError(
                    "E_CACHE_CONFIG_CONFLICT",
                    "configuration conflicts with the authoritative transaction identity of this cache",
                    details={
                        "cachePath": str(canonical_cache),
                        "bindingPath": str(binding_path),
                        "conflictingPaths": mismatches,
                        "authoritative": stored_paths,
                        "configured": expected_paths,
                        "next": "use-authoritative-config-or-resolve-state",
                    },
                    exit_code=1,
                )
            for directory in layout.values():
                ensure_layout_owner(directory, canonical_cache, create=False)
            return record
    if not create_if_missing:
        raise EngineError(
            "E_CACHE_BINDING_MISSING",
            "cache identity binding not found",
            details={"path": str(binding_path)},
            exit_code=1,
        )
    for directory in layout.values():
        ensure_layout_owner(directory, canonical_cache, create=False)
    record = {
        "bindingVersion": 1,
        "cachePath": str(canonical_cache),
        "paths": expected_paths,
        "createdAt": created_at,
    }
    staging.write_json_atomic(binding_path, record)
    return record


def inspect_cache_binding(config: Any, cache_path: str | Path) -> dict[str, Any]:
    """Read-only binding status for diagnostics (never creates files)."""
    canonical_cache = Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(cache_path)))))
    binding_path = cache_binding_path_for(canonical_cache)
    layout = configured_cache_layout(config)
    result: dict[str, Any] = {
        "cachePath": str(canonical_cache),
        "bindingPath": str(binding_path),
        "bindingExists": binding_path.exists(),
        "configuredPaths": {key: str(value) for key, value in layout.items()},
    }
    if not binding_path.exists():
        return result
    try:
        record = ensure_cache_binding(
            config,
            canonical_cache,
            created_at="",
            create_if_missing=False,
        )
        result["compatible"] = True
        result["authoritativePaths"] = record.get("paths")
    except EngineError as exc:
        result["compatible"] = False
        result["errorCode"] = exc.code
        result["details"] = exc.details
    return result


OWNER_MARKER_NAME = ".msfs_engine_cache_owner.json"


def ensure_layout_owner(
    directory: str | Path,
    cache_path: str | Path,
    *,
    create: bool,
) -> None:
    """Ensure a configured state/journal/backup directory belongs to one cache.

    This prevents two different cache files from sharing the same journal,
    legacy state, approvals or backup directory. Existing markers are checked
    read-only; a missing marker is created atomically only on write paths.
    """
    directory_path = Path(directory)
    marker = directory_path / OWNER_MARKER_NAME
    canonical_cache = Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(cache_path)))))
    expected_key = canonical_identity_key(canonical_cache)
    if marker.exists():
        record = _read_json(
            marker,
            missing_code="E_CACHE_BINDING_MISSING",
            corrupt_code="E_CACHE_BINDING_CORRUPT",
        )
        if (
            record is None
            or record.get("bindingVersion") != 1
            or not isinstance(record.get("cachePath"), str)
        ):
            raise EngineError(
                "E_CACHE_BINDING_CORRUPT",
                "cache owner marker is malformed",
                details={"path": str(marker)},
                exit_code=1,
            )
        if canonical_identity_key(record["cachePath"]) != expected_key:
            raise EngineError(
                "E_CACHE_CONFIG_CONFLICT",
                "configured state/journal/backup directory is already bound to another cache",
                details={
                    "directory": str(directory_path),
                    "ownerCachePath": record["cachePath"],
                    "configuredCachePath": str(canonical_cache),
                },
                exit_code=1,
            )
        return
    if not create:
        return
    try:
        directory_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EngineError(
            "E_IO",
            f"cannot create layout directory: {exc}",
            details={"path": str(directory_path), "reason": str(exc)},
            exit_code=1,
        ) from exc
    try:
        payload = (
            json.dumps(
                {
                    "bindingVersion": 1,
                    "cachePath": str(canonical_cache),
                    "directoryKind": "transaction-layout",
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise EngineError("E_IO", f"cannot encode owner marker: {exc}", exit_code=1) from exc
    try:
        fd = os.open(str(marker), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Another cache won the atomic ownership race; re-validate its marker.
        ensure_layout_owner(directory_path, canonical_cache, create=False)
        return
    except OSError as exc:
        raise EngineError(
            "E_IO",
            f"cannot create cache owner marker: {exc}",
            details={"path": str(marker), "reason": str(exc)},
            exit_code=1,
        ) from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        staging.fsync_directory(directory_path)
    except OSError as exc:
        raise EngineError(
            "E_IO",
            f"cannot write cache owner marker: {exc}",
            details={"path": str(marker), "reason": str(exc)},
            exit_code=1,
        ) from exc


class JournalStore:
    def __init__(self, config: Any) -> None:
        self.config = config
        self.journal_dir = Path(config.paths.journal)
        self.current_path = self.journal_dir / "current.json"
        self.completed_dir = self.journal_dir / "completed"

    def load_current(self) -> dict[str, Any] | None:
        record = _read_json(
            self.current_path,
            missing_code="E_JOURNAL_NOT_FOUND",
            corrupt_code="E_JOURNAL_CORRUPT",
        )
        if record is None:
            return None
        if record.get("journalVersion") != JOURNAL_VERSION:
            raise EngineError("E_JOURNAL_CORRUPT", "unsupported journal version", details={"path": str(self.current_path)})
        if record.get("state") not in JOURNAL_STATES:
            raise EngineError("E_JOURNAL_CORRUPT", "unknown journal state", details={"path": str(self.current_path)})
        csid = record.get("changeSetId")
        if not isinstance(csid, str) or not _CS_ID_RE.fullmatch(csid):
            raise EngineError(
                "E_JOURNAL_CORRUPT",
                "journal changeSetId is missing or invalid",
                details={"path": str(self.current_path)},
            )
        return record

    def write_current(self, record: Mapping[str, Any]) -> None:
        try:
            ensure_layout_owner(self.journal_dir, self.config.paths.cache, create=True)
            staging.write_json_atomic(self.current_path, record)
        except EngineError:
            raise
        except Exception as exc:
            raise EngineError(
                "E_JOURNAL_WRITE",
                f"cannot persist journal: {exc}",
                details={"path": str(self.current_path)},
                exit_code=1,
            ) from exc

    def _completed_path(self, change_set_id: str) -> Path:
        if not isinstance(change_set_id, str) or not _CS_ID_RE.fullmatch(change_set_id):
            raise EngineError("E_JOURNAL_CORRUPT", "invalid changeSetId", exit_code=1)
        return self.completed_dir / f"{change_set_id}.json"

    def load_completed(self, change_set_id: str) -> dict[str, Any] | None:
        record = _read_json(
            self._completed_path(change_set_id),
            missing_code="E_JOURNAL_NOT_FOUND",
            corrupt_code="E_JOURNAL_CORRUPT",
        )
        if record is None:
            return None
        if record.get("journalVersion") != JOURNAL_VERSION or record.get("changeSetId") != change_set_id:
            raise EngineError("E_JOURNAL_CORRUPT", "invalid completed receipt record", details={"path": str(self._completed_path(change_set_id))})
        if not isinstance(record.get("receipt"), dict):
            raise EngineError("E_JOURNAL_CORRUPT", "completed record missing receipt", details={"path": str(self._completed_path(change_set_id))})
        return record

    def write_completed(
        self,
        change_set_id: str,
        payload_digest: str,
        receipt: Mapping[str, Any],
        completed_at: str,
        *,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        path = self._completed_path(change_set_id)
        record = {
            "journalVersion": JOURNAL_VERSION,
            "changeSetId": change_set_id,
            "payloadDigest": payload_digest,
            "completedAt": completed_at,
            "receipt": dict(receipt),
        }
        if extra:
            supplied = dict(extra)
            # Never allow extra metadata to replace canonical envelope fields
            # with conflicting values.
            for key in ("journalVersion", "changeSetId", "payloadDigest", "receipt"):
                if key in supplied and supplied[key] != record[key]:
                    raise EngineError(
                        "E_JOURNAL_CONFLICT",
                        f"completed transaction metadata conflicts on `{key}`",
                        details={"changeSetId": change_set_id, "field": key},
                        exit_code=1,
                    )
            for key, value in supplied.items():
                record[key] = copy.deepcopy(value)
        existing = self.load_completed(change_set_id)
        if existing is not None:
            if existing.get("payloadDigest") != payload_digest:
                raise EngineError(
                    "E_JOURNAL_CONFLICT",
                    "completed transaction exists with a different payload digest",
                    details={"changeSetId": change_set_id},
                    exit_code=1,
                )
            for key in ("baseSha256", "expectedSha256"):
                if key in existing and key in record and existing[key] != record[key]:
                    raise EngineError(
                        "E_JOURNAL_CONFLICT",
                        "completed transaction exists with different base/result hashes",
                        details={"changeSetId": change_set_id, "field": key},
                        exit_code=1,
                    )
            return existing
        ensure_layout_owner(self.completed_dir, self.config.paths.cache, create=True)
        staging.write_json_atomic(path, record)
        staging.fsync_directory(self.completed_dir)
        return record


def _retirable_kind_for_registry_key(registry_key: str) -> str | None:
    for registry_key_name, kind in _RETIRABLE_KINDS:
        if registry_key_name == registry_key:
            return kind
    return None


def frozen_exception_items(registry: Mapping[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """Return (stable_key, kind, frozen_item) for retirable legacy exceptions."""
    items: list[tuple[str, str, dict[str, Any]]] = []
    for registry_key, kind in _RETIRABLE_KINDS:
        for item in registry.get(registry_key, []):
            if not isinstance(item, dict):
                continue
            digest = schema.canonical_digest(item)[:24]
            items.append((f"{kind}:{digest}", kind, copy.deepcopy(item)))
    return items


def _preserved_fingerprint(kind: str, item: Mapping[str, Any]) -> tuple[Any, ...]:
    if kind == "legacy_confidence":
        return (item.get("entry_id"), item.get("value"))
    if kind == "legacy_cross_reference_title":
        # The category number is a mutable position (category.reorder), not
        # part of the stable identity of the frozen cross-reference defect.
        return (
            item.get("entry_id"),
            item.get("stored_title"),
            item.get("home_title"),
        )
    if kind == "legacy_related_empty_note":
        return (item.get("entry_id"), item.get("related_index"), item.get("target_entry_id"))
    return ()


def adapt_registry_for_layout(
    registry: Mapping[str, Any],
    cache_data: Any,
) -> dict[str, Any]:
    """Map positional legacy cross-reference fingerprints to current category numbers.

    The frozen registry records the baseline category number (3) of the one
    historic cross-reference title mismatch. ``category.reorder`` may legally
    renumber that category while keeping the same historic defect. This creates
    a copy of the registry for validation only; the frozen registry file and
    persisted active-state keys are never rewritten.
    """
    adapted = copy.deepcopy(dict(registry))
    items = adapted.get("legacy_cross_reference_titles")
    if not isinstance(items, list) or not isinstance(cache_data, dict):
        return adapted
    categories = cache_data.get("categories")
    if not isinstance(categories, list):
        return adapted
    for item in items:
        if not isinstance(item, dict):
            continue
        entry_id = item.get("entry_id")
        stored_title = item.get("stored_title")
        found_number: int | None = None
        for category in categories:
            if not isinstance(category, dict):
                continue
            refs = category.get("crossReferences")
            if not isinstance(refs, list):
                continue
            for ref in refs:
                if (
                    isinstance(ref, dict)
                    and ref.get("entryId") == entry_id
                    and ref.get("title") == stored_title
                ):
                    number = category.get("number")
                    if isinstance(number, int) and not isinstance(number, bool):
                        found_number = number
                    break
            if found_number is not None:
                break
        if found_number is not None:
            item["category_number"] = found_number
    return adapted


def active_state_path(config: Any) -> Path:
    return Path(config.paths.state) / "legacy_active.json"


def _validate_active_state_record(
    record: Mapping[str, Any],
    *,
    path: Path,
    frozen_registry: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if record.get("stateVersion") != LEGACY_STATE_VERSION or not isinstance(record.get("retired"), dict):
        raise EngineError("E_LEGACY_STATE_CORRUPT", "invalid legacy active state", details={"path": str(path)}, exit_code=1)
    retired = record["retired"]
    for key, entry in retired.items():
        if not isinstance(key, str) or ":" not in key:
            raise EngineError(
                "E_LEGACY_STATE_CORRUPT",
                "invalid retired legacy key",
                details={"path": str(path), "key": key},
                exit_code=1,
            )
        kind = key.split(":", 1)[0]
        if kind not in {kind_name for _registry_key, kind_name in _RETIRABLE_KINDS}:
            raise EngineError(
                "E_LEGACY_STATE_CORRUPT",
                "unknown retired legacy exception kind",
                details={"path": str(path), "key": key},
                exit_code=1,
            )
        if not isinstance(entry, dict) or not isinstance(entry.get("fingerprint"), dict):
            raise EngineError(
                "E_LEGACY_STATE_CORRUPT",
                "retired legacy entry missing fingerprint",
                details={"path": str(path), "key": key},
                exit_code=1,
            )
    if frozen_registry is not None:
        known = {key for key, _kind, _item in frozen_exception_items(frozen_registry)}
        unknown = set(retired) - known
        if unknown:
            raise EngineError(
                "E_LEGACY_STATE_CORRUPT",
                "legacy active state contains unknown exception keys",
                details={"path": str(path), "unknownKeys": sorted(unknown)},
                exit_code=1,
            )
    return record


def load_active_legacy_state(
    config: Any,
    *,
    frozen_registry: Mapping[str, Any] | None = None,
    missing_ok: bool = True,
) -> dict[str, Any]:
    path = active_state_path(config)
    record = _read_json(
        path,
        missing_code="E_LEGACY_STATE_NOT_FOUND",
        corrupt_code="E_LEGACY_STATE_CORRUPT",
    )
    if record is None:
        if not missing_ok:
            raise EngineError(
                "E_LEGACY_STATE_NOT_FOUND",
                "persistent legacy active state is missing after initialization; refusing to re-enable frozen exceptions",
                details={"path": str(path)},
                exit_code=1,
            )
        return {"stateVersion": LEGACY_STATE_VERSION, "retired": {}}
    return _validate_active_state_record(record, path=path, frozen_registry=frozen_registry)


def write_active_legacy_state(config: Any, state: Mapping[str, Any]) -> None:
    if state.get("stateVersion") != LEGACY_STATE_VERSION or not isinstance(state.get("retired"), dict):
        raise EngineError(
            "E_LEGACY_STATE_CORRUPT",
            "refusing to persist malformed legacy active state",
            exit_code=1,
        )
    ensure_layout_owner(Path(config.paths.state), config.paths.cache, create=True)
    staging.write_json_atomic(active_state_path(config), state)


def ensure_active_legacy_state(
    config: Any,
    *,
    frozen_registry: Mapping[str, Any] | None = None,
    expected_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Initialize the active legacy state exactly once before journal staging.

    After initialization the file must exist and validate; deletion or
    corruption is fail-closed and can never silently re-enable retired frozen
    exceptions.
    """
    path = active_state_path(config)
    if path.exists():
        return load_active_legacy_state(
            config, frozen_registry=frozen_registry, missing_ok=False
        )
    state = (
        copy.deepcopy(dict(expected_state))
        if expected_state is not None
        else {"stateVersion": LEGACY_STATE_VERSION, "retired": {}}
    )
    write_active_legacy_state(config, state)
    return load_active_legacy_state(config, frozen_registry=frozen_registry, missing_ok=False)


def effective_legacy_registry(frozen_registry: Mapping[str, Any], active_state: Mapping[str, Any]) -> dict[str, Any]:
    retired = set(active_state.get("retired", {}))
    frozen_items = {key: (registry_key, item) for key, registry_key, item in _iter_frozen_with_registry_keys(frozen_registry)}
    effective = copy.deepcopy(dict(frozen_registry))
    for registry_key, kind in _RETIRABLE_KINDS:
        kept = []
        for item in effective.get(registry_key, []):
            digest = schema.canonical_digest(item)[:24]
            key = f"{kind}:{digest}"
            if key not in retired:
                kept.append(item)
        effective[registry_key] = kept
    return effective


def _iter_frozen_with_registry_keys(registry: Mapping[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    for registry_key, kind in _RETIRABLE_KINDS:
        for item in registry.get(registry_key, []):
            if isinstance(item, dict):
                digest = schema.canonical_digest(item)[:24]
                yield f"{kind}:{digest}", registry_key, item


def compute_new_retirements(
    proposed_report: Mapping[str, Any],
    frozen_registry: Mapping[str, Any],
    active_state: Mapping[str, Any],
    *,
    change_set_id: str,
    retired_at: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compute new retired keys not preserved by the proposed cache."""
    retired_existing = dict(active_state.get("retired", {}))
    preserved = proposed_report.get("legacy", {}).get("preserved", [])
    preserved_by_kind: dict[str, set[tuple[Any, ...]]] = {}
    for item in preserved:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if isinstance(kind, str):
            preserved_by_kind.setdefault(kind, set()).add(_preserved_fingerprint(kind, item))
    after = copy.deepcopy(dict(active_state))
    after["retired"] = copy.deepcopy(retired_existing)
    newly_retired: list[dict[str, Any]] = []
    for key, kind, item in frozen_exception_items(frozen_registry):
        if key in retired_existing:
            continue
        fingerprint = _preserved_fingerprint(kind, item)
        if fingerprint in preserved_by_kind.get(kind, set()):
            continue
        entry = {
            "kind": kind,
            "fingerprint": item,
            "retiredBy": change_set_id,
            "retiredAt": retired_at,
        }
        after["retired"][key] = entry
        newly_retired.append({"key": key, "kind": kind, "fingerprint": item})
    return after, newly_retired
