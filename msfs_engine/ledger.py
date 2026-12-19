"""Deterministic local accounting ledger for plugin tool invocations (M5).

Runtime OpenCode session/tool IDs are recorded only as runtime correlation
metadata. Persistent artifact/change/authority IDs returned by the engine stay
distinct in ``artifactRefs`` and are never replaced by session identifiers.
Updates are atomic under an OS lock so concurrent plugin invocations cannot
lose counts or double-count the same invocation id.
"""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from . import journal, staging
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M5"
LEDGER_VERSION = 1
LEDGER_OUTCOMES = (
    "permission_denied",
    "guard_denied",
    "executed",
    "failed",
    "cancelled",
)
OUTCOME_COUNTER = {
    "permission_denied": "permissionDenied",
    "guard_denied": "guardDenied",
    "executed": "executed",
    "failed": "failed",
    "cancelled": "cancelled",
}
COUNTER_KEYS = (
    "attempts",
    "permissionDenied",
    "guardDenied",
    "executed",
    "failed",
    "cancelled",
    "retries",
    "durationMsTotal",
    "outerExecuteIgnored",
    "hookBuiltinObserved",
)
MAX_EVENTS = 1000
_ARTIFACT_REF_KEYS = ("resultId", "receiptId", "changeSetId", "evidenceId", "authorityRef")


