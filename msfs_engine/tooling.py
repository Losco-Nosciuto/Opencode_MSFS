"""Single normative catalog for OpenCode V2 tools, capability policy and profiles (M5).

The TypeScript plugin is a thin adapter: it loads this manifest from the Python
engine at setup, registers the listed JSON Schemas, asserts permissions and
runtime caller chains, and invokes ``python -m msfs_engine tool-call <name>``
asynchronously. All contract validation, cache/registry operations, locking,
recovery and receipts remain in the Python engine.
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from typing import Any, Mapping

from . import apply as apply_mod
from . import authority, journal, registry, schema, validation, version_gate, views
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M5"
TOOL_MANIFEST_VERSION = 1
TOOL_ARGUMENT_VERSION = 1

READ_ROLES = ("orchestrator", "updater", "planner", "research", "scout", "writer")

ROLES: dict[str, dict[str, Any]] = {
    "orchestrator": {"aliases": ["OpenCode MSFS", "msfs-orchestrator"]},
    "updater": {"aliases": ["msfs-cache-updater"]},
    "writer": {"aliases": ["msfs-cache-writer", "MSFS-Cache-Writer-Subagent"]},
    "planner": {"aliases": ["plan-msfs"]},
    "research": {"aliases": ["msfs-research", "MSFS-Research-SubAgent"]},
    "scout": {"aliases": ["msfs-source-scout", "MSFS-Source-Scout"]},
    "triage": {"aliases": ["msfs-triage", "triage-dump"]},
    "general": {"aliases": ["general"]},
}


def _role_alias_map() -> dict[str, str]:
    result: dict[str, str] = {}
    for role, data in ROLES.items():
        for alias in data["aliases"]:
            result[alias.casefold()] = role
    return result


_ROLE_BY_ALIAS = _role_alias_map()


def canonical_role(agent: Any) -> str | None:
    if not isinstance(agent, str) or not agent.strip():
        return None
    return _ROLE_BY_ALIAS.get(agent.strip().casefold())


# ---------------------------------------------------------------------------
# Minimal JSON Schema builder/validator (only the subset used by the manifest)


def _obj(properties: Mapping[str, Any], required: list[str] | tuple[str, ...] = (), **extra: Any) -> dict[str, Any]:
    schema_obj: dict[str, Any] = {
        "type": "object",
        "properties": dict(properties),
        "required": list(required),
        "additionalProperties": False,
    }
    schema_obj.update(extra)
    return schema_obj


def _string(**extra: Any) -> dict[str, Any]:
    return {"type": "string", **extra}


def _bool() -> dict[str, Any]:
    return {"type": "boolean"}


def _int(**extra: Any) -> dict[str, Any]:
    return {"type": "integer", **extra}


def _num(**extra: Any) -> dict[str, Any]:
    return {"type": "number", **extra}


def _array(items: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    return {"type": "array", "items": dict(items), **extra}


def _any_of(*variants: Mapping[str, Any]) -> dict[str, Any]:
    return {"anyOf": [dict(v) for v in variants]}


def _date_schema() -> dict[str, Any]:
    return {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "schema_summary",
        "description": "Return the guide-derived schema summary (fields, kinds, statuses, contracts). Read-only.",
        "action": "msfs_schema_summary",
        "inputSchema": _obj({}),
    },
    {
        "name": "cache_lookup",
        "description": "Deterministic read-only cache lookup with optional filters and concise candidates. Use full=true for full entries.",
        "action": "msfs_cache_lookup",
        "inputSchema": _obj(
            {
                "query": _string(),
                "entryId": _string(minLength=1),
                "title": _string(),
                "category": _string(),
                "tag": _string(),
                "status": _any_of(_string(), _array(_string(minLength=1))),
                "kind": _string(),
                "limit": _int(minimum=1),
                "offset": _int(minimum=0),
                "full": _bool(),
                "snippetChars": _int(minimum=1),
                "viewRef": _string(minLength=1),
            }
        ),
    },
    {
        "name": "entry_get",
        "description": "Retrieve one full cache entry by UUID with its category and view session metadata.",
        "action": "msfs_cache_lookup",
        "inputSchema": _obj(
            {"entryId": _string(minLength=1), "viewRef": _string(minLength=1)},
            ["entryId"],
        ),
    },
    {
        "name": "version_gate",
        "description": "Deterministic first path for SDK version/current-release tasks using configured official endpoints; lazy once per run with cacheOnly/offline/TTL/refresh modes. Do not manually fetch release-notes/manifest URLs for version questions.",
        "action": "msfs_version_gate",
        "inputSchema": _obj(
            {
                "runId": _string(minLength=1),
                "cacheOnly": _bool(),
                "offline": _bool(),
                "refresh": _bool(),
                "timeoutSeconds": _num(exclusiveMinimum=0),
                "ttlSeconds": _int(minimum=0),
            }
        ),
    },
    {
        "name": "result_submit",
        "description": "Validate, seal and register an immutable research-result (Research) or scout-result (Scout). Prefer the structured findings[].statusValues enum without a hand-written status field: the engine deterministically renders canonical backticked status for the sealed artifact; legacy explicit status input remains accepted and strictly validated.",
        "action": "msfs_result_submit",
        "contractPath": ["draft", "contract"],
        "inputSchema": schema.result_submit_input_schema(),
    },
    {
        "name": "result_get",
        "description": "Retrieve a registered result artifact by resultId (concise summary by default; full envelope only with full=true) or list persisted results by exact requestRef to recover partial results after interruption.",
        "action": "msfs_registry_read",
        "inputSchema": _obj(
            {
                "resultId": _string(minLength=1),
                "requestRef": _string(minLength=1),
                "full": _bool(),
            },
            anyOf=[{"required": ["resultId"]}, {"required": ["requestRef"]}],
        ),
    },
    {
        "name": "evidence_register",
        "description": "Register immutable source evidence from a source-evidence draft (Research/Scout).",
        "action": "msfs_evidence_register",
        "inputSchema": _obj(
            {"proposal": schema.source_evidence_json_schema(), "context": {"type": "object"}},
            ["proposal"],
        ),
    },
    {
        "name": "evidence_get",
        "description": "Get one evidence record by evidenceId or find evidence records by locator (optional rung).",
        "action": "msfs_registry_read",
        "inputSchema": _obj(
            {
                "evidenceId": _string(minLength=1),
                "locator": _string(minLength=1),
                "rung": {"type": "string", "enum": list(schema.ALLOWED_RUNGS)},
            },
            anyOf=[{"required": ["evidenceId"]}, {"required": ["locator"]}],
        ),
    },
    {
        "name": "evidence_mark",
        "description": "Record a forward evidence state transition (source-acquired -> source-consulted -> evidence-verified).",
        "action": "msfs_evidence_mark",
        "inputSchema": _obj(
            {
                "evidenceId": _string(minLength=1),
                "state": {"type": "string", "enum": list(registry.EVIDENCE_STATES)},
                "note": _string(),
            },
            ["evidenceId", "state"],
        ),
    },
    {
        "name": "authority_register",
        "description": "Register an immutable contract-A update-request containing the maintainer's exact claim (Updater only).",
        "action": "msfs_authority_register",
        "inputSchema": schema.update_request_json_schema(),
    },
    {
        "name": "authority_get",
        "description": "Read a registered contract-A authority record by authorityRef.",
        "action": "msfs_authority_get",
        "inputSchema": _obj({"authorityRef": _string(minLength=1)}, ["authorityRef"]),
    },
    {
        "name": "cache_apply_ordinary",
        "description": "Atomically validate and apply an ordinary change-set draft in one invocation (Writer chain only).",
        "action": "msfs_cache_apply_ordinary",
        "inputSchema": schema.change_set_json_schema(),
    },
    {
        "name": "cache_apply_structural",
        "description": "Apply an approved structural-request draft atomically; requires Updater<-Orchestrator chain and a valid one-use local human approval record.",
        "action": "msfs_cache_apply_structural",
        "inputSchema": schema.structural_request_json_schema(),
    },
    {
        "name": "cache_status",
        "description": "Read-only transaction/legacy/cache identity diagnostics; concise summary by default, full status with full=true.",
        "action": "msfs_cache_diagnostics",
        "inputSchema": _obj({"full": _bool()}),
    },
    {
        "name": "cache_recover",
        "description": "Deterministically reconcile an incomplete cache transaction (Updater chain only).",
        "action": "msfs_cache_recover",
        "inputSchema": _obj({}),
    },
    {
        "name": "ingest_recover",
        "description": "Deterministic dump-ingestion workflow service (Updater only). Default operation recover reconstructs state from staged inventory/artifacts/journal/receipts and cleanup=true applies safe cleanup; operations prepare (shaping + inventory), consolidate (atomic item metadata/candidates), sync (reconcile state, identify ready batch/flush), resolve (record explicit semantically motivated drop/no-mutation), record_receipt (link completed Writer receipt to batch items). Never reinterprets findings or deletes artifacts/dump.",
        "action": "msfs_ingest_recover",
        "inputSchema": _obj(
            {
                "operation": {"type": "string", "enum": ["recover", "prepare", "consolidate", "sync", "resolve", "record_receipt"]},
                "inventoryPath": _string(minLength=1),
                "dumpPath": _string(minLength=1),
                "stem": _string(minLength=1),
                "items": {"type": "array", "items": {"type": "object"}},
                "itemId": _string(minLength=1),
                "disposition": {"type": "string", "enum": ["dropped", "no-mutation"]},
                "reason": _string(minLength=1),
                "resultRefs": {"type": "array", "items": _string(minLength=1)},
                "batchId": _string(minLength=1),
                "changeSetId": _string(minLength=1),
                "receiptId": _string(minLength=1),
                "itemIds": {"type": "array", "items": _string(minLength=1)},
                "cleanup": _bool(),
            }
        ),
    },
    {
        "name": "root_search",
        "description": "Read-only bounded deterministic search scoped strictly to configured SDK/documentation/samples roots (Research/Scout/Planner only). mode=content searches lines (regex or literal) and returns matches with path as the resolved absolute file path, plus root, relativePath, line and snippet; mode=files matches filename globs/substrings and returns path as the resolved absolute file path plus root/relativePath. Pass returned path directly to read. Rejects absolute/traversal paths, skips symlinks, and never searches workspace or host paths.",
        "action": "msfs_root_search",
        "inputSchema": _obj(
            {
                "pattern": _string(minLength=1, maxLength=500),
                "mode": {"type": "string", "enum": ["content", "files"]},
                "root": {"type": "string", "enum": ["all", "sdk", "docs", "samples"]},
                "path": _string(minLength=1, maxLength=1000),
                "include": _string(minLength=1, maxLength=500),
                "literal": _bool(),
                "caseSensitive": _bool(),
                "maxResults": _int(minimum=1, maximum=100),
                "maxFileBytes": _int(minimum=1, maximum=1048576),
                "maxTotalBytes": _int(minimum=1, maximum=8000000),
            },
            ["pattern"],
        ),
    },
]

TOOL_BY_NAME = {spec["name"]: spec for spec in TOOL_SPECS}

CAPABILITY_POLICY: dict[str, dict[str, Any]] = {
    "msfs_schema_summary": {"allowedRoles": list(READ_ROLES), "allowedChains": None, "roleContracts": None},
    "msfs_cache_lookup": {"allowedRoles": list(READ_ROLES), "allowedChains": None, "roleContracts": None},
    "msfs_version_gate": {"allowedRoles": list(READ_ROLES), "allowedChains": None, "roleContracts": None},
    "msfs_result_submit": {
        "allowedRoles": ["research", "scout"],
        "allowedChains": None,
        "roleContracts": {"research": "research-result", "scout": "scout-result"},
    },
    "msfs_registry_read": {"allowedRoles": list(READ_ROLES), "allowedChains": None, "roleContracts": None},
    "msfs_evidence_register": {"allowedRoles": ["research", "scout"], "allowedChains": None, "roleContracts": None},
    "msfs_evidence_mark": {"allowedRoles": ["research", "updater", "orchestrator"], "allowedChains": None, "roleContracts": None},
    "msfs_authority_register": {
        "allowedRoles": ["updater"],
        "allowedChains": [["updater"], ["updater", "orchestrator"]],
        "roleContracts": None,
    },
    "msfs_authority_get": {"allowedRoles": ["orchestrator", "updater", "writer"], "allowedChains": None, "roleContracts": None},
    "msfs_cache_apply_ordinary": {
        "allowedRoles": ["writer"],
        "allowedChains": [["writer", "updater", "orchestrator"]],
        "roleContracts": None,
    },
    "msfs_cache_apply_structural": {
        "allowedRoles": ["updater"],
        "allowedChains": [["updater", "orchestrator"]],
        "roleContracts": None,
    },
    "msfs_cache_diagnostics": {"allowedRoles": list(READ_ROLES), "allowedChains": None, "roleContracts": None},
    "msfs_cache_recover": {
        "allowedRoles": ["updater"],
        "allowedChains": [["updater"], ["updater", "orchestrator"]],
        "roleContracts": None,
    },
    "msfs_ingest_recover": {
        "allowedRoles": ["updater"],
        "allowedChains": [["updater"], ["updater", "orchestrator"]],
        "roleContracts": None,
    },
    "msfs_root_search": {
        "allowedRoles": ["research", "scout", "planner"],
        "allowedChains": None,
        "roleContracts": None,
    },
}


def list_tool_actions() -> list[str]:
    actions: list[str] = []
    for spec in TOOL_SPECS:
        action = spec["action"]
        if action not in actions:
            actions.append(action)
    return actions


def tool_manifest() -> dict[str, Any]:
    return {
        "manifestVersion": TOOL_MANIFEST_VERSION,
        "tools": copy.deepcopy(TOOL_SPECS),
        "roles": copy.deepcopy(ROLES),
        "policy": copy.deepcopy(CAPABILITY_POLICY),
    }


def permission_profiles() -> dict[str, Any]:
    """Ready-to-apply per-role plugin action rules for M6 agent profiles."""
    profiles: dict[str, Any] = {}
    all_roles = list(ROLES)
    for role in all_roles:
        rules: list[dict[str, str]] = []
        for action in list_tool_actions():
            policy = CAPABILITY_POLICY[action]
            effect = "allow" if role in policy["allowedRoles"] else "deny"
            # Explicit deny after allow for the same action is not needed: one
            # deterministic rule per capability keeps last-match semantics clear.
            if policy["allowedRoles"] and effect == "allow" and policy.get("allowedChains"):
                # Chain/approval constraints are enforced by the plugin guard/engine;
                # the permission profile grants the action only to its allowed role.
                pass
            rules.append({"action": action, "resource": "*", "effect": effect})
        profiles[role] = {
            "canonicalRole": role,
            "aliases": list(ROLES[role]["aliases"]),
            "permissionRules": rules,
            "chainConstraints": {
                action: policy["allowedChains"]
                for action, policy in CAPABILITY_POLICY.items()
                if policy.get("allowedChains") and role in policy["allowedRoles"]
            },
        }
    return {
        "profilesVersion": 1,
        "generatedFrom": "msfs_engine.tooling.permission_profiles",
        "roles": profiles,
    }


# ---------------------------------------------------------------------------
# Lightweight JSON Schema validator for the manifest subset


def _schema_type_ok(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def validate_against_schema(value: Any, schema_obj: Mapping[str, Any], path: str = "$") -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []

    def add(message: str, at: str = path, **details: Any) -> None:
        item: dict[str, Any] = {"path": at, "message": message}
        if details:
            item["details"] = details
        errors.append(item)

    if "anyOf" in schema_obj:
        variants = schema_obj.get("anyOf")
        if isinstance(variants, list):
            valid = any(
                not validate_against_schema(value, variant, path)
                for variant in variants
                if isinstance(variant, Mapping)
            )
            if not valid:
                # For discriminated object unions (contract/type const), report
                # the selected branch's actionable field errors directly.
                chosen = None
                if isinstance(value, dict):
                    for variant in variants:
                        if not isinstance(variant, Mapping):
                            continue
                        props = variant.get("properties")
                        if not isinstance(props, Mapping):
                            continue
                        for disc in ("type", "contract"):
                            schema_field = props.get(disc)
                            if (
                                isinstance(schema_field, Mapping)
                                and "const" in schema_field
                                and value.get(disc) == schema_field.get("const")
                            ):
                                chosen = variant
                                break
                        if chosen is not None:
                            break
                if chosen is not None:
                    return validate_against_schema(value, chosen, path)
                add("value does not match any allowed schema variant")
                return errors

    if "const" in schema_obj and value != schema_obj["const"]:
        add(f"must equal {schema_obj['const']!r}", details={"expected": schema_obj["const"], "actual": value})
        return errors
    enum = schema_obj.get("enum")
    if isinstance(enum, list) and value not in enum:
        add(f"must be one of {enum!r}", details={"allowed": enum, "actual": value})
        return errors
    expected = schema_obj.get("type")
    if isinstance(expected, str):
        if not _schema_type_ok(value, expected):
            add(f"expected {expected}", details={"expected": expected, "actual": type(value).__name__})
            return errors
    elif isinstance(expected, list):
        if not any(_schema_type_ok(value, t) for t in expected if isinstance(t, str)):
            add(f"expected one of {expected!r}", details={"expected": expected})
            return errors

    if isinstance(value, str):
        if "minLength" in schema_obj and len(value) < int(schema_obj["minLength"]):
            add(f"string shorter than minLength {schema_obj['minLength']}")
        if "maxLength" in schema_obj and len(value) > int(schema_obj["maxLength"]):
            add(f"string longer than maxLength {schema_obj['maxLength']}")
        pattern = schema_obj.get("pattern")
        if isinstance(pattern, str):
            try:
                if re.search(pattern, value) is None:
                    add(f"string does not match pattern {pattern!r}")
            except re.error:
                add("invalid schema pattern")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema_obj and value < schema_obj["minimum"]:
            add(f"value below minimum {schema_obj['minimum']}")
        if "maximum" in schema_obj and value > schema_obj["maximum"]:
            add(f"value above maximum {schema_obj['maximum']}")
        if "exclusiveMinimum" in schema_obj and value <= schema_obj["exclusiveMinimum"]:
            add(f"value must be > {schema_obj['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema_obj and value >= schema_obj["exclusiveMaximum"]:
            add(f"value must be < {schema_obj['exclusiveMaximum']}")
    if isinstance(value, list):
        if "minItems" in schema_obj and len(value) < int(schema_obj["minItems"]):
            add(f"array shorter than minItems {schema_obj['minItems']}")
        if "maxItems" in schema_obj and len(value) > int(schema_obj["maxItems"]):
            add(f"array longer than maxItems {schema_obj['maxItems']}")
        item_schema = schema_obj.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                errors.extend(validate_against_schema(item, item_schema, f"{path}[{index}]"))
    if isinstance(value, dict):
        properties = schema_obj.get("properties")
        prop_map = properties if isinstance(properties, Mapping) else {}
        for key in schema_obj.get("required", []):
            if isinstance(key, str) and key not in value:
                add(f"missing required property `{key}`", f"{path}.{key}")
        additional = schema_obj.get("additionalProperties", True)
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key in prop_map:
                child_schema = prop_map[key]
                if isinstance(child_schema, Mapping):
                    errors.extend(validate_against_schema(child, child_schema, child_path))
            elif additional is False:
                add(f"unknown property `{key}`", child_path)
            elif isinstance(additional, Mapping):
                errors.extend(validate_against_schema(child, additional, child_path))
    return errors


def validate_tool_input(tool_name: str, arguments: Any) -> list[dict[str, Any]]:
    spec = TOOL_BY_NAME.get(tool_name)
    if spec is None:
        return [{"path": "$.tool", "message": f"unknown tool: {tool_name!r}"}]
    if not isinstance(arguments, dict):
        return [{"path": "$", "message": "arguments must be a JSON object"}]
    return validate_against_schema(arguments, spec["inputSchema"])


# ---------------------------------------------------------------------------
# Runtime capability policy evaluation


def _extract_path(value: Any, path: list[str]) -> Any:
    current = value
    for key in path:
        if not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]
    return current


def evaluate_runtime_policy(
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    agent: Any,
    chain_agents: list[Any] | None,
) -> dict[str, Any]:
    spec = TOOL_BY_NAME.get(tool_name)
    if spec is None:
        return {"ok": False, "code": "E_TOOL_UNKNOWN", "message": f"unknown tool: {tool_name!r}"}
    action = spec["action"]
    policy = CAPABILITY_POLICY[action]
    role = canonical_role(agent)
    if role is None or role not in policy["allowedRoles"]:
        return {
            "ok": False,
            "code": "E_CALLER_ROLE",
            "message": "caller role is not authorized for this capability",
            "details": {"agent": agent, "role": role, "tool": tool_name, "action": action},
        }
    allowed_chains = policy.get("allowedChains")
    if allowed_chains is not None:
        raw_chain = list(chain_agents or [])
        chain_roles: list[str | None] = [canonical_role(a) for a in raw_chain]
        if not raw_chain or any(r is None for r in chain_roles) or list(chain_roles) not in allowed_chains:
            return {
                "ok": False,
                "code": "E_CALLER_CHAIN",
                "message": "runtime caller chain is not authorized for this capability",
                "details": {
                    "agent": agent,
                    "role": role,
                    "chainAgents": raw_chain,
                    "chainRoles": chain_roles,
                    "allowedChains": allowed_chains,
                    "tool": tool_name,
                    "action": action,
                },
            }
    role_contracts = policy.get("roleContracts")
    if isinstance(role_contracts, Mapping) and role in role_contracts:
        contract_path = spec.get("contractPath") or ["contract"]
        actual_contract = _extract_path(arguments, list(contract_path))
        expected_contract = role_contracts[role]
        if actual_contract != expected_contract:
            return {
                "ok": False,
                "code": "E_CALLER_CONTRACT",
                "message": "result draft contract does not match the caller role",
                "details": {
                    "agent": agent,
                    "role": role,
                    "expectedContract": expected_contract,
                    "actualContract": actual_contract,
                    "tool": tool_name,
                    "action": action,
                },
            }
    return {"ok": True, "role": role, "action": action}


# ---------------------------------------------------------------------------
# Tool execution (all operations delegate to the authoritative Python engine)


def _load_cache_data(config: Any) -> Any:
    path = Path(config.paths.cache)
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise EngineError("E_CACHE_READ", f"cache file not found: {path}", details={"path": str(path)}, exit_code=1) from exc
    except OSError as exc:
        raise EngineError("E_CACHE_READ", f"cannot read cache file: {exc}", details={"path": str(path), "reason": str(exc)}, exit_code=1) from exc
    try:
        return loads_strict(raw)
    except (json.JSONDecodeError, StrictJSONError) as exc:
        raise EngineError("E_CACHE_INVALID_JSON", f"cache is not valid JSON: {exc}", details={"path": str(path)}, exit_code=1) from exc


_SEARCH_ROOT_ORDER = (("sdk", "root"), ("docs", "documentation"), ("samples", "samples"))
_SEARCH_SNIPPET_CHARS = 240


def _search_configured_roots(config: Any) -> list[tuple[str, Path]]:
    entries: list[tuple[str, Path]] = []
    sdk = config.sdk
    for name, attr in _SEARCH_ROOT_ORDER:
        value = getattr(sdk, attr, None)
        if value is None:
            continue
        try:
            resolved = Path(value).resolve()
        except OSError:
            resolved = Path(os.path.abspath(str(value)))
        entries.append((name, resolved))
    return entries


def _search_select_roots(config: Any, selector: str) -> list[tuple[str, Path]]:
    entries = _search_configured_roots(config)
    by_name = dict(entries)
    if selector != "all":
        if selector not in by_name:
            raise EngineError(
                "E_SEARCH_ROOT",
                f"configured search root is not available: {selector!r}",
                details={"root": selector, "configured": sorted(by_name)},
                exit_code=2,
            )
        path = by_name[selector]
        if not path.is_dir():
            raise EngineError(
                "E_SEARCH_ROOT",
                f"configured search root directory does not exist: {path}",
                details={"root": selector, "path": str(path)},
                exit_code=1,
            )
        return [(selector, path)]
    available = [(index, name, path) for index, (name, path) in enumerate(entries) if path.is_dir()]
    # Drop duplicate/nested roots order-independently by keeping ancestor roots:
    # any root contained in another selected root is omitted so each file is
    # searched once regardless of configured root ordering.
    kept: list[tuple[int, str, Path]] = []
    for candidate in sorted(available, key=lambda item: (len(item[2].parts), item[2].as_posix(), item[0])):
        _index, _name, path = candidate
        if any(path == existing or existing in path.parents for _i, _n, existing in kept):
            continue
        kept.append(candidate)
    kept.sort(key=lambda item: item[0])
    return [(name, path) for _index, name, path in kept]


def _search_normalize_subpath(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, str):
        raise EngineError("E_SEARCH_PATH", "path must be a string", exit_code=2)
    value = raw.strip()
    if not value or value == ".":
        return []
    value = value.replace("\\", "/")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise EngineError(
            "E_SEARCH_PATH",
            "search path must be relative to a configured root",
            details={"path": raw},
            exit_code=2,
        )
    parts: list[str] = []
    for part in value.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise EngineError(
                "E_SEARCH_PATH",
                "search path must not contain traversal segments",
                details={"path": raw},
                exit_code=2,
            )
        if "\x00" in part:
            raise EngineError("E_SEARCH_PATH", "search path contains NUL", details={"path": raw}, exit_code=2)
        parts.append(part)
    return parts


def _search_wildcard_regex(pattern: str, *, case_sensitive: bool) -> re.Pattern[str]:
    converted = pattern.replace("\\", "/")
    out: list[str] = []
    for ch in converted:
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        elif ch in ".+^${}()|[]\\":
            out.append("\\" + ch)
        else:
            out.append(ch)
    flags = re.DOTALL | (0 if case_sensitive else re.IGNORECASE)
    return re.compile("^" + "".join(out) + "$", flags)


def _search_locate_base(root: Path, parts: list[str]) -> tuple[str, Path] | None:
    root_real = root.resolve()
    current = root_real
    for part in parts:
        current = current / part
        try:
            if current.is_symlink():
                raise EngineError(
                    "E_SEARCH_PATH",
                    "search path must not traverse symlinks",
                    details={"path": "/".join(parts), "component": part},
                    exit_code=2,
                )
        except OSError:
            pass
    try:
        resolved = current.resolve()
    except OSError:
        return None
    if resolved != root_real and root_real not in resolved.parents:
        raise EngineError(
            "E_SEARCH_PATH",
            "search path escapes configured root",
            details={"path": "/".join(parts), "root": str(root_real)},
            exit_code=2,
        )
    try:
        if resolved.is_file():
            return ("file", resolved)
        if resolved.is_dir():
            return ("dir", resolved)
    except OSError:
        return None
    return None


def _search_walk_files(root: Path, base: tuple[str, Path] | None):
    if base is None:
        return
    kind, path = base
    root_real = root.resolve()
    if kind == "file":
        if path.is_symlink() or not path.is_file():
            return
        if root_real in path.parents or path == root_real:
            yield path
        return
    for current, dirnames, filenames in os.walk(path, topdown=True, followlinks=False):
        current_path = Path(current)
        kept_dirs = []
        for dirname in sorted(dirnames):
            candidate = current_path / dirname
            try:
                if candidate.is_symlink():
                    continue
            except OSError:
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs
        for filename in sorted(filenames):
            candidate = current_path / filename
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
            except OSError:
                continue
            yield candidate


def _search_root_tool(config: Any, arguments: Mapping[str, Any]) -> dict[str, Any]:
    mode = str(arguments.get("mode") or "content")
    selector = str(arguments.get("root") or "all")
    pattern = str(arguments["pattern"])
    parts = _search_normalize_subpath(arguments.get("path"))
    case_sensitive = bool(arguments.get("caseSensitive", True))
    literal = bool(arguments.get("literal", False))
    max_results = int(arguments.get("maxResults", 50))
    max_file_bytes = int(arguments.get("maxFileBytes", 262144))
    max_total_bytes = int(arguments.get("maxTotalBytes", 2000000))
    include_raw = arguments.get("include")
    include_re = None
    if isinstance(include_raw, str) and include_raw.strip():
        include_pattern = include_raw.strip().replace("\\", "/")
        include_re = _search_wildcard_regex(include_pattern, case_sensitive=case_sensitive)
        include_path_mode = "/" in include_pattern
    else:
        include_path_mode = False

    content_re = None
    file_re = None
    if mode == "content":
        try:
            content_re = re.compile(
                re.escape(pattern) if literal else pattern,
                0 if case_sensitive else re.IGNORECASE,
            )
        except re.error as exc:
            raise EngineError(
                "E_SEARCH_PATTERN",
                f"invalid search pattern: {exc}",
                details={"pattern": pattern},
                exit_code=2,
            ) from exc
    elif mode == "files":
        if "*" in pattern or "?" in pattern:
            file_re = _search_wildcard_regex(pattern.replace("\\", "/"), case_sensitive=case_sensitive)
            file_path_mode = "/" in pattern.replace("\\", "/")
        else:
            file_re = None
            file_path_mode = True
    else:
        raise EngineError(
            "E_TOOL_ARGUMENT",
            f"unsupported root_search mode: {mode!r}",
            details={"allowed": ["content", "files"]},
            exit_code=2,
        )

    selected = _search_select_roots(config, selector)
    matches: list[dict[str, Any]] = []
    truncated = False
    stop_search = False
    scanned_files = 0
    scanned_bytes = 0
    skipped_files = 0

    for root_name, root_path in selected:
        base = _search_locate_base(root_path, parts)
        if base is None:
            continue
        root_real = root_path.resolve()
        for file_path in _search_walk_files(root_path, base):
            if len(matches) >= max_results:
                truncated = True
                stop_search = True
                break
            try:
                rel = file_path.relative_to(root_real).as_posix()
            except ValueError:
                continue
            if include_re is not None:
                include_target = rel if include_path_mode else rel.rsplit("/", 1)[-1]
                if include_re.match(include_target) is None:
                    continue
            if mode == "files":
                target = rel if file_path_mode else rel.rsplit("/", 1)[-1]
                if file_re is not None:
                    matched = file_re.match(target) is not None
                else:
                    matched = pattern in target if case_sensitive else pattern.casefold() in target.casefold()
                if matched:
                    matches.append(
                        {
                            "root": root_name,
                            "path": str(file_path.resolve()),
                            "relativePath": rel,
                        }
                    )
                    if len(matches) >= max_results:
                        truncated = True
                        stop_search = True
                        break
                continue
            try:
                size = file_path.stat().st_size
            except OSError:
                skipped_files += 1
                continue
            if size > max_file_bytes:
                skipped_files += 1
                truncated = True
                continue
            if scanned_bytes + size > max_total_bytes:
                truncated = True
                stop_search = True
                break
            try:
                data = file_path.read_bytes()
            except OSError:
                skipped_files += 1
                continue
            if b"\x00" in data:
                skipped_files += 1
                continue
            scanned_files += 1
            scanned_bytes += len(data)
            try:
                text = data.decode("utf-8", errors="replace")
            except Exception:
                skipped_files += 1
                continue
            assert content_re is not None
            for line_no, line in enumerate(text.splitlines(), 1):
                if content_re.search(line) is None:
                    continue
                snippet = line.strip()
                if len(snippet) > _SEARCH_SNIPPET_CHARS:
                    snippet = snippet[:_SEARCH_SNIPPET_CHARS] + "..."
                matches.append(
                    {
                        "root": root_name,
                        "path": str(file_path.resolve()),
                        "relativePath": rel,
                        "line": line_no,
                        "snippet": snippet,
                    }
                )
                if len(matches) >= max_results:
                    truncated = True
                    stop_search = True
                    break
            if stop_search:
                break
        if stop_search:
            break

    return {
        "mode": mode,
        "root": selector,
        "path": "/".join(parts) if parts else None,
        "roots": [name for name, _path in selected],
        "matches": matches,
        "count": len(matches),
        "truncated": truncated,
        "scannedFiles": scanned_files,
        "scannedBytes": scanned_bytes,
        "skippedFiles": skipped_files,
    }


def _dispatch(tool_name: str, arguments: dict[str, Any], config: Any) -> dict[str, Any]:
    if tool_name == "schema_summary":
        return schema.schema_summary()
    if tool_name == "cache_lookup":
        return views.cache_lookup(
            arguments.get("query", ""),
            cache_path=config.paths.cache,
            config=config,
            view_ref=arguments.get("viewRef"),
            entry_id=arguments.get("entryId"),
            title=arguments.get("title"),
            category=arguments.get("category"),
            tag=arguments.get("tag"),
            status=arguments.get("status"),
            kind=arguments.get("kind"),
            limit=arguments.get("limit"),
            offset=arguments.get("offset", 0),
            include_full=bool(arguments.get("full", False)),
            snippet_chars=arguments.get("snippetChars"),
        )
    if tool_name == "entry_get":
        return views.get_entry(
            arguments["entryId"],
            cache_path=config.paths.cache,
            config=config,
            view_ref=arguments.get("viewRef"),
        )
    if tool_name == "version_gate":
        return version_gate.VersionGate(config).evaluate(
            arguments.get("runId", "default"),
            cache_only=bool(arguments.get("cacheOnly", False)),
            offline=bool(arguments.get("offline", False)),
            refresh=bool(arguments.get("refresh", False)),
            timeout_seconds=arguments.get("timeoutSeconds"),
            ttl_seconds=arguments.get("ttlSeconds"),
        )
    if tool_name == "result_submit":
        draft = schema.normalize_result_submit_draft(arguments["draft"])
        return registry.ArtifactRegistry(config).register_result(
            draft,
            metadata=arguments.get("metadata"),
        )
    if tool_name == "result_get":
        store = registry.ArtifactRegistry(config)
        if arguments.get("resultId"):
            if bool(arguments.get("full", False)):
                return store.get_result(arguments["resultId"], summary=False)
            return store.get_result(arguments["resultId"], summary=True)
        if arguments.get("requestRef"):
            return store.find_results_by_request_ref(str(arguments["requestRef"]))
        raise EngineError(
            "E_TOOL_ARGUMENT",
            "result_get requires resultId or requestRef",
            exit_code=2,
        )
    if tool_name == "evidence_register":
        return registry.ArtifactRegistry(config).register_source_evidence(
            arguments["proposal"],
            context=arguments.get("context"),
        )
    if tool_name == "evidence_get":
        store = registry.ArtifactRegistry(config)
        if arguments.get("evidenceId"):
            return store.get_evidence(arguments["evidenceId"])
        return store.find_evidence_by_locator(arguments["locator"], rung=arguments.get("rung"))
    if tool_name == "evidence_mark":
        return registry.ArtifactRegistry(config).record_evidence_state(
            arguments["evidenceId"],
            arguments["state"],
            note=arguments.get("note"),
        )
    if tool_name == "authority_register":
        return authority.AuthorityStore(config).register(arguments)
    if tool_name == "authority_get":
        record = authority.AuthorityStore(config).get(arguments["authorityRef"])
        if record is None:
            raise EngineError(
                "E_AUTHORITY_NOT_REGISTERED",
                "authorityRef is not registered as a verified contract-A update request",
                details={"authorityRef": arguments["authorityRef"]},
                exit_code=1,
            )
        return record
    if tool_name == "cache_apply_ordinary" or tool_name == "cache_apply_structural":
        return apply_mod.CacheApplyEngine(config).apply(arguments)
    if tool_name == "cache_status":
        status = apply_mod.CacheApplyEngine(config).status()
        if bool(arguments.get("full", False)):
            return status
        journal_record = status.get("journal") or {}
        return {
            "journalState": journal_record.get("state"),
            "changeSetId": journal_record.get("changeSetId"),
            "legacyRetiredCount": status.get("legacy", {}).get("retiredCount", 0),
            "cacheSha256": status.get("cacheSha256"),
            "identityCompatible": status.get("identity", {}).get("compatible"),
            "lockPath": status.get("lockPath"),
        }
    if tool_name == "cache_recover":
        return apply_mod.CacheApplyEngine(config).recover()
    if tool_name == "ingest_recover":
        from . import ingest

        operation = str(arguments.get("operation") or "recover")
        inventory_path = arguments.get("inventoryPath")
        if operation == "recover":
            return ingest.recover_ingest(
                config,
                inventory_path=inventory_path,
                cleanup=bool(arguments.get("cleanup", False)),
            )
        if operation == "prepare":
            dump_path = arguments.get("dumpPath")
            if not isinstance(dump_path, str) or not dump_path.strip():
                raise EngineError("E_TOOL_ARGUMENT", "ingest_recover prepare requires dumpPath", details={"field": "dumpPath"}, exit_code=2)
            return ingest.prepare_dump(config, dump_path, stem=arguments.get("stem"))
        if operation == "consolidate":
            if "items" not in arguments:
                raise EngineError("E_TOOL_ARGUMENT", "ingest_recover consolidate requires items", details={"field": "items"}, exit_code=2)
            return ingest.consolidate_inventory(config, inventory_path=inventory_path, items=arguments.get("items"))
        if operation == "sync":
            return ingest.sync_inventory(config, inventory_path=inventory_path)
        if operation == "resolve":
            required = [name for name in ("itemId", "disposition", "reason") if not isinstance(arguments.get(name), str) or not arguments.get(name).strip()]
            if required:
                raise EngineError("E_TOOL_ARGUMENT", "ingest_recover resolve requires itemId, disposition and reason", details={"missing": required}, exit_code=2)
            return ingest.record_disposition(
                config,
                inventory_path=inventory_path,
                item_id=arguments["itemId"],
                disposition=arguments["disposition"],
                reason=arguments["reason"],
                result_refs=arguments.get("resultRefs"),
            )
        if operation == "record_receipt":
            if not isinstance(arguments.get("batchId"), str) or not arguments.get("batchId").strip():
                raise EngineError("E_TOOL_ARGUMENT", "ingest_recover record_receipt requires batchId", details={"field": "batchId"}, exit_code=2)
            return ingest.record_receipt(
                config,
                inventory_path=inventory_path,
                batch_id=arguments.get("batchId"),
                change_set_id=arguments.get("changeSetId"),
                receipt_id=arguments.get("receiptId"),
                item_ids=arguments.get("itemIds"),
            )
        raise EngineError("E_TOOL_ARGUMENT", f"unknown ingest_recover operation: {operation!r}", details={"allowed": ["recover", "prepare", "consolidate", "sync", "resolve", "record_receipt"]}, exit_code=2)
    if tool_name == "root_search":
        return _search_root_tool(config, arguments)
    raise EngineError("E_TOOL_UNKNOWN", f"unknown tool: {tool_name!r}", exit_code=2)


def call_tool(
    tool_name: str,
    arguments: Any,
    *,
    config: Any,
    runtime: Mapping[str, Any] | None = None,
    enforce_runtime_policy: bool = True,
) -> dict[str, Any]:
    spec = TOOL_BY_NAME.get(tool_name)
    if spec is None:
        raise EngineError("E_TOOL_UNKNOWN", f"unknown tool: {tool_name!r}", details={"tool": tool_name}, exit_code=2)
    errors = validate_tool_input(tool_name, arguments)
    if errors:
        raise EngineError(
            "E_TOOL_ARGUMENT",
            f"arguments for tool `{tool_name}` failed schema validation",
            details={"tool": tool_name, "errors": errors},
            exit_code=2,
        )
    assert isinstance(arguments, dict)
    if enforce_runtime_policy and isinstance(runtime, Mapping) and runtime.get("agent") is not None:
        chain = runtime.get("chainAgents")
        if not isinstance(chain, list):
            chain = [runtime.get("agent")]
        decision = evaluate_runtime_policy(
            tool_name,
            arguments,
            agent=runtime.get("agent"),
            chain_agents=[str(a) for a in chain],
        )
        if not decision["ok"]:
            raise EngineError(
                str(decision["code"]),
                str(decision.get("message", "runtime capability evidence denied")),
                details=dict(decision.get("details") or {}),
                exit_code=1,
            )
    return _dispatch(tool_name, copy.deepcopy(arguments), config)
