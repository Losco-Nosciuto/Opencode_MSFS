"""Global installer, health check, rollback and uninstall for V3.

V3-3 installs the deterministic engine/runtime, configuration, shared
documentation/template, launcher and initial knowledge database. V3-4 adds
the thin ``msfs-knowledge`` OpenCode plugin in the global plugins directory.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import shlex
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from ..errors import EngineError
from ..jsonutil import StrictJSONError, loads_strict
from . import config as config_mod
from . import store

INSTALLER_VERSION = 2
INSTALL_MANIFEST_SCHEMA = 1
PRODUCT_NAME = config_mod.PRODUCT_NAME
PRODUCT_SLUG = config_mod.PRODUCT_SLUG
PLUGIN_SLUG = "msfs-knowledge"
PLUGIN_REL_PREFIX = f"../plugins/{PLUGIN_SLUG}/"
PLUGIN_SOURCE_FILES = (
    "package.json",
    "index.ts",
    "runtime.mjs",
    "rpc.ts",
    "gui/plugin.toml",
    "gui/init.js",
    "gui/locales/en.json",
    "gui/locales/it.json",
    "gui/icons/msfs-ok.svg",
    "gui/icons/msfs-off.svg",
    "gui/icons/msfs-warn.svg",
)
LAUNCHER_PY = "bin/msfs-engine.py"
LAUNCHER_POSIX = "bin/msfs-engine"
LAUNCHER_WINDOWS = "bin/msfs-engine.cmd"
REQUIRED_SOURCE_FILES = (
    "msfs_engine/__init__.py",
    "msfs_engine/v3/__init__.py",
    "utilities/MSFS2024_informations.guide.json",
    "MSFS2024_informations.json",
    "docs/KNOWLEDGE_GUIDE.md",
    "docs/AGENTS.block.md",
    *(f"plugin/{PLUGIN_SLUG}/{name}" for name in PLUGIN_SOURCE_FILES),
)


def _err(code: str, message: str, *, details: dict[str, Any] | None = None, exit_code: int = 1) -> EngineError:
    return EngineError(code, message, details=details, exit_code=exit_code)


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _atomic_write(path: Path, data: bytes, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.msfs-tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    try:
        tmp.write_bytes(data)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        raise


def _default_source_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _resolve_source_root(source_root: str | Path | None) -> Path:
    root = Path(os.path.expanduser(str(source_root))).resolve() if source_root is not None else _default_source_root()
    missing = [rel for rel in REQUIRED_SOURCE_FILES if not (root / rel).is_file()]
    if missing:
        raise _err("E_INSTALL_SOURCE_MISSING", "source checkout is missing required V3 resources", details={"sourceRoot": str(root), "missing": missing})
    return root


def _central_dir(opencode_config_dir: str | Path | None = None, *, env: Mapping[str, str] | None = None, home: str | Path | None = None) -> Path:
    return config_mod.central_dir_for(opencode_config_dir=opencode_config_dir, env=env, home=home)


def _runtime_files(source_root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    pkg = source_root / "msfs_engine"
    for dirpath, dirnames, filenames in os.walk(pkg):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(source_root).as_posix()
            files[f"runtime/{rel}"] = path.read_bytes()
    guide = source_root / "utilities" / "MSFS2024_informations.guide.json"
    files["runtime/utilities/MSFS2024_informations.guide.json"] = guide.read_bytes()
    return files


def _launcher_files(python_executable: str) -> dict[str, bytes]:
    py_launcher = (
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        "central = Path(__file__).resolve().parent.parent\n"
        "runtime = str(central / \"runtime\")\n"
        "sys.path.insert(0, runtime)\n"
        "os.environ[\"MSFS_ENGINE_CONFIG\"] = str(central / \"engine.json\")\n"
        "from msfs_engine.v3.cli import main\n\n"
        "raise SystemExit(main())\n"
    )
    posix = (
        "#!/bin/sh\n"
        "set -eu\n"
        "SCRIPT_DIR=$(CDPATH= cd -- \"$(dirname -- \"$0\")\" && pwd)\n"
        f"exec {shlex.quote(python_executable)} -I \"$SCRIPT_DIR/msfs-engine.py\" \"$@\"\n"
    )
    windows = (
        "@echo off\n"
        "setlocal\n"
        "set \"SCRIPT_DIR=%~dp0\"\n"
        f"\"{python_executable}\" -I \"%SCRIPT_DIR%msfs-engine.py\" %*\n"
        "exit /b %ERRORLEVEL%\n"
    )
    return {
        LAUNCHER_PY: py_launcher.encode("utf-8"),
        LAUNCHER_POSIX: posix.encode("utf-8"),
        LAUNCHER_WINDOWS: windows.encode("utf-8"),
    }


def _plugin_pointer(central: Path, python_executable: str) -> bytes:
    return _json_bytes(
        {
            "schemaVersion": 1,
            "centralDir": str(central),
            "engineConfig": str(central / "engine.json"),
            "python": python_executable,
        }
    )


def _desired_files(source_root: Path, python_executable: str, central: Path | None = None) -> tuple[dict[str, bytes], dict[str, str]]:
    contents: dict[str, bytes] = {}
    components: dict[str, str] = {}
    for rel, data in _runtime_files(source_root).items():
        contents[rel] = data
        components[rel] = "runtime"
    files = {
        "docs/KNOWLEDGE_GUIDE.md": (source_root / "docs" / "KNOWLEDGE_GUIDE.md").read_bytes(),
        "templates/AGENTS.block.md": (source_root / "docs" / "AGENTS.block.md").read_bytes(),
    }
    for rel, data in files.items():
        contents[rel] = data
        components[rel] = "docs" if rel.startswith("docs/") else "template"
    for rel, data in _launcher_files(python_executable).items():
        contents[rel] = data
        components[rel] = "cli"
    config_bytes = _json_bytes(config_mod.config_to_payload())
    contents["engine.json"] = config_bytes
    components["engine.json"] = "config"
    for name in PLUGIN_SOURCE_FILES:
        source_file = source_root / "plugin" / PLUGIN_SLUG / name
        rel = PLUGIN_REL_PREFIX + name
        contents[rel] = source_file.read_bytes()
        components[rel] = "plugin"
    if central is not None:
        pointer_rel = PLUGIN_REL_PREFIX + "install.json"
        contents[pointer_rel] = _plugin_pointer(central, python_executable)
        components[pointer_rel] = "plugin"
    return contents, components


def _read_manifest(central: Path) -> dict[str, Any] | None:
    path = central / "installation.json"
    if not path.exists():
        return None
    if not path.is_file():
        raise _err("E_INSTALL_MANIFEST", f"installation manifest is not a file: {path}", details={"path": str(path)})
    try:
        data = loads_strict(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, StrictJSONError) as exc:
        raise _err("E_INSTALL_MANIFEST", f"cannot read installation manifest: {exc}", details={"path": str(path)}) from exc
    if not isinstance(data, dict) or data.get("schemaVersion") != INSTALL_MANIFEST_SCHEMA:
        raise _err("E_INSTALL_MANIFEST", "unsupported installation manifest", details={"path": str(path)})
    return data


def _manifest_files(manifest: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not manifest:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for item in manifest.get("files", []):
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            result[item["path"]] = item
    return result


def _tx_entries_backup(backup_dir: Path, entries: Mapping[str, bytes | None]) -> list[dict[str, Any]]:
    files_dir = backup_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    for rel in sorted(entries):
        data = entries[rel]
        item: dict[str, Any] = {"path": rel, "existed": data is not None}
        if data is not None:
            name = rel.replace("/", "__").replace("\\", "__")
            (files_dir / name).write_bytes(data)
            item["backupFile"] = name
        out.append(item)
    return out


def _restore_tx_entries(central: Path, tx_dir: Path, entries: Any) -> list[str]:
    restored: list[str] = []
    if not isinstance(entries, list):
        return restored
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            continue
        rel = entry["path"]
        target = central / rel
        if entry.get("existed"):
            backup_file = entry.get("backupFile")
            if not isinstance(backup_file, str):
                continue
            source = tx_dir / "files" / backup_file
            if source.is_file():
                _atomic_write(target, source.read_bytes(), mode=0o755 if rel == LAUNCHER_POSIX else None)
                restored.append(rel)
        else:
            try:
                if target.is_file() or target.is_symlink():
                    target.unlink()
                    restored.append(rel)
            except FileNotFoundError:
                pass
    return restored


def _recover_pending(central: Path) -> list[str]:
    recovered: list[str] = []
    backups = central / "install-backups"
    if not backups.is_dir():
        return recovered
    for tx_dir in sorted([p for p in backups.iterdir() if p.is_dir()]):
        tx_path = tx_dir / "transaction.json"
        if not tx_path.is_file():
            continue
        try:
            tx = loads_strict(tx_path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(tx, dict) or tx.get("status") != "pending":
            continue
        restored = _restore_tx_entries(central, tx_dir, tx.get("entries"))
        tx["status"] = "aborted"
        tx["recoveredAt"] = _now_iso()
        _atomic_write(tx_path, _json_bytes(tx))
        recovered.append(tx_dir.name)
        _ = restored
    return recovered


def _source_status(central: Path, contents: Mapping[str, bytes], components: Mapping[str, str]) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    for rel in sorted(contents):
        target = central / rel
        data = contents[rel]
        if not target.exists():
            changes.append({"path": rel, "action": "create", "component": components[rel]})
        elif not target.is_file():
            changes.append({"path": rel, "action": "conflict", "component": components[rel], "reason": "target is not a file"})
        elif target.read_bytes() != data:
            changes.append({"path": rel, "action": "update", "component": components[rel]})
    return changes


def install(
    *,
    opencode_config_dir: str | Path | None = None,
    source_root: str | Path | None = None,
    python_executable: str | None = None,
    dry_run: bool = False,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
    fault_hook: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    source = _resolve_source_root(source_root)
    python_exe = str(Path(python_executable or sys.executable).resolve())
    central = _central_dir(opencode_config_dir, env=env, home=home)
    if not dry_run:
        _recover_pending(central)
    contents, components = _desired_files(source, python_exe, central)
    existing_manifest = _read_manifest(central)
    old_files = _manifest_files(existing_manifest)
    changes = _source_status(central, contents, components)
    conflicts = [c for c in changes if c["action"] == "conflict"]
    if conflicts:
        raise _err("E_INSTALL_PATH_CONFLICT", "installation path conflicts with a non-file target", details={"conflicts": conflicts})
    removals: list[dict[str, Any]] = []
    for rel, item in sorted(old_files.items()):
        if rel in contents:
            continue
        target = central / rel
        if not target.exists():
            continue
        if target.is_file() and _sha256_file(target) == item.get("sha256"):
            removals.append({"path": rel, "action": "remove", "component": item.get("component", "runtime")})
        else:
            removals.append({"path": rel, "action": "preserve-modified", "component": item.get("component", "runtime")})
    db_path = central / "user" / "knowledge.sqlite"
    db_exists = db_path.is_file()
    db_action = "preserve" if db_exists else "create"
    manifest_exists = (central / "installation.json").is_file()
    changed = bool(changes or [r for r in removals if r["action"] == "remove"] or not db_exists or not manifest_exists)
    launcher_path = central / LAUNCHER_POSIX
    plan = {
        "ok": True,
        "dryRun": bool(dry_run),
        "changed": changed,
        "centralDir": str(central),
        "sourceRoot": str(source),
        "python": python_exe,
        "files": changes + removals,
        "database": {"path": str(db_path), "action": db_action},
        "launcherPath": str(launcher_path),
        "launcherPathWindows": str(central / LAUNCHER_WINDOWS),
    }
    if dry_run or not changed:
        return plan

    backup_id = f"{_dt.datetime.now(_dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex[:8]}"
    backup_dir = central / "install-backups" / backup_id
    backup_dir.mkdir(parents=True, exist_ok=True)
    touched: dict[str, bytes | None] = {}
    for change in changes:
        if change["action"] in ("create", "update"):
            rel = change["path"]
            target = central / rel
            touched[rel] = target.read_bytes() if target.exists() else None
    for removal in removals:
        if removal["action"] == "remove":
            rel = removal["path"]
            touched[rel] = (central / rel).read_bytes()
    if not old_files and not (central / "installation.json").exists():
        touched["installation.json"] = None
    else:
        touched["installation.json"] = (central / "installation.json").read_bytes() if (central / "installation.json").exists() else None
    tx_entries = _tx_entries_backup(backup_dir, touched)
    tx = {
        "schemaVersion": 1,
        "kind": "install",
        "backupId": backup_id,
        "createdAt": _now_iso(),
        "status": "pending",
        "entries": tx_entries,
        "databaseCreated": not db_exists,
    }
    _atomic_write(backup_dir / "transaction.json", _json_bytes(tx))
    db_created_now = False
    try:
        for change in changes:
            rel = change["path"]
            target = central / rel
            mode = 0o755 if rel == LAUNCHER_POSIX else None
            _atomic_write(target, contents[rel], mode=mode)
        for removal in removals:
            if removal["action"] == "remove":
                target = central / removal["path"]
                try:
                    target.unlink()
                except FileNotFoundError:
                    pass
        if fault_hook:
            fault_hook("after_files")
        if not db_exists:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_db = db_path.with_name(db_path.name + ".install-tmp")
            try:
                if tmp_db.exists():
                    tmp_db.unlink()
                store.import_cache_json(source / "MSFS2024_informations.json", tmp_db)
                os.replace(tmp_db, db_path)
                for side in (Path(str(tmp_db) + "-wal"), Path(str(tmp_db) + "-shm")):
                    try:
                        side.unlink()
                    except FileNotFoundError:
                        pass
                db_created_now = True
            finally:
                if tmp_db.exists():
                    try:
                        tmp_db.unlink()
                    except OSError:
                        pass
            if fault_hook:
                fault_hook("after_database")
        manifest = {
            "schemaVersion": INSTALL_MANIFEST_SCHEMA,
            "product": PRODUCT_NAME,
            "installerVersion": INSTALLER_VERSION,
            "installedAt": _now_iso(),
            "python": python_exe,
            "centralDir": str(central),
            "launcher": LAUNCHER_POSIX,
            "launcherWindows": LAUNCHER_WINDOWS,
            "lastBackupId": backup_id,
            "pendingComponents": [],
            "files": [
                {
                    "path": rel,
                    "sha256": _sha256_bytes(contents[rel]),
                    "size": len(contents[rel]),
                    "component": components[rel],
                }
                for rel in sorted(contents)
            ],
        }
        _atomic_write(central / "installation.json", _json_bytes(manifest))
        if fault_hook:
            fault_hook("after_manifest")
        tx["status"] = "committed"
        tx["committedAt"] = _now_iso()
        _atomic_write(backup_dir / "transaction.json", _json_bytes(tx))
    except BaseException:
        # Interrupted installs leave the pending transaction for recovery;
        # normal exceptions can be restored immediately.
        try:
            if not isinstance(sys.exc_info()[1], (KeyboardInterrupt, SystemExit)):
                _restore_tx_entries(central, backup_dir, tx_entries)
                tx["status"] = "aborted"
                tx["abortedAt"] = _now_iso()
                _atomic_write(backup_dir / "transaction.json", _json_bytes(tx))
                if db_created_now and db_path.exists():
                    db_path.unlink()
        except Exception:
            pass
        raise
    plan.update({
        "changed": True,
        "backupId": backup_id,
        "backupPath": str(backup_dir),
        "database": {"path": str(db_path), "action": db_action},
        "launcherPath": str(launcher_path),
        "launcherPathWindows": str(central / LAUNCHER_WINDOWS),
        "files": changes + removals,
    })
    return plan


def health(
    *,
    opencode_config_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    try:
        cfg = config_mod.load_config(opencode_config_dir=opencode_config_dir, env=env, home=home)
    except EngineError as exc:
        return {"ok": False, "healthy": False, "errors": [{"code": exc.code, "message": exc.message, "details": exc.details}], "warnings": []}
    central = cfg.central_dir
    try:
        manifest = _read_manifest(central)
    except EngineError as exc:
        manifest = None
        errors.append({"code": exc.code, "message": exc.message, "details": exc.details})
    if manifest is None and not errors:
        errors.append({"code": "E_INSTALL_MANIFEST_MISSING", "message": "installation manifest is missing"})
    if manifest:
        for item in manifest.get("files", []):
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                continue
            target = central / item["path"]
            if not target.is_file():
                errors.append({"code": "E_INSTALL_FILE_MISSING", "message": "managed file is missing", "details": {"path": item["path"]}})
            elif _sha256_file(target) != item.get("sha256"):
                errors.append({"code": "E_INSTALL_FILE_MODIFIED", "message": "managed file hash mismatch", "details": {"path": item["path"]}})
    for rel in (LAUNCHER_PY, LAUNCHER_POSIX, LAUNCHER_WINDOWS):
        if not (central / rel).is_file():
            errors.append({"code": "E_INSTALL_LAUNCHER_MISSING", "message": "launcher file missing", "details": {"path": rel}})
    plugin_files = []
    if manifest:
        for item in manifest.get("files", []):
            if isinstance(item, dict) and item.get("component") == "plugin":
                plugin_files.append(item)
    plugin_installed = bool(plugin_files) and all(
        isinstance(item, dict)
        and isinstance(item.get("path"), str)
        and (central / item["path"]).is_file()
        and _sha256_file(central / item["path"]) == item.get("sha256")
        for item in plugin_files
    )
    if manifest and not plugin_installed:
        errors.append({"code": "E_INSTALL_PLUGIN_INVALID", "message": "plugin component is missing or modified"})
    if os.name != "nt":
        try:
            if not os.access(central / LAUNCHER_POSIX, os.X_OK):
                errors.append({"code": "E_INSTALL_LAUNCHER_NOT_EXECUTABLE", "message": "POSIX launcher is not executable", "details": {"path": LAUNCHER_POSIX}})
        except OSError:
            pass
    for path, label in ((cfg.docs_dir / "KNOWLEDGE_GUIDE.md", "guide"), (cfg.template_path, "template")):
        if not path.is_file():
            errors.append({"code": "E_INSTALL_DOC_MISSING", "message": f"managed {label} is missing", "details": {"path": str(path)}})
    if not cfg.database_path.is_file():
        errors.append({"code": "E_INSTALL_DB_MISSING", "message": "knowledge database is missing", "details": {"path": str(cfg.database_path)}})
    else:
        try:
            report = store.validate_database(cfg.database_path)
            if not report.get("ok"):
                errors.append({"code": "E_INSTALL_DB_INVALID", "message": "knowledge database validation failed", "details": {"errors": report.get("errors", [])}})
        except EngineError as exc:
            errors.append({"code": exc.code, "message": exc.message, "details": exc.details})
    return {
        "ok": not errors,
        "healthy": not errors,
        "centralDir": str(central),
        "config": cfg.to_dict(),
        "launcherPath": str(central / LAUNCHER_POSIX),
        "launcherPathWindows": str(central / LAUNCHER_WINDOWS),
        "pluginInstalled": plugin_installed,
        "pendingComponents": [] if plugin_installed else ["plugin"],
        "errors": errors,
        "warnings": warnings,
    }


def rollback(
    *,
    opencode_config_dir: str | Path | None = None,
    backup_id: str | None = None,
    dry_run: bool = False,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> dict[str, Any]:
    central = _central_dir(opencode_config_dir, env=env, home=home)
    _recover_pending(central)
    manifest = _read_manifest(central)
    selected = backup_id or (manifest.get("lastBackupId") if manifest else None)
    if not isinstance(selected, str) or not selected:
        raise _err("E_ROLLBACK_NO_BACKUP", "no installation backup available", details={"centralDir": str(central)})
    tx_dir = central / "install-backups" / selected
    tx_path = tx_dir / "transaction.json"
    if not tx_path.is_file():
        raise _err("E_ROLLBACK_BACKUP_NOT_FOUND", f"install backup not found: {selected}", details={"backupId": selected})
    tx = loads_strict(tx_path.read_text(encoding="utf-8-sig"))
    if not isinstance(tx, dict) or tx.get("kind") != "install":
        raise _err("E_ROLLBACK_INVALID_BACKUP", "not an install backup", details={"backupId": selected})
    entries = tx.get("entries")
    files = [e.get("path") for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    if dry_run:
        return {"ok": True, "dryRun": True, "backupId": selected, "files": files}
    restored = _restore_tx_entries(central, tx_dir, entries)
    tx["rolledBackAt"] = _now_iso()
    # keep status committed so a second rollback is not automatically repeated
    # as pending recovery; record that rollback happened.
    tx["lastRolledBackAt"] = tx["rolledBackAt"]
    _atomic_write(tx_path, _json_bytes(tx))
    return {"ok": True, "dryRun": False, "backupId": selected, "restored": restored, "files": files}


def uninstall(
    *,
    opencode_config_dir: str | Path | None = None,
    dry_run: bool = False,
    purge_data: bool = False,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> dict[str, Any]:
    central = _central_dir(opencode_config_dir, env=env, home=home)
    _recover_pending(central)
    manifest = _read_manifest(central)
    if manifest is None:
        return {"ok": True, "dryRun": dry_run, "removed": [], "preserved": [], "message": "not installed"}
    removed: list[str] = []
    preserved: list[str] = []
    planned_remove: list[str] = []
    for item in manifest.get("files", []):
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        rel = item["path"]
        target = central / rel
        if not target.exists():
            continue
        if target.is_file() and _sha256_file(target) == item.get("sha256"):
            if dry_run:
                planned_remove.append(rel)
            else:
                try:
                    target.unlink()
                    removed.append(rel)
                except OSError:
                    preserved.append(rel)
        else:
            preserved.append(rel)
    if dry_run:
        return {
            "ok": True,
            "dryRun": True,
            "removed": planned_remove,
            "preserved": preserved,
            "databasePreserved": not purge_data,
            "purgeData": purge_data,
        }
    manifest_path = central / "installation.json"
    if manifest_path.exists():
        manifest_path.unlink()
    # Remove empty managed directories, never user data/backups or preserved files.
    for rel_dir in ("bin", "docs", "templates", "runtime"):
        d = central / rel_dir
        if d.is_dir():
            _remove_empty_tree(d)
    plugin_dir = central.parent / "plugins" / PLUGIN_SLUG
    if plugin_dir.is_dir():
        _remove_empty_tree(plugin_dir)
    try:
        (central.parent / "plugins").rmdir()
    except OSError:
        pass
    if purge_data:
        user_dir = central / "user"
        if user_dir.is_dir():
            shutil.rmtree(user_dir, ignore_errors=True)
    return {
        "ok": True,
        "dryRun": False,
        "removed": removed,
        "preserved": preserved,
        "databasePreserved": not purge_data,
        "purgeData": purge_data,
    }


def _remove_empty_tree(root: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        p = Path(dirpath)
        try:
            p.rmdir()
        except OSError:
            pass