def _iso(epoch: float) -> str:
    return (
        _dt.datetime.fromtimestamp(epoch, tz=_dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _empty_bucket() -> dict[str, Any]:
    return {key: 0 for key in COUNTER_KEYS}


def empty_ledger() -> dict[str, Any]:
    return {
        "ledgerVersion": LEDGER_VERSION,
        "counters": _empty_bucket(),
        "byTool": {},
        "byAgent": {},
        "byAction": {},
        "events": [],
    }


def ledger_path(config: Any) -> Path:
    return Path(config.paths.state) / "tool_ledger.json"


def _lock(config: Any) -> journal.CacheFileLock:
    return journal.CacheFileLock(
        Path(config.paths.state) / "tool_ledger.lock",
        timeout_seconds=config.runtime.lock_timeout_seconds,
    )


def _load(config: Any) -> dict[str, Any]:
    path = ledger_path(config)
    if not path.exists():
        return empty_ledger()
    try:
        record = loads_strict(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, StrictJSONError) as exc:
        raise EngineError(
            "E_LEDGER_CORRUPT",
            f"cannot read tool ledger: {exc}",
            details={"path": str(path)},
            exit_code=1,
        ) from exc
    if not isinstance(record, dict) or record.get("ledgerVersion") != LEDGER_VERSION:
        raise EngineError("E_LEDGER_CORRUPT", "invalid tool ledger", details={"path": str(path)}, exit_code=1)
    if not isinstance(record.get("counters"), dict) or not isinstance(record.get("events"), list):
        raise EngineError("E_LEDGER_CORRUPT", "malformed tool ledger structure", details={"path": str(path)}, exit_code=1)
    base = empty_ledger()
    for key in ("counters", "byTool", "byAgent", "byAction", "events"):
        if key not in record:
            record[key] = base[key]
    for key in COUNTER_KEYS:
        record["counters"].setdefault(key, 0)
    return record


def _write(config: Any, record: Mapping[str, Any]) -> None:
    staging.write_json_atomic(ledger_path(config), record)


def _bump(bucket: dict[str, Any], counter: str, delta: int) -> None:
    bucket[counter] = int(bucket.get(counter, 0)) + int(delta)


def _artifact_refs(value: Any, *, depth: int = 0) -> dict[str, Any]:
    if depth > 4 or not isinstance(value, Mapping):
        return {}
    refs: dict[str, Any] = {}
    for key in _ARTIFACT_REF_KEYS:
        if key in value and isinstance(value[key], str) and value[key].strip():
            refs[key] = value[key]
    for nested_key in ("receipt", "result"):
        nested = value.get(nested_key)
        if isinstance(nested, Mapping):
            for key, ref in _artifact_refs(nested, depth=depth + 1).items():
                refs.setdefault(key, ref)
    return refs


def record_event(
    config: Any,
    *,
    tool: str,
    action: str | None,
    runtime: Mapping[str, Any] | None = None,
    outcome: str,
    code: str | None = None,
    duration_ms: float | int | None = None,
    invocation_id: str | None = None,
    result: Mapping[str, Any] | None = None,
    clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    if outcome not in LEDGER_OUTCOMES:
        raise EngineError("E_LEDGER_ARGUMENT", f"unknown ledger outcome: {outcome!r}", exit_code=2)
    if not isinstance(tool, str) or not tool.strip():
        raise EngineError("E_LEDGER_ARGUMENT", "ledger tool must be a non-empty string", exit_code=2)
    runtime = dict(runtime or {})
    agent = runtime.get("agent")
    session_id = runtime.get("sessionID")
    message_id = runtime.get("messageID")
    tool_id = runtime.get("toolID", runtime.get("id"))
    chain_agents = runtime.get("chainAgents")
    duration_value = int(round(float(duration_ms or 0)))
    inv_id = invocation_id if isinstance(invocation_id, str) and invocation_id.strip() else None
    if inv_id is None:
        seed = json.dumps(
            {
                "tool": tool,
                "action": action,
                "agent": agent,
                "sessionID": session_id,
                "messageID": message_id,
                "toolID": tool_id,
                "outcome": outcome,
                "clock": time.time(),
            },
            sort_keys=True,
            default=str,
        )
        inv_id = "inv_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
    now = float(clock()) if callable(clock) else time.time()
    with _lock(config):
        ledger = _load(config)
        for existing in ledger["events"]:
            if isinstance(existing, dict) and existing.get("invocationId") == inv_id:
                return {
                    "ok": True,
                    "deduplicated": True,
                    "invocationId": inv_id,
                    "eventId": existing.get("eventId"),
                    "outcome": existing.get("outcome"),
                    "counters": copy.deepcopy(ledger["counters"]),
                }
        previous_for_context = [
            event
            for event in ledger["events"]
            if isinstance(event, dict)
            and event.get("tool") == tool
            and event.get("agent") == agent
            and event.get("sessionID") == session_id
            and event.get("messageID") == message_id
        ]
        retry = bool(
            previous_for_context
            and previous_for_context[-1].get("outcome")
            in ("failed", "guard_denied", "permission_denied", "cancelled")
        )
        counter_name = OUTCOME_COUNTER[outcome]
        event_id = "evt_" + hashlib.sha256(inv_id.encode("utf-8")).hexdigest()[:20]
        event = {
            "eventId": event_id,
            "invocationId": inv_id,
            "at": _iso(now),
            "atEpoch": now,
            "tool": tool,
            "action": action,
            "outcome": outcome,
            "code": code,
            "retry": retry,
            "durationMs": duration_value,
            "agent": agent,
            "sessionID": session_id,
            "messageID": message_id,
            "toolID": tool_id,
            "chainAgents": list(chain_agents) if isinstance(chain_agents, list) else None,
            "artifactRefs": _artifact_refs(result or {}),
        }
        ledger["events"].append(event)
        if len(ledger["events"]) > MAX_EVENTS:
            ledger["events"] = ledger["events"][-MAX_EVENTS:]
        for bucket in (
            ledger["counters"],
            ledger["byTool"].setdefault(tool, _empty_bucket()),
            ledger["byAgent"].setdefault(str(agent or "unknown"), _empty_bucket()),
            ledger["byAction"].setdefault(str(action or "unknown"), _empty_bucket()),
        ):
            _bump(bucket, "attempts", 1)
            _bump(bucket, counter_name, 1)
            if retry:
                _bump(bucket, "retries", 1)
            _bump(bucket, "durationMsTotal", duration_value)
        _write(config, ledger)
        return {
            "ok": True,
            "deduplicated": False,
            "invocationId": inv_id,
            "eventId": event_id,
            "outcome": outcome,
            "retry": retry,
            "counters": copy.deepcopy(ledger["counters"]),
        }


def record_hook_observation(
    config: Any,
    *,
    tool: str | None,
    runtime: Mapping[str, Any] | None = None,
    kind: str = "outer_execute",
) -> dict[str, Any]:
    """Record hook telemetry without double-counting nested plugin operations."""
    if kind not in ("outer_execute", "builtin"):
        raise EngineError("E_LEDGER_ARGUMENT", f"unknown hook observation kind: {kind!r}", exit_code=2)
    runtime = dict(runtime or {})
    with _lock(config):
        ledger = _load(config)
        counter = "outerExecuteIgnored" if kind == "outer_execute" else "hookBuiltinObserved"
        _bump(ledger["counters"], counter, 1)
        _write(config, ledger)
        return {"ok": True, "recorded": kind, "counters": copy.deepcopy(ledger["counters"])}


def summary(config: Any, *, include_events: bool = False, limit: int = 50) -> dict[str, Any]:
    ledger = _load(config)
    result = {
        "ledgerVersion": ledger["ledgerVersion"],
        "counters": copy.deepcopy(ledger["counters"]),
        "byTool": copy.deepcopy(ledger["byTool"]),
        "byAgent": copy.deepcopy(ledger["byAgent"]),
        "byAction": copy.deepcopy(ledger["byAction"]),
        "eventCount": len(ledger["events"]),
    }
    if include_events:
        result["events"] = copy.deepcopy(ledger["events"][-max(1, int(limit)) :])
    return result
