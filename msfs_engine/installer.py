"""Cross-platform installer, migration, rollback and health check (M8).

The installer is deterministic and stdlib-only. It reuses the M1 engine
configuration contract, the M5 capability/permission profiles and the M4
transactional cache state without duplicating their logic. User data (the
knowledge cache and its journal/binding/legacy state) is preserved unless an
explicit destructive action is requested; OpenCode's own JSONC configuration
and unrelated agents/plugins are never rewritten.
"""

from __future__ import annotations

import dataclasses
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import config as config_mod
from . import tooling, validation
from .errors import ConfigError, EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M8"
INSTALLER_VERSION = 1
MANIFEST_VERSION = 1
PRODUCT_NAME = "OpenCode MSFS"
PRODUCT_SLUG = "msfs-cache"
MIN_PYTHON = (3, 10)
DEFAULT_SDK_NAME = "MSFS 2024 SDK"
TRIAGE_SHA256 = "eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5"
_FORBIDDEN_MODEL_TOKENS = (
    "deep" + "seek",
    "open" + "ai",
    "anthro" + "pic",
    "opencode" + "-go/",
    "open" + "router/",
)

AGENT_FILES: dict[str, str] = {
    "OpenCode MSFS.md": "orchestrator",
    "msfs-cache-updater.md": "updater",
    "MSFS-Cache-Writer-Subagent.md": "writer",
    "MSFS-Research-SubAgent.md": "research",
    "MSFS-Source-Scout.md": "scout",
    "plan-msfs.md": "planner",
    "triage-dump.md": "triage",
}
PLUGIN_REQUIRED_FILES = (
    "package.json",
    "index.ts",
    "runtime.mjs",
    "permission-profiles.json",
)
RUNTIME_UTILITY_FILES = (
    "utilities/MSFS2024_informations.guide.json",
    "utilities/declog_chat.py",
    "utilities/declogger_FS2020_manualonly.py",
    "utilities/split_extracts.py",
)
RUNTIME_REQUIRED_FILES = (
    "msfs_engine/__init__.py",
    "msfs_engine/cli.py",
    "msfs_engine/data/legacy_registry.json",
    *RUNTIME_UTILITY_FILES,
)
REQUIRED_SOURCE_FILES = (
    "msfs_engine/__init__.py",
    "msfs_engine/data/legacy_registry.json",
    *RUNTIME_UTILITY_FILES,
    "MSFS2024_informations.json",
    "plugin/msfs-cache/package.json",
    "plugin/msfs-cache/index.ts",
    "plugin/msfs-cache/runtime.mjs",
    "plugin/msfs-cache/permission-profiles.json",
    *[f"custom agent/{name}" for name in AGENT_FILES],
)
BUILTIN_ACTIONS = {
    "read",
    "glob",
    "grep",
    "edit",
    "write",
    "patch",
    "shell",
    "webfetch",
    "websearch",
    "question",
    "subagent",
    "external_directory",
    "execute",
    "skill",
    "task",
    "browser",
}
ALLOWED_COMPONENTS = ("agents", "plugin", "config", "runtime", "data")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)
_PLACEHOLDER_RE_CACHE: dict[str, re.Pattern[str]] = {}


@dataclass
class InstallOptions:
    source_root: str | Path | None = None
    opencode_cli: str | None = None
    opencode_config_dir: str | Path | None = None
    agents_dir: str | Path | None = None
    plugin_dir: str | Path | None = None
    python: str | None = None
    sdk_root: str | None = None
    wine_prefix: str | Path | None = None
    documentation_path: str | None = None
    samples_path: str | None = None
    cache_path: str | Path | None = None
    data_dir: str | Path | None = None
    dry_run: bool = False
    yes: bool = False
    interactive: bool = False
    require_sdk: bool = False
    components: Sequence[str] | None = None
    backup_id: str | None = None
    mode: str = "standard"
    env: Mapping[str, str] | None = field(default=None, repr=False)
    home: str | Path | None = None
    platform_name: str | None = None
    fault_hook: Callable[[str, Path, int], Any] | None = field(default=None, repr=False)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _env(options: InstallOptions) -> Mapping[str, str]:
    return options.env if options.env is not None else os.environ


def _home(options: InstallOptions) -> Path:
    if options.home is not None:
        return Path(options.home).expanduser()
    return Path.home()


def _platform(options: InstallOptions) -> str:
    return options.platform_name or os.name


def _resolve_native(raw: str | Path, base: Path | None = None) -> Path:
    try:
        path = Path(os.path.expanduser(str(raw)))
        if not path.is_absolute():
            path = (base if base is not None else Path.cwd()) / path
        return path.resolve(strict=False)
    except (OSError, ValueError) as exc:
        raise EngineError(
            "E_INSTALL_INVALID_PATH",
            f"invalid path: {raw!r}",
            details={"path": str(raw), "reason": str(exc)},
            exit_code=1,
        ) from exc


