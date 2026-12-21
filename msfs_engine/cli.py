"""Canonical CLI for the MSFS engine.

Commands write one concise JSON object to stdout on success and one structured
JSON error envelope to stderr on failure. The CLI remains independent from
OpenCode and is the canonical administrative/test interface.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import (
    __version__,
    apply as apply_engine,
    approval,
    authority,
    ingest,
    installer,
    journal,
    ledger,
    registry,
    schema,
    tooling,
    validation,
    version_gate,
    views,
    websearch,
)
from .baseline import compute_manifest, verify_manifest
from . import config as config_mod
from .config import EngineConfig, load_config
from .diagnostics import engine_info, module_status
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict
from .receipts import dumps, success_receipt


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # pragma: no cover - exercised via CLI
        raise EngineError(
            "E_CLI_ARGUMENT",
            message,
            details={"usage": self.format_usage().strip()},
            exit_code=2,
        )


def _add_config_option(parser: argparse.ArgumentParser, *, suppress_default: bool = False) -> None:
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=argparse.SUPPRESS if suppress_default else None,
        help="path to the engine JSON configuration file (default: MSFS_ENGINE_CONFIG or built-in defaults)",
    )


def _resolve_arg_path(raw: str, *, base_dir: Path | None = None) -> Path:
    try:
        p = Path(os.path.expanduser(raw))
    except (OSError, ValueError) as exc:
        raise EngineError(
            "E_CLI_ARGUMENT",
            f"invalid path argument: {exc}",
            details={"reason": str(exc)},
            exit_code=2,
        ) from exc
    if not p.is_absolute():
        p = (base_dir if base_dir is not None else Path.cwd()) / p
    return p.resolve(strict=False)


def _cache_path(args: argparse.Namespace, config: EngineConfig) -> Path:
    raw_cache = getattr(args, "cache", None)
    if raw_cache:
        return _resolve_arg_path(raw_cache)
    return config.paths.cache


def _cmd_version(_args: argparse.Namespace) -> dict[str, Any]:
    return success_receipt(command="version", engine=engine_info())


def _cmd_health(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    return success_receipt(
        command="health",
        engine=engine_info(),
        modules=module_status(),
        config_source=str(config.source) if config.source is not None else None,
        path_status=config.path_status(),
    )


def _cmd_config_check(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    path_status = config.validate_paths(require_cache=True)
    return success_receipt(
        command="config_check",
        config=config.to_dict(),
        path_status=path_status,
    )


def _cmd_config_roots(args: argparse.Namespace) -> dict[str, Any]:
    """Read-only resolved filesystem scopes for installed plugin enforcement."""
    config = load_config(args.config)
    sdk = config.sdk
    result = {
        "sdk": str(sdk.root) if sdk.root is not None else None,
        "documentation": str(sdk.documentation) if sdk.documentation is not None else None,
        "samples": str(sdk.samples) if sdk.samples is not None else None,
        "staging": str(config.paths.staging),
    }
    return success_receipt(command="config_roots", result=result)


def _cmd_config_set_feature(args: argparse.Namespace) -> dict[str, Any]:
    raw = str(args.value).strip().lower()
    if raw in ("on", "true", "enable", "enabled", "1"):
        enabled = True
    elif raw in ("off", "false", "disable", "disabled", "0"):
        enabled = False
    else:
        raise EngineError(
            "E_CLI_ARGUMENT",
            "feature value must be one of: on/off, true/false, enable/disable",
            details={"value": args.value},
            exit_code=2,
        )
    result = config_mod.set_feature_flag(args.config, args.feature, enabled)
    return success_receipt(command="config_set_feature", result=result)


def _cmd_config_websearch_readiness(args: argparse.Namespace) -> dict[str, Any]:
    if args.opencode_config_dir:
        config_dir = _resolve_arg_path(args.opencode_config_dir)
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(os.path.expanduser(xdg)) if xdg else Path.home() / ".config"
        config_dir = (base / "opencode").resolve(strict=False)
    directory = _resolve_arg_path(args.directory) if args.directory else Path.cwd().resolve()
    result = websearch.readiness(config_dir, directory=directory)
    if args.headless or args.require_websearch:
        websearch.assert_headless_ready(result, require_websearch=bool(args.require_websearch))
    return success_receipt(command="config_websearch_readiness", result=result)


def _cmd_ingest_recover(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    result = ingest.recover_ingest(
        config,
        inventory_path=args.inventory,
        cleanup=bool(args.cleanup and not args.dry_run),
    )
    return success_receipt(command="ingest_recover", result=result)


def _cmd_ingest_prepare(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    result = ingest.prepare_dump(config, args.dump, stem=args.stem)
    return success_receipt(command="ingest_prepare", result=result)


def _cmd_ingest_consolidate(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    payload = _read_json_source(args.items, label="inventory items")
    items = payload.get("items") if isinstance(payload, dict) else payload
    result = ingest.consolidate_inventory(config, inventory_path=args.inventory, items=items)
    return success_receipt(command="ingest_consolidate", result=result)


def _cmd_ingest_sync(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    result = ingest.sync_inventory(config, inventory_path=args.inventory)
    return success_receipt(command="ingest_sync", result=result)


def _cmd_ingest_resolve(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    result = ingest.record_disposition(
        config,
        inventory_path=args.inventory,
        item_id=args.item_id,
        disposition=args.disposition,
        reason=args.reason,
        result_refs=args.result_ref or None,
    )
    return success_receipt(command="ingest_resolve", result=result)


def _cmd_ingest_record_receipt(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    result = ingest.record_receipt(
        config,
        inventory_path=args.inventory,
        batch_id=args.batch_id,
        change_set_id=args.change_set_id,
        receipt_id=args.receipt_id,
        item_ids=args.item_id or None,
    )
    return success_receipt(command="ingest_record_receipt", result=result)


def _cmd_baseline_manifest(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    cache = _cache_path(args, config)
    manifest = compute_manifest(cache)
    return success_receipt(
        command="baseline_manifest",
        cache=str(cache),
        manifest=manifest,
    )


def _cmd_baseline_verify(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    cache = _cache_path(args, config)
    manifest_path = _resolve_arg_path(args.manifest)
    actual, differences = verify_manifest(cache, manifest_path)
    if differences:
        raise EngineError(
            "E_BASELINE_MISMATCH",
            "cache does not match the frozen baseline manifest",
            details={
                "cache": str(cache),
                "manifest": str(manifest_path),
                "differences": differences,
            },
            exit_code=1,
        )
    return success_receipt(
        command="baseline_verify",
        cache=str(cache),
        manifest=str(manifest_path),
        file=actual["file"],
        counts=actual["counts"],
    )


def _read_json_source(raw: str, *, label: str) -> Any:
    if raw == "-":
        text = sys.stdin.read()
        source = "stdin"
    else:
        path = _resolve_arg_path(raw)
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError as exc:
            raise EngineError(
                "E_CLI_FILE_NOT_FOUND",
                f"{label} file not found: {path}",
                details={"path": str(path)},
                exit_code=2,
            ) from exc
        except OSError as exc:
            raise EngineError(
                "E_CLI_FILE_READ",
                f"cannot read {label} file: {exc}",
                details={"path": str(path), "reason": str(exc)},
                exit_code=2,
            ) from exc
        source = str(path)
    try:
        return loads_strict(text)
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_CLI_INVALID_JSON",
            f"{label} is not valid JSON: {exc.msg}",
            details={"source": source, "line": exc.lineno, "column": exc.colno},
            exit_code=2,
        ) from exc
    except StrictJSONError as exc:
        raise EngineError(
            "E_CLI_INVALID_JSON",
            f"{label} is not valid JSON: {exc}",
            details={"source": source, "reason": str(exc)},
            exit_code=2,
        ) from exc


def _cmd_schema_summary(args: argparse.Namespace) -> dict[str, Any]:
    summary = schema.schema_summary(args.guide)
    return success_receipt(command="schema_summary", schema=summary)


def _cmd_schema_tools(_args: argparse.Namespace) -> dict[str, Any]:
    return success_receipt(command="schema_tools", manifest=tooling.tool_manifest())


def _cmd_schema_permissions(_args: argparse.Namespace) -> dict[str, Any]:
    return success_receipt(command="schema_permissions", profiles=tooling.permission_profiles())


def _cache_binding_guard(config: Any, fn: Callable[[], Any]) -> Any:
    cache_path = Path(config.paths.cache)
    lock = journal.CacheFileLock(
        journal.cache_lock_path_for(cache_path),
        timeout_seconds=config.runtime.lock_timeout_seconds,
    )
    lock.acquire()
    try:
        journal.ensure_cache_binding(
            config,
            cache_path,
            created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        return fn()
    finally:
        lock.release()


def _cmd_tool_call(args: argparse.Namespace) -> dict[str, Any]:
    started = time.monotonic()
    envelope = _read_json_source(args.file, label="tool call")
    if not isinstance(envelope, dict) or not isinstance(envelope.get("arguments"), dict):
        raise EngineError(
            "E_CLI_ARGUMENT",
            "tool call envelope must contain an `arguments` object",
            exit_code=2,
        )
    runtime = envelope.get("runtime") if isinstance(envelope.get("runtime"), dict) else {}
    invocation_id = envelope.get("invocationId")
    action = tooling.TOOL_BY_NAME.get(args.tool, {}).get("action")
    config = load_config(args.config)

    def duration_ms() -> int:
        return int(round((time.monotonic() - started) * 1000))

    try:
        result = tooling.call_tool(
            args.tool,
            envelope["arguments"],
            config=config,
            runtime=runtime,
            enforce_runtime_policy=True,
        )
    except EngineError as exc:
        if runtime:
            try:
                ledger.record_event(
                    config,
                    tool=args.tool,
                    action=action,
                    runtime=runtime,
                    outcome="failed",
                    code=exc.code,
                    duration_ms=duration_ms(),
                    invocation_id=invocation_id if isinstance(invocation_id, str) else None,
                    result=exc.details,
                )
            except EngineError:
                pass
        raise
    response: dict[str, Any] = {
        "tool": args.tool,
        "action": action,
        "result": result,
    }
    if runtime:
        try:
            ledger.record_event(
                config,
                tool=args.tool,
                action=action,
                runtime=runtime,
                outcome="executed",
                duration_ms=duration_ms(),
                invocation_id=invocation_id if isinstance(invocation_id, str) else None,
                result=result if isinstance(result, dict) else {},
            )
        except EngineError as exc:
            response["ledgerWarning"] = exc.code
    return success_receipt(**response)


def _cmd_ledger_record(args: argparse.Namespace) -> dict[str, Any]:
    envelope = _read_json_source(args.file, label="ledger event")
    if not isinstance(envelope, dict):
        raise EngineError("E_CLI_ARGUMENT", "ledger event must be a JSON object", exit_code=2)
    config = load_config(args.config)
    runtime = envelope.get("runtime") if isinstance(envelope.get("runtime"), dict) else {}
    result = ledger.record_event(
        config,
        tool=str(envelope.get("tool", "")),
        action=envelope.get("action") if isinstance(envelope.get("action"), str) else None,
        runtime=runtime,
        outcome=str(envelope.get("outcome", "")),
        code=envelope.get("code") if isinstance(envelope.get("code"), str) else None,
        duration_ms=envelope.get("durationMs") if isinstance(envelope.get("durationMs"), (int, float)) else 0,
        invocation_id=envelope.get("invocationId") if isinstance(envelope.get("invocationId"), str) else None,
        result=envelope.get("result") if isinstance(envelope.get("result"), dict) else None,
    )
    return success_receipt(command="ledger_record", result=result)


def _cmd_ledger_hook(args: argparse.Namespace) -> dict[str, Any]:
    envelope = _read_json_source(args.file, label="ledger hook")
    if not isinstance(envelope, dict):
        raise EngineError("E_CLI_ARGUMENT", "ledger hook event must be a JSON object", exit_code=2)
    config = load_config(args.config)
    runtime = envelope.get("runtime") if isinstance(envelope.get("runtime"), dict) else {}
    result = ledger.record_hook_observation(
        config,
        tool=envelope.get("tool") if isinstance(envelope.get("tool"), str) else None,
        runtime=runtime,
        kind=str(envelope.get("kind", "outer_execute")),
    )
    return success_receipt(command="ledger_hook", result=result)


def _cmd_ledger_summary(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    result = ledger.summary(config, include_events=bool(args.events), limit=args.limit)
    return success_receipt(command="ledger_summary", result=result)


def _cmd_validate_cache(args: argparse.Namespace) -> dict[str, Any]:
    if args.file:
        cache_path = _resolve_arg_path(args.file)
    else:
        config = load_config(args.config)
        cache_path = config.paths.cache
    report = validation.validate_cache_file(
        cache_path,
        guide_path=args.guide,
        legacy_registry_path=args.legacy_registry,
    )
    if not report["ok"]:
        raise EngineError(
            "E_CACHE_INVALID",
            "cache validation failed",
            details={"report": report},
            exit_code=1,
        )
    return success_receipt(command="validate_cache", report=report)


def _cmd_validate_payload(args: argparse.Namespace) -> dict[str, Any]:
    payload = _read_json_source(args.file, label="payload")
    report = schema.validate_payload(
        payload,
        args.contract,
        mode=args.mode,
        guide=args.guide,
    )
    if not report["ok"]:
        raise EngineError(
            "E_PAYLOAD_INVALID",
            "payload validation failed",
            details={"report": report},
            exit_code=1,
        )
    return success_receipt(command="validate_payload", report=report)


def _cmd_validate_preconditions(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    cache_path = _resolve_arg_path(args.cache) if args.cache else config.paths.cache
    try:
        cache_data = loads_strict(cache_path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise EngineError(
            "E_CLI_FILE_NOT_FOUND",
            f"cache file not found: {cache_path}",
            details={"path": str(cache_path)},
            exit_code=2,
        ) from exc
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_CLI_INVALID_JSON",
            f"cache is not valid JSON: {exc.msg}",
            details={"path": str(cache_path), "line": exc.lineno, "column": exc.colno},
            exit_code=2,
        ) from exc
    except StrictJSONError as exc:
        raise EngineError(
            "E_CLI_INVALID_JSON",
            f"cache is not valid JSON: {exc}",
            details={"path": str(cache_path), "reason": str(exc)},
            exit_code=2,
        ) from exc
    payload = _read_json_source(args.payload, label="payload")
    report = validation.validate_change_preconditions(
        cache_data,
        payload,
        guide=args.guide,
        legacy_registry=args.legacy_registry,
    )
    if not report["ok"]:
        raise EngineError(
            "E_PRECONDITIONS_FAILED",
            "change preconditions failed",
            details={"report": report},
            exit_code=1,
        )
    return success_receipt(command="validate_preconditions", report=report)


def _cmd_lookup(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    cache_path = _resolve_arg_path(args.cache) if args.cache else config.paths.cache
    result = views.cache_lookup(
        args.query or "",
        cache_path=cache_path,
        config=config,
        view_ref=args.view_ref,
        entry_id=args.entry_id,
        title=args.title,
        category=args.category,
        tag=args.tag,
        status=args.status if args.status else None,
        kind=args.kind,
        limit=args.limit,
        offset=args.offset,
        include_full=args.full,
        snippet_chars=args.snippet_chars,
    )
    return success_receipt(command="lookup", result=result)


def _cmd_entry(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    cache_path = _resolve_arg_path(args.cache) if args.cache else config.paths.cache
    result = views.get_entry(
        args.id,
        cache_path=cache_path,
        config=config,
        view_ref=args.view_ref,
    )
    return success_receipt(command="entry", result=result)


def _cmd_version_gate(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    gate = version_gate.VersionGate(config)
    result = gate.evaluate(
        args.run_id,
        cache_only=args.cache_only,
        offline=args.offline,
        refresh=args.refresh,
        timeout_seconds=args.timeout,
        ttl_seconds=args.ttl,
    )
    return success_receipt(command="version_gate", result=result)


def _parse_json_option(raw: str | None, *, label: str) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        value = loads_strict(raw)
    except (json.JSONDecodeError, StrictJSONError) as exc:
        raise EngineError(
            "E_CLI_INVALID_JSON",
            f"{label} is not valid JSON: {exc}",
            details={"option": label},
            exit_code=2,
        ) from exc
    if not isinstance(value, dict):
        raise EngineError("E_CLI_ARGUMENT", f"{label} must be a JSON object", exit_code=2)
    return value


def _cmd_registry_register_result(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    draft = _read_json_source(args.file, label="result draft")
    metadata = _parse_json_option(args.metadata_json, label="metadata")
    store = registry.ArtifactRegistry(config)
    result = store.register_result(draft, metadata=metadata)
    return success_receipt(command="registry_register_result", result=result)


def _cmd_registry_get_result(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    store = registry.ArtifactRegistry(config)
    result = store.get_result(args.id, summary=args.summary)
    return success_receipt(command="registry_get_result", result=result)


def _cmd_registry_register_evidence(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    proposal = _read_json_source(args.file, label="evidence proposal")
    context = _parse_json_option(args.context_json, label="context")
    store = registry.ArtifactRegistry(config)
    result = store.register_source_evidence(proposal, context=context)
    return success_receipt(command="registry_register_evidence", result=result)


def _cmd_registry_get_evidence(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    store = registry.ArtifactRegistry(config)
    result = store.get_evidence(args.id)
    return success_receipt(command="registry_get_evidence", result=result)


def _cmd_registry_find_evidence(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    store = registry.ArtifactRegistry(config)
    result = store.find_evidence_by_locator(args.locator, rung=args.rung)
    return success_receipt(command="registry_find_evidence", result=result)


def _cmd_registry_mark_evidence(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    store = registry.ArtifactRegistry(config)
    result = store.record_evidence_state(args.id, args.state, note=args.note)
    return success_receipt(command="registry_mark_evidence", result=result)


def _cmd_apply(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    payload = _read_json_source(args.file, label="draft")
    engine = apply_engine.CacheApplyEngine(config)
    receipt = engine.apply(payload, auto=bool(args.auto))
    return receipt


def _cmd_apply_status(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    engine = apply_engine.CacheApplyEngine(config)
    result = engine.status()
    return success_receipt(
        command="apply_status",
        features=dict(config.features),
        result=result,
    )


def _cmd_recover(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    engine = apply_engine.CacheApplyEngine(config)
    result = engine.recover()
    return success_receipt(command="recover", result=result)


def _cmd_consent_status(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    store = approval.LocalApprovalStore(config)
    record = store.get(args.pending_id)
    if record is None:
        raise EngineError(
            "E_APPROVAL_NOT_FOUND",
            "approval record not found",
            details={"pendingId": args.pending_id},
            exit_code=1,
        )
    return success_receipt(
        command="consent_status",
        result={
            "pendingId": record.get("pendingId"),
            "status": record.get("status"),
            "approvalDigest": record.get("approvalDigest"),
            "baseSha256": record.get("baseSha256"),
            "expiresAt": record.get("expiresAt"),
            "summary": record.get("summary"),
            "audit": record.get("audit", []),
        },
    )


def _cmd_consent_approve(args: argparse.Namespace) -> dict[str, Any]:
    if args.auto:
        raise EngineError(
            "E_APPROVAL_NONINTERACTIVE",
            "--auto can never confirm a structural operation; interactive approval is required",
            details={"pendingId": args.pending_id, "reason": "--auto rejected"},
            exit_code=1,
        )
    if not sys.stdin.isatty():
        raise EngineError(
            "E_APPROVAL_NONINTERACTIVE",
            "structural approval requires an interactive terminal on stdin",
            details={"pendingId": args.pending_id, "reason": "stdin is not a TTY"},
            exit_code=1,
        )
    config = load_config(args.config)
    store = approval.LocalApprovalStore(config)
    pending = _cache_binding_guard(config, lambda: store.get(args.pending_id))
    if pending is None:
        raise EngineError(
            "E_APPROVAL_NOT_FOUND",
            "approval record not found",
            details={"pendingId": args.pending_id},
            exit_code=1,
        )
    if pending.get("status") != "pending":
        status_name = pending.get("status")
        code = {
            "approved": "E_APPROVAL_ALREADY_APPROVED",
            "consumed": "E_APPROVAL_CONSUMED",
            "denied": "E_APPROVAL_DENIED",
        }.get(str(status_name), "E_APPROVAL_STATE_CORRUPT")
        raise EngineError(
            code,
            f"approval record is not pending (status={status_name})",
            details={"pendingId": args.pending_id, "status": status_name},
            exit_code=1,
        )
    digest = str(pending.get("approvalDigest", ""))
    expected = f"APPROVE {digest[:12]}"
    prompt_lines = [
        "Structural cache operation requires explicit human confirmation.",
        f"Pending ID: {pending.get('pendingId')}",
        f"Digest: {digest}",
        "Summary: " + json.dumps(pending.get("summary", {}), ensure_ascii=False, sort_keys=True),
        f"Type exactly: {expected}",
    ]
    sys.stderr.write("\n".join(prompt_lines) + "\n> ")
    sys.stderr.flush()
    line = sys.stdin.readline()
    sys.stderr.write("\n")
    sys.stderr.flush()
    confirmed = line != "" and line.rstrip("\r\n") == expected
    record = _cache_binding_guard(
        config,
        lambda: store.approve(args.pending_id, confirmed=confirmed),
    )
    return success_receipt(
        command="consent_approve",
        result={
            "pendingId": record.get("pendingId"),
            "status": record.get("status"),
            "approvalDigest": record.get("approvalDigest"),
            "baseSha256": record.get("baseSha256"),
            "approvedAt": record.get("approvedAt"),
            "expiresAt": record.get("expiresAt"),
        },
    )


def _cmd_consent_deny(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    store = approval.LocalApprovalStore(config)
    record = _cache_binding_guard(config, lambda: store.deny(args.pending_id))
    return success_receipt(
        command="consent_deny",
        result={
            "pendingId": record.get("pendingId"),
            "status": record.get("status"),
            "deniedAt": record.get("deniedAt"),
        },
    )


def _cmd_authority_register(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    draft = _read_json_source(args.file, label="update-request")
    store = authority.AuthorityStore(config)
    record = store.register(draft)
    return success_receipt(command="authority_register", result=record)


def _cmd_authority_get(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    store = authority.AuthorityStore(config)
    record = store.get(args.ref)
    if record is None:
        raise EngineError(
            "E_AUTHORITY_NOT_REGISTERED",
            "authorityRef is not registered as a verified contract-A update request",
            details={"authorityRef": args.ref},
            exit_code=1,
        )
    return success_receipt(command="authority_get", result=record)


def _installer_options_from_args(args: argparse.Namespace) -> installer.InstallOptions:
    return installer.InstallOptions(
        source_root=getattr(args, "source_root", None),
        opencode_cli=getattr(args, "opencode_cli", None),
        opencode_config_dir=getattr(args, "opencode_config_dir", None),
        agents_dir=getattr(args, "agents_dir", None),
        plugin_dir=getattr(args, "plugin_dir", None),
        python=getattr(args, "python", None),
        sdk_root=getattr(args, "sdk_root", None),
        wine_prefix=getattr(args, "wine_prefix", None),
        documentation_path=getattr(args, "documentation_path", None),
        samples_path=getattr(args, "samples_path", None),
        cache_path=getattr(args, "cache_path", None),
        data_dir=getattr(args, "data_dir", None),
        dry_run=bool(getattr(args, "dry_run", False)),
        yes=bool(getattr(args, "yes", False)),
        interactive=bool(getattr(args, "interactive", False)),
        require_sdk=bool(getattr(args, "require_sdk", False)),
        components=getattr(args, "components", None),
        backup_id=getattr(args, "backup_id", None),
        mode=getattr(args, "mode", "standard"),
    )


def _cmd_install(args: argparse.Namespace) -> dict[str, Any]:
    options = _installer_options_from_args(args)
    if options.interactive:
        result = installer.interactive_install(options)
    else:
        result = installer.install(options)
    return success_receipt(command="install", result=result)


def _cmd_uninstall(args: argparse.Namespace) -> dict[str, Any]:
    options = _installer_options_from_args(args)
    result = installer.uninstall(options)
    return success_receipt(command="uninstall", result=result)


def _cmd_rollback(args: argparse.Namespace) -> dict[str, Any]:
    options = _installer_options_from_args(args)
    result = installer.rollback(options)
    return success_receipt(command="rollback", result=result)


def _cmd_install_health(args: argparse.Namespace) -> dict[str, Any]:
    options = _installer_options_from_args(args)
    report = installer.health_check(options)
    if not report["ok"]:
        raise EngineError(
            "E_INSTALL_HEALTH",
            "OpenCode MSFS installation health check failed",
            details={"health": report},
            exit_code=1,
        )
    return success_receipt(command="install_health", result=report)


def build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="msfs_engine",
        description="OpenCode MSFS deterministic engine CLI.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"msfs_engine {__version__}",
    )
    _add_config_option(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    version_parser = subparsers.add_parser("version", help="show engine version")
    version_parser.set_defaults(handler=_cmd_version)

    health_parser = subparsers.add_parser("health", help="show configured paths and module status")
    _add_config_option(health_parser, suppress_default=True)
    health_parser.set_defaults(handler=_cmd_health)

    config_parser = subparsers.add_parser("config", help="configuration commands")
    config_sub = config_parser.add_subparsers(dest="config_command", required=True)
    config_check_parser = config_sub.add_parser("check", help="resolve and validate configuration")
    _add_config_option(config_check_parser, suppress_default=True)
    config_check_parser.set_defaults(handler=_cmd_config_check)
    config_roots_parser = config_sub.add_parser(
        "roots",
        help="show resolved read-only SDK/documentation/samples/staging roots",
    )
    _add_config_option(config_roots_parser, suppress_default=True)
    config_roots_parser.set_defaults(handler=_cmd_config_roots)
    config_feature_parser = config_sub.add_parser(
        "set-feature",
        help="enable or disable a documented feature flag in an existing engine configuration",
    )
    _add_config_option(config_feature_parser, suppress_default=True)
    config_feature_parser.add_argument("feature", help="feature flag name from the configuration schema")
    config_feature_parser.add_argument("value", help="on/off (also true/false, enable/disable)")
    config_feature_parser.set_defaults(handler=_cmd_config_set_feature)
    config_websearch_parser = config_sub.add_parser(
        "websearch-readiness",
        help="read-only Web Search config readiness/preflight for OpenCode V2",
    )
    config_websearch_parser.add_argument(
        "--opencode-config-dir", metavar="PATH", default=None, help="OpenCode global config directory"
    )
    config_websearch_parser.add_argument(
        "--directory", metavar="PATH", default=None, help="OpenCode location/project directory (default: cwd)"
    )
    config_websearch_parser.add_argument(
        "--headless",
        action="store_true",
        help="fail closed for absent/invalid provider configuration that would trigger an interactive form",
    )
    config_websearch_parser.add_argument(
        "--require-websearch",
        action="store_true",
        help="fail unless an explicit websearch.provider is configured",
    )
    config_websearch_parser.set_defaults(handler=_cmd_config_websearch_readiness)

    baseline_parser = subparsers.add_parser("baseline", help="read-only baseline commands")
    baseline_sub = baseline_parser.add_subparsers(dest="baseline_command", required=True)

    manifest_parser = baseline_sub.add_parser("manifest", help="compute the cache manifest")
    _add_config_option(manifest_parser, suppress_default=True)
    manifest_parser.add_argument("--cache", metavar="PATH", help="override cache path")
    manifest_parser.set_defaults(handler=_cmd_baseline_manifest)

    verify_parser = baseline_sub.add_parser("verify", help="verify cache against a frozen manifest")
    _add_config_option(verify_parser, suppress_default=True)
    verify_parser.add_argument("--cache", metavar="PATH", help="override cache path")
    verify_parser.add_argument("--manifest", metavar="PATH", required=True, help="frozen manifest JSON")
    verify_parser.set_defaults(handler=_cmd_baseline_verify)

    schema_parser = subparsers.add_parser("schema", help="schema and contract summary")
    schema_sub = schema_parser.add_subparsers(dest="schema_command", required=True)
    schema_summary_parser = schema_sub.add_parser("summary", help="emit guide-derived schema summary")
    schema_summary_parser.add_argument("--guide", metavar="PATH", help="guide JSON path")
    schema_summary_parser.set_defaults(handler=_cmd_schema_summary)
    schema_tools_parser = schema_sub.add_parser("tools", help="emit the normative OpenCode tool manifest")
    schema_tools_parser.set_defaults(handler=_cmd_schema_tools)
    schema_permissions_parser = schema_sub.add_parser(
        "permissions", help="emit M6-ready per-role plugin permission profiles"
    )
    schema_permissions_parser.set_defaults(handler=_cmd_schema_permissions)

    validate_parser = subparsers.add_parser("validate", help="read-only validation commands")
    validate_sub = validate_parser.add_subparsers(dest="validate_command", required=True)

    cache_parser = validate_sub.add_parser("cache", help="validate cache structure and references")
    _add_config_option(cache_parser, suppress_default=True)
    cache_parser.add_argument("--file", metavar="PATH", help="cache file (default: configured cache)")
    cache_parser.add_argument("--guide", metavar="PATH", help="guide JSON path")
    cache_parser.add_argument("--legacy-registry", metavar="PATH", help="legacy exception registry JSON")
    cache_parser.set_defaults(handler=_cmd_validate_cache)

    payload_parser = validate_sub.add_parser("payload", help="validate a draft/envelope/receipt payload")
    payload_parser.add_argument("--contract", metavar="NAME", help="contract name (default: payload field)")
    payload_parser.add_argument(
        "--mode",
        choices=("auto", "draft", "envelope", "receipt"),
        default="auto",
        help="validation mode (default: auto)",
    )
    payload_parser.add_argument("--file", metavar="PATH", default="-", help="JSON file or '-' for stdin")
    payload_parser.add_argument("--guide", metavar="PATH", help="guide JSON path")
    payload_parser.set_defaults(handler=_cmd_validate_payload)

    preconditions_parser = validate_sub.add_parser(
        "preconditions", help="validate change-set/structural preconditions against a cache snapshot"
    )
    _add_config_option(preconditions_parser, suppress_default=True)
    preconditions_parser.add_argument("--cache", metavar="PATH", help="cache file (default: configured cache)")
    preconditions_parser.add_argument("--payload", metavar="PATH", required=True, help="payload JSON file or '-'")
    preconditions_parser.add_argument("--guide", metavar="PATH", help="guide JSON path")
    preconditions_parser.add_argument("--legacy-registry", metavar="PATH", help="legacy exception registry JSON")
    preconditions_parser.set_defaults(handler=_cmd_validate_preconditions)

    lookup_parser = subparsers.add_parser("lookup", help="deterministic read-only cache lookup")
    _add_config_option(lookup_parser, suppress_default=True)
    lookup_parser.add_argument("--query", metavar="TEXT", default="", help="full-text query terms")
    lookup_parser.add_argument("--entry-id", metavar="UUID", help="exact entry id filter")
    lookup_parser.add_argument("--title", metavar="TEXT", help="title substring filter")
    lookup_parser.add_argument("--category", metavar="NAME", help="category title/number filter")
    lookup_parser.add_argument("--tag", metavar="TAG", help="exact tag filter")
    lookup_parser.add_argument("--status", action="append", metavar="STATUS", help="statusValues filter (repeatable)")
    lookup_parser.add_argument("--kind", metavar="KIND", help="kind filter")
    lookup_parser.add_argument("--limit", type=int, default=None, help="maximum results (capped by config)")
    lookup_parser.add_argument("--offset", type=int, default=0, help="pagination offset")
    lookup_parser.add_argument("--full", action="store_true", help="include full entries")
    lookup_parser.add_argument("--snippet-chars", type=int, default=None, help="snippet length override")
    lookup_parser.add_argument("--cache", metavar="PATH", help="cache file (default: configured cache)")
    lookup_parser.add_argument("--view-ref", metavar="REF", help="expected view reference")
    lookup_parser.set_defaults(handler=_cmd_lookup)

    entry_parser = subparsers.add_parser("entry", help="get one full cache entry by id")
    _add_config_option(entry_parser, suppress_default=True)
    entry_parser.add_argument("--id", required=True, metavar="UUID", help="entry id")
    entry_parser.add_argument("--cache", metavar="PATH", help="cache file (default: configured cache)")
    entry_parser.add_argument("--view-ref", metavar="REF", help="expected view reference")
    entry_parser.set_defaults(handler=_cmd_entry)

    gate_parser = subparsers.add_parser("version-gate", help="run the lazy SDK version gate")
    _add_config_option(gate_parser, suppress_default=True)
    gate_parser.add_argument("--run-id", default="cli", help="run identifier for reuse/TTL")
    gate_parser.add_argument("--cache-only", action="store_true", help="never contact remote")
    gate_parser.add_argument("--offline", action="store_true", help="offline mode; never contact remote")
    gate_parser.add_argument("--refresh", action="store_true", help="force a new remote check")
    gate_parser.add_argument("--timeout", type=float, default=None, help="remote timeout seconds")
    gate_parser.add_argument("--ttl", type=int, default=None, help="run TTL seconds")
    gate_parser.set_defaults(handler=_cmd_version_gate)

    registry_parser = subparsers.add_parser("registry", help="evidence and artifact registry commands")
    registry_sub = registry_parser.add_subparsers(dest="registry_command", required=True)

    rr = registry_sub.add_parser("register-result", help="register a research/scout result draft")
    _add_config_option(rr, suppress_default=True)
    rr.add_argument("--file", metavar="PATH", default="-", help="draft JSON file or '-' for stdin")
    rr.add_argument("--metadata-json", metavar="JSON", help="optional envelope metadata JSON object")
    rr.set_defaults(handler=_cmd_registry_register_result)

    gr = registry_sub.add_parser("get-result", help="get a registered result by id")
    _add_config_option(gr, suppress_default=True)
    gr.add_argument("--id", required=True, metavar="ID", help="result id")
    gr.add_argument("--summary", action="store_true", help="return compact summary only")
    gr.set_defaults(handler=_cmd_registry_get_result)

    re = registry_sub.add_parser("register-evidence", help="register a source-evidence proposal")
    _add_config_option(re, suppress_default=True)
    re.add_argument("--file", metavar="PATH", default="-", help="proposal JSON file or '-' for stdin")
    re.add_argument("--context-json", metavar="JSON", help="optional acquisition context JSON object")
    re.set_defaults(handler=_cmd_registry_register_evidence)

    ge = registry_sub.add_parser("get-evidence", help="get a registered evidence record")
    _add_config_option(ge, suppress_default=True)
    ge.add_argument("--id", required=True, metavar="ID", help="evidence id")
    ge.set_defaults(handler=_cmd_registry_get_evidence)

    fe = registry_sub.add_parser("find-evidence", help="find evidence records by locator")
    _add_config_option(fe, suppress_default=True)
    fe.add_argument("--locator", required=True, help="original locator")
    fe.add_argument("--rung", help="optional canonical rung filter")
    fe.set_defaults(handler=_cmd_registry_find_evidence)

    me = registry_sub.add_parser("mark-evidence", help="record a forward evidence state transition")
    _add_config_option(me, suppress_default=True)
    me.add_argument("--id", required=True, metavar="ID", help="evidence id")
    me.add_argument("--state", required=True, choices=registry.EVIDENCE_STATES, help="target state")
    me.add_argument("--note", default=None, help="optional transition note")
    me.set_defaults(handler=_cmd_registry_mark_evidence)

    apply_parser = subparsers.add_parser(
        "apply", help="atomically apply a validated change-set or structural-request draft"
    )
    _add_config_option(apply_parser, suppress_default=True)
    apply_parser.add_argument(
        "--file", metavar="PATH", default="-", help="draft JSON file or '-' for stdin"
    )
    apply_parser.add_argument(
        "--auto",
        action="store_true",
        help="compatibility flag; never creates or satisfies structural consent",
    )
    apply_parser.set_defaults(handler=_cmd_apply)

    apply_status_parser = subparsers.add_parser(
        "apply-status", help="read-only journal/legacy active state status"
    )
    _add_config_option(apply_status_parser, suppress_default=True)
    apply_status_parser.set_defaults(handler=_cmd_apply_status)

    recover_parser = subparsers.add_parser(
        "recover", help="deterministically reconcile an incomplete cache transaction"
    )
    _add_config_option(recover_parser, suppress_default=True)
    recover_parser.set_defaults(handler=_cmd_recover)

    consent_parser = subparsers.add_parser(
        "consent", help="local structural consent records"
    )
    consent_sub = consent_parser.add_subparsers(dest="consent_command", required=True)

    consent_approve = consent_sub.add_parser(
        "approve", help="interactively confirm a pending structural operation"
    )
    _add_config_option(consent_approve, suppress_default=True)
    consent_approve.add_argument("--pending-id", required=True, metavar="ID", help="pending approval id")
    consent_approve.add_argument(
        "--auto", action="store_true", help="rejected; --auto can never grant consent"
    )
    consent_approve.set_defaults(handler=_cmd_consent_approve)

    consent_deny = consent_sub.add_parser("deny", help="deny a pending structural operation")
    _add_config_option(consent_deny, suppress_default=True)
    consent_deny.add_argument("--pending-id", required=True, metavar="ID", help="pending approval id")
    consent_deny.set_defaults(handler=_cmd_consent_deny)

    consent_status = consent_sub.add_parser("status", help="show a local approval record")
    _add_config_option(consent_status, suppress_default=True)
    consent_status.add_argument("--pending-id", required=True, metavar="ID", help="pending approval id")
    consent_status.set_defaults(handler=_cmd_consent_status)

    authority_parser = subparsers.add_parser(
        "authority", help="local immutable contract-A update-request registry"
    )
    authority_sub = authority_parser.add_subparsers(dest="authority_command", required=True)
    auth_register = authority_sub.add_parser(
        "register", help="register an update-request containing exact contract-A authority"
    )
    _add_config_option(auth_register, suppress_default=True)
    auth_register.add_argument(
        "--file", metavar="PATH", default="-", help="update-request JSON file or '-' for stdin"
    )
    auth_register.set_defaults(handler=_cmd_authority_register)
    auth_get = authority_sub.add_parser("get", help="read a registered authority record")
    _add_config_option(auth_get, suppress_default=True)
    auth_get.add_argument("--ref", required=True, metavar="REF", help="authorityRef")
    auth_get.set_defaults(handler=_cmd_authority_get)

    tool_call_parser = subparsers.add_parser(
        "tool-call",
        help="execute one normative OpenCode plugin tool with structured stdin arguments (plugin adapter)",
    )
    _add_config_option(tool_call_parser, suppress_default=True)
    tool_call_parser.add_argument("tool", metavar="TOOL", help="manifest tool name")
    tool_call_parser.add_argument(
        "--file", metavar="PATH", default="-", help="tool-call envelope JSON file or '-' for stdin"
    )
    tool_call_parser.set_defaults(handler=_cmd_tool_call)

    ledger_parser = subparsers.add_parser("ledger", help="deterministic plugin accounting ledger")
    ledger_sub = ledger_parser.add_subparsers(dest="ledger_command", required=True)
    ledger_record = ledger_sub.add_parser("record", help="record one invocation outcome")
    _add_config_option(ledger_record, suppress_default=True)
    ledger_record.add_argument("--file", metavar="PATH", default="-", help="ledger event JSON or '-' for stdin")
    ledger_record.set_defaults(handler=_cmd_ledger_record)
    ledger_hook = ledger_sub.add_parser("hook", help="record hook telemetry without double counting")
    _add_config_option(ledger_hook, suppress_default=True)
    ledger_hook.add_argument("--file", metavar="PATH", default="-", help="hook event JSON or '-' for stdin")
    ledger_hook.set_defaults(handler=_cmd_ledger_hook)
    ledger_summary = ledger_sub.add_parser("summary", help="read aggregated ledger counters")
    _add_config_option(ledger_summary, suppress_default=True)
    ledger_summary.add_argument("--events", action="store_true", help="include recent events")
    ledger_summary.add_argument("--limit", type=int, default=50, help="recent event limit (default 50)")
    ledger_summary.set_defaults(handler=_cmd_ledger_summary)


    ingest_parser = subparsers.add_parser(
        "ingest", help="engine-managed dump-ingestion workflow, recovery state and safe cleanup"
    )
    ingest_sub = ingest_parser.add_subparsers(dest="ingest_command", required=True)
    ingest_recover_parser = ingest_sub.add_parser(
        "recover", help="classify inventory artifacts, applied receipts and pending operations; optionally clean up safely"
    )
    _add_config_option(ingest_recover_parser, suppress_default=True)
    ingest_recover_parser.add_argument(
        "--inventory", metavar="PATH", default=None, help="staged inventory path inside configured staging"
    )
    ingest_recover_parser.add_argument(
        "--cleanup",
        action="store_true",
        help="remove transient staging files only when computed workflow state proves cleanup safe",
    )
    ingest_recover_parser.add_argument(
        "--dry-run", action="store_true", help="report recovery/cleanup state without deleting anything"
    )
    ingest_recover_parser.set_defaults(handler=_cmd_ingest_recover)

    ingest_prepare_parser = ingest_sub.add_parser(
        "prepare", help="run canonical dump shaping utilities and create the staged inventory atomically"
    )
    _add_config_option(ingest_prepare_parser, suppress_default=True)
    ingest_prepare_parser.add_argument("--dump", required=True, metavar="PATH", help="raw dump path (read-only)")
    ingest_prepare_parser.add_argument("--stem", default=None, help="inventory/extract stem (default: dump basename)")
    ingest_prepare_parser.set_defaults(handler=_cmd_ingest_prepare)

    ingest_consolidate_parser = ingest_sub.add_parser(
        "consolidate", help="write Updater-selected semantic items with engine ids, refs and cache candidates"
    )
    _add_config_option(ingest_consolidate_parser, suppress_default=True)
    ingest_consolidate_parser.add_argument("--inventory", default=None, metavar="PATH")
    ingest_consolidate_parser.add_argument("--items", required=True, metavar="PATH", help="JSON items array or {'items': [...]} file or '-'")
    ingest_consolidate_parser.set_defaults(handler=_cmd_ingest_consolidate)

    ingest_sync_parser = ingest_sub.add_parser(
        "sync", help="reconcile inventory state atomically and identify the ready batch/flush"
    )
    _add_config_option(ingest_sync_parser, suppress_default=True)
    ingest_sync_parser.add_argument("--inventory", default=None, metavar="PATH")
    ingest_sync_parser.set_defaults(handler=_cmd_ingest_sync)

    ingest_resolve_parser = ingest_sub.add_parser(
        "resolve", help="record an explicit semantically motivated drop/no-mutation disposition"
    )
    _add_config_option(ingest_resolve_parser, suppress_default=True)
    ingest_resolve_parser.add_argument("--inventory", default=None, metavar="PATH")
    ingest_resolve_parser.add_argument("--item-id", required=True, metavar="ID")
    ingest_resolve_parser.add_argument("--disposition", required=True, choices=sorted(ingest._DISPOSITIONS))
    ingest_resolve_parser.add_argument("--reason", required=True, help="traceable semantic reason")
    ingest_resolve_parser.add_argument("--result-ref", action="append", default=[], metavar="REF")
    ingest_resolve_parser.set_defaults(handler=_cmd_ingest_resolve)

    ingest_receipt_parser = ingest_sub.add_parser(
        "record-receipt", help="associate a verified completed Writer receipt with the engine batch"
    )
    _add_config_option(ingest_receipt_parser, suppress_default=True)
    ingest_receipt_parser.add_argument("--inventory", default=None, metavar="PATH")
    ingest_receipt_parser.add_argument("--batch-id", required=True, metavar="ID")
    ingest_receipt_parser.add_argument("--change-set-id", default=None, metavar="ID")
    ingest_receipt_parser.add_argument("--receipt-id", default=None, metavar="ID")
    ingest_receipt_parser.add_argument("--item-id", action="append", default=[], metavar="ID")
    ingest_receipt_parser.set_defaults(handler=_cmd_ingest_record_receipt)

    install_parser = subparsers.add_parser(
        "install", help="install, update or migrate OpenCode MSFS (agents, plugin, config)"
    )
    install_parser.add_argument("--repo", dest="source_root", metavar="PATH", help="OpenCode MSFS source checkout")
    install_parser.add_argument("--opencode-cli", metavar="PATH", help="effective OpenCode V2 CLI executable")
    install_parser.add_argument("--opencode-config-dir", metavar="PATH", help="OpenCode global config directory")
    install_parser.add_argument("--agents-dir", metavar="PATH", help="legacy override for the agents directory")
    install_parser.add_argument("--plugin-dir", metavar="PATH", help="override plugin install directory")
    install_parser.add_argument("--python", metavar="PATH", help="Python >= 3.10 interpreter for the engine")
    install_parser.add_argument("--sdk", dest="sdk_root", metavar="PATH", help="MSFS SDK root (native or Windows path)")
    install_parser.add_argument("--wine-prefix", metavar="PATH", help="Wine/Proton prefix for Windows SDK paths")
    install_parser.add_argument("--docs", dest="documentation_path", metavar="PATH", help="separate local Documentation root")
    install_parser.add_argument("--samples", dest="samples_path", metavar="PATH", help="separate Samples root")
    install_parser.add_argument("--cache", dest="cache_path", metavar="PATH", help="existing or desired user cache path")
    install_parser.add_argument("--data-dir", metavar="PATH", help="central user data directory")
    install_parser.add_argument(
        "--mode", choices=("standard", "development"), default="standard",
        help="standard deploys a managed runtime copy; development links this source checkout",
    )
    install_parser.add_argument("--dry-run", action="store_true", help="preview actions without writing")
    install_parser.add_argument("--yes", "--non-interactive", dest="yes", action="store_true", help="non-interactive mode")
    install_parser.add_argument("--interactive", action="store_true", help="simple text UI for configuration")
    install_parser.add_argument("--require-sdk", action="store_true", help="fail if no SDK root is configured/detected")
    install_parser.set_defaults(handler=_cmd_install)

    uninstall_parser = subparsers.add_parser(
        "uninstall", help="selectively remove installed OpenCode MSFS components"
    )
    uninstall_parser.add_argument("--opencode-config-dir", metavar="PATH", help="OpenCode global config directory")
    uninstall_parser.add_argument("--agents-dir", metavar="PATH", help="legacy override for the agents directory")
    uninstall_parser.add_argument("--plugin-dir", metavar="PATH", help="override plugin install directory")
    uninstall_parser.add_argument("--data-dir", metavar="PATH", help="central user data directory")
    uninstall_parser.add_argument(
        "--component", dest="components", action="append", choices=list(installer.ALLOWED_COMPONENTS),
        help="component to remove (repeatable; default agents, plugin, config; data is explicit)",
    )
    uninstall_parser.add_argument("--mode", choices=("standard", "development"), default="standard", help=argparse.SUPPRESS)
    uninstall_parser.add_argument("--dry-run", action="store_true", help="preview removals without writing")
    uninstall_parser.set_defaults(handler=_cmd_uninstall)

    rollback_parser = subparsers.add_parser(
        "rollback", help="restore files from the latest committed install/uninstall transaction"
    )
    rollback_parser.add_argument("--opencode-config-dir", metavar="PATH", help="OpenCode global config directory")
    rollback_parser.add_argument("--backup-id", metavar="ID", help="specific backup transaction id")
    rollback_parser.add_argument("--dry-run", action="store_true", help="preview restored entries without writing")
    rollback_parser.set_defaults(handler=_cmd_rollback)

    health_parser_inst = subparsers.add_parser(
        "install-health", help="run deterministic post-install health diagnostics (no LLM)"
    )
    health_parser_inst.add_argument("--opencode-config-dir", metavar="PATH", help="OpenCode global config directory")
    health_parser_inst.add_argument("--agents-dir", metavar="PATH", help="legacy override for the agents directory")
    health_parser_inst.add_argument("--plugin-dir", metavar="PATH", help="override plugin install directory")
    health_parser_inst.add_argument("--data-dir", metavar="PATH", help="central user data directory")
    health_parser_inst.set_defaults(handler=_cmd_install_health)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        result = args.handler(args)
        print(dumps(result))
        return 0
    except EngineError as exc:
        print(dumps(exc.to_dict()), file=sys.stderr)
        return exc.exit_code
