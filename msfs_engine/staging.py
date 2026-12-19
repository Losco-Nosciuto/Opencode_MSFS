"""Backup, temporary-file and atomic replacement helpers (M4)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping

from .errors import EngineError

MILESTONE = "M4"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    p = Path(path)
    try:
        raw = p.read_bytes()
    except FileNotFoundError as exc:
        raise EngineError(
            "E_FILE_NOT_FOUND",
            f"file not found: {p}",
            details={"path": str(p)},
            exit_code=1,
        ) from exc
    except OSError as exc:
        raise EngineError(
            "E_IO",
            f"cannot read file: {exc}",
            details={"path": str(p), "reason": str(exc)},
            exit_code=1,
        ) from exc
    return sha256_bytes(raw)


def fsync_directory(path: Path) -> None:
    """Best-effort directory fsync for durable rename on POSIX.

    Windows does not expose directory fsync through Python's stdlib; the
    durability boundary there is os.replace plus filesystem flushing. This
    difference is documented in the M4 report and does not affect process
    crash consistency of the journal/backup ordering.
    """
    if os.name == "nt":
        return
    fd: int | None = None
    try:
        fd = os.open(str(path), os.O_RDONLY)
        os.fsync(fd)
    except OSError:
        pass
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def fsync_file(path: Path) -> None:
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_bytes_durable(path: str | Path, data: bytes, *, mode: int | None = None) -> None:
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EngineError(
            "E_IO",
            f"cannot create directory: {exc}",
            details={"path": str(p.parent), "reason": str(exc)},
            exit_code=1,
        ) from exc
    try:
        fd = os.open(
            str(p),
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
            mode if mode is not None else 0o600,
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            # fdopen closes fd on context failure as well.
            raise
        if mode is not None:
            try:
                os.chmod(str(p), mode)
            except OSError:
                pass
        fsync_directory(p.parent)
    except EngineError:
        raise
    except OSError as exc:
        raise EngineError(
            "E_IO",
            f"cannot write file: {exc}",
            details={"path": str(p), "reason": str(exc)},
            exit_code=1,
        ) from exc


def write_json_atomic(path: str | Path, payload: Mapping[str, Any]) -> None:
    p = Path(path)
    try:
        data = (
            json.dumps(
                payload,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise EngineError(
            "E_SERIALIZE",
            f"cannot encode JSON state: {exc}",
            details={"path": str(p), "reason": str(exc)},
            exit_code=1,
        ) from exc
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        temp = p.with_name(f".{p.name}.tmp-{os.getpid()}-{os.urandom(6).hex()}")
        write_bytes_durable(temp, data, mode=0o600)
        os.replace(str(temp), str(p))
        fsync_directory(p.parent)
    except EngineError:
        raise
    except OSError as exc:
        raise EngineError(
            "E_IO",
            f"cannot atomically write file: {exc}",
            details={"path": str(p), "reason": str(exc)},
            exit_code=1,
        ) from exc


def write_temp_cache(cache_path: str | Path, data: bytes, change_set_id: str) -> Path:
    """Write the proposed cache next to the live cache for same-FS swap."""
    cache = Path(cache_path)
    try:
        parent = cache.parent
        if not parent.is_dir():
            raise EngineError(
                "E_IO",
                f"cache parent directory does not exist: {parent}",
                details={"path": str(parent)},
                exit_code=1,
            )
        mode = cache.stat().st_mode & 0o777 if cache.exists() else 0o600
        temp = parent / f".{cache.name}.tmp-{change_set_id}"
        write_bytes_durable(temp, data, mode=mode)
        actual = sha256_file(temp)
        expected = sha256_bytes(data)
        if actual != expected:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            raise EngineError(
                "E_TEMP_VERIFY",
                "temporary cache hash mismatch after write",
                details={"path": str(temp), "expected": expected, "actual": actual},
                exit_code=1,
            )
        return temp
    except EngineError:
        raise
    except OSError as exc:
        raise EngineError(
            "E_TEMP_WRITE",
            f"cannot write temporary cache: {exc}",
            details={"path": str(cache), "reason": str(exc)},
            exit_code=1,
        ) from exc


def create_backup(cache_path: str | Path, backup_dir: str | Path, change_set_id: str, base_bytes: bytes) -> Path:
    """Create and verify a durable backup of the base cache."""
    cache = Path(cache_path)
    directory = Path(backup_dir)
    backup = directory / f"{change_set_id}.backup.json"
    expected = sha256_bytes(base_bytes)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EngineError(
            "E_BACKUP_FAILED",
            f"cannot create backup directory: {exc}",
            details={"path": str(directory), "reason": str(exc)},
            exit_code=1,
        ) from exc
    try:
        if backup.exists():
            existing = backup.read_bytes()
            if sha256_bytes(existing) != expected:
                raise EngineError(
                    "E_BACKUP_CONFLICT",
                    "existing backup does not match transaction base",
                    details={"path": str(backup)},
                    exit_code=1,
                )
            fsync_file(backup)
        else:
            write_bytes_durable(backup, base_bytes, mode=0o600)
        verified = sha256_file(backup)
        if verified != expected:
            raise EngineError(
                "E_BACKUP_FAILED",
                "backup verification hash mismatch",
                details={"path": str(backup), "expected": expected, "actual": verified},
                exit_code=1,
            )
        return backup
    except EngineError:
        raise
    except OSError as exc:
        raise EngineError(
            "E_BACKUP_FAILED",
            f"cannot create backup: {exc}",
            details={"path": str(backup), "reason": str(exc)},
            exit_code=1,
        ) from exc


def atomic_replace(temp_path: str | Path, cache_path: str | Path) -> None:
    """Atomically replace the live cache using a same-filesystem temp file."""
    temp = Path(temp_path)
    cache = Path(cache_path)
    if temp.parent.resolve(strict=False) != cache.parent.resolve(strict=False):
        raise EngineError(
            "E_SWAP_CROSS_DEVICE",
            "temporary cache must be on the same filesystem as the live cache",
            details={"temp": str(temp), "cache": str(cache)},
            exit_code=1,
        )
    try:
        os.replace(str(temp), str(cache))
        fsync_directory(cache.parent)
    except OSError as exc:
        raise EngineError(
            "E_ATOMIC_SWAP",
            f"atomic cache replacement failed: {exc}",
            details={"temp": str(temp), "cache": str(cache), "reason": str(exc)},
            exit_code=1,
        ) from exc


def restore_from_backup(
    backup_path: str | Path,
    cache_path: str | Path,
    expected_sha256: str,
    *,
    temp_path: str | Path | None = None,
) -> None:
    backup = Path(backup_path)
    cache = Path(cache_path)
    try:
        raw = backup.read_bytes()
    except OSError as exc:
        raise EngineError(
            "E_BACKUP_FAILED",
            f"cannot read backup for restore: {exc}",
            details={"backup": str(backup), "reason": str(exc)},
            exit_code=1,
        ) from exc
    if sha256_bytes(raw) != expected_sha256:
        raise EngineError(
            "E_BACKUP_INTEGRITY",
            "backup hash does not match expected base cache",
            details={"backup": str(backup), "expected": expected_sha256},
            exit_code=1,
        )
    temp = (
        Path(temp_path)
        if temp_path is not None
        else cache.parent / f".{cache.name}.rollback-{os.getpid()}-{os.urandom(6).hex()}"
    )
    try:
        write_bytes_durable(temp, raw, mode=cache.stat().st_mode & 0o777 if cache.exists() else 0o600)
        atomic_replace(temp, cache)
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def cleanup_file(path: str | Path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