def _quote_yaml_single(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _resolve_source_root(options: InstallOptions) -> Path:
    raw = options.source_root if options.source_root is not None else Path(__file__).resolve().parent.parent
    root = _resolve_native(raw)
    missing = [rel for rel in REQUIRED_SOURCE_FILES if not (root / rel).is_file()]
    if missing:
        raise EngineError(
            "E_INSTALL_SOURCE_MISSING",
            "source checkout is missing required OpenCode MSFS resources",
            details={"sourceRoot": str(root), "missing": missing},
            exit_code=1,
        )
    return root


def _default_opencode_config_dir(options: InstallOptions) -> Path:
    env = _env(options)
    home = _home(options)
    explicit = env.get("OPENCODE_CONFIG_DIR")
    if explicit:
        return _resolve_native(explicit)
    xdg = env.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else home / ".config"
    return (base / "opencode").resolve(strict=False)


@dataclass
class InstallPaths:
    config_dir: Path
    central_dir: Path
    agents_dir: Path
    plugin_dir: Path
    engine_config: Path
    installation_file: Path
    backups_dir: Path
    data_dir: Path
    runtime_dir: Path

    def to_dict(self) -> dict[str, str]:
        return {
            "opencodeConfigDir": str(self.config_dir),
            "centralDir": str(self.central_dir),
            "agentsDir": str(self.agents_dir),
            "pluginDir": str(self.plugin_dir),
            "engineConfig": str(self.engine_config),
            "installationFile": str(self.installation_file),
            "backupsDir": str(self.backups_dir),
            "dataDir": str(self.data_dir),
            "runtimeDir": str(self.runtime_dir),
        }


def _resolve_install_paths(options: InstallOptions) -> InstallPaths:
    if options.opencode_config_dir is not None:
        config_dir = _resolve_native(options.opencode_config_dir)
    elif options.agents_dir is not None:
        config_dir = _resolve_native(options.agents_dir).parent
    else:
        config_dir = _default_opencode_config_dir(options)
    central_dir = config_dir / PRODUCT_SLUG
    agents_dir = (
        _resolve_native(options.agents_dir)
        if options.agents_dir is not None
        else config_dir / "agents"
    )
    plugin_dir = (
        _resolve_native(options.plugin_dir)
        if options.plugin_dir is not None
        else config_dir / "plugins" / PRODUCT_SLUG
    )
    data_dir = (
        _resolve_native(options.data_dir)
        if options.data_dir is not None
        else central_dir / "user"
    )
    return InstallPaths(
        config_dir=config_dir,
        central_dir=central_dir,
        agents_dir=agents_dir,
        plugin_dir=plugin_dir,
        engine_config=central_dir / "engine.json",
        installation_file=central_dir / "installation.json",
        backups_dir=central_dir / "install-backups",
        data_dir=data_dir,
        runtime_dir=central_dir / "runtime",
    )


def _check_path_type(path: Path, *, label: str, want_dir: bool) -> None:
    if not path.exists():
        return
    if want_dir and not path.is_dir():
        raise EngineError(
            "E_INSTALL_PATH_CONFLICT",
            f"{label} exists but is not a directory",
            details={"path": str(path), "label": label},
            exit_code=1,
        )
    if not want_dir and not path.is_file():
        raise EngineError(
            "E_INSTALL_PATH_CONFLICT",
            f"{label} exists but is not a file",
            details={"path": str(path), "label": label},
            exit_code=1,
        )


# ---------------------------------------------------------------------------
# Runtime dependency discovery


def probe_python(candidate: str | None = None, *, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    env_map = dict(os.environ if env is None else env)
    raw = str(candidate) if candidate else sys.executable
    if candidate and (os.sep in raw or (os.altsep and os.altsep in raw) or Path(raw).expanduser().exists()):
        path = _resolve_native(raw)
        if not path.is_file():
            raise EngineError(
                "E_INSTALL_PYTHON_NOT_FOUND",
                "configured Python interpreter was not found",
                details={"python": raw},
                exit_code=1,
            )
        command = str(path)
    elif candidate and candidate not in (sys.executable,):
        found = shutil.which(raw, path=env_map.get("PATH"))
        if not found:
            raise EngineError(
                "E_INSTALL_PYTHON_NOT_FOUND",
                "Python interpreter was not found on PATH",
                details={"python": raw},
                exit_code=1,
            )
        command = found
    else:
        path = _resolve_native(raw)
        if path.is_file():
            command = str(path)
        else:
            found = shutil.which("python3", path=env_map.get("PATH")) or shutil.which(
                "python", path=env_map.get("PATH")
            )
            if not found:
                raise EngineError(
                    "E_INSTALL_PYTHON_NOT_FOUND",
                    "no compatible Python interpreter was found",
                    details={"candidates": ["python3", "python"]},
                    exit_code=1,
                )
            command = found
    code = (
        "import json, sys; "
        "print(json.dumps({'version': list(sys.version_info[:3]), "
        "'executable': sys.executable}))"
    )
    try:
        proc = subprocess.run(
            [command, "-B", "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            env=env_map,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise EngineError(
            "E_INSTALL_PYTHON_INVALID",
            f"cannot execute Python interpreter: {exc}",
            details={"python": command, "reason": str(exc)},
            exit_code=1,
        ) from exc
    if proc.returncode != 0:
        raise EngineError(
            "E_INSTALL_PYTHON_INVALID",
            "Python interpreter probe failed",
            details={"python": command, "exitCode": proc.returncode, "stderr": proc.stderr.strip()[:400]},
            exit_code=1,
        )
    try:
        info = json.loads(proc.stdout.strip().splitlines()[-1])
        version = tuple(int(x) for x in info["version"])
        executable = str(info["executable"])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise EngineError(
            "E_INSTALL_PYTHON_INVALID",
            "Python interpreter returned malformed version information",
            details={"python": command, "stdout": proc.stdout.strip()[:200]},
            exit_code=1,
        ) from exc
    if version[:2] < MIN_PYTHON:
        raise EngineError(
            "E_INSTALL_PYTHON_INCOMPATIBLE",
            "Python >= 3.10 is required",
            details={
                "python": executable,
                "version": ".".join(str(x) for x in version[:3]),
                "minimum": ".".join(str(x) for x in MIN_PYTHON),
            },
            exit_code=1,
        )
    resolved = str(Path(executable).resolve(strict=False))
    return {
        "path": resolved,
        "version": ".".join(str(x) for x in version[:3]),
        "versionTuple": list(version[:3]),
        "minimum": ".".join(str(x) for x in MIN_PYTHON),
    }


def probe_engine(source_root: Path, python_path: str) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [python_path, "-B", "-m", "msfs_engine", "version"],
            cwd=str(source_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise EngineError(
            "E_INSTALL_ENGINE_UNREACHABLE",
            f"cannot reach the Python engine with {python_path}: {exc}",
            details={"engineRoot": str(source_root), "python": python_path, "reason": str(exc)},
            exit_code=1,
        ) from exc
    if proc.returncode != 0:
        raise EngineError(
            "E_INSTALL_ENGINE_UNREACHABLE",
            "Python engine probe failed",
            details={
                "engineRoot": str(source_root),
                "python": python_path,
                "exitCode": proc.returncode,
                "stderr": proc.stderr.strip()[:400],
            },
            exit_code=1,
        )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_INSTALL_ENGINE_UNREACHABLE",
            "Python engine returned malformed version output",
            details={"engineRoot": str(source_root), "python": python_path, "stdout": proc.stdout.strip()[:200]},
            exit_code=1,
        ) from exc
    engine = payload.get("engine") if isinstance(payload, dict) else None
    if not payload.get("ok") or not isinstance(engine, dict) or engine.get("name") != "msfs_engine":
        raise EngineError(
            "E_INSTALL_ENGINE_UNREACHABLE",
            "Python engine returned an unexpected response",
            details={"engineRoot": str(source_root), "python": python_path},
            exit_code=1,
        )
    return {
        "root": str(source_root),
        "python": python_path,
        "version": engine.get("version"),
        "milestone": engine.get("milestone"),
    }


def _opencode_looks_like_cli(help_text: str) -> bool:
    folded = help_text.lower()
    return "run" in folded and ("debug" in folded or "serve" in folded or "subcommands" in folded)


def probe_opencode_cli(candidate: str | Path, *, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    env_map = dict(os.environ if env is None else env)
    raw = str(candidate)
    if Path(raw).expanduser().exists():
        path = _resolve_native(raw)
    else:
        found = shutil.which(raw, path=env_map.get("PATH"))
        if not found:
            raise EngineError(
                "E_INSTALL_OPENCODE_CLI_INVALID",
                "OpenCode CLI was not found",
                details={"cli": raw},
                exit_code=1,
            )
        path = _resolve_native(found)
    if not path.is_file():
        raise EngineError(
            "E_INSTALL_OPENCODE_CLI_INVALID",
            "OpenCode CLI is not a file",
            details={"cli": str(path)},
            exit_code=1,
        )
    try:
        help_proc = subprocess.run(
            [str(path), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            env=env_map,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise EngineError(
            "E_INSTALL_OPENCODE_CLI_INVALID",
            f"cannot execute OpenCode CLI: {exc}",
            details={"cli": str(path), "reason": str(exc)},
            exit_code=1,
        ) from exc
    if help_proc.returncode != 0 or not _opencode_looks_like_cli(help_proc.stdout + help_proc.stderr):
        raise EngineError(
            "E_INSTALL_OPENCODE_CLI_INVALID",
            "executable does not look like the OpenCode CLI (the desktop launcher is not the CLI)",
            details={"cli": str(path), "exitCode": help_proc.returncode},
            exit_code=1,
        )
    try:
        version_proc = subprocess.run(
            [str(path), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            env=env_map,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise EngineError(
            "E_INSTALL_OPENCODE_CLI_INVALID",
            f"cannot query OpenCode CLI version: {exc}",
            details={"cli": str(path), "reason": str(exc)},
            exit_code=1,
        ) from exc
    version_text = (version_proc.stdout + version_proc.stderr).strip()
    match = _SEMVER_RE.search(version_text)
    if version_proc.returncode != 0 or not match:
        raise EngineError(
            "E_INSTALL_OPENCODE_CLI_INVALID",
            "could not determine an OpenCode V2 CLI version",
            details={"cli": str(path), "versionOutput": version_text[:200]},
            exit_code=1,
        )
    major = int(match.group(1))
    if major < 2:
        raise EngineError(
            "E_INSTALL_OPENCODE_VERSION",
            "OpenCode V2 or newer is required",
            details={"cli": str(path), "version": version_text[:120]},
            exit_code=1,
        )
    return {
        "path": str(path),
        "version": match.group(0),
        "versionOutput": version_text.splitlines()[0][:160],
    }


def _opencode_cli_candidate_paths(
    options: InstallOptions, env: Mapping[str, str], home: Path, platform_name: str
) -> list[Path]:
    paths: list[Path] = []

    def add(value: str | Path | None) -> None:
        if not value:
            return
        try:
            p = _resolve_native(value)
        except EngineError:
            return
        if p not in paths:
            paths.append(p)

    for name in ("opencode-cli", "opencode"):
        found = shutil.which(name, path=env.get("PATH"))
        if found:
            add(found)
    if platform_name == "nt":
        local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
        patterns = [
            local / "Programs" / "*" / "opencode-cli.exe",
            local / "*" / "cli" / "*" / "opencode-cli.exe",
            local / "*" / "bin" / "opencode-cli.exe",
            home / ".local" / "share" / "*" / "cli" / "*" / "opencode-cli.exe",
        ]
    else:
        patterns = [
            home / ".local" / "share" / "*" / "cli" / "*" / "opencode-cli",
            home / ".local" / "share" / "*" / "cli" / "opencode-cli",
            home / ".local" / "share" / "*" / "bin" / "opencode-cli",
            home / ".local" / "share" / "opencode" / "bin" / "*" / "opencode-cli",
            home / ".cache" / "opencode" / "bin" / "*" / "opencode-cli",
            home / ".local" / "bin" / "opencode-cli",
        ]
    for pattern in patterns:
        try:
            for match in sorted(glob.glob(str(pattern))):
                candidate = Path(match)
                if candidate.is_file():
                    add(candidate)
        except OSError:
            continue
    return paths


def find_opencode_cli_candidates(
    options: InstallOptions, *, env: Mapping[str, str] | None = None, home: Path | None = None, platform_name: str | None = None
) -> list[dict[str, Any]]:
    env_map = _env(options) if env is None else env
    home_path = _home(options) if home is None else home
    plat = _platform(options) if platform_name is None else platform_name
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in _opencode_cli_candidate_paths(options, env_map, home_path, plat):
        key = os.path.normcase(str(path.resolve(strict=False)))
        if key in seen:
            continue
        seen.add(key)
        try:
            record = probe_opencode_cli(path, env=env_map)
        except EngineError:
            continue
        record["source"] = str(path)
        found.append(record)
    return found


def resolve_opencode_cli(
    options: InstallOptions, *, env: Mapping[str, str] | None = None, home: Path | None = None, platform_name: str | None = None
) -> dict[str, Any]:
    env_map = _env(options) if env is None else env
    explicit = options.opencode_cli or env_map.get("OPENCODE_CLI") or env_map.get("MSFS_OPENCODE_CLI")
    if explicit:
        return probe_opencode_cli(explicit, env=env_map)
    candidates = find_opencode_cli_candidates(options, env=env_map, home=home, platform_name=platform_name)
    if not candidates:
        raise EngineError(
            "E_INSTALL_OPENCODE_NOT_FOUND",
            "no OpenCode V2 CLI was found; pass --opencode-cli (the desktop launcher may not be the CLI)",
            details={"searched": "PATH and standard local CLI locations"},
            exit_code=1,
        )
    if len(candidates) > 1:
        raise EngineError(
            "E_INSTALL_OPENCODE_CLI_AMBIGUOUS",
            "multiple OpenCode CLI candidates were found; pass --opencode-cli to select one",
            details={"candidates": candidates},
            exit_code=1,
        )
    return candidates[0]


def default_opencode_config_dir(options: InstallOptions) -> Path:
    return _default_opencode_config_dir(options)


# ---------------------------------------------------------------------------
# SDK discovery (native, Wine/Proton, Steam libraries)


def _map_windows_path(raw: str, wine_prefix: Path, *, field: str) -> Path:
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", raw)
    if not match:
        raise EngineError(
            "E_INSTALL_INVALID_PATH",
            f"{field} is not a Windows drive path: {raw}",
            details={"path": raw, "field": field},
            exit_code=1,
        )
    drive = match.group(1).lower()
    parts = [part for part in re.split(r"[\\/]+", match.group(2)) if part]
    if any(part in (".", "..") for part in parts):
        raise EngineError(
            "E_INSTALL_INVALID_PATH",
            f"{field} must not contain '.' or '..' components",
            details={"path": raw, "field": field},
            exit_code=1,
        )
    mapped = wine_prefix / "drive_c" if drive == "c" else wine_prefix / "dosdevices" / f"{drive}:"
    for part in parts:
        mapped = mapped / part
    return mapped.resolve(strict=False)


def _resolve_sdk_spec_path(
    raw: str,
    *,
    field: str,
    wine_prefix: Path | None,
    platform_name: str,
    base: Path | None = None,
) -> tuple[Path, str]:
    if not isinstance(raw, str) or not raw.strip():
        raise EngineError(
            "E_INSTALL_INVALID_PATH",
            f"{field} must be a non-empty path",
            details={"field": field},
            exit_code=1,
        )
    if _WINDOWS_DRIVE_RE.match(raw):
        if platform_name == "nt":
            path = Path(raw).resolve(strict=False)
            return path, raw
        if wine_prefix is None:
            raise EngineError(
                "E_INSTALL_WINE_PREFIX_REQUIRED",
                f"{field} is a Windows path and requires --wine-prefix on this platform",
                details={"field": field, "path": raw},
                exit_code=1,
            )
        return _map_windows_path(raw, wine_prefix, field=field), raw
    resolved = _resolve_native(raw, base)
    return resolved, str(resolved)


def _find_steam_roots(env: Mapping[str, str], home: Path, platform_name: str) -> list[Path]:
    roots: list[Path] = []
    for key in ("STEAM_ROOT", "STEAM_PATH"):
        raw = env.get(key)
        if raw:
            for item in raw.split(os.pathsep):
                if item.strip():
                    roots.append(Path(os.path.expanduser(item.strip())))
    if platform_name == "nt":
        for key in ("ProgramFiles(x86)", "ProgramFiles"):
            raw = env.get(key)
            if raw:
                roots.append(Path(raw) / "Steam")
    else:
        roots.extend(
            [
                home / ".steam" / "steam",
                home / ".steam" / "root",
                home / ".local" / "share" / "Steam",
                home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
                home / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "steam",
            ]
        )
    result: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        try:
            resolved = root.expanduser().resolve(strict=False)
        except (OSError, ValueError):
            continue
        key = os.path.normcase(str(resolved))
        if key not in seen and resolved.is_dir():
            seen.add(key)
            result.append(resolved)
    return result


def find_steam_libraries(env: Mapping[str, str], home: Path, platform_name: str) -> list[Path]:
    libraries: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        try:
            resolved = path.expanduser().resolve(strict=False)
        except (OSError, ValueError):
            return
        key = os.path.normcase(str(resolved))
        if key not in seen and resolved.is_dir():
            seen.add(key)
            libraries.append(resolved)

    for root in _find_steam_roots(env, home, platform_name):
        add(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            try:
                text = vdf.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                text = ""
            for match in _VDF_PATH_RE.finditer(text):
                raw = match.group(1).replace("\\\\", "\\")
                candidate = Path(os.path.expanduser(raw))
                if not candidate.is_absolute() and platform_name != "nt":
                    # VDF paths are usually absolute; ignore malformed relative values.
                    continue
                add(candidate)
    return libraries


def _looks_like_sdk_dir(path: Path) -> bool:
    if not path.is_dir():
        return False
    return (
        (path / "version.txt").is_file()
        or (path / "Documentation").is_dir()
        or (path / "Samples").is_dir()
    )


def _sdk_candidate_record(
    *,
    root_spec: str,
    wine_prefix: Path | None,
    resolved_root: Path,
    source: str,
    kind: str,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "source": source,
        "root": root_spec,
        "wine_prefix": str(wine_prefix) if wine_prefix is not None else None,
        "resolved_root": str(resolved_root),
    }


def detect_sdk_candidates(options: InstallOptions) -> list[dict[str, Any]]:
    env = _env(options)
    home = _home(options)
    platform_name = _platform(options)
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(record: dict[str, Any]) -> None:
        key = (
            record["kind"],
            os.path.normcase(record["root"]),
            os.path.normcase(record.get("wine_prefix") or ""),
        )
        if key not in seen:
            seen.add(key)
            candidates.append(record)

    explicit = options.sdk_root or env.get("MSFS_SDK_ROOT")
    explicit_prefix_raw = options.wine_prefix or env.get("MSFS_WINE_PREFIX")
    explicit_prefix = _resolve_native(explicit_prefix_raw) if explicit_prefix_raw else None
    if explicit:
        resolved, spec = _resolve_sdk_spec_path(
            explicit,
            field="sdk.root",
            wine_prefix=explicit_prefix,
            platform_name=platform_name,
        )
        if not resolved.is_dir():
            raise EngineError(
                "E_INSTALL_SDK_PATH_NOT_FOUND",
                "configured SDK root does not exist",
                details={"sdkRoot": explicit, "resolved": str(resolved)},
                exit_code=1,
            )
        add(
            _sdk_candidate_record(
                root_spec=spec,
                wine_prefix=explicit_prefix,
                resolved_root=resolved,
                source="explicit",
                kind="native" if platform_name == "nt" or not _WINDOWS_DRIVE_RE.match(spec) else "wine-prefix",
            )
        )

    native_names = (DEFAULT_SDK_NAME, "MSFS2024 SDK", "MSFS SDK")
    for name in native_names:
        for base in (home, home / "Documents"):
            path = base / name
            if _looks_like_sdk_dir(path):
                resolved = path.resolve(strict=False)
                add(
                    _sdk_candidate_record(
                        root_spec=str(resolved),
                        wine_prefix=explicit_prefix,
                        resolved_root=resolved,
                        source="native",
                        kind="native",
                    )
                )
    for library in find_steam_libraries(env, home, platform_name):
        compatdata = library / "steamapps" / "compatdata"
        if not compatdata.is_dir():
            continue
        try:
            app_dirs = sorted(p for p in compatdata.iterdir() if p.is_dir())
        except OSError:
            continue
        for app_dir in app_dirs:
            pfx = app_dir / "pfx"
            drive_c = pfx / "drive_c"
            if not drive_c.is_dir():
                continue
            try:
                entries = sorted(p for p in drive_c.iterdir() if p.is_dir())
            except OSError:
                continue
            for entry in entries:
                folded = entry.name.lower()
                if not ("msfs" in folded and "sdk" in folded) and not _looks_like_sdk_dir(entry):
                    continue
                if not _looks_like_sdk_dir(entry):
                    continue
                resolved = entry.resolve(strict=False)
                add(
                    _sdk_candidate_record(
                        root_spec=f"C:\\{entry.name}",
                        wine_prefix=pfx.resolve(strict=False),
                        resolved_root=resolved,
                        source=f"steam:{library}",
                        kind="wine-prefix",
                    )
                )
    return candidates


def _build_sdk_section(
    options: InstallOptions,
    *,
    platform_name: str,
    base_dir: Path,
    selected_candidate: Mapping[str, Any] | None = None,
    existing_section: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[str], dict[str, Any]]:
    env = _env(options)
    sources: list[str] = []
    explicit_root = options.sdk_root or env.get("MSFS_SDK_ROOT")
    explicit_prefix = options.wine_prefix or env.get("MSFS_WINE_PREFIX")
    explicit_docs = options.documentation_path or env.get("MSFS_DOCUMENTATION_ROOT")
    explicit_samples = options.samples_path or env.get("MSFS_SAMPLES_ROOT")
    root_from_existing = False
    docs_from_existing = False
    samples_from_existing = False
    raw_root = explicit_root
    raw_prefix = explicit_prefix
    raw_docs = explicit_docs
    raw_samples = explicit_samples
    if selected_candidate is not None:
        raw_root = selected_candidate.get("root")
        if selected_candidate.get("wine_prefix") and not raw_prefix:
            raw_prefix = selected_candidate.get("wine_prefix")
        sources.append(str(selected_candidate.get("source", "detected")))
    if existing_section is not None:
        if raw_root is None and existing_section.get("root") is not None:
            raw_root = existing_section.get("root")
            root_from_existing = True
        if raw_prefix is None and existing_section.get("wine_prefix") is not None:
            raw_prefix = existing_section.get("wine_prefix")
        if raw_docs is None and existing_section.get("documentation_root") is not None:
            raw_docs = existing_section.get("documentation_root")
            docs_from_existing = True
        if raw_samples is None and existing_section.get("samples_root") is not None:
            raw_samples = existing_section.get("samples_root")
            samples_from_existing = True
    wine_prefix = _resolve_native(raw_prefix) if raw_prefix else None
    if wine_prefix is not None and explicit_prefix and not wine_prefix.is_dir():
        raise EngineError(
            "E_INSTALL_WINE_PREFIX_NOT_FOUND",
            "configured Wine/Proton prefix does not exist",
            details={"winePrefix": str(wine_prefix)},
            exit_code=1,
        )
    root_spec = None
    resolved_root = None
    if raw_root:
        resolved_root, root_spec = _resolve_sdk_spec_path(
            raw_root,
            field="sdk.root",
            wine_prefix=wine_prefix,
            platform_name=platform_name,
            base=base_dir,
        )
        if not root_from_existing and not resolved_root.is_dir():
            raise EngineError(
                "E_INSTALL_SDK_PATH_NOT_FOUND",
                "configured SDK root does not exist",
                details={"sdkRoot": raw_root, "resolved": str(resolved_root)},
                exit_code=1,
            )
        if explicit_root or selected_candidate is not None:
            sources.append("explicit" if explicit_root else "detected")
        elif root_from_existing:
            sources.append("existing-config")
    docs_resolved = docs_spec = None
    if raw_docs:
        docs_resolved, docs_spec = _resolve_sdk_spec_path(
            raw_docs,
            field="sdk.documentation_root",
            wine_prefix=wine_prefix,
            platform_name=platform_name,
            base=Path.cwd(),
        )
        if not docs_from_existing and not docs_resolved.is_dir():
            raise EngineError(
                "E_INSTALL_DOCUMENTATION_PATH_NOT_FOUND",
                "configured Documentation path does not exist",
                details={"documentationPath": raw_docs, "resolved": str(docs_resolved)},
                exit_code=1,
            )
        if docs_from_existing:
            sources.append("existing-config")
    samples_resolved = samples_spec = None
    if raw_samples:
        samples_resolved, samples_spec = _resolve_sdk_spec_path(
            raw_samples,
            field="sdk.samples_root",
            wine_prefix=wine_prefix,
            platform_name=platform_name,
            base=Path.cwd(),
        )
        if not samples_from_existing and not samples_resolved.is_dir():
            raise EngineError(
                "E_INSTALL_SAMPLES_PATH_NOT_FOUND",
                "configured Samples path does not exist",
                details={"samplesPath": raw_samples, "resolved": str(samples_resolved)},
                exit_code=1,
            )
        if samples_from_existing:
            sources.append("existing-config")
    if options.require_sdk and root_spec is None:
        raise EngineError(
            "E_INSTALL_SDK_NOT_FOUND",
            "--require-sdk was requested but no SDK root was configured or detected",
            details={"candidates": [], "source": "none"},
            exit_code=1,
        )
    if existing_section is None and root_spec is None and docs_spec is None and samples_spec is None:
        return None, sources, {"root": None, "resolvedRoot": None}
    section: dict[str, Any] = {
        "root": root_spec,
        "wine_prefix": str(wine_prefix) if wine_prefix is not None else None,
        "documentation": "Documentation",
        "documentation_root": docs_spec,
        "samples": "Samples",
        "samples_root": samples_spec,
        "version_file": "version.txt",
        "documentation_version_file": "version.txt",
    }
    if existing_section is not None:
        for key, value in existing_section.items():
            if key in section:
                section[key] = value
            else:
                section[key] = value
        section["root"] = root_spec
        section["wine_prefix"] = str(wine_prefix) if wine_prefix is not None else None
        section["documentation_root"] = docs_spec
        section["samples_root"] = samples_spec
    summary = {
        "root": root_spec,
        "resolvedRoot": str(resolved_root) if resolved_root is not None else None,
        "winePrefix": str(wine_prefix) if wine_prefix is not None else None,
        "documentationRoot": docs_spec,
        "documentationResolved": str(docs_resolved) if docs_resolved is not None else None,
        "samplesRoot": samples_spec,
        "samplesResolved": str(samples_resolved) if samples_resolved is not None else None,
        "sources": list(dict.fromkeys(sources)) or ["none"],
        "kind": "wine-prefix" if root_spec and _WINDOWS_DRIVE_RE.match(root_spec) else ("native" if root_spec else "none"),
    }
    return section, sources, summary


# ---------------------------------------------------------------------------
# Existing installation detection and configuration planning


def _read_json_file(path: Path, *, code: str) -> Any:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise EngineError(code, f"cannot read {path}: {exc}", details={"path": str(path)}, exit_code=1) from exc
    try:
        return loads_strict(text)
    except (json.JSONDecodeError, StrictJSONError) as exc:
        raise EngineError(
            code,
            f"invalid JSON in {path}: {exc}",
            details={"path": str(path)},
            exit_code=1,
        ) from exc


def detect_installation(paths: InstallPaths) -> dict[str, Any]:
    manifest_exists = paths.installation_file.is_file()
    manifest: dict[str, Any] | None = None
    manifest_error: str | None = None
    if manifest_exists:
        try:
            raw = _read_json_file(paths.installation_file, code="E_INSTALL_MANIFEST_INVALID")
            if isinstance(raw, dict) and raw.get("manifestVersion") == MANIFEST_VERSION and raw.get("product") == PRODUCT_NAME:
                manifest = raw
            else:
                manifest_error = "unsupported or malformed installation manifest"
        except EngineError as exc:
            manifest_error = exc.message
    existing_agents: list[str] = []
    if paths.agents_dir.is_dir():
        try:
            existing_agents = sorted(p.name for p in paths.agents_dir.glob("*.md") if p.is_file())
        except OSError:
            existing_agents = []
    plugin_present = paths.plugin_dir.is_dir() and (paths.plugin_dir / "index.ts").is_file()
    msfs_agent_names = set(AGENT_FILES)
    present_msfs = [name for name in existing_agents if name in msfs_agent_names]
    if manifest is not None:
        status = "installed"
    elif manifest_exists:
        status = "previous-v2"
    elif "OpenCode MSFS.md" in existing_agents or plugin_present:
        status = "previous-v2"
    elif present_msfs:
        status = "legacy"
    else:
        status = "clean"
    return {
        "status": status,
        "manifestExists": manifest_exists,
        "manifest": manifest,
        "manifestError": manifest_error,
        "existingAgents": existing_agents,
        "pluginPresent": plugin_present,
        "legacyAgents": present_msfs if status == "legacy" else [],
    }


def _has_legacy_transactional_state(source_root: Path) -> bool:
    cache = source_root / "MSFS2024_informations.json"
    sidecar = source_root / f".{cache.name}.msfs_engine"
    if sidecar.is_dir() and any(sidecar.iterdir()):
        return True
    staging = source_root / ".cache_staging"
    for sub in ("state", "journal", "backups", "artifacts", "logs"):
        path = staging / sub
        if path.is_dir():
            try:
                if any(item.name != ".gitkeep" for item in path.iterdir()):
                    return True
            except OSError:
                continue
    return False


def _read_existing_engine_config(paths: InstallPaths) -> tuple[dict[str, Any] | None, bytes | None, config_mod.EngineConfig | None]:
    if not paths.engine_config.exists():
        return None, None, None
    raw_bytes = paths.engine_config.read_bytes()
    loaded = config_mod.load_config(paths.engine_config, env={})
    data = _read_json_file(paths.engine_config, code="E_INSTALL_CONFIG_INVALID")
    if not isinstance(data, dict):
        raise EngineError(
            "E_INSTALL_CONFIG_INVALID",
            "engine configuration root must be an object",
            details={"path": str(paths.engine_config)},
            exit_code=1,
        )
    return data, raw_bytes, loaded


def _validate_config_payload(payload: Mapping[str, Any], *, base_dir: Path) -> config_mod.EngineConfig:
    with tempfile.TemporaryDirectory(prefix="msfs-install-cfg-") as tmp:
        cfg = Path(tmp) / "engine.json"
        cfg.write_bytes(_json_bytes(payload))
        return config_mod.load_config(cfg, base_dir=base_dir, env={})


def _agent_extra_permission_rules(
    role: str,
    *,
    sdk_root: Path | None,
    docs_path: Path | None,
    samples_path: Path | None,
    platform_name: str = os.name,
) -> str:
    """Render extra allow/deny rules for separate external Docs/Samples roots.

    Rules are appended after the agent frontmatter so last-match-wins preserves
    the configured-root grants after the role's default denies. OpenCode
    resolves paths inside the session workspace to workspace-relative
    permission resources, so these absolute root patterns (exact root and
    root/*) only authorize configured roots located outside the workspace;
    workspace-contained roots fail closed for default-deny roles.
    """
    if role in ("research", "scout"):
        actions = ("external_directory", "read")
    elif role == "planner":
        actions = ("external_directory", "read", "glob", "grep")
    else:
        return ""
    root = sdk_root
    extras: list[Path] = []
    sep = "\\" if platform_name == "nt" else "/"
    traversal_patterns = ("..", "../*", "*/../*", "*/..")

    def fmt(path: Path) -> str:
        text = str(path)
        if platform_name == "nt":
            return text.replace("/", "\\")
        return text.replace("\\", "/")

    def outside_root(path: Path | None) -> bool:
        if path is None:
            return False
        if root is None:
            return True
        try:
            path.relative_to(root)
            return False
        except ValueError:
            return path != root
    if outside_root(docs_path):
        extras.append(docs_path)  # type: ignore[arg-type]
    if outside_root(samples_path) and samples_path not in extras:
        extras.append(samples_path)  # type: ignore[arg-type]
    if not extras:
        return ""
    lines: list[str] = []
    for path in extras:
        path_text = fmt(path)
        child_pattern = path_text + "*" if path_text.endswith(sep) else path_text + sep + "*"
        for pattern in (path_text, child_pattern):
            quoted = _quote_yaml_single(pattern)
            for action in actions:
                lines.extend(
                    [
                        f"  - action: {action}",
                        f"    resource: {quoted}",
                        "    effect: allow",
                    ]
                )
    for action in actions:
        for pattern in traversal_patterns:
            lines.extend(
                [
                    f"  - action: {action}",
                    f"    resource: '{pattern}'",
                    "    effect: deny",
                ]
            )
    return "\n".join(lines)


def _render_agent_text(
    source_text: str,
    *,
    role: str,
    source_root: Path,
    config: config_mod.EngineConfig,
    platform_name: str,
    fallback_sdk_root: Path | None = None,
) -> str:
    sep = "\\" if platform_name == "nt" else "/"
    sdk_root = config.sdk.root or fallback_sdk_root or (source_root / ".cache_staging" / "sdk-not-configured")
    docs_path = config.sdk.documentation or (sdk_root / "Documentation")
    samples_path = config.sdk.samples or (sdk_root / "Samples")
    if platform_name == "nt":
        def fmt(path: Path) -> str:
            return str(path).replace("/", "\\")
    else:
        def fmt(path: Path) -> str:
            return str(path).replace("\\", "/")

    text = source_text
    docs_public = docs_path / "public"
    if docs_public.exists() and docs_public.is_dir():
        docs_public_text = fmt(docs_public)
    else:
        docs_public_text = fmt(docs_path / "public")
    text = text.replace("{{SDK}}\\Documentation\\public", docs_public_text)
    text = text.replace("{{SDK}}/Documentation/public", docs_public_text)
    text = text.replace("`Samples`", f"`{fmt(samples_path)}`")
    text = text.replace("{{SDK}}\\Samples", fmt(samples_path))
    text = text.replace("{{SDK}}/Samples", fmt(samples_path))

    def replace_placeholder(value: str, placeholder: str, base: str) -> str:
        pattern = _PLACEHOLDER_RE_CACHE.get(placeholder)
        if pattern is None:
            # Consume path segments after the placeholder in either separator
            # style and including literal template markers such as `<stem>`.
            # Punctuation delimiters terminate the path; this prevents a
            # Linux installation from retaining a backslash before `<stem>`.
            pattern = re.compile(
                re.escape(placeholder) + r"((?:[\\/][^\\/\s\"'`|,;:()]+)*)"
            )
            _PLACEHOLDER_RE_CACHE[placeholder] = pattern

        def repl(match: re.Match[str]) -> str:
            suffix = match.group(1)
            if not suffix:
                return base
            parts = [part for part in re.split(r"[\\/]", suffix) if part]
            return base + (sep + sep.join(parts) if parts else "")

        return pattern.sub(repl, value)

    text = replace_placeholder(text, "{{SDK}}", fmt(sdk_root))
    text = replace_placeholder(text, "{{REPO}}", fmt(source_root))
    text = replace_placeholder(text, "{{STAGING}}", fmt(config.paths.staging))
    # The raw legacy template keeps the historical inventory permission
    # pattern; render it against the configured staging directory so edits
    # outside the runtime checkout target the centralized user staging area.
    staging_glob = f"*{config.paths.staging.name}/inventory/*"
    text = text.replace('"*.cache_staging/inventory/*"', json.dumps(staging_glob, ensure_ascii=False))
    extra = _agent_extra_permission_rules(
        role,
        sdk_root=sdk_root if config.sdk.root is not None else None,
        docs_path=docs_path if (config.sdk.documentation is not None or config.sdk.root is not None) else None,
        samples_path=samples_path if (config.sdk.samples is not None or config.sdk.root is not None) else None,
        platform_name=platform_name,
    )
    if extra:
        delimiter = "\n---\n"
        idx = text.find(delimiter, 4)
        if idx < 0:
            raise EngineError(
                "E_INSTALL_AGENT_FRONTMATTER",
                "cannot locate closing frontmatter delimiter while rendering agent",
                details={"role": role},
                exit_code=1,
            )
        text = text[:idx] + "\n" + extra + text[idx:]
    return text


def _plugin_source_files(source_root: Path) -> dict[str, bytes]:
    plugin_src = source_root / "plugin" / "msfs-cache"
    files: dict[str, bytes] = {}

    def walk(directory: Path, prefix: str) -> None:
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            if entry.name in ("tests", "__pycache__", ".DS_Store") or entry.name.endswith(".pyc"):
                continue
            rel = f"{prefix}/{entry.name}" if prefix else entry.name
            if entry.is_dir():
                walk(entry, rel)
            elif entry.is_file():
                files[rel] = entry.read_bytes()

    walk(plugin_src, "")
    return files


def _runtime_source_files(source_root: Path) -> dict[str, bytes]:
    """Collect the minimal self-contained Python engine and normative resources."""
    files: dict[str, bytes] = {}
    engine_dir = source_root / "msfs_engine"
    for path in sorted(engine_dir.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(engine_dir).parts
        if any(part == "__pycache__" for part in rel_parts) or path.suffix in (".pyc", ".pyo"):
            continue
        files[f"msfs_engine/{path.relative_to(engine_dir).as_posix()}"] = path.read_bytes()
    for rel in RUNTIME_UTILITY_FILES:
        utility = source_root / rel
        if not utility.is_file():
            raise EngineError(
                "E_INSTALL_SOURCE_MISSING",
                "source checkout is missing a required runtime resource",
                details={"sourceRoot": str(source_root), "missing": [rel]},
                exit_code=1,
            )
        files[rel] = utility.read_bytes()
    return files


def _normalize_component_list(raw: Sequence[str] | None, *, default: Sequence[str]) -> list[str]:
    if not raw:
        return list(default)
    result: list[str] = []
    for item in raw:
        for part in str(item).split(","):
            name = part.strip()
            if not name:
                continue
            if name not in ALLOWED_COMPONENTS:
                raise EngineError(
                    "E_INSTALL_UNKNOWN_COMPONENT",
                    f"unknown installer component: {name!r}",
                    details={"component": name, "allowed": list(ALLOWED_COMPONENTS)},
                    exit_code=2,
                )
            if name not in result:
                result.append(name)
    return result or list(default)


def _next_backup_id(backups_dir: Path) -> str:
    max_id = 0
    if backups_dir.is_dir():
        for child in backups_dir.iterdir():
            match = re.match(r"^bk_(\d+)$", child.name)
            if match and child.is_dir():
                max_id = max(max_id, int(match.group(1)))
    return f"bk_{max_id + 1:04d}"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_transaction(backup_dir: Path) -> dict[str, Any] | None:
    path = backup_dir / "transaction.json"
    if not path.is_file():
        return None
    try:
        data = _read_json_file(path, code="E_INSTALL_BACKUP_CORRUPT")
    except EngineError:
        return None
    return data if isinstance(data, dict) else None


def _restore_entries(backup_dir: Path, entries: Iterable[Mapping[str, Any]]) -> tuple[list[str], list[str]]:
    restored: list[str] = []
    preserved: list[str] = []
    for entry in reversed(list(entries)):
        target = Path(str(entry["target"]))
        if entry.get("existed"):
            backup_rel = str(entry.get("backupRelative") or "")
            source = backup_dir / backup_rel
            if not source.is_file():
                raise EngineError(
                    "E_INSTALL_BACKUP_CORRUPT",
                    "backup file is missing",
                    details={"backupId": backup_dir.name, "target": str(target), "backupFile": str(source)},
                    exit_code=1,
                )
            _atomic_write(target, source.read_bytes())
            restored.append(str(target))
        else:
            try:
                if target.is_file() or target.is_symlink():
                    if entry.get("preserveIfModified"):
                        expected = entry.get("expectedInstalledSha256")
                        if isinstance(expected, str) and target.is_file():
                            if _sha256(target.read_bytes()) != expected:
                                # User data (e.g. knowledge cache) was legitimately changed
                                # after installation: never roll back/delete those changes.
                                preserved.append(str(target))
                                continue
                    target.unlink()
                    restored.append(str(target))
            except OSError as exc:
                raise EngineError(
                    "E_INSTALL_ROLLBACK_FAILED",
                    f"cannot remove newly-created file during rollback: {exc}",
                    details={"target": str(target), "reason": str(exc)},
                    exit_code=1,
                ) from exc
    return restored, preserved


def _recover_pending_transactions(backups_dir: Path) -> list[str]:
    recovered: list[str] = []
    if not backups_dir.is_dir():
        return recovered
    tx_dirs: list[tuple[int, Path]] = []
    for child in backups_dir.iterdir():
        match = re.match(r"^bk_(\d+)$", child.name)
        if match and child.is_dir():
            tx_dirs.append((int(match.group(1)), child))
    for _, backup_dir in sorted(tx_dirs, reverse=True):
        tx = _read_transaction(backup_dir)
        if tx and tx.get("status") == "in_progress":
            entries = tx.get("entries") if isinstance(tx.get("entries"), list) else []
            _restore_entries(backup_dir, entries)
            tx["status"] = "rolled_back"
            tx["recovered"] = True
            _atomic_write(backup_dir / "transaction.json", _json_bytes(tx))
            recovered.append(backup_dir.name)
    return recovered


def _apply_operations(
    *,
    backups_dir: Path,
    operations: Sequence[Mapping[str, Any]],
    operation_name: str,
    fault_hook: Callable[[str, Path, int], Any] | None = None,
) -> str:
    backup_id = _next_backup_id(backups_dir)
    backup_dir = backups_dir / backup_id
    files_dir = backup_dir / "files"
    entries: list[dict[str, Any]] = []
    for index, op in enumerate(operations):
        target = Path(str(op["target"]))
        entry: dict[str, Any] = {
            "target": str(target),
            "component": op.get("component"),
            "action": op.get("action"),
            "existed": False,
        }
        if op.get("preserveIfModified"):
            entry["preserveIfModified"] = True
            entry["expectedInstalledSha256"] = op.get("expectedInstalledSha256")
        if target.exists():
            if not target.is_file():
                raise EngineError(
                    "E_INSTALL_PATH_CONFLICT",
                    "target exists but is not a regular file",
                    details={"path": str(target)},
                    exit_code=1,
                )
            files_dir.mkdir(parents=True, exist_ok=True)
            rel = f"files/{index:04d}.data"
            _atomic_write(backup_dir / rel, target.read_bytes())
            entry["existed"] = True
            entry["backupRelative"] = rel
        entries.append(entry)
    tx = {
        "transactionVersion": 1,
        "backupId": backup_id,
        "operation": operation_name,
        "status": "in_progress",
        "entries": entries,
    }
    backup_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write(backup_dir / "transaction.json", _json_bytes(tx))
    try:
        for index, op in enumerate(operations):
            target = Path(str(op["target"]))
            action = op["action"]
            if action == "delete":
                if target.is_file() or target.is_symlink():
                    target.unlink()
            else:
                data = op.get("data")
                if not isinstance(data, (bytes, bytearray)):
                    raise EngineError(
                        "E_INSTALL_APPLY_FAILED",
                        "installer operation is missing file data",
                        details={"target": str(target)},
                        exit_code=1,
                    )
                _atomic_write(target, bytes(data))
            if fault_hook is not None:
                fault_hook(operation_name, target, index)
        tx["status"] = "committed"
        _atomic_write(backup_dir / "transaction.json", _json_bytes(tx))
    except Exception as exc:
        try:
            _restore_entries(backup_dir, entries)
            tx["status"] = "rolled_back"
            tx["error"] = str(exc)
            _atomic_write(backup_dir / "transaction.json", _json_bytes(tx))
        except Exception:
            pass
        if isinstance(exc, EngineError):
            raise
        raise EngineError(
            "E_INSTALL_APPLY_FAILED",
            "installation failed while applying changes; previous files were restored",
            details={"backupId": backup_id, "reason": str(exc)},
            exit_code=1,
        ) from exc
    return backup_id


def _existing_installation_record(paths: InstallPaths) -> dict[str, Any] | None:
    if not paths.installation_file.is_file():
        return None
    try:
        value = _read_json_file(paths.installation_file, code="E_INSTALL_MANIFEST_INVALID")
    except EngineError:
        return None
    if isinstance(value, dict):
        return value
    return None


def _plan_install(options: InstallOptions) -> dict[str, Any]:
    source_root = _resolve_source_root(options)
    paths = _resolve_install_paths(options)
    mode = options.mode or "standard"
    if mode not in ("standard", "development"):
        raise EngineError(
            "E_INSTALL_INVALID_MODE",
            "install mode must be 'standard' or 'development'",
            details={"mode": mode, "allowed": ["standard", "development"]},
            exit_code=2,
        )
    development = mode == "development"
    runtime_root = source_root if development else paths.runtime_dir
    for label, path, want_dir in (
        ("opencodeConfigDir", paths.config_dir, True),
        ("centralDir", paths.central_dir, True),
        ("agentsDir", paths.agents_dir, True),
        ("pluginDir", paths.plugin_dir, True),
        ("dataDir", paths.data_dir, True),
        ("runtimeDir", paths.runtime_dir, True),
    ):
        _check_path_type(path, label=label, want_dir=want_dir)
    engine_config_path = paths.engine_config
    _check_path_type(engine_config_path, label="engineConfig", want_dir=False)
    _check_path_type(paths.installation_file, label="installationFile", want_dir=False)
    if paths.backups_dir.exists() and not paths.backups_dir.is_dir():
        raise EngineError(
            "E_INSTALL_PATH_CONFLICT",
            "install backups path exists but is not a directory",
            details={"path": str(paths.backups_dir)},
            exit_code=1,
        )
    platform_name = _platform(options)
    recovered: list[str] = []
    if not options.dry_run:
        recovered = _recover_pending_transactions(paths.backups_dir)
    python = probe_python(options.python or _env(options).get("MSFS_ENGINE_PYTHON"), env=_env(options))
    engine_probe = probe_engine(source_root, python["path"])
    opencode_cli = resolve_opencode_cli(options)
    detection = detect_installation(paths)
    existing_data, existing_config_bytes, existing_config = _read_existing_engine_config(paths)
    existing_installation = (
        detection["manifest"] if isinstance(detection["manifest"], dict) else _existing_installation_record(paths)
    )

    # Resolve SDK selection: explicit overrides or detected candidate; existing config is preserved unless overridden.
    explicit_sdk_inputs = any(
        value
        for value in (
            options.sdk_root,
            _env(options).get("MSFS_SDK_ROOT"),
            options.wine_prefix,
            _env(options).get("MSFS_WINE_PREFIX"),
            options.documentation_path,
            _env(options).get("MSFS_DOCUMENTATION_ROOT"),
            options.samples_path,
            _env(options).get("MSFS_SAMPLES_ROOT"),
        )
    )
    sdk_summary: dict[str, Any]
    if existing_config is not None and not explicit_sdk_inputs:
        sdk_summary = {
            "root": existing_config.sdk.root_spec,
            "resolvedRoot": str(existing_config.sdk.root) if existing_config.sdk.root is not None else None,
            "winePrefix": str(existing_config.sdk.wine_prefix) if existing_config.sdk.wine_prefix is not None else None,
            "documentationRoot": existing_config.sdk.documentation_root_spec,
            "documentationResolved": str(existing_config.sdk.documentation) if existing_config.sdk.documentation is not None else None,
            "samplesRoot": existing_config.sdk.samples_root_spec,
            "samplesResolved": str(existing_config.sdk.samples) if existing_config.sdk.samples is not None else None,
            "sources": ["existing-config"],
            "kind": "wine-prefix" if existing_config.sdk.root_spec and _WINDOWS_DRIVE_RE.match(existing_config.sdk.root_spec) else ("native" if existing_config.sdk.root_spec else "none"),
        }
        sdk_section = None
    else:
        root_override_inputs = bool(options.sdk_root or _env(options).get("MSFS_SDK_ROOT"))
        candidates: list[dict[str, Any]] = []
        selected_candidate = None
        if existing_config is not None and not root_override_inputs:
            # Existing SDK root is preserved; explicit docs/samples/wine overrides are merged below.
            selected_candidate = None
        elif explicit_sdk_inputs or root_override_inputs:
            candidates = detect_sdk_candidates(options)
            selected_candidate = candidates[0] if candidates else None
        else:
            candidates = detect_sdk_candidates(options)
            if len(candidates) > 1:
                raise EngineError(
                    "E_INSTALL_SDK_AMBIGUOUS",
                    "multiple SDK candidates were detected; pass --sdk (and --wine-prefix if needed) to select one",
                    details={"candidates": candidates},
                    exit_code=1,
                )
            if len(candidates) == 1:
                selected_candidate = candidates[0]
        sdk_section, sdk_sources, sdk_summary = _build_sdk_section(
            options,
            platform_name=platform_name,
            base_dir=paths.config_dir,
            selected_candidate=selected_candidate,
            existing_section=(
                existing_data.get("sdk")
                if isinstance(existing_data, dict)
                else None
            ),
        )
        if sdk_section is not None:
            sdk_summary["sources"] = sdk_sources

    # Resolve cache/state paths and engine configuration payload.
    legacy_state = _has_legacy_transactional_state(source_root)
    cache_path: Path
    cache_created = False
    if existing_config is not None:
        cache_path = existing_config.paths.cache
        if options.cache_path is not None:
            cache_path = _resolve_native(options.cache_path)
        if cache_path.exists() and not cache_path.is_file():
            raise EngineError(
                "E_INSTALL_PATH_CONFLICT",
                "cache path exists but is not a file",
                details={"path": str(cache_path)},
                exit_code=1,
            )
        previous_created = (
            existing_installation.get("createdDataFiles", [])
            if isinstance(existing_installation, dict)
            else []
        )
        cache_created = str(cache_path) in {str(Path(x)) for x in previous_created} if isinstance(previous_created, list) else False
    elif options.cache_path is not None:
        cache_path = _resolve_native(options.cache_path)
        if cache_path.exists() and not cache_path.is_file():
            raise EngineError(
                "E_INSTALL_PATH_CONFLICT",
                "cache path exists but is not a file",
                details={"path": str(cache_path)},
                exit_code=1,
            )
    elif detection["status"] in ("legacy", "previous-v2") or legacy_state:
        cache_path = source_root / "MSFS2024_informations.json"
    else:
        cache_path = paths.data_dir / "MSFS2024_informations.json"

    if existing_config is None:
        if detection["status"] in ("legacy", "previous-v2") or legacy_state:
            staging_path = source_root / ".cache_staging"
            state_path = staging_path / "state"
            journal_path = staging_path / "journal"
            backup_path = staging_path / "backups"
            artifact_path = staging_path / "artifacts"
            log_path = staging_path / "logs"
        else:
            staging_path = paths.data_dir / "staging"
            state_path = paths.data_dir / "state"
            journal_path = paths.data_dir / "journal"
            backup_path = paths.data_dir / "backups"
            artifact_path = paths.data_dir / "artifacts"
            log_path = paths.data_dir / "logs"
        features = dict(config_mod.DEFAULT_FEATURES)
        config_payload: dict[str, Any] = {
            "config_version": 1,
            "paths": {
                "cache": str(cache_path),
                "staging": str(staging_path),
                "state": str(state_path),
                "journal": str(journal_path),
                "backup": str(backup_path),
                "artifact": str(artifact_path),
                "log": str(log_path),
            },
            "sdk": sdk_section or {
                "root": None,
                "wine_prefix": None,
                "documentation": "Documentation",
                "documentation_root": None,
                "samples": "Samples",
                "samples_root": None,
                "version_file": "version.txt",
                "documentation_version_file": "version.txt",
            },
            "features": features,
        }
        desired_config_bytes = _json_bytes(config_payload)
        resolved_config = _validate_config_payload(config_payload, base_dir=paths.config_dir)
    else:
        config_payload = json.loads(json.dumps(existing_data)) if isinstance(existing_data, dict) else {}
        changed_config = False
        if options.cache_path is not None:
            config_payload.setdefault("paths", {})["cache"] = str(cache_path)
            changed_config = True
        if sdk_section is not None:
            sdk_payload = dict(config_payload.get("sdk") or {})
            for key, value in sdk_section.items():
                sdk_payload[key] = value
            # Existing custom specs remain untouched; only explicitly supplied fields updated.
            if not explicit_sdk_inputs:
                pass
            config_payload["sdk"] = sdk_payload
            changed_config = True
        if changed_config:
            desired_config_bytes = _json_bytes(config_payload)
            resolved_config = _validate_config_payload(config_payload, base_dir=paths.config_dir)
        else:
            assert existing_config_bytes is not None
            desired_config_bytes = existing_config_bytes
            resolved_config = existing_config

    # Validate cache existence/copy policy and plan cache data copy if needed.
    source_cache = source_root / "MSFS2024_informations.json"
    cache_copy_needed = False
    cache_existed_before = cache_path.is_file()
    if not cache_existed_before:
        if not source_cache.is_file():
            raise EngineError(
                "E_INSTALL_CACHE_SOURCE_MISSING",
                "distributed cache source is missing",
                details={"source": str(source_cache)},
                exit_code=1,
            )
        cache_copy_needed = True
        cache_created = True
    if options.cache_path is None and cache_path.is_file() and not cache_created:
        # Preserve existing user cache byte-for-byte.
        pass

    # Render desired agent files. In standard mode all {{REPO}} paths point to
    # the managed installed runtime; development mode explicitly links the checkout.
    runtime_files = {} if development else _runtime_source_files(source_root)
    desired_product: dict[Path, tuple[str, bytes]] = {}
    for filename, role in AGENT_FILES.items():
        src_text = (source_root / "custom agent" / filename).read_text(encoding="utf-8")
        rendered = _render_agent_text(
            src_text,
            role=role,
            source_root=runtime_root,
            config=resolved_config,
            platform_name=platform_name,
            fallback_sdk_root=paths.engine_config.parent / "sdk-not-configured",
        )
        desired_product[paths.agents_dir / filename] = ("agents", rendered.encode("utf-8"))
    for rel, data in runtime_files.items():
        desired_product[paths.runtime_dir / rel] = ("runtime", data)

    for rel, data in _plugin_source_files(source_root).items():
        desired_product[paths.plugin_dir / rel] = ("plugin", data)
    pointer_payload = {
        "installerVersion": INSTALLER_VERSION,
        "pluginId": PRODUCT_SLUG,
        "engineRoot": str(runtime_root),
        "engineConfig": str(paths.engine_config),
        "python": python["path"],
    }
    desired_product[paths.plugin_dir / "install.json"] = ("plugin", _json_bytes(pointer_payload))
    desired_product[paths.engine_config] = ("config", desired_config_bytes)

    # Build installation metadata.
    file_records: list[dict[str, Any]] = []
    for target in sorted(desired_product, key=lambda p: str(p)):
        component, data = desired_product[target]
        file_records.append(
            {
                "component": component,
                "path": str(target),
                "sha256": _sha256(data),
            }
        )
    created_data_files = (
        [str(cache_path)] if (cache_created and cache_copy_needed) else list(
            existing_installation.get("createdDataFiles", []) if isinstance(existing_installation, dict) else []
        )
    )
    # Preserve created data record on upgrades if path still exists; only add new copy.
    if cache_created and cache_copy_needed and str(cache_path) not in created_data_files:
        created_data_files.append(str(cache_path))
    installation_payload = {
        "product": PRODUCT_NAME,
        "installerVersion": INSTALLER_VERSION,
        "manifestVersion": MANIFEST_VERSION,
        "mode": mode,
        "sourceRoot": str(source_root),
        "runtime": {
            "path": str(runtime_root),
            "engineRoot": str(runtime_root),
            "version": engine_probe.get("version"),
            "milestone": engine_probe.get("milestone"),
            "linked": development,
        },
        "opencodeConfigDir": str(paths.config_dir),
        "opencodeCli": {"path": opencode_cli["path"], "version": opencode_cli["version"]},
        "python": {"path": python["path"], "version": python["version"]},
        "engineConfigPath": str(paths.engine_config),
        "paths": resolved_config.paths.as_dict(),
        "sdk": {
            "root": resolved_config.sdk.root_spec,
            "winePrefix": str(resolved_config.sdk.wine_prefix) if resolved_config.sdk.wine_prefix is not None else None,
            "documentationRoot": resolved_config.sdk.documentation_root_spec,
            "samplesRoot": resolved_config.sdk.samples_root_spec,
        },
        "features": dict(resolved_config.features),
        "components": {
            "agents": {"path": str(paths.agents_dir), "files": sorted(AGENT_FILES)},
            "plugin": {
                "path": str(paths.plugin_dir),
                "files": sorted([*_plugin_source_files(source_root).keys(), "install.json"]),
            },
            "config": {"path": str(paths.engine_config)},
            "runtime": {
                "path": str(runtime_root),
                "engineRoot": str(runtime_root),
                "mode": mode,
                "linked": development,
                "version": engine_probe.get("version"),
                "files": sorted(runtime_files),
            },
            "data": {"root": str(paths.data_dir), "cache": str(cache_path)},
        },
        "files": file_records,
        "createdDataFiles": sorted(set(created_data_files)),
    }
    desired_metadata_bytes = _json_bytes(installation_payload)

    operations: list[dict[str, Any]] = []
    warnings: list[str] = []
    if resolution_warning := _sdk_warnings_simple(resolved_config):
        warnings.extend(resolution_warning)

    existing_files_by_path: dict[str, dict[str, Any]] = {}
    if isinstance(existing_installation, dict) and isinstance(existing_installation.get("files"), list):
        for rec in existing_installation["files"]:
            if isinstance(rec, dict) and isinstance(rec.get("path"), str) and rec.get("component") in ("agents", "plugin", "config", "runtime"):
                existing_files_by_path[rec["path"]] = rec

    desired_paths = set(desired_product)
    for target in sorted(desired_product, key=lambda p: str(p)):
        component, data = desired_product[target]
        action = "create"
        if target.is_file():
            current = target.read_bytes()
            if current == data:
                continue
            action = "update"
        operations.append(
            {
                "component": component,
                "action": action,
                "target": str(target),
                "data": data,
                "sha256": _sha256(data),
            }
        )
    for old_path, rec in sorted(existing_files_by_path.items()):
        target = Path(old_path)
        if target not in desired_paths and target.is_file():
            operations.append(
                {
                    "component": rec.get("component"),
                    "action": "delete",
                    "target": str(target),
                    "sha256": None,
                }
            )
    if cache_copy_needed:
        operations.append(
            {
                "component": "data",
                "action": "create",
                "target": str(cache_path),
                "data": source_cache.read_bytes(),
                "sha256": _sha256(source_cache.read_bytes()),
                "preserveIfModified": True,
                "expectedInstalledSha256": _sha256(source_cache.read_bytes()),
            }
        )
    existing_metadata = paths.installation_file.read_bytes() if paths.installation_file.is_file() else None
    if existing_metadata != desired_metadata_bytes:
        operations.append(
            {
                "component": "metadata",
                "action": "update" if existing_metadata is not None else "create",
                "target": str(paths.installation_file),
                "data": desired_metadata_bytes,
                "sha256": _sha256(desired_metadata_bytes),
                "metadata": True,
            }
        )
    # Keep metadata write last.
    operations.sort(key=lambda op: (1 if op.get("metadata") else 0, str(op["target"])))
    result = {
        "action": _install_action_name(detection["status"], bool(operations)),
        "detection": {
            "status": detection["status"],
            "manifestExists": detection["manifestExists"],
            "existingAgents": detection["existingAgents"],
            "pluginPresent": detection["pluginPresent"],
            "manifestError": detection["manifestError"],
        },
        "paths": paths.to_dict(),
        "cache": {
            "path": str(cache_path),
            "source": str(source_cache),
            "copiedFromDistribution": cache_copy_needed,
            "preservedExisting": cache_existed_before and not cache_copy_needed,
            "createdByInstaller": cache_created,
            "statePreserved": True,
            "legacyStateDetected": legacy_state,
        },
        "mode": mode,
        "runtime": {
            "path": str(runtime_root),
            "engineRoot": str(runtime_root),
            "mode": mode,
            "linked": development,
            "version": engine_probe.get("version"),
            "managedFiles": len(runtime_files),
        },
        "sdk": sdk_summary,
        "python": python,
        "engine": engine_probe,
        "opencodeCli": opencode_cli,
        "config": {
            "path": str(paths.engine_config),
            "changed": desired_config_bytes != existing_config_bytes,
            "features": dict(resolved_config.features),
        },
        "warnings": warnings,
        "configurationStatus": "partial" if warnings else "complete",
        "operations": [
            {
                "component": op["component"],
                "action": op["action"],
                "path": str(op["target"]),
            }
            for op in operations
        ],
        "recoveredTransactions": recovered,
    }
    return {
        "options": options,
        "source_root": source_root,
        "paths": paths,
        "resolved_config": resolved_config,
        "operations": operations,
        "result": result,
        "desired_metadata": installation_payload,
    }


def _sdk_warnings_simple(config: config_mod.EngineConfig) -> list[str]:
    warnings: list[str] = []
    if config.sdk.root is None:
        warnings.append("sdk-not-configured")
    else:
        if config.sdk.version_file is None or not config.sdk.version_file.is_file():
            warnings.append("sdk-version-file-missing")
        if config.sdk.documentation is None or not config.sdk.documentation.is_dir():
            warnings.append("documentation-missing")
        if config.sdk.samples is None or not config.sdk.samples.is_dir():
            warnings.append("samples-missing")
    return warnings


def _install_action_name(detection_status: str, changed: bool) -> str:
    if not changed:
        return "unchanged"
    return {
        "clean": "installed",
        "legacy": "migrated-legacy",
        "previous-v2": "upgraded-v2",
        "installed": "updated",
    }.get(detection_status, "installed")


def install(options: InstallOptions) -> dict[str, Any]:
    plan = _plan_install(options)
    result = plan["result"]
    operations = plan["operations"]
    if options.dry_run:
        result = dict(result)
        result["status"] = "preview"
        result["changed"] = bool(operations)
        return result
    recovered = result.get("recoveredTransactions", [])
    if not operations:
        result = dict(result)
        result["status"] = "unchanged"
        result["changed"] = False
        result["backupId"] = None
        return result
    backup_id = _apply_operations(
        backups_dir=plan["paths"].backups_dir,
        operations=operations,
        operation_name="install",
        fault_hook=options.fault_hook,
    )
    result = dict(result)
    result["status"] = result["action"]
    result["changed"] = True
    result["backupId"] = backup_id
    if recovered:
        result["recoveredTransactions"] = recovered
    return result


# ---------------------------------------------------------------------------
# Uninstall and rollback


def _operation_to_delete(target: Path, component: str) -> dict[str, Any]:
    return {
        "component": component,
        "action": "delete",
        "target": str(target),
        "data": None,
        "sha256": None,
    }


def _prune_empty_tree(path: Path) -> bool:
    if not path.is_dir():
        return False
    try:
        children = sorted(path.iterdir(), key=lambda p: len(p.parts), reverse=True)
    except OSError:
        return False
    for child in children:
        if child.is_dir():
            _prune_empty_tree(child)
    try:
        path.rmdir()
        return True
    except OSError:
        return False


def _prune_empty_dirs(start: Path, stop: Path) -> None:
    try:
        current = start.resolve(strict=False)
        stop_resolved = stop.resolve(strict=False)
        if stop_resolved not in current.parents and current != stop_resolved:
            return
        _prune_empty_tree(current)
        current = current.parent
        while current != stop_resolved and stop_resolved in current.parents:
            try:
                current.rmdir()
            except OSError:
                break
            parent = current.parent
            if parent == current:
                break
            current = parent
    except (OSError, ValueError):
        return


def uninstall(options: InstallOptions) -> dict[str, Any]:
    paths = _resolve_install_paths(options)
    if not paths.installation_file.is_file():
        raise EngineError(
            "E_INSTALL_NOT_INSTALLED",
            "no OpenCode MSFS installation manifest was found",
            details={"opencodeConfigDir": str(paths.config_dir), "manifest": str(paths.installation_file)},
            exit_code=1,
        )
    manifest = _read_json_file(paths.installation_file, code="E_INSTALL_MANIFEST_INVALID")
    if not isinstance(manifest, dict) or manifest.get("product") != PRODUCT_NAME:
        raise EngineError(
            "E_INSTALL_MANIFEST_INVALID",
            "installation manifest is malformed or belongs to another product",
            details={"path": str(paths.installation_file)},
            exit_code=1,
        )
    components = _normalize_component_list(options.components, default=("agents", "plugin", "config", "runtime"))
    recovered = [] if options.dry_run else _recover_pending_transactions(paths.backups_dir)
    files = manifest.get("files") if isinstance(manifest.get("files"), list) else []
    operations: list[dict[str, Any]] = []
    removed_paths: list[str] = []
    for rec in files:
        if not isinstance(rec, dict):
            continue
        component = rec.get("component")
        if component not in components:
            continue
        raw_path = rec.get("path")
        if not isinstance(raw_path, str):
            continue
        target = Path(raw_path)
        if target.is_file():
            operations.append(_operation_to_delete(target, str(component)))
            removed_paths.append(str(target))
    created_data = manifest.get("createdDataFiles") if isinstance(manifest.get("createdDataFiles"), list) else []
    if "data" in components:
        data_targets: list[Path] = []
        for raw in created_data:
            if isinstance(raw, str):
                data_targets.append(Path(raw))
        data_root = Path(str((manifest.get("components") or {}).get("data", {}).get("root") or paths.data_dir))
        if data_root.is_dir():
            for item in sorted(data_root.rglob("*")):
                if item.is_file():
                    data_targets.append(item)
        seen_data: set[str] = set()
        for target in data_targets:
            key = str(target)
            if key in seen_data:
                continue
            seen_data.add(key)
            if target.is_file():
                operations.append(_operation_to_delete(target, "data"))
                removed_paths.append(str(target))
    new_manifest = json.loads(json.dumps(manifest))
    new_manifest["files"] = [
        rec for rec in files
        if not (isinstance(rec, dict) and rec.get("component") in components)
    ]
    if "data" in components:
        new_manifest["createdDataFiles"] = []
    if isinstance(new_manifest.get("components"), dict):
        for component in components:
            if component in new_manifest["components"] and component != "data":
                comp = new_manifest["components"][component]
                if isinstance(comp, dict):
                    if component == "agents":
                        comp["files"] = []
                    elif component == "plugin":
                        comp["files"] = []
                    elif component == "runtime":
                        comp["files"] = []
                        comp["linked"] = False
                    elif component == "config":
                        comp["present"] = False
            elif component == "data" and component in new_manifest["components"]:
                new_manifest["components"][component]["removed"] = True
    desired_metadata = _json_bytes(new_manifest)
    existing_metadata = paths.installation_file.read_bytes()
    if existing_metadata != desired_metadata:
        operations.append(
            {
                "component": "metadata",
                "action": "update",
                "target": str(paths.installation_file),
                "data": desired_metadata,
                "sha256": _sha256(desired_metadata),
                "metadata": True,
            }
        )
    operations.sort(key=lambda op: (1 if op.get("metadata") else 0, str(op["target"])))
    result = {
        "status": "preview" if options.dry_run else ("uninstalled" if operations else "unchanged"),
        "changed": bool(operations),
        "components": components,
        "removed": removed_paths,
        "preserved": {
            "userData": "data" not in components,
            "foreignAgents": True,
            "opencodeConfig": True,
        },
        "operations": [
            {
                "component": op["component"],
                "action": op["action"],
                "path": str(op["target"]),
            }
            for op in operations
        ],
        "warnings": [
            "user cache/state preserved by default; use --component data for explicit destructive removal",
        ]
        if "data" not in components
        else [],
        "recoveredTransactions": recovered,
    }
    if options.dry_run:
        result["backupId"] = None
        return result
    if not operations:
        result["backupId"] = None
        return result
    backup_id = _apply_operations(
        backups_dir=paths.backups_dir,
        operations=operations,
        operation_name="uninstall",
        fault_hook=options.fault_hook,
    )
    if "plugin" in components:
        _prune_empty_dirs(paths.plugin_dir, paths.config_dir)
    if "agents" in components:
        _prune_empty_dirs(paths.agents_dir, paths.config_dir)
    if "runtime" in components:
        _prune_empty_dirs(paths.runtime_dir, paths.central_dir)
    if "data" in components:
        _prune_empty_dirs(paths.data_dir, paths.central_dir)
    result["backupId"] = backup_id
    return result


def rollback(options: InstallOptions) -> dict[str, Any]:
    paths = _resolve_install_paths(options)
    if not options.dry_run:
        recovered = _recover_pending_transactions(paths.backups_dir)
    else:
        recovered = []
    candidates: list[tuple[int, Path]] = []
    if paths.backups_dir.is_dir():
        for child in paths.backups_dir.iterdir():
            match = re.match(r"^bk_(\d+)$", child.name)
            if match and child.is_dir():
                candidates.append((int(match.group(1)), child))
    selected: tuple[int, Path] | None = None
    if options.backup_id:
        target = paths.backups_dir / options.backup_id
        if not target.is_dir():
            raise EngineError(
                "E_INSTALL_BACKUP_NOT_FOUND",
                "requested backup transaction was not found",
                details={"backupId": options.backup_id, "backupsDir": str(paths.backups_dir)},
                exit_code=1,
            )
        selected = (0, target)
    else:
        for item in sorted(candidates, reverse=True):
            tx = _read_transaction(item[1])
            if tx and tx.get("status") == "committed":
                selected = item
                break
    if selected is None:
        raise EngineError(
            "E_INSTALL_BACKUP_NOT_FOUND",
            "no committed installation transaction is available to roll back",
            details={"backupsDir": str(paths.backups_dir)},
            exit_code=1,
        )
    backup_dir = selected[1]
    tx = _read_transaction(backup_dir)
    if not tx or not isinstance(tx.get("entries"), list):
        raise EngineError(
            "E_INSTALL_BACKUP_CORRUPT",
            "backup transaction metadata is invalid",
            details={"backupId": backup_dir.name},
            exit_code=1,
        )
    if tx.get("status") == "rolled_back":
        return {
            "status": "unchanged",
            "backupId": backup_dir.name,
            "changed": False,
            "restored": [],
            "recoveredTransactions": recovered,
        }
    entries = tx["entries"]
    preview = [
        {"target": entry.get("target"), "restore": "previous" if entry.get("existed") else "remove"}
        for entry in entries
    ]
    if options.dry_run:
        return {
            "status": "preview",
            "backupId": backup_dir.name,
            "changed": True,
            "entries": preview,
            "recoveredTransactions": recovered,
        }
    restored, preserved = _restore_entries(backup_dir, entries)
    tx["status"] = "rolled_back"
    _atomic_write(backup_dir / "transaction.json", _json_bytes(tx))
    return {
        "status": "rolled_back",
        "backupId": backup_dir.name,
        "changed": True,
        "restored": restored,
        "preserved": preserved,
        "recoveredTransactions": recovered,
    }


# ---------------------------------------------------------------------------
# Health check and diagnostics


@dataclass
class AgentFrontmatter:
    fields: dict[str, Any]
    body: str


def _unquote(value: str) -> str:
    value = value.strip()
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    if value.startswith('"') and value.endswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    return value


def parse_agent_frontmatter(path: Path) -> AgentFrontmatter:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "missing opening frontmatter delimiter", details={"path": str(path)}, exit_code=1)
    end = text.find("\n---\n", 4)
    if end < 0:
        raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "missing closing frontmatter delimiter", details={"path": str(path)}, exit_code=1)
    header = text[4:end].splitlines()
    body = text[end + 5 :]
    fields: dict[str, Any] = {}
    permissions: list[dict[str, str]] = []
    index = 0
    while index < len(header):
        line = header[index]
        if not line.strip() or line.strip().startswith("#"):
            index += 1
            continue
        if line.startswith("  "):
            raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "unexpected indented frontmatter line", details={"path": str(path), "line": line}, exit_code=1)
        key, sep, raw_value = line.partition(":")
        if not sep:
            raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "invalid frontmatter line", details={"path": str(path), "line": line}, exit_code=1)
        key = key.strip()
        raw_value = raw_value.strip()
        if key == "permissions":
            if raw_value:
                raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "permissions must be a block list", details={"path": str(path)}, exit_code=1)
            index += 1
            current: dict[str, str] | None = None
            while index < len(header) and (
                header[index].startswith("  ")
                or header[index].strip().startswith("#")
                or not header[index].strip()
            ):
                item_line = header[index]
                if not item_line.strip() or item_line.strip().startswith("#"):
                    index += 1
                    continue
                if item_line.startswith("  - "):
                    if current is not None:
                        permissions.append(current)
                    current = {}
                    item_key, item_sep, item_value = item_line[4:].partition(":")
                    if not item_sep:
                        raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "invalid permission entry", details={"path": str(path), "line": item_line}, exit_code=1)
                    current[item_key.strip()] = _unquote(item_value)
                elif item_line.startswith("    ") and current is not None:
                    sub_key, sub_sep, sub_value = item_line.strip().partition(":")
                    if not sub_sep:
                        raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "invalid permission field", details={"path": str(path), "line": item_line}, exit_code=1)
                    current[sub_key.strip()] = _unquote(sub_value)
                else:
                    raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "invalid permission line", details={"path": str(path), "line": item_line}, exit_code=1)
                index += 1
            if current is not None:
                permissions.append(current)
            fields["permissions"] = permissions
            continue
        if key in fields:
            raise EngineError("E_INSTALL_AGENT_FRONTMATTER", f"duplicate frontmatter key {key}", details={"path": str(path)}, exit_code=1)
        fields[key] = _unquote(raw_value)
        index += 1
    if "steps" in fields:
        try:
            fields["steps"] = int(fields["steps"])
        except (TypeError, ValueError) as exc:
            raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "steps must be an integer", details={"path": str(path)}, exit_code=1) from exc
    if not body.strip():
        raise EngineError("E_INSTALL_AGENT_FRONTMATTER", "agent prompt body is empty", details={"path": str(path)}, exit_code=1)
    return AgentFrontmatter(fields=fields, body=body)


def _last_effect(permissions: Sequence[Mapping[str, str]], action: str, resource: str) -> str:
    import fnmatch

    effect = "allow"
    for rule in permissions:
        if fnmatch.fnmatchcase(action, str(rule.get("action", ""))) and fnmatch.fnmatchcase(
            resource, str(rule.get("resource", ""))
        ):
            effect = str(rule.get("effect", "allow"))
    return effect


def _check_agents(
    paths: InstallPaths,
    *,
    runtime_root: Path | None,
    expected_profiles: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    present: list[str] = []
    errors: list[dict[str, Any]] = []
    profiles = (expected_profiles or tooling.permission_profiles())["roles"]
    policy_by_action = dict(tooling.CAPABILITY_POLICY)
    expected_roles = {role: filename for filename, role in AGENT_FILES.items()}
    for filename, role in AGENT_FILES.items():
        path = paths.agents_dir / filename
        if not path.is_file():
            errors.append({"code": "agent-missing", "path": str(path), "role": role})
            present.append(f"{filename}:missing")
            continue
        try:
            parsed = parse_agent_frontmatter(path)
            text = path.read_text(encoding="utf-8")
        except EngineError as exc:
            errors.append({"code": "agent-frontmatter-invalid", "path": str(path), "role": role, "message": exc.message})
            present.append(f"{filename}:invalid")
            continue
        fields = parsed.fields
        expected_mode = "primary" if role == "orchestrator" else "subagent"
        if fields.get("mode") != expected_mode:
            errors.append({"code": "agent-mode-mismatch", "path": str(path), "role": role, "expected": expected_mode, "actual": fields.get("mode")})
        if not str(fields.get("description", "")).strip():
            errors.append({"code": "agent-description-missing", "path": str(path), "role": role})
        steps = fields.get("steps")
        if not isinstance(steps, int) or isinstance(steps, bool) or steps <= 0:
            errors.append({"code": "agent-steps-invalid", "path": str(path), "role": role})
        for forbidden in ("model", "provider", "reasoning"):
            if forbidden in fields:
                errors.append({"code": "agent-hardcoded-field", "path": str(path), "role": role, "field": forbidden})
        lowered = text.lower()
        for token in _FORBIDDEN_MODEL_TOKENS:
            if token in lowered:
                errors.append({"code": "agent-hardcoded-model", "path": str(path), "role": role, "token": token})
        if "{{REPO}}" in text or "{{SDK}}" in text or "{{STAGING}}" in text:
            errors.append({"code": "agent-unresolved-placeholder", "path": str(path), "role": role})
        permissions = fields.get("permissions")
        if not isinstance(permissions, list) or not permissions:
            errors.append({"code": "agent-permissions-invalid", "path": str(path), "role": role})
            continue
        for rule in permissions:
            if set(rule) != {"action", "resource", "effect"}:
                errors.append({"code": "agent-permission-rule-invalid", "path": str(path), "role": role, "rule": rule})
                break
            action = str(rule.get("action", ""))
            if action not in tooling.CAPABILITY_POLICY and action not in {
                "read", "glob", "grep", "edit", "write", "patch", "shell", "webfetch", "websearch",
                "question", "subagent", "external_directory", "execute", "skill", "task", "browser",
            }:
                errors.append({"code": "agent-permission-action-unknown", "path": str(path), "role": role, "action": action})
            if rule.get("effect") not in ("allow", "deny", "ask"):
                errors.append({"code": "agent-permission-effect-invalid", "path": str(path), "role": role, "rule": rule})
        plugin_rules = [rule for rule in permissions if str(rule.get("action", "")).startswith("msfs_")]
        if role != "triage":
            expected_rules = profiles[role]["permissionRules"]
            if len(plugin_rules) != len(expected_rules) or any(
                (a.get("action"), a.get("resource"), a.get("effect"))
                != (e["action"], e["resource"], e["effect"])
                for a, e in zip(plugin_rules, expected_rules)
            ):
                errors.append(
                    {
                        "code": "agent-plugin-permissions-mismatch",
                        "path": str(path),
                        "role": role,
                        "actualCount": len(plugin_rules),
                        "expectedCount": len(expected_rules),
                    }
                )
        else:
            if plugin_rules:
                errors.append({"code": "agent-triage-plugin-rules", "path": str(path), "role": role})
            actual_hash = _sha256(path.read_bytes())
            expected_hash = TRIAGE_SHA256
            if runtime_root is not None:
                triage_src = runtime_root / "custom agent" / "triage-dump.md"
                if triage_src.is_file():
                    expected_hash = _sha256(triage_src.read_bytes())
            if actual_hash != expected_hash:
                errors.append({"code": "agent-triage-modified", "path": str(path), "role": role})
        if role == "orchestrator":
            for action, resource in (
                ("execute", "*"), ("edit", "*"), ("shell", "**"), ("webfetch", "*"), ("websearch", "*"), ("external_directory", "*"),
            ):
                if _last_effect(permissions, action, resource) != "deny":
                    errors.append({"code": "agent-orchestrator-permission-boundary", "path": str(path), "action": action, "resource": resource})
            root_subagent_allows = {
                str(rule.get("resource"))
                for rule in permissions
                if rule.get("action") == "subagent" and rule.get("effect") == "allow"
            }
            if root_subagent_allows != {"msfs-cache-updater", "plan-msfs", "MSFS-Research-SubAgent", "general"}:
                errors.append({"code": "agent-orchestrator-delegate-unexpected", "path": str(path), "allowRules": sorted(root_subagent_allows)})
            for delegate in ("msfs-cache-updater", "plan-msfs", "MSFS-Research-SubAgent", "general"):
                if _last_effect(permissions, "subagent", delegate) != "allow":
                    errors.append({"code": "agent-orchestrator-delegate-missing", "path": str(path), "delegate": delegate})
            for delegate in ("MSFS-Cache-Writer-Subagent", "triage-dump", "build", "MSFS-Source-Scout"):
                if _last_effect(permissions, "subagent", delegate) != "deny":
                    errors.append({"code": "agent-orchestrator-delegate-unexpected", "path": str(path), "delegate": delegate})
        if role == "research":
            research_subagent_allows = {
                str(rule.get("resource"))
                for rule in permissions
                if rule.get("action") == "subagent" and rule.get("effect") == "allow"
            }
            if research_subagent_allows != {"MSFS-Source-Scout"}:
                errors.append({"code": "agent-research-delegate-unexpected", "path": str(path), "allowRules": sorted(research_subagent_allows)})
            if _last_effect(permissions, "subagent", "MSFS-Source-Scout") != "allow":
                errors.append({"code": "agent-research-delegate-missing", "path": str(path), "delegate": "MSFS-Source-Scout"})
            for delegate in (
                "OpenCode MSFS", "msfs-cache-updater", "MSFS-Cache-Writer-Subagent", "plan-msfs",
                "triage-dump", "general", "MSFS-Research-SubAgent", "*",
            ):
                if _last_effect(permissions, "subagent", delegate) != "deny":
                    errors.append({"code": "agent-research-delegate-unexpected", "path": str(path), "delegate": delegate})
        present.append(filename)
    if errors:
        issues.extend(
            {"code": item.get("code", "agent-invalid"), "component": "agents", "details": item}
            for item in errors
        )
    return (
        {
            "status": "error" if errors else "ok",
            "path": str(paths.agents_dir),
            "expected": len(AGENT_FILES),
            "installed": len([name for name in AGENT_FILES if (paths.agents_dir / name).is_file()]),
            "issues": errors,
        },
        issues,
    )


def _check_plugin(
    paths: InstallPaths,
    *,
    manifest: Mapping[str, Any],
    runtime_root: Path,
    expected_profiles: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    plugin = paths.plugin_dir
    if not plugin.is_dir():
        errors.append({"code": "plugin-dir-missing", "path": str(plugin)})
    for rel in PLUGIN_REQUIRED_FILES:
        if not (plugin / rel).is_file():
            errors.append({"code": "plugin-file-missing", "path": str(plugin / rel)})
    pointer = plugin / "install.json"
    pointer_status = "missing"
    pointer_data: dict[str, Any] | None = None
    if pointer.is_file():
        try:
            raw = json.loads(pointer.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                pointer_data = raw
                pointer_status = "ok"
        except (OSError, json.JSONDecodeError) as exc:
            errors.append({"code": "plugin-install-pointer-invalid", "path": str(pointer), "reason": str(exc)})
            pointer_status = "invalid"
    if pointer_data is not None:
        expected_engine = str(runtime_root)
        expected_config = str(manifest.get("engineConfigPath") or paths.engine_config)
        expected_python = str((manifest.get("python") or {}).get("path") or "") if isinstance(manifest.get("python"), dict) else ""
        if pointer_data.get("engineRoot") != expected_engine:
            errors.append({"code": "plugin-install-pointer-engine-mismatch", "expected": expected_engine, "actual": pointer_data.get("engineRoot")})
        if pointer_data.get("engineConfig") != expected_config:
            errors.append({"code": "plugin-install-pointer-config-mismatch", "expected": expected_config, "actual": pointer_data.get("engineConfig")})
        if expected_python and pointer_data.get("python") != expected_python:
            errors.append({"code": "plugin-install-pointer-python-mismatch", "expected": expected_python, "actual": pointer_data.get("python")})
    try:
        package = json.loads((plugin / "package.json").read_text(encoding="utf-8"))
        if package.get("name") != PRODUCT_SLUG or package.get("type") != "module":
            errors.append({"code": "plugin-package-invalid", "path": str(plugin / "package.json")})
        exports = package.get("exports")
        if not isinstance(exports, dict) or not isinstance(exports.get("."), str) or not (plugin / exports["."]).is_file():
            errors.append({"code": "plugin-entrypoint-invalid", "path": str(plugin / "package.json")})
    except (OSError, json.JSONDecodeError) as exc:
        errors.append({"code": "plugin-package-invalid", "path": str(plugin / "package.json"), "reason": str(exc)})
    try:
        profiles_path = plugin / "permission-profiles.json"
        if profiles_path.is_file():
            profiles = json.loads(profiles_path.read_text(encoding="utf-8"))
            if profiles != expected_profiles:
                errors.append({"code": "plugin-permission-profiles-mismatch", "path": str(profiles_path)})
    except (OSError, json.JSONDecodeError) as exc:
        errors.append({"code": "plugin-permission-profiles-invalid", "path": str(plugin / "permission-profiles.json"), "reason": str(exc)})
    issues = [
        {"code": item.get("code", "plugin-invalid"), "component": "plugin", "details": item}
        for item in errors
    ]
    return (
        {
            "status": "error" if errors else "ok",
            "path": str(plugin),
            "pointer": pointer_status,
            "filesPresent": sorted(p.name for p in plugin.iterdir()) if plugin.is_dir() else [],
        },
        issues,
    )


def _check_engine(
    manifest: Mapping[str, Any],
    paths: InstallPaths,
    config_obj: config_mod.EngineConfig | None,
    *,
    runtime_root: Path,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    engine_version: Any = None
    python_info = manifest.get("python") if isinstance(manifest.get("python"), dict) else {}
    python_path = str(python_info.get("path") or "")
    if not runtime_root.is_dir():
        errors.append({"code": "engine-root-missing", "path": str(runtime_root)})
    elif not (runtime_root / "msfs_engine" / "__init__.py").is_file():
        errors.append({"code": "engine-package-missing", "path": str(runtime_root / "msfs_engine")})
    if not python_path:
        errors.append({"code": "engine-python-missing"})
    if runtime_root.is_dir() and python_path:
        try:
            proc = subprocess.run(
                [python_path, "-B", "-m", "msfs_engine", "version"],
                cwd=str(runtime_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=15,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
            if proc.returncode != 0:
                errors.append({"code": "engine-unreachable", "python": python_path, "exitCode": proc.returncode, "stderr": proc.stderr.strip()[:300]})
            else:
                payload = json.loads(proc.stdout)
                if not payload.get("ok") or payload.get("engine", {}).get("name") != "msfs_engine":
                    errors.append({"code": "engine-unexpected-response"})
                else:
                    engine_version = payload.get("engine", {}).get("version")
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            errors.append({"code": "engine-unreachable", "python": python_path, "reason": str(exc)})
    issues = [
        {"code": item.get("code", "engine-invalid"), "component": "engine", "details": item}
        for item in errors
    ]
    return (
        {
            "status": "error" if errors else "ok",
            "root": str(runtime_root),
            "python": python_path or None,
            "version": engine_version,
            "configReachable": config_obj is not None,
        },
        issues,
    )


def _installed_runtime_profiles(
    runtime_root: Path,
    python_path: str,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        proc = subprocess.run(
            [
                python_path,
                "-B",
                "-c",
                "import json; from msfs_engine import tooling; print(json.dumps(tooling.permission_profiles()))",
            ],
            cwd=str(runtime_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        if proc.returncode != 0:
            return None, proc.stderr.strip()[:300] or f"exit {proc.returncode}"
        payload = json.loads(proc.stdout)
        if not isinstance(payload, dict) or not isinstance(payload.get("roles"), dict):
            return None, "malformed permission profiles"
        return payload, None
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return None, str(exc)


def _check_manifest_consistency(manifest: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    mutable_config: list[str] = []
    files = manifest.get("files")
    if not isinstance(files, list):
        errors.append({"code": "manifest-files-invalid"})
    else:
        for rec in files:
            if not isinstance(rec, dict) or not isinstance(rec.get("path"), str):
                errors.append({"code": "manifest-file-record-invalid"})
                continue
            target = Path(rec["path"])
            if not target.is_file():
                errors.append({"code": "installed-file-missing", "path": str(target), "component": rec.get("component")})
                continue
            if rec.get("component") == "config":
                # User configuration is mutable: schema, path coherence and
                # preconditions are checked by the config/health sections; a
                # legitimate feature-flag edit must not look like runtime tamper.
                mutable_config.append(str(target))
                continue
            if _sha256(target.read_bytes()) != rec.get("sha256"):
                errors.append({"code": "installed-file-mismatch", "path": str(target), "component": rec.get("component")})
    for item in errors:
        issues.append({"code": item.get("code", "manifest-inconsistent"), "component": "consistency", "details": item})
    return (
        {
            "status": "error" if errors else "ok",
            "filesChecked": len(files) if isinstance(files, list) else 0,
            "mutableConfig": sorted(set(mutable_config)),
            "issues": errors,
        },
        issues,
    )


def _check_cache_and_sdk(
    config_obj: config_mod.EngineConfig | None,
    source_root: Path | None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], list[str]]:
    blocking: list[dict[str, Any]] = []
    warnings: list[str] = []
    if config_obj is None:
        cache_report = {"status": "error", "path": None, "valid": False}
        sdk_report = {"status": "error", "root": None}
        blocking.append({"code": "config-unavailable", "component": "config"})
        return cache_report, sdk_report, blocking, warnings
    cache_path = config_obj.paths.cache
    cache_report: dict[str, Any] = {"status": "missing", "path": str(cache_path), "valid": False}
    if not cache_path.is_file():
        blocking.append({"code": "cache-missing", "component": "cache", "path": str(cache_path)})
    else:
        try:
            guide = None
            legacy = None
            if source_root is not None:
                g = source_root / "utilities" / "MSFS2024_informations.guide.json"
                r = source_root / "msfs_engine" / "data" / "legacy_registry.json"
                if g.is_file():
                    guide = g
                if r.is_file():
                    legacy = r
            report = validation.validate_cache_file(cache_path, guide_path=guide, legacy_registry_path=legacy)
            if report.get("ok"):
                cache_report = {
                    "status": "ok",
                    "path": str(cache_path),
                    "valid": True,
                    "entries": report.get("counts", {}).get("entries"),
                    "categories": report.get("counts", {}).get("categories"),
                    "counts": report.get("counts", {}),
                }
            else:
                cache_report = {
                    "status": "error",
                    "path": str(cache_path),
                    "valid": False,
                    "errors": report.get("errors", [])[:10],
                }
                blocking.append({"code": "cache-invalid", "component": "cache", "path": str(cache_path)})
        except Exception as exc:
            cache_report = {"status": "error", "path": str(cache_path), "valid": False, "message": str(exc)}
            blocking.append({"code": "cache-invalid", "component": "cache", "path": str(cache_path)})
    sdk = config_obj.sdk
    resources: dict[str, Any] = {}
    if sdk.root is None and sdk.documentation is None and sdk.samples is None:
        sdk_report = {
            "status": "missing",
            "root": None,
            "documentation": None,
            "samples": None,
            "resources": {"sdkRoot": False, "documentation": False, "samples": False, "versionFile": False},
        }
        warnings.append("sdk-not-configured")
    else:
        if sdk.root is not None and not sdk.root.is_dir():
            sdk_report = {
                "status": "error",
                "root": str(sdk.root),
                "documentation": str(sdk.documentation) if sdk.documentation else None,
                "samples": str(sdk.samples) if sdk.samples else None,
                "resources": {"sdkRoot": False},
            }
            blocking.append({"code": "sdk-root-missing", "component": "sdk", "path": str(sdk.root)})
        else:
            doc_ok = bool(sdk.documentation is not None and sdk.documentation.is_dir())
            samples_ok = bool(sdk.samples is not None and sdk.samples.is_dir())
            version_ok = bool(sdk.version_file is not None and sdk.version_file.is_file())
            resources = {
                "sdkRoot": bool(sdk.root is not None and sdk.root.is_dir()),
                "documentation": doc_ok,
                "documentationPublic": bool(sdk.documentation is not None and (sdk.documentation / "public").is_dir()),
                "samples": samples_ok,
                "versionFile": version_ok,
                "documentationVersionFile": bool(
                    sdk.documentation_version_file is not None and sdk.documentation_version_file.is_file()
                ),
            }
            if not doc_ok:
                warnings.append("documentation-missing")
            if not samples_ok:
                warnings.append("samples-missing")
            if not version_ok:
                warnings.append("sdk-version-file-missing")
            status = "ok" if (doc_ok and samples_ok and version_ok) else "partial"
            sdk_report = {
                "status": status,
                "root": str(sdk.root) if sdk.root is not None else None,
                "winePrefix": str(sdk.wine_prefix) if sdk.wine_prefix is not None else None,
                "documentation": str(sdk.documentation) if sdk.documentation is not None else None,
                "samples": str(sdk.samples) if sdk.samples is not None else None,
                "versionFile": str(sdk.version_file) if sdk.version_file is not None else None,
                "resources": resources,
            }
    return cache_report, sdk_report, blocking, warnings


def health_check(options: InstallOptions) -> dict[str, Any]:
    paths = _resolve_install_paths(options)
    blocking: list[dict[str, Any]] = []
    warnings: list[str] = []
    manifest: dict[str, Any] = {}
    manifest_status = "missing"
    if not paths.installation_file.is_file():
        blocking.append({"code": "installation-manifest-missing", "component": "config", "path": str(paths.installation_file)})
    else:
        try:
            raw = _read_json_file(paths.installation_file, code="E_INSTALL_MANIFEST_INVALID")
            if isinstance(raw, dict) and raw.get("manifestVersion") == MANIFEST_VERSION and raw.get("product") == PRODUCT_NAME:
                manifest = raw
                manifest_status = "ok"
            else:
                blocking.append({"code": "installation-manifest-invalid", "component": "config", "path": str(paths.installation_file)})
                manifest_status = "invalid"
        except EngineError as exc:
            blocking.append({"code": "installation-manifest-invalid", "component": "config", "path": str(paths.installation_file), "message": exc.message})
            manifest_status = "invalid"
    config_obj: config_mod.EngineConfig | None = None
    config_error: str | None = None
    if not paths.engine_config.is_file():
        blocking.append({"code": "config-missing", "component": "config", "path": str(paths.engine_config)})
    else:
        try:
            config_obj = config_mod.load_config(paths.engine_config, env={})
        except ConfigError as exc:
            config_error = f"{exc.code}: {exc.message}"
            blocking.append({"code": "config-invalid", "component": "config", "path": str(paths.engine_config), "message": config_error})
    mode = str(manifest.get("mode") or "development") if manifest_status == "ok" else "unknown"
    runtime_info = manifest.get("runtime") if isinstance(manifest.get("runtime"), dict) else {}
    source_root = Path(str(manifest.get("sourceRoot"))) if manifest.get("sourceRoot") else None
    runtime_raw = runtime_info.get("engineRoot") or runtime_info.get("path")
    if not runtime_raw and isinstance(manifest.get("components"), dict):
        comp_runtime = manifest["components"].get("runtime")
        if isinstance(comp_runtime, dict):
            runtime_raw = comp_runtime.get("engineRoot") or comp_runtime.get("path")
    if not runtime_raw and manifest_status == "ok" and mode == "standard":
        runtime_raw = str(paths.runtime_dir)
    if not runtime_raw and manifest_status == "ok":
        runtime_raw = manifest.get("sourceRoot")
    runtime_root: Path | None = Path(str(runtime_raw)) if runtime_raw else (paths.runtime_dir if manifest_status == "ok" else None)

    runtime_errors: list[dict[str, Any]] = []
    required_resources: dict[str, bool] = {}
    if manifest_status == "ok":
        if runtime_root is None or not runtime_root.is_dir():
            runtime_errors.append({"code": "runtime-root-missing", "path": str(runtime_root)})
        else:
            for rel in RUNTIME_REQUIRED_FILES:
                ok = (runtime_root / rel).is_file()
                required_resources[rel] = ok
                if not ok:
                    runtime_errors.append({"code": "runtime-resource-missing", "path": str(runtime_root / rel)})
    for item in runtime_errors:
        blocking.append({"code": item["code"], "component": "runtime", "path": item.get("path")})
    runtime_report = {
        "status": "error" if runtime_errors or manifest_status != "ok" else "ok",
        "path": str(runtime_root) if runtime_root is not None else None,
        "engineRoot": str(runtime_root) if runtime_root is not None else None,
        "mode": mode,
        "linked": mode == "development",
        "version": runtime_info.get("version"),
        "milestone": runtime_info.get("milestone"),
        "sourceOrigin": str(source_root) if source_root is not None else None,
        "sourceOriginExists": bool(source_root is not None and source_root.is_dir()),
        "requiredResources": required_resources,
    }
    consistency_report: dict[str, Any] = {"status": "missing", "filesChecked": 0, "issues": []}
    if manifest_status == "ok":
        consistency_report, consistency_issues = _check_manifest_consistency(manifest)
        blocking.extend(consistency_issues)
    expected_profiles: Mapping[str, Any] | None = None
    runtime_profiles_error: str | None = None
    if manifest_status == "ok" and runtime_root is not None and runtime_root.is_dir():
        python_info = manifest.get("python") if isinstance(manifest.get("python"), dict) else {}
        python_path = str(python_info.get("path") or "")
        if python_path:
            expected_profiles, runtime_profiles_error = _installed_runtime_profiles(runtime_root, python_path)
            if expected_profiles is None:
                blocking.append(
                    {
                        "code": "runtime-permissions-query-failed",
                        "component": "runtime",
                        "path": str(runtime_root),
                        "message": runtime_profiles_error,
                    }
                )
    profiles_for_checks = expected_profiles if expected_profiles is not None else tooling.permission_profiles()
    engine_report, engine_issues = (
        _check_engine(manifest, paths, config_obj, runtime_root=runtime_root or paths.runtime_dir)
        if manifest_status == "ok"
        else (
            {"status": "error", "root": None, "python": None, "configReachable": config_obj is not None},
            [],
        )
    )
    blocking.extend(engine_issues)
    if (
        manifest_status == "ok"
        and runtime_report.get("version") is not None
        and engine_report.get("version") is not None
        and str(runtime_report["version"]) != str(engine_report["version"])
    ):
        blocking.append(
            {
                "code": "runtime-version-mismatch",
                "component": "runtime",
                "manifestVersion": runtime_report["version"],
                "engineVersion": engine_report["version"],
            }
        )
        runtime_report["status"] = "error"
    plugin_report, plugin_issues = _check_plugin(
        paths,
        manifest=manifest,
        runtime_root=runtime_root or paths.runtime_dir,
        expected_profiles=profiles_for_checks,
    )
    blocking.extend(plugin_issues)
    agents_report, agent_issues = _check_agents(
        paths,
        runtime_root=runtime_root,
        expected_profiles=profiles_for_checks,
    )
    blocking.extend(agent_issues)
    cache_report, sdk_report, cache_issues, sdk_warnings = _check_cache_and_sdk(config_obj, runtime_root)
    blocking.extend(cache_issues)
    warnings.extend(sdk_warnings)
    cli_info = manifest.get("opencodeCli") if isinstance(manifest.get("opencodeCli"), dict) else None
    cli_report: dict[str, Any] = {"status": "missing", "path": None, "version": None}
    if cli_info and cli_info.get("path"):
        try:
            probed = probe_opencode_cli(str(cli_info["path"]), env=_env(options))
            cli_report = {"status": "ok", "path": probed["path"], "version": probed["version"]}
        except EngineError as exc:
            blocking.append({"code": "opencode-cli-unavailable", "component": "opencode", "message": exc.message, "path": cli_info.get("path")})
            cli_report = {"status": "error", "path": cli_info.get("path"), "message": exc.message}
    else:
        blocking.append({"code": "opencode-cli-not-recorded", "component": "opencode"})
    if manifest_status == "ok" and isinstance(manifest.get("files"), list):
        installed_product = [
            rec
            for rec in manifest["files"]
            if isinstance(rec, dict) and rec.get("component") in ("agents", "plugin", "config", "runtime")
        ]
        if not installed_product:
            warnings.append("installation-components-absent")
    hardcoding_issues = [
        item
        for item in agent_issues
        if item["code"] in ("agent-hardcoded-model", "agent-hardcoded-field")
    ]
    permission_issues = [
        item
        for item in agent_issues
        if item["code"]
        in (
            "agent-permission-rule-invalid",
            "agent-permission-action-unknown",
            "agent-permission-effect-invalid",
            "agent-plugin-permissions-mismatch",
            "agent-orchestrator-permission-boundary",
            "agent-orchestrator-delegate-missing",
            "agent-orchestrator-delegate-unexpected",
            "agent-research-delegate-missing",
            "agent-research-delegate-unexpected",
            "agent-triage-plugin-rules",
        )
    ]
    status = "error" if blocking else ("partial" if warnings else "healthy")
    components = {
        "manifest": {"status": manifest_status, "path": str(paths.installation_file), "mode": mode},
        "consistency": consistency_report,
        "config": {
            "status": "ok" if config_obj is not None else ("invalid" if config_error else "missing"),
            "path": str(paths.engine_config),
            "error": config_error,
            "features": dict(config_obj.features) if config_obj is not None else None,
        },
        "runtime": runtime_report,
        "engine": engine_report,
        "plugin": plugin_report,
        "agents": agents_report,
        "cache": cache_report,
        "sdk": sdk_report,
        "opencode": {"status": cli_report["status"], "opencodeCli": cli_report},
        "permissions": {"status": "error" if permission_issues else "ok", "issues": permission_issues},
        "hardcoding": {"status": "error" if hardcoding_issues else "ok", "issues": hardcoding_issues},
    }
    return {
        "ok": not blocking,
        "status": status,
        "blocking": blocking,
        "warnings": sorted(set(warnings)),
        "components": components,
        "paths": paths.to_dict(),
    }


# ---------------------------------------------------------------------------
# Interactive setup (simple text UI; no third-party UI dependency)


def interactive_install(
    options: InstallOptions,
    *,
    prompt_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] | None = None,
    check_tty: bool = True,
) -> dict[str, Any]:
    if check_tty and not sys.stdin.isatty():
        raise EngineError(
            "E_INSTALL_NONINTERACTIVE",
            "--interactive requires a terminal on stdin; use explicit flags for non-interactive installation",
            exit_code=1,
        )
    emit = output_fn or (lambda text: print(text, file=sys.stderr))
    source_root = _resolve_source_root(options)
    env = _env(options)
    home = _home(options)
    platform_name = _platform(options)
    default_config_dir = _default_opencode_config_dir(options)
    emit("OpenCode MSFS installer (interactive setup)")
    emit(f"Source checkout: {source_root}")
    config_raw = prompt_fn(f"OpenCode config directory [{default_config_dir}]: ").strip()
    config_dir = _resolve_native(config_raw) if config_raw else default_config_dir
    opts = dataclasses.replace(options, opencode_config_dir=config_dir, interactive=False)

    candidates = find_opencode_cli_candidates(opts, env=env, home=home, platform_name=platform_name)
    if not candidates:
        explicit = prompt_fn("OpenCode V2 CLI path (required): ").strip()
        if not explicit:
            raise EngineError("E_INSTALL_OPENCODE_NOT_FOUND", "OpenCode V2 CLI path is required", exit_code=1)
        cli_choice = explicit
    elif len(candidates) == 1:
        cli_raw = prompt_fn(f"OpenCode CLI [{candidates[0]['path']}]: ").strip()
        cli_choice = cli_raw or candidates[0]["path"]
    else:
        for idx, cand in enumerate(candidates, 1):
            emit(f"  {idx}. {cand['path']} ({cand['version']})")
        selection = prompt_fn("Select OpenCode CLI number or path: ").strip()
        if selection.isdigit() and 1 <= int(selection) <= len(candidates):
            cli_choice = candidates[int(selection) - 1]["path"]
        else:
            cli_choice = selection
    if not cli_choice:
        raise EngineError("E_INSTALL_OPENCODE_NOT_FOUND", "OpenCode V2 CLI path is required", exit_code=1)
    opts = dataclasses.replace(opts, opencode_cli=cli_choice)
    probe_opencode_cli(cli_choice, env=env)

    python_raw = prompt_fn(f"Python interpreter [{sys.executable}]: ").strip()
    opts = dataclasses.replace(opts, python=python_raw or sys.executable)
    probe_python(opts.python, env=env)

    sdk_candidates = detect_sdk_candidates(opts)
    if sdk_candidates:
        for idx, cand in enumerate(sdk_candidates, 1):
            emit(f"  SDK {idx}: {cand['root']} ({cand['source']})")
        sdk_prompt = (
            f"Select SDK number, enter another path, or leave empty to "
            f"{'use 1' if len(sdk_candidates) == 1 else 'skip'}: "
        )
    else:
        sdk_prompt = "SDK root path (leave empty to skip SDK configuration): "
    sdk_raw = prompt_fn(sdk_prompt).strip()
    chosen_sdk: dict[str, Any] | None = None
    if sdk_raw:
        if sdk_raw.isdigit() and 1 <= int(sdk_raw) <= len(sdk_candidates):
            chosen_sdk = sdk_candidates[int(sdk_raw) - 1]
        else:
            opts = dataclasses.replace(opts, sdk_root=sdk_raw)
    elif len(sdk_candidates) == 1:
        chosen_sdk = sdk_candidates[0]
    if chosen_sdk is not None:
        opts = dataclasses.replace(
            opts,
            sdk_root=str(chosen_sdk["root"]),
            wine_prefix=chosen_sdk.get("wine_prefix") or opts.wine_prefix,
        )
    if opts.sdk_root and _WINDOWS_DRIVE_RE.match(str(opts.sdk_root)) and platform_name != "nt" and not opts.wine_prefix:
        prefix_raw = prompt_fn("Wine/Proton prefix path: ").strip()
        if not prefix_raw:
            raise EngineError("E_INSTALL_WINE_PREFIX_REQUIRED", "Wine/Proton prefix is required for a Windows SDK path", exit_code=1)
        opts = dataclasses.replace(opts, wine_prefix=prefix_raw)
    if opts.sdk_root or opts.wine_prefix:
        docs_raw = prompt_fn("Documentation path (leave empty for default under SDK root): ").strip()
        if docs_raw:
            opts = dataclasses.replace(opts, documentation_path=docs_raw)
        samples_raw = prompt_fn("Samples path (leave empty for default under SDK root): ").strip()
        if samples_raw:
            opts = dataclasses.replace(opts, samples_path=samples_raw)
    default_cache_hint = (
        str(_resolve_native(options.cache_path))
        if options.cache_path is not None
        else str((_resolve_install_paths(opts)).data_dir / "MSFS2024_informations.json")
    )
    cache_raw = prompt_fn(f"User cache path [{default_cache_hint}]: ").strip()
    if cache_raw:
        opts = dataclasses.replace(opts, cache_path=cache_raw)

    preview = install(dataclasses.replace(opts, dry_run=True))
    emit("Planned changes:")
    if not preview.get("operations"):
        emit("  (no changes; installation is current)")
    else:
        for op in preview["operations"]:
            emit(f"  {op['action']:6} {op['component']:8} {op['path']}")
    if preview.get("warnings"):
        emit("Warnings: " + ", ".join(preview["warnings"]))
    answer = prompt_fn("Apply these changes? [y/N]: ").strip().lower()
    if answer not in ("y", "yes"):
        preview["status"] = "cancelled"
        return preview
    return install(dataclasses.replace(opts, dry_run=False, yes=True))


__all__ = [
    "AGENT_FILES",
    "InstallOptions",
    "MILESTONE",
    "default_opencode_config_dir",
    "detect_installation",
    "detect_sdk_candidates",
    "find_opencode_cli_candidates",
    "find_steam_libraries",
    "health_check",
    "install",
    "interactive_install",
    "parse_agent_frontmatter",
    "probe_engine",
    "probe_opencode_cli",
    "probe_python",
    "resolve_opencode_cli",
    "rollback",
    "uninstall",
]
