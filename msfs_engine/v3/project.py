"""Per-project activation of OpenCode MSFS V3 (V3-3).

No plugin or agent tool is installed here. Activation only writes portable
project files (marker and a delimited block in the native instruction file)
and delegates actual tool availability to V3-4.

Project backups are used only by an explicit restore command; deactivation is
deterministic and never auto-restores a backup, so a cloned project or another
worktree cannot trigger restoration of files from a different checkout.
"""

from __future__ import annotations

import codecs
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Mapping

from ..errors import EngineError
from ..jsonutil import StrictJSONError, loads_strict
from . import config as config_mod

MARKER_REL = Path(".opencode") / "msfs-knowledge.json"
MARKER_SCHEMA = 1
PRODUCT_NAME = "OpenCode MSFS"
BEGIN_LINE = "<!-- msfs-knowledge:begin v1 -->"
END_LINE = "<!-- msfs-knowledge:end -->"
BEGIN_RE = re.compile(r"(?m)^<!-- msfs-knowledge:begin[^\r\n]*-->[ \t]*(?:\r\n|\n|\r|$)")
END_RE = re.compile(r"(?m)^<!-- msfs-knowledge:end[ \t]*-->[ \t]*(?:\r\n|\n|\r|$)")
PRODUCT_TOKEN_RE = re.compile(r"msfs-knowledge|KNOWLEDGE_GUIDE\.md|msfs_engine|msfs-engine")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".cache_staging", ".opencode"}
ALLOWED_MARKER_KEYS = {
    "schemaVersion",
    "product",
    "activationId",
    "instructionsFile",
    "instructionsFileCreated",
    "opencodeDirectoryCreated",
    "blockLeadingNewlines",
    "templateSha256",
}


def _err(code: str, message: str, *, details: dict[str, Any] | None = None, exit_code: int = 1) -> EngineError:
    return EngineError(code, message, details=details, exit_code=exit_code)


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _norm_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def template_info(config: config_mod.V3Config) -> dict[str, Any]:
    try:
        raw = config.template_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise _err("E_TEMPLATE_MISSING", f"instruction template not found: {config.template_path}", details={"path": str(config.template_path)}) from exc
    except OSError as exc:
        raise _err("E_TEMPLATE_READ", f"cannot read instruction template: {exc}", details={"path": str(config.template_path)}) from exc
    normalized = _norm_text(raw)
    if not normalized.endswith("\n"):
        normalized += "\n"
    if BEGIN_LINE not in normalized or END_LINE not in normalized:
        raise _err("E_TEMPLATE_INVALID", "instruction template is missing managed block delimiters", details={"path": str(config.template_path)})
    return {"text": normalized, "sha256": _sha256_bytes(normalized.encode("utf-8"))}


def find_project_root(path: str | Path | None = None) -> dict[str, Any]:
    raw = Path.cwd() if path is None else Path(os.path.expanduser(str(path)))
    if not raw.exists():
        raise _err("E_PROJECT_PATH", f"project path does not exist: {raw}", details={"path": str(raw)}, exit_code=2)
    if not raw.is_dir():
        raise _err("E_PROJECT_PATH", f"project path must be a directory: {raw}", details={"path": str(raw)}, exit_code=2)
    start = raw.resolve()
    current = start
    markers = (".git", "opencode.jsonc", "opencode.json", ".opencode")
    while True:
        for marker in markers:
            if (current / marker).exists():
                return {"root": current, "start": start, "detectedBy": marker}
        if current.parent == current:
            break
        current = current.parent
    return {"root": start, "start": start, "detectedBy": "explicit-path"}


def _marker_path(root: Path) -> Path:
    return root / MARKER_REL


