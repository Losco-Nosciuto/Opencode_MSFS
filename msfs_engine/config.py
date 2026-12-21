"""Centralized engine configuration (M1 foundation).

Resolution order:

1. explicit ``config_path`` argument (or CLI ``--config``);
2. ``MSFS_ENGINE_CONFIG`` environment variable;
3. built-in portable defaults relative to the repository/package root.

No machine-specific path is embedded in the code. A configuration file is a
JSON object with optional ``paths``, ``sdk``, ``runtime`` and ``features``
sections; omitted keys inherit the defaults. Relative paths in a configuration
file resolve against that file's directory (or explicit ``base_dir``); default
paths resolve against the repository root.

The loader only resolves and validates configuration. It never creates
directories, locks, journals or cache files; feature-flag updates use the
explicit atomic writer ``set_feature_flag``.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from .errors import ConfigError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M1"
CONFIG_VERSION = 1
ENV_CONFIG_VAR = "MSFS_ENGINE_CONFIG"
REPO_ROOT = Path(__file__).resolve().parent.parent

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")

DEFAULT_FEATURES: dict[str, bool] = {
    "cache_apply_ordinary": False,
    "cache_apply_structural": False,
    "plugin_tools": False,
    "artifact_store": False,
    "version_gate_online": False,
}

DEFAULT_PATHS: dict[str, str] = {
    "cache": "MSFS2024_informations.json",
    "staging": ".cache_staging",
    "state": ".cache_staging/state",
    "journal": ".cache_staging/journal",
    "backup": ".cache_staging/backups",
    "artifact": ".cache_staging/artifacts",
    "log": ".cache_staging/logs",
}

DEFAULT_SDK: dict[str, Any] = {
    "root": None,
    "wine_prefix": None,
    "documentation": "Documentation",
    "documentation_root": None,
    "samples": "Samples",
    "samples_root": None,
    "version_file": "version.txt",
    "documentation_version_file": "version.txt",
    "release_notes_url": "https://docs.flightsimulator.com/msfs2024/retail/introduction/sdk-release-notes/",
    "release_notes_track": "retail",
    "manifest_url": "https://sdk.flightsimulator.com/msfs2024/files/sdk.json",
}

DEFAULT_RUNTIME: dict[str, Any] = {
    "lock_timeout_seconds": 30.0,
    "staging_retention_days": 30,
    "journal_retention_days": 30,
    "artifact_retention_days": 30,
    "version_gate_timeout_seconds": 10.0,
    "version_gate_ttl_seconds": 300,
    "lookup_default_limit": 20,
    "lookup_max_limit": 100,
    "lookup_snippet_chars": 240,
    "approval_ttl_seconds": 300,
}


@dataclass(frozen=True)
class PathsConfig:
    cache: Path
    staging: Path
    state: Path
    journal: Path
    backup: Path
    artifact: Path
    log: Path

    def as_dict(self) -> dict[str, str]:
        return {
            "cache": str(self.cache),
            "staging": str(self.staging),
            "state": str(self.state),
            "journal": str(self.journal),
            "backup": str(self.backup),
            "artifact": str(self.artifact),
            "log": str(self.log),
        }


@dataclass(frozen=True)
class SdkConfig:
    root: Path | None
    documentation: Path | None
    samples: Path | None
    version_file: Path | None
    documentation_version_file: Path | None
    wine_prefix: Path | None
    root_spec: str | None
    wine_prefix_spec: str | None
    documentation_spec: str
    documentation_root_spec: str | None
    samples_spec: str
    samples_root_spec: str | None
    version_file_spec: str
    documentation_version_file_spec: str
    release_notes_url: str
    release_notes_track: str
    manifest_url: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.root) if self.root is not None else None,
            "wine_prefix": str(self.wine_prefix) if self.wine_prefix is not None else None,
            "documentation": str(self.documentation) if self.documentation is not None else None,
            "documentation_root": self.documentation_root_spec,
            "samples": str(self.samples) if self.samples is not None else None,
            "samples_root": self.samples_root_spec,
            "version_file": str(self.version_file) if self.version_file is not None else None,
            "documentation_version_file": (
                str(self.documentation_version_file)
                if self.documentation_version_file is not None
                else None
            ),
            "release_notes_url": self.release_notes_url,
            "release_notes_track": self.release_notes_track,
            "manifest_url": self.manifest_url,
            "spec": {
                "root": self.root_spec,
                "wine_prefix": self.wine_prefix_spec,
                "documentation": self.documentation_spec,
                "documentation_root": self.documentation_root_spec,
                "samples": self.samples_spec,
                "samples_root": self.samples_root_spec,
                "version_file": self.version_file_spec,
                "documentation_version_file": self.documentation_version_file_spec,
            },
        }


@dataclass(frozen=True)
class RuntimeConfig:
    lock_timeout_seconds: float
    staging_retention_days: int
    journal_retention_days: int
    artifact_retention_days: int
    version_gate_timeout_seconds: float
    version_gate_ttl_seconds: int
    lookup_default_limit: int
    lookup_max_limit: int
    lookup_snippet_chars: int
    approval_ttl_seconds: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "lock_timeout_seconds": self.lock_timeout_seconds,
            "staging_retention_days": self.staging_retention_days,
            "journal_retention_days": self.journal_retention_days,
            "artifact_retention_days": self.artifact_retention_days,
            "version_gate_timeout_seconds": self.version_gate_timeout_seconds,
            "version_gate_ttl_seconds": self.version_gate_ttl_seconds,
            "lookup_default_limit": self.lookup_default_limit,
            "lookup_max_limit": self.lookup_max_limit,
            "lookup_snippet_chars": self.lookup_snippet_chars,
            "approval_ttl_seconds": self.approval_ttl_seconds,
        }


@dataclass(frozen=True)
class EngineConfig:
    config_version: int
    source: Path | None
    base_dir: Path
    paths: PathsConfig
    sdk: SdkConfig
    runtime: RuntimeConfig
    features: dict[str, bool]

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_version": self.config_version,
            "source": str(self.source) if self.source is not None else None,
            "base_dir": str(self.base_dir),
            "paths": self.paths.as_dict(),
            "sdk": self.sdk.as_dict(),
            "runtime": self.runtime.as_dict(),
            "features": dict(self.features),
        }

    def path_status(self) -> dict[str, dict[str, Any]]:
        """Return read-only existence checks for configured paths."""
        config_paths = self.paths
        status: dict[str, dict[str, Any]] = {
            "cache": {"path": str(config_paths.cache), "exists": config_paths.cache.is_file()},
        }
        for name in ("staging", "state", "journal", "backup", "artifact", "log"):
            p = getattr(config_paths, name)
            status[name] = {"path": str(p), "exists": p.is_dir()}
        if self.sdk.root is not None:
            status["sdk_root"] = {"path": str(self.sdk.root), "exists": self.sdk.root.is_dir()}
        if self.sdk.documentation is not None:
            status["sdk_documentation"] = {
                "path": str(self.sdk.documentation),
                "exists": self.sdk.documentation.is_dir(),
            }
        if self.sdk.samples is not None:
            status["sdk_samples"] = {
                "path": str(self.sdk.samples),
                "exists": self.sdk.samples.is_dir(),
            }
        if self.sdk.version_file is not None:
            status["sdk_version_file"] = {
                "path": str(self.sdk.version_file),
                "exists": self.sdk.version_file.is_file(),
            }
        if self.sdk.documentation_version_file is not None:
            status["sdk_documentation_version_file"] = {
                "path": str(self.sdk.documentation_version_file),
                "exists": self.sdk.documentation_version_file.is_file(),
            }
        return status

    def require_cache(self) -> None:
        if not self.paths.cache.is_file():
            raise ConfigError(
                "E_CONFIG_CACHE_NOT_FOUND",
                f"cache file not found: {self.paths.cache}",
                field="paths.cache",
                reason="file does not exist",
                details={"path": str(self.paths.cache)},
            )

    def validate_paths(self, *, require_cache: bool = True, require_sdk: bool = False) -> dict[str, dict[str, Any]]:
        if require_cache:
            self.require_cache()
        if require_sdk:
            if self.sdk.root is None:
                raise ConfigError(
                    "E_CONFIG_SDK_NOT_CONFIGURED",
                    "SDK root is not configured",
                    field="sdk.root",
                    reason="missing SDK root",
                )
            if not self.sdk.root.is_dir():
                raise ConfigError(
                    "E_CONFIG_SDK_NOT_FOUND",
                    f"SDK root not found: {self.sdk.root}",
                    field="sdk.root",
                    reason="directory does not exist",
                    details={"path": str(self.sdk.root)},
                )
        return self.path_status()


def _invalid_value(field: str, reason: str) -> ConfigError:
    return ConfigError(
        "E_CONFIG_INVALID_VALUE",
        f"invalid value for {field}: {reason}",
        field=field,
        reason=reason,
    )


def _invalid_type(field: str, expected: str) -> ConfigError:
    return ConfigError(
        "E_CONFIG_INVALID_TYPE",
        f"invalid type for {field}: expected {expected}",
        field=field,
        reason=f"expected {expected}",
    )


def _check_section(value: Any, field: str, defaults: Mapping[str, Any]) -> dict[str, Any]:
    if value is None:
        return copy.deepcopy(dict(defaults))
    if not isinstance(value, dict):
        raise _invalid_type(field, "object")
    unknown = sorted(set(value) - set(defaults))
    if unknown:
        key = unknown[0]
        raise ConfigError(
            "E_CONFIG_UNKNOWN_KEY",
            f"unknown configuration key: {field}.{key}",
            field=f"{field}.{key}",
            reason="unknown key",
        )
    merged = copy.deepcopy(dict(defaults))
    merged.update(value)
    return merged


def _resolve_native_path(raw: Any, field: str, base_dir: Path, *, allow_none: bool = False) -> Path | None:
    if raw is None:
        if allow_none:
            return None
        raise _invalid_type(field, "string")
    if not isinstance(raw, str):
        raise _invalid_type(field, "string")
    if not raw.strip():
        raise _invalid_value(field, "path must not be empty")
    if _WINDOWS_DRIVE_RE.match(raw) and os.name != "nt":
        raise ConfigError(
            "E_CONFIG_INVALID_PATH",
            f"Windows drive path is not valid here on this platform: {field}",
            field=field,
            reason="use a native path or sdk.wine_prefix for SDK paths",
        )
    try:
        p = Path(os.path.expanduser(raw))
        if not p.is_absolute():
            p = base_dir / p
        return p.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigError(
            "E_CONFIG_INVALID_PATH",
            f"cannot resolve path for {field}: {exc}",
            field=field,
            reason=str(exc),
        ) from exc


def _validate_relative_spec(raw: Any, field: str) -> str:
    if not isinstance(raw, str):
        raise _invalid_type(field, "string")
    if not raw.strip():
        raise _invalid_value(field, "path must not be empty")
    if _WINDOWS_DRIVE_RE.match(raw) or raw.startswith(("/", "\\")):
        raise ConfigError(
            "E_CONFIG_INVALID_PATH",
            f"{field} must be a relative path under the SDK root",
            field=field,
            reason="absolute path not allowed",
        )
    parts = [part for part in re.split(r"[\\/]+", raw) if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise ConfigError(
            "E_CONFIG_INVALID_PATH",
            f"{field} must not contain '.' or '..' components",
            field=field,
            reason="unsafe relative path",
        )
    return "/".join(parts)


def _split_windows_drive_path(raw: str, field: str) -> tuple[str, list[str]]:
    drive = raw[0].lower()
    rest = raw[2:]
    parts = [part for part in re.split(r"[\\/]+", rest) if part]
    if any(part in (".", "..") for part in parts):
        raise ConfigError(
            "E_CONFIG_INVALID_PATH",
            f"{field} must not contain '.' or '..' components",
            field=field,
            reason="unsafe Windows path",
        )
    return drive, parts


def _resolve_sdk_root(
    raw_root: Any,
    wine_prefix: Path | None,
    base_dir: Path,
    *,
    platform_name: str | None = None,
) -> tuple[Path | None, str | None]:
    if raw_root is None:
        return None, None
    if not isinstance(raw_root, str):
        raise _invalid_type("sdk.root", "string or null")
    if not raw_root.strip():
        raise _invalid_value("sdk.root", "path must not be empty")
    platform_name = platform_name or os.name
    if _WINDOWS_DRIVE_RE.match(raw_root):
        if platform_name == "nt":
            try:
                return Path(raw_root).resolve(strict=False), raw_root
            except (OSError, ValueError) as exc:
                raise ConfigError(
                    "E_CONFIG_INVALID_PATH",
                    f"cannot resolve sdk.root: {exc}",
                    field="sdk.root",
                    reason=str(exc),
                ) from exc
        if wine_prefix is None:
            raise ConfigError(
                "E_CONFIG_SDK_PREFIX_REQUIRED",
                "Windows SDK path requires sdk.wine_prefix on this platform",
                field="sdk.wine_prefix",
                reason="Wine/Proton prefix missing",
            )
        drive, parts = _split_windows_drive_path(raw_root, "sdk.root")
        if drive == "c":
            mapped = wine_prefix / "drive_c"
        else:
            mapped = wine_prefix / "dosdevices" / f"{drive}:"
        for part in parts:
            mapped = mapped / part
        return mapped, raw_root
    resolved = _resolve_native_path(raw_root, "sdk.root", base_dir)
    assert resolved is not None
    return resolved, raw_root


def _resolve_sdk_resource_root(
    raw_value: Any,
    field: str,
    wine_prefix: Path | None,
    base_dir: Path,
    *,
    platform_name: str | None = None,
) -> tuple[Path | None, str | None]:
    """Resolve an optional separate Documentation/Samples root.

    Native paths are resolved against the configuration base directory. A
    Windows drive path maps through a configured Wine/Proton prefix on POSIX
    (same drive mapping as ``sdk.root``); on native Windows it resolves
    directly. A configured override replaces only that resource root, keeping
    the relative ``documentation``/``samples`` spec inside it.
    """
    if raw_value is None:
        return None, None
    if not isinstance(raw_value, str):
        raise _invalid_type(field, "string or null")
    if not raw_value.strip():
        raise _invalid_value(field, "path must not be empty")
    platform_name = platform_name or os.name
    if _WINDOWS_DRIVE_RE.match(raw_value):
        if platform_name == "nt":
            try:
                return Path(raw_value).resolve(strict=False), raw_value
            except (OSError, ValueError) as exc:
                raise ConfigError(
                    "E_CONFIG_INVALID_PATH",
                    f"cannot resolve {field}: {exc}",
                    field=field,
                    reason=str(exc),
                ) from exc
        if wine_prefix is None:
            raise ConfigError(
                "E_CONFIG_SDK_PREFIX_REQUIRED",
                f"{field} is a Windows drive path and requires sdk.wine_prefix on this platform",
                field=field,
                reason="Wine/Proton prefix missing",
            )
        drive, parts = _split_windows_drive_path(raw_value, field)
        if drive == "c":
            mapped = wine_prefix / "drive_c"
        else:
            mapped = wine_prefix / "dosdevices" / f"{drive}:"
        for part in parts:
            mapped = mapped / part
        return mapped, raw_value
    resolved = _resolve_native_path(raw_value, field, base_dir)
    return resolved, raw_value


def _validate_runtime(section: dict[str, Any]) -> RuntimeConfig:
    timeout = section["lock_timeout_seconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise _invalid_type("runtime.lock_timeout_seconds", "positive number")
    if not math.isfinite(float(timeout)) or float(timeout) <= 0:
        raise _invalid_value("runtime.lock_timeout_seconds", "must be a positive finite number")
    for key in ("staging_retention_days", "journal_retention_days", "artifact_retention_days"):
        value = section[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise _invalid_type(f"runtime.{key}", "non-negative integer")
        if value < 0:
            raise _invalid_value(f"runtime.{key}", "must be non-negative")
    gate_timeout = section["version_gate_timeout_seconds"]
    if isinstance(gate_timeout, bool) or not isinstance(gate_timeout, (int, float)):
        raise _invalid_type("runtime.version_gate_timeout_seconds", "positive number")
    if not math.isfinite(float(gate_timeout)) or float(gate_timeout) <= 0:
        raise _invalid_value("runtime.version_gate_timeout_seconds", "must be a positive finite number")
    ttl = section["version_gate_ttl_seconds"]
    if isinstance(ttl, bool) or not isinstance(ttl, int):
        raise _invalid_type("runtime.version_gate_ttl_seconds", "non-negative integer")
    if ttl < 0:
        raise _invalid_value("runtime.version_gate_ttl_seconds", "must be non-negative")
    default_limit = section["lookup_default_limit"]
    max_limit = section["lookup_max_limit"]
    snippet_chars = section["lookup_snippet_chars"]
    approval_ttl = section["approval_ttl_seconds"]
    for key, value in (
        ("lookup_default_limit", default_limit),
        ("lookup_max_limit", max_limit),
        ("lookup_snippet_chars", snippet_chars),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise _invalid_type(f"runtime.{key}", "positive integer")
        if value < 1:
            raise _invalid_value(f"runtime.{key}", "must be >= 1")
    if default_limit > max_limit:
        raise _invalid_value("runtime.lookup_default_limit", "must not exceed lookup_max_limit")
    if isinstance(approval_ttl, bool) or not isinstance(approval_ttl, int):
        raise _invalid_type("runtime.approval_ttl_seconds", "non-negative integer")
    if approval_ttl < 0:
        raise _invalid_value("runtime.approval_ttl_seconds", "must be non-negative")
    return RuntimeConfig(
        lock_timeout_seconds=float(timeout),
        staging_retention_days=int(section["staging_retention_days"]),
        journal_retention_days=int(section["journal_retention_days"]),
        artifact_retention_days=int(section["artifact_retention_days"]),
        version_gate_timeout_seconds=float(gate_timeout),
        version_gate_ttl_seconds=int(ttl),
        lookup_default_limit=int(default_limit),
        lookup_max_limit=int(max_limit),
        lookup_snippet_chars=int(snippet_chars),
        approval_ttl_seconds=int(approval_ttl),
    )


def load_config(
    config_path: str | os.PathLike[str] | None = None,
    *,
    base_dir: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> EngineConfig:
    """Load, merge, resolve and validate engine configuration (read-only)."""
    env_map: Mapping[str, str] = os.environ if env is None else env
    source_path: Path | None = None
    raw_config_path = config_path
    if raw_config_path is None:
        env_value = env_map.get(ENV_CONFIG_VAR)
        if env_value:
            raw_config_path = env_value

    data: dict[str, Any] = {}
    if raw_config_path is not None:
        try:
            source_path = Path(os.path.expanduser(os.fspath(raw_config_path)))
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                "E_CONFIG_INVALID_PATH",
                f"invalid configuration path: {exc}",
                field="config",
                reason=str(exc),
            ) from exc
        if not source_path.is_absolute():
            source_path = Path.cwd() / source_path
        source_path = source_path.resolve(strict=False)
        if not source_path.is_file():
            raise ConfigError(
                "E_CONFIG_FILE_NOT_FOUND",
                f"configuration file not found: {source_path}",
                field="config",
                reason="file does not exist",
                details={"path": str(source_path)},
            )
        try:
            text = source_path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise ConfigError(
                "E_CONFIG_FILE_READ",
                f"cannot read configuration file: {exc}",
                field="config",
                reason=str(exc),
                details={"path": str(source_path)},
            ) from exc
        try:
            loaded = loads_strict(text)
        except json.JSONDecodeError as exc:
            raise ConfigError(
                "E_CONFIG_INVALID_JSON",
                f"invalid configuration JSON: {exc.msg}",
                field="config",
                reason=exc.msg,
                details={"path": str(source_path), "line": exc.lineno, "column": exc.colno},
            ) from exc
        except StrictJSONError as exc:
            raise ConfigError(
                "E_CONFIG_INVALID_JSON",
                f"invalid configuration JSON: {exc}",
                field="config",
                reason=str(exc),
                details={"path": str(source_path)},
            ) from exc
        if not isinstance(loaded, dict):
            raise ConfigError(
                "E_CONFIG_INVALID_ROOT",
                "configuration root must be a JSON object",
                field="config",
                reason="root is not an object",
                details={"path": str(source_path)},
            )
        data = loaded

    inferred_base: Path
    if base_dir is not None:
        inferred_base = Path(os.path.expanduser(os.fspath(base_dir)))
        if not inferred_base.is_absolute():
            inferred_base = Path.cwd() / inferred_base
    elif source_path is not None:
        inferred_base = source_path.parent
    else:
        inferred_base = REPO_ROOT
    try:
        resolved_base = inferred_base.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigError(
            "E_CONFIG_INVALID_PATH",
            f"cannot resolve base directory: {exc}",
            field="base_dir",
            reason=str(exc),
        ) from exc

    allowed_top = {"config_version", "paths", "sdk", "runtime", "features"}
    unknown_top = sorted(set(data) - allowed_top)
    if unknown_top:
        key = unknown_top[0]
        raise ConfigError(
            "E_CONFIG_UNKNOWN_KEY",
            f"unknown configuration key: {key}",
            field=key,
            reason="unknown key",
        )

    config_version = data.get("config_version", CONFIG_VERSION)
    if isinstance(config_version, bool) or not isinstance(config_version, int):
        raise _invalid_type("config_version", "integer")
    if config_version != CONFIG_VERSION:
        raise _invalid_value(
            "config_version",
            f"unsupported version {config_version}; expected {CONFIG_VERSION}",
        )

    paths_section = _check_section(data.get("paths"), "paths", DEFAULT_PATHS)
    resolved_paths: dict[str, Path] = {}
    for key in sorted(DEFAULT_PATHS):
        value = paths_section[key]
        if not isinstance(value, str):
            raise _invalid_type(f"paths.{key}", "string")
        path = _resolve_native_path(value, f"paths.{key}", resolved_base)
        assert path is not None
        resolved_paths[key] = path
    cache_path = resolved_paths["cache"]
    for key in sorted(DEFAULT_PATHS):
        if key == "cache":
            continue
        if resolved_paths[key] == cache_path:
            raise ConfigError(
                "E_CONFIG_PATH_COLLISION",
                f"paths.{key} must not resolve to the cache file path",
                field=f"paths.{key}",
                reason="directory path collides with paths.cache",
                details={"path": str(cache_path)},
            )
    paths_config = PathsConfig(**resolved_paths)

    sdk_section = _check_section(data.get("sdk"), "sdk", DEFAULT_SDK)
    raw_root = sdk_section["root"]
    raw_wine_prefix = sdk_section["wine_prefix"]
    if raw_root is not None and not isinstance(raw_root, str):
        raise _invalid_type("sdk.root", "string or null")
    if raw_wine_prefix is not None and not isinstance(raw_wine_prefix, str):
        raise _invalid_type("sdk.wine_prefix", "string or null")
    wine_prefix_path = _resolve_native_path(
        raw_wine_prefix, "sdk.wine_prefix", resolved_base, allow_none=True
    )
    root_path, root_spec = _resolve_sdk_root(raw_root, wine_prefix_path, resolved_base)
    documentation_spec = _validate_relative_spec(sdk_section["documentation"], "sdk.documentation")
    samples_spec = _validate_relative_spec(sdk_section["samples"], "sdk.samples")
    documentation_override_path, documentation_root_spec = _resolve_sdk_resource_root(
        sdk_section["documentation_root"],
        "sdk.documentation_root",
        wine_prefix_path,
        resolved_base,
    )
    samples_override_path, samples_root_spec = _resolve_sdk_resource_root(
        sdk_section["samples_root"],
        "sdk.samples_root",
        wine_prefix_path,
        resolved_base,
    )
    version_file_spec = _validate_relative_spec(sdk_section["version_file"], "sdk.version_file")
    doc_version_spec = _validate_relative_spec(
        sdk_section["documentation_version_file"], "sdk.documentation_version_file"
    )
    release_notes_url = sdk_section["release_notes_url"]
    if not isinstance(release_notes_url, str) or not release_notes_url.strip():
        raise _invalid_type("sdk.release_notes_url", "non-empty URL string")
    parsed_url = urlparse(release_notes_url)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
        raise _invalid_value("sdk.release_notes_url", "must be an http(s) URL")
    release_notes_track = sdk_section["release_notes_track"]
    if not isinstance(release_notes_track, str) or release_notes_track not in ("retail", "flighting"):
        raise _invalid_value("sdk.release_notes_track", "must be 'retail' or 'flighting'")
    manifest_url = sdk_section["manifest_url"]
    if not isinstance(manifest_url, str) or not manifest_url.strip():
        raise _invalid_type("sdk.manifest_url", "non-empty URL string")
    parsed_manifest = urlparse(manifest_url)
    if parsed_manifest.scheme not in ("http", "https") or not parsed_manifest.netloc:
        raise _invalid_value("sdk.manifest_url", "must be an http(s) URL")
    if root_path is not None:
        root_resolved = root_path
        documentation_path = root_resolved.joinpath(*documentation_spec.split("/"))
        samples_path = root_resolved.joinpath(*samples_spec.split("/"))
        version_file_path = root_resolved.joinpath(*version_file_spec.split("/"))
    else:
        documentation_path = samples_path = version_file_path = None
    if documentation_override_path is not None:
        documentation_path = documentation_override_path
    if samples_override_path is not None:
        samples_path = samples_override_path
    if documentation_path is not None:
        documentation_version_path = documentation_path.joinpath(*doc_version_spec.split("/"))
    else:
        documentation_version_path = None
    sdk_config = SdkConfig(
        root=root_path,
        documentation=documentation_path,
        samples=samples_path,
        version_file=version_file_path,
        documentation_version_file=documentation_version_path,
        wine_prefix=wine_prefix_path,
        root_spec=root_spec,
        wine_prefix_spec=raw_wine_prefix,
        documentation_spec=documentation_spec,
        documentation_root_spec=documentation_root_spec,
        samples_spec=samples_spec,
        samples_root_spec=samples_root_spec,
        version_file_spec=version_file_spec,
        documentation_version_file_spec=doc_version_spec,
        release_notes_url=release_notes_url.strip(),
        release_notes_track=release_notes_track,
        manifest_url=manifest_url.strip(),
    )

    runtime_section = _check_section(data.get("runtime"), "runtime", DEFAULT_RUNTIME)
    runtime_config = _validate_runtime(runtime_section)

    features_section = _check_section(data.get("features"), "features", DEFAULT_FEATURES)
    features: dict[str, bool] = {}
    for key in sorted(DEFAULT_FEATURES):
        value = features_section[key]
        if type(value) is not bool:
            raise _invalid_type(f"features.{key}", "boolean")
        features[key] = value

    return EngineConfig(
        config_version=config_version,
        source=source_path,
        base_dir=resolved_base,
        paths=paths_config,
        sdk=sdk_config,
        runtime=runtime_config,
        features=features,
    )

def set_feature_flag(
    config_path: str | os.PathLike[str] | None,
    feature: str,
    enabled: bool,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Atomically toggle one documented feature flag in an existing config.

    User configuration is mutable operational state: only the selected flag is
    changed, the resulting document is validated with the normal strict loader
    before replacement, and all other paths/SDK/runtime settings are preserved.
    The caller must provide an explicit config path or MSFS_ENGINE_CONFIG; no
    implicit repository file is created.
    """
    if not isinstance(feature, str) or not feature.strip():
        raise ConfigError("E_CONFIG_INVALID_VALUE", "feature name must be a non-empty string", field="feature")
    feature = feature.strip()
    if feature not in DEFAULT_FEATURES:
        raise ConfigError(
            "E_CONFIG_UNKNOWN_KEY",
            f"unknown configuration key: features.{feature}",
            field=f"features.{feature}",
            reason="unknown key",
        )
    if type(enabled) is not bool:
        raise _invalid_type("feature", "boolean")
    env_map: Mapping[str, str] = os.environ if env is None else env
    raw_path = config_path if config_path is not None else env_map.get(ENV_CONFIG_VAR)
    if not raw_path:
        raise ConfigError(
            "E_CONFIG_FILE_NOT_FOUND",
            "configuration path is required (pass --config or set MSFS_ENGINE_CONFIG)",
            field="config",
            reason="no configuration file path provided",
        )
    path = Path(os.path.expanduser(os.fspath(raw_path)))
    if not path.is_absolute():
        path = Path.cwd() / path
    path = path.resolve(strict=False)
    if not path.is_file():
        raise ConfigError(
            "E_CONFIG_FILE_NOT_FOUND",
            f"configuration file not found: {path}",
            field="config",
            reason="file does not exist",
            details={"path": str(path)},
        )
    current = load_config(path, env=env_map)
    previous = bool(current.features[feature])
    if previous == enabled:
        return {
            "path": str(path),
            "feature": feature,
            "previous": previous,
            "enabled": enabled,
            "changed": False,
            "features": dict(current.features),
        }
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(
            "E_CONFIG_FILE_READ",
            f"cannot read configuration file: {exc}",
            field="config",
            reason=str(exc),
            details={"path": str(path)},
        ) from exc
    try:
        data = loads_strict(raw_text)
    except (json.JSONDecodeError, StrictJSONError) as exc:
        raise ConfigError(
            "E_CONFIG_INVALID_JSON",
            f"invalid configuration JSON: {exc}",
            field="config",
            reason=str(exc),
            details={"path": str(path)},
        ) from exc
    if not isinstance(data, dict):
        raise ConfigError(
            "E_CONFIG_INVALID_ROOT",
            "configuration root must be a JSON object",
            field="config",
            reason="root is not an object",
            details={"path": str(path)},
        )
    feature_section = data.get("features")
    if feature_section is None:
        feature_section = {}
    if not isinstance(feature_section, dict):
        raise _invalid_type("features", "object")
    new_data = copy.deepcopy(data)
    new_section = dict(feature_section)
    new_section[feature] = enabled
    new_data["features"] = new_section
    payload = (json.dumps(new_data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    except OSError as exc:
        raise ConfigError(
            "E_CONFIG_WRITE",
            f"cannot create temporary configuration file: {exc}",
            field="config",
            reason=str(exc),
            details={"path": str(path)},
        ) from exc
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        validated = load_config(tmp_path, env=env_map)
        os.replace(tmp_path, path)
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except ConfigError:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except OSError as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ConfigError(
            "E_CONFIG_WRITE",
            f"cannot update configuration file: {exc}",
            field="config",
            reason=str(exc),
            details={"path": str(path)},
        ) from exc
    return {
        "path": str(path),
        "feature": feature,
        "previous": previous,
        "enabled": enabled,
        "changed": True,
        "features": dict(validated.features),
    }