def _validate_marker(marker: Any) -> dict[str, Any]:
    if not isinstance(marker, dict):
        raise _err("E_MARKER_INVALID", "activation marker must be an object")
    extra = sorted(set(marker) - ALLOWED_MARKER_KEYS)
    missing = sorted({"schemaVersion", "product", "activationId", "instructionsFile", "instructionsFileCreated", "blockLeadingNewlines", "templateSha256"} - set(marker))
    if missing:
        raise _err("E_MARKER_INVALID", "activation marker is missing required fields", details={"missing": missing})
    if extra:
        raise _err("E_MARKER_INVALID", "activation marker has unknown fields", details={"unknown": extra})
    if marker.get("schemaVersion") != MARKER_SCHEMA:
        raise _err("E_MARKER_UNSUPPORTED", "unsupported activation marker schemaVersion", details={"schemaVersion": marker.get("schemaVersion")})
    if marker.get("product") != PRODUCT_NAME:
        raise _err("E_MARKER_INVALID", "activation marker product mismatch")
    if not isinstance(marker.get("activationId"), str) or not marker["activationId"].startswith("act_"):
        raise _err("E_MARKER_INVALID", "activation marker activationId is invalid")
    if marker.get("instructionsFile") not in ("AGENTS.md", "CLAUDE.md"):
        raise _err("E_MARKER_INVALID", "activation marker instructionsFile must be AGENTS.md or CLAUDE.md")
    for key in ("instructionsFileCreated", "opencodeDirectoryCreated"):
        if key in marker and not isinstance(marker[key], bool):
            raise _err("E_MARKER_INVALID", f"activation marker {key} must be boolean")
    if not isinstance(marker.get("blockLeadingNewlines"), int) or isinstance(marker.get("blockLeadingNewlines"), bool) or marker["blockLeadingNewlines"] not in (0, 1, 2):
        raise _err("E_MARKER_INVALID", "activation marker blockLeadingNewlines must be 0, 1 or 2")
    sha = marker.get("templateSha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise _err("E_MARKER_INVALID", "activation marker templateSha256 must be a sha256 hex string")
    return marker


def _read_marker(root: Path) -> dict[str, Any] | None:
    path = _marker_path(root)
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_dir():
        raise _err("E_MARKER_INVALID", "activation marker path is a directory", details={"path": str(path)})
    try:
        raw = path.read_text(encoding="utf-8-sig")
        marker = loads_strict(raw)
    except (OSError, json.JSONDecodeError, StrictJSONError) as exc:
        raise _err("E_MARKER_INVALID", f"activation marker is not valid JSON: {exc}", details={"path": str(path)}) from exc
    return _validate_marker(marker)


def _marker_bytes(marker: Mapping[str, Any]) -> bytes:
    return (json.dumps(marker, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _choose_instruction_file(root: Path) -> str:
    agents = root / "AGENTS.md"
    claude = root / "CLAUDE.md"
    if agents.exists() or agents.is_symlink():
        return "AGENTS.md"
    if claude.exists() or claude.is_symlink():
        return "CLAUDE.md"
    return "AGENTS.md"


def _target_path(root: Path, filename: str) -> tuple[Path, bool]:
    """Return (real write target, is_symlink); keep symlinks inside root."""
    path = root / filename
    if path.exists() and path.is_dir():
        raise _err("E_ACTIVATION_CONFLICT", f"instruction file is a directory: {path}", details={"path": str(path)})
    is_symlink = path.is_symlink()
    if is_symlink:
        try:
            resolved = path.resolve(strict=True)
        except OSError as exc:
            raise _err("E_ACTIVATION_CONFLICT", f"cannot resolve instruction symlink: {exc}", details={"path": str(path)}) from exc
        try:
            resolved.relative_to(root.resolve())
        except ValueError as exc:
            raise _err("E_ACTIVATION_CONFLICT", "instruction symlink points outside the project root", details={"path": str(path), "target": str(resolved)}) from exc
        return resolved, True
    return path, False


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


def _decode_file(path: Path) -> tuple[bytes | None, bool, str, bool]:
    """Return (raw or None, existed, text without BOM, has_bom)."""
    if not path.exists() and not path.is_symlink():
        return None, False, "", False
    if path.is_dir():
        raise _err("E_ACTIVATION_CONFLICT", f"instruction path is a directory: {path}", details={"path": str(path)})
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise _err("E_ACTIVATION_CONFLICT", f"cannot read instruction file: {exc}", details={"path": str(path)}) from exc
    has_bom = raw.startswith(codecs.BOM_UTF8)
    body = raw[len(codecs.BOM_UTF8):] if has_bom else raw
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _err("E_INSTRUCTION_ENCODING", "instruction file is not valid UTF-8", details={"path": str(path), "reason": str(exc)}) from exc
    return raw, True, text, has_bom


def _newline_style(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _parse_block(text: str) -> dict[str, Any] | None:
    begins = list(BEGIN_RE.finditer(text))
    ends = list(END_RE.finditer(text))
    if not begins and not ends:
        return None
    if len(begins) != 1 or len(ends) != 1:
        raise _err("E_BLOCK_CONFLICT", "managed block delimiters are duplicate or unbalanced", details={"begin": len(begins), "end": len(ends)})
    begin, end = begins[0], ends[0]
    if begin.start() >= end.start():
        raise _err("E_BLOCK_CONFLICT", "managed block delimiters are out of order")
    span_start = begin.start()
    span_end = end.end()
    raw_block = text[span_start:span_end]
    normalized = _norm_text(raw_block)
    if not normalized.endswith("\n"):
        normalized += "\n"
    return {
        "beginStart": span_start,
        "endEnd": span_end,
        "raw": raw_block,
        "normalized": normalized,
        "sha256": _sha256_bytes(normalized.encode("utf-8")),
    }


def _outside_block_text(text: str, block: Mapping[str, Any] | None) -> str:
    if block is None:
        return text
    return text[: block["beginStart"]] + text[block["endEnd"]:]


def _scan_nested_instructions(root: Path, target_rel: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not Path(dirpath, d).is_symlink())
        for name in sorted(filenames):
            if name not in ("AGENTS.md", "CLAUDE.md"):
                continue
            path = Path(dirpath) / name
            try:
                rel = path.relative_to(root).as_posix()
            except ValueError:
                continue
            if rel == target_rel:
                continue
            conflicts: list[str] = []
            try:
                raw = path.read_bytes()
                text = raw.decode("utf-8-sig")
            except (OSError, UnicodeDecodeError) as exc:
                conflicts.append(f"unreadable instruction file: {exc}")
                found.append({"path": rel, "conflicts": conflicts})
                continue
            try:
                block = _parse_block(text)
            except EngineError as exc:
                conflicts.append(exc.message)
                block = None
            if block is not None:
                conflicts.append("nested managed msfs-knowledge block present")
            elif PRODUCT_TOKEN_RE.search(text):
                conflicts.append("nested instruction file mentions msfs-knowledge product tokens without a managed block")
            if conflicts:
                found.append({"path": rel, "conflicts": conflicts})
    return found


def _conflict_tokens_outside_block(text: str, block: Mapping[str, Any] | None) -> list[str]:
    outside = _outside_block_text(text, block)
    hits = sorted(set(PRODUCT_TOKEN_RE.findall(outside)))
    return hits


def _make_activation_backup(
    config: config_mod.V3Config,
    root: Path,
    *,
    action: str,
    activation_id: str,
    files: Mapping[str, bytes | None],
) -> str:
    directory = config.install_backups_dir / f"project-{_dt.datetime.now(_dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}-{activation_id}"
    files_dir = directory / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for rel in sorted(files):
        data = files[rel]
        entry: dict[str, Any] = {"path": rel, "existed": data is not None}
        if data is not None:
            backup_name = rel.replace("/", "__").replace("\\", "__")
            (files_dir / backup_name).write_bytes(data)
            entry["backupFile"] = backup_name
        entries.append(entry)
    meta = {
        "schemaVersion": 1,
        "kind": "project-activation",
        "action": action,
        "projectRoot": str(root.resolve()),
        "activationId": activation_id,
        "createdAt": _now_iso(),
        "entries": entries,
    }
    (directory / "backup.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return str(directory)


def _render_block(template_text: str, newline: str) -> str:
    return template_text.replace("\n", newline)


def _build_insert_text(existing_text: str, created: bool, newline: str, template_text: str) -> tuple[str, int]:
    block = _render_block(template_text, newline)
    if created or existing_text == "":
        leading = 0
        prefix = ""
    elif existing_text.endswith("\n"):
        leading = 1
        prefix = newline
    else:
        leading = 2
        prefix = newline + newline
    return existing_text + prefix + block, leading


def _remove_block_text(text: str, block: Mapping[str, Any], leading: int) -> str:
    pos = int(block["beginStart"])
    removed = 0
    for _ in range(leading):
        if pos >= 2 and text[pos - 2:pos] == "\r\n":
            pos -= 2
        elif pos >= 1 and text[pos - 1] == "\n":
            pos -= 1
        else:
            raise _err("E_BLOCK_CONFLICT", "managed block leading separator is not intact")
        removed += 1
    if removed != leading:
        raise _err("E_BLOCK_CONFLICT", "managed block leading separator is not intact")
    return text[:pos] + text[block["endEnd"]:]


def _encode_with_bom(text: str, has_bom: bool) -> bytes:
    body = text.encode("utf-8")
    return (codecs.BOM_UTF8 + body) if has_bom else body


def _project_conflicts(root: Path, target_rel: str, target_text: str, target_block: Mapping[str, Any] | None, template: Mapping[str, Any]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    hits = _conflict_tokens_outside_block(target_text, target_block)
    if hits:
        conflicts.append({"path": target_rel, "reason": "existing unmarked product instructions", "tokens": hits})
    if target_block is not None:
        if target_block["sha256"] != template["sha256"]:
            conflicts.append({"path": target_rel, "reason": "managed block content is not the current template"})
    conflicts.extend(_scan_nested_instructions(root, target_rel))
    return conflicts


def _find_block_for_marker(text: str, marker: Mapping[str, Any], template: Mapping[str, Any]) -> dict[str, Any]:
    block = _parse_block(text)
    if block is None:
        raise _err("E_BLOCK_CONFLICT", "activation marker exists but managed block is missing")
    if block["sha256"] not in {marker["templateSha256"], template["sha256"]}:
        raise _err(
            "E_BLOCK_CONFLICT",
            "managed block was modified or does not match a known template",
            details={"blockSha256": block["sha256"], "templateSha256": marker["templateSha256"]},
        )
    return block


def _write_instruction(path: Path, data: bytes) -> None:
    _atomic_write(path, data)


def activate_project(
    config: config_mod.V3Config,
    path: str | Path | None = None,
    *,
    dry_run: bool = False,
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    detected = find_project_root(path)
    root: Path = detected["root"]
    template = template_info(config)
    marker = _read_marker(root)
    target_rel = marker["instructionsFile"] if marker is not None else _choose_instruction_file(root)
    target, is_symlink = _target_path(root, target_rel)
    raw, existed, text, has_bom = _decode_file(target)
    block = _parse_block(text) if marker is not None else _parse_block(text)
    conflicts: list[dict[str, Any]] = []

    if marker is not None:
        # Validate existing block; an old unmodified template can be updated.
        block = _find_block_for_marker(text, marker, template)
        hits = _conflict_tokens_outside_block(text, block)
        if hits:
            conflicts.append({"path": target_rel, "reason": "existing unmarked product instructions", "tokens": hits})
        if conflicts:
            raise _err("E_ACTIVATION_CONFLICT", "existing instructions conflict with activation", details={"projectRoot": str(root), "conflicts": conflicts})
        if block["sha256"] == template["sha256"] and marker["templateSha256"] == template["sha256"]:
            nested = _scan_nested_instructions(root, target_rel)
            if nested:
                raise _err("E_ACTIVATION_CONFLICT", "nested instructions conflict with activation", details={"projectRoot": str(root), "conflicts": nested})
            return {
                "ok": True,
                "dryRun": dry_run,
                "changed": False,
                "projectRoot": str(root),
                "detectedBy": detected["detectedBy"],
                "activationId": marker["activationId"],
                "instructionsFile": target_rel,
                "files": [],
                "conflicts": [],
                "warnings": [],
            }
        # Update the unmodified old block in place.
        newline = _newline_style(text)
        new_block = _render_block(template["text"], newline)
        new_text = text[: block["beginStart"]] + new_block + text[block["endEnd"]:]
        new_marker = dict(marker)
        new_marker["templateSha256"] = template["sha256"]
        backup_path = None
        if not dry_run:
            backup_path = _make_activation_backup(
                config, root, action="update", activation_id=marker["activationId"],
                files={target_rel: raw, MARKER_REL.as_posix(): _marker_path(root).read_bytes()},
            )
            _write_instruction(target, _encode_with_bom(new_text, has_bom))
            _atomic_write(_marker_path(root), _marker_bytes(new_marker))
        return {
            "ok": True,
            "dryRun": dry_run,
            "changed": True,
            "projectRoot": str(root),
            "detectedBy": detected["detectedBy"],
            "activationId": marker["activationId"],
            "instructionsFile": target_rel,
            "files": [
                {"path": target_rel, "action": "updated"},
                {"path": MARKER_REL.as_posix(), "action": "updated"},
            ],
            "conflicts": [],
            "warnings": [],
            "backup": backup_path,
        }

    # Fresh activation.
    if block is not None:
        raise _err("E_ACTIVATION_CONFLICT", "managed block exists without activation marker", details={"projectRoot": str(root), "path": target_rel})
    conflicts = _project_conflicts(root, target_rel, text, block, template)
    if conflicts:
        raise _err("E_ACTIVATION_CONFLICT", "existing instructions conflict with activation", details={"projectRoot": str(root), "conflicts": conflicts})
    created_file = not existed
    newline = "\n" if created_file else _newline_style(text)
    new_text, leading = _build_insert_text(text, created_file, newline, template["text"])
    new_raw = _encode_with_bom(new_text, has_bom and existed)
    marker_rel = MARKER_REL.as_posix()
    opencode_dir = root / ".opencode"
    dir_created = not opencode_dir.exists()
    marker_exists = _marker_path(root).exists() or _marker_path(root).is_symlink()
    if marker_exists:
        raise _err("E_ACTIVATION_CONFLICT", "marker path exists but is not a valid activation marker", details={"path": str(_marker_path(root))})
    activation_id = "act_" + uuid.uuid4().hex
    new_marker = {
        "schemaVersion": MARKER_SCHEMA,
        "product": PRODUCT_NAME,
        "activationId": activation_id,
        "instructionsFile": target_rel,
        "instructionsFileCreated": created_file,
        "opencodeDirectoryCreated": dir_created,
        "blockLeadingNewlines": leading,
        "templateSha256": template["sha256"],
    }
    files_changed = [{"path": target_rel, "action": "created" if created_file else "updated"}]
    if dir_created:
        files_changed.append({"path": ".opencode", "action": "created-directory"})
    files_changed.append({"path": marker_rel, "action": "created"})
    backup_path = None
    if not dry_run:
        original_files: dict[str, bytes | None] = {target_rel: raw if existed else None, marker_rel: None}
        backup_path = _make_activation_backup(config, root, action="activate", activation_id=activation_id, files=original_files)
        try:
            _write_instruction(target, new_raw)
            _atomic_write(_marker_path(root), _marker_bytes(new_marker))
        except Exception:
            # Restore the narrow in-progress mutation without relying on global state.
            try:
                if existed and raw is not None:
                    _write_instruction(target, raw)
                elif not existed:
                    target.unlink(missing_ok=True)
                _marker_path(root).unlink(missing_ok=True)
                if dir_created:
                    try:
                        opencode_dir.rmdir()
                    except OSError:
                        pass
            except Exception:
                pass
            raise
    warnings = []
    if target_rel == "AGENTS.md" and (root / "CLAUDE.md").exists():
        warnings.append({"path": "CLAUDE.md", "reason": "CLAUDE.md is present but AGENTS.md is the effective instruction file"})
    return {
        "ok": True,
        "dryRun": dry_run,
        "changed": True,
        "projectRoot": str(root),
        "detectedBy": detected["detectedBy"],
        "activationId": activation_id,
        "instructionsFile": target_rel,
        "files": files_changed,
        "conflicts": [],
        "warnings": warnings,
        "backup": backup_path,
    }


def update_project(
    config: config_mod.V3Config,
    path: str | Path | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    detected = find_project_root(path)
    root: Path = detected["root"]
    template = template_info(config)
    marker = _read_marker(root)
    if marker is None:
        raise _err("E_PROJECT_NOT_ACTIVE", "project is not activated", details={"projectRoot": str(root)})
    target_rel = marker["instructionsFile"]
    target, _is_symlink = _target_path(root, target_rel)
    raw, _existed, text, has_bom = _decode_file(target)
    block = _find_block_for_marker(text, marker, template)
    if block["sha256"] == template["sha256"] and marker["templateSha256"] == template["sha256"]:
        return {
            "ok": True,
            "dryRun": dry_run,
            "changed": False,
            "projectRoot": str(root),
            "activationId": marker["activationId"],
            "instructionsFile": target_rel,
            "files": [],
        }
    if block["sha256"] != marker["templateSha256"]:
        raise _err("E_BLOCK_CONFLICT", "managed block was modified; refusing to update", details={"path": target_rel})
    newline = _newline_style(text)
    new_text = text[: block["beginStart"]] + _render_block(template["text"], newline) + text[block["endEnd"]:]
    new_marker = dict(marker)
    new_marker["templateSha256"] = template["sha256"]
    backup_path = None
    if not dry_run:
        backup_path = _make_activation_backup(
            config, root, action="update", activation_id=marker["activationId"],
            files={target_rel: raw, MARKER_REL.as_posix(): _marker_path(root).read_bytes()},
        )
        _write_instruction(target, _encode_with_bom(new_text, has_bom))
        _atomic_write(_marker_path(root), _marker_bytes(new_marker))
    return {
        "ok": True,
        "dryRun": dry_run,
        "changed": True,
        "projectRoot": str(root),
        "activationId": marker["activationId"],
        "instructionsFile": target_rel,
        "files": [
            {"path": target_rel, "action": "updated"},
            {"path": MARKER_REL.as_posix(), "action": "updated"},
        ],
        "backup": backup_path,
    }


def deactivate_project(
    config: config_mod.V3Config,
    path: str | Path | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    detected = find_project_root(path)
    root: Path = detected["root"]
    template = template_info(config)
    marker = _read_marker(root)
    if marker is None:
        raise _err("E_PROJECT_NOT_ACTIVE", "project is not activated", details={"projectRoot": str(root)})
    target_rel = marker["instructionsFile"]
    target, _is_symlink = _target_path(root, target_rel)
    raw, existed, text, has_bom = _decode_file(target)
    if not existed:
        raise _err("E_BLOCK_CONFLICT", "instruction file referenced by activation marker is missing", details={"path": target_rel})
    block = _parse_block(text)
    if block is None:
        raise _err("E_BLOCK_CONFLICT", "activation marker exists but managed block is missing")
    if block["sha256"] not in {marker["templateSha256"], template["sha256"]}:
        raise _err("E_BLOCK_CONFLICT", "managed block was modified; refusing to deactivate", details={"path": target_rel})
    new_text = _remove_block_text(text, block, int(marker["blockLeadingNewlines"]))
    marker_rel = MARKER_REL.as_posix()
    remove_file = bool(marker.get("instructionsFileCreated")) and new_text == ""
    if remove_file:
        new_raw = None
    else:
        new_raw = _encode_with_bom(new_text, has_bom)
    backup_path = None
    if not dry_run:
        backup_path = _make_activation_backup(
            config, root, action="deactivate", activation_id=marker["activationId"],
            files={target_rel: raw, marker_rel: _marker_path(root).read_bytes()},
        )
        if remove_file:
            target.unlink(missing_ok=True)
        else:
            _write_instruction(target, new_raw)
        _marker_path(root).unlink(missing_ok=True)
        if marker.get("opencodeDirectoryCreated"):
            try:
                (root / ".opencode").rmdir()
            except OSError:
                pass
    files = [{"path": target_rel, "action": "deleted" if remove_file else "updated"}, {"path": marker_rel, "action": "deleted"}]
    if marker.get("opencodeDirectoryCreated"):
        files.append({"path": ".opencode", "action": "removed-directory-if-empty"})
    return {
        "ok": True,
        "dryRun": dry_run,
        "changed": True,
        "projectRoot": str(root),
        "activationId": marker["activationId"],
        "instructionsFile": target_rel,
        "files": files,
        "backup": backup_path,
    }


def project_status(config: config_mod.V3Config, path: str | Path | None = None) -> dict[str, Any]:
    detected = find_project_root(path)
    root: Path = detected["root"]
    warnings: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    marker = None
    try:
        marker = _read_marker(root)
    except EngineError as exc:
        conflicts.append({"path": MARKER_REL.as_posix(), "reason": exc.message, "code": exc.code})
    template = None
    try:
        template = template_info(config)
    except EngineError as exc:
        conflicts.append({"path": str(config.template_path), "reason": exc.message, "code": exc.code})
    if marker is None:
        stray = []
        for rel in ("AGENTS.md", "CLAUDE.md"):
            p = root / rel
            if p.exists() or p.is_symlink():
                try:
                    text = p.read_bytes().decode("utf-8-sig")
                    if _parse_block(text) is not None:
                        stray.append(rel)
                except Exception:
                    pass
        if stray:
            conflicts.append({"path": stray[0], "reason": "managed block exists without activation marker"})
        active = bool(marker) and not conflicts
        return {
            "ok": True,
            "active": active,
            "state": "active" if active else ("conflict" if conflicts else "inactive"),
            "projectRoot": str(root),
            "detectedBy": detected["detectedBy"],
            "instructionsFile": None,
            "activationId": None,
            "blockCurrent": False,
            "templateOutdated": False,
            "files": [],
            "warnings": warnings,
            "conflicts": conflicts,
        }
    target_rel = marker["instructionsFile"]
    target = root / target_rel
    raw, existed, text, _has_bom = _decode_file(target) if (target.exists() or target.is_symlink()) else (None, False, "", False)
    block_current = False
    outdated = False
    if not existed:
        conflicts.append({"path": target_rel, "reason": "instruction file is missing"})
    else:
        try:
            block = _parse_block(text)
            if block is None:
                conflicts.append({"path": target_rel, "reason": "managed block is missing"})
            elif template is not None:
                if block["sha256"] == template["sha256"]:
                    block_current = True
                elif block["sha256"] == marker["templateSha256"]:
                    outdated = marker["templateSha256"] != template["sha256"]
                else:
                    conflicts.append({"path": target_rel, "reason": "managed block was modified or matches no known template"})
                hits = _conflict_tokens_outside_block(text, block)
                if hits:
                    warnings.append({"path": target_rel, "reason": "unmarked product tokens outside managed block", "tokens": hits})
        except EngineError as exc:
            conflicts.append({"path": target_rel, "reason": exc.message, "code": exc.code})
        if target_rel == "AGENTS.md" and (root / "CLAUDE.md").exists():
            warnings.append({"path": "CLAUDE.md", "reason": "CLAUDE.md is present but AGENTS.md is effective"})
    nested = _scan_nested_instructions(root, target_rel)
    for item in nested:
        warnings.append({"path": item["path"], "reason": "; ".join(item["conflicts"])})
    active = not conflicts
    return {
        "ok": True,
        "active": active,
        "state": "active" if active else "conflict",
        "projectRoot": str(root),
        "detectedBy": detected["detectedBy"],
        "instructionsFile": target_rel,
        "activationId": marker.get("activationId"),
        "templateOutdated": outdated,
        "blockCurrent": block_current,
        "files": [target_rel, MARKER_REL.as_posix()],
        "warnings": warnings,
        "conflicts": conflicts,
    }


def restore_project_backup(
    config: config_mod.V3Config,
    backup_path: str | Path,
    path: str | Path | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    detected = find_project_root(path)
    root: Path = detected["root"]
    backup = Path(os.path.expanduser(str(backup_path)))
    if backup.is_dir():
        backup = backup / "backup.json"
    if not backup.is_file():
        raise _err("E_BACKUP_NOT_FOUND", f"project backup metadata not found: {backup}", details={"path": str(backup)})
    try:
        meta = loads_strict(backup.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, StrictJSONError) as exc:
        raise _err("E_BACKUP_INVALID", f"cannot read project backup metadata: {exc}", details={"path": str(backup)}) from exc
    if not isinstance(meta, dict) or meta.get("kind") != "project-activation" or meta.get("schemaVersion") != 1:
        raise _err("E_BACKUP_INVALID", "not a V3 project activation backup", details={"path": str(backup)})
    saved_root = Path(str(meta.get("projectRoot") or "")).resolve(strict=False)
    if saved_root != root.resolve():
        raise _err(
            "E_BACKUP_PROJECT_MISMATCH",
            "backup belongs to a different project checkout",
            details={"backupProjectRoot": str(saved_root), "currentProjectRoot": str(root.resolve())},
        )
    entries = meta.get("entries")
    if not isinstance(entries, list):
        raise _err("E_BACKUP_INVALID", "backup entries must be an array")
    base_dir = backup.parent
    planned = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise _err("E_BACKUP_INVALID", "invalid backup entry")
        rel = entry["path"]
        if rel not in ("AGENTS.md", "CLAUDE.md", MARKER_REL.as_posix()):
            raise _err("E_BACKUP_INVALID", "backup entry path is outside allowed project files", details={"path": rel})
        planned.append(entry)
    if not dry_run:
        for entry in planned:
            rel = entry["path"]
            target = root / rel
            if entry.get("existed"):
                backup_name = entry.get("backupFile")
                if not isinstance(backup_name, str):
                    raise _err("E_BACKUP_INVALID", "backup entry is missing backupFile", details={"path": rel})
                source = base_dir / "files" / backup_name
                if not source.is_file():
                    raise _err("E_BACKUP_INVALID", "backup file is missing", details={"path": str(source)})
                _atomic_write(target, source.read_bytes())
            else:
                if target.is_file() or target.is_symlink():
                    target.unlink()
        # Remove empty .opencode if marker restored as absent.
        marker_entry = next((e for e in planned if e["path"] == MARKER_REL.as_posix()), None)
        if marker_entry is not None and not marker_entry.get("existed"):
            try:
                (root / ".opencode").rmdir()
            except OSError:
                pass
    return {
        "ok": True,
        "dryRun": dry_run,
        "projectRoot": str(root),
        "backup": str(backup),
        "restored": [e["path"] for e in planned],
    }
