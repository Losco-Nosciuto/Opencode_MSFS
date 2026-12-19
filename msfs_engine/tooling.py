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


_TRAIL_ROW_SCHEMA = _obj({"date": _date_schema(), "summary": _string(minLength=1)}, ["date", "summary"])
_UPDATE_REQUEST_A_SCHEMA = _obj(
    {
        "contract": {"const": "update-request"},
        "draftVersion": {"const": schema.DRAFT_VERSION},
        "requestedContract": {"const": "A"},
        "scope": _string(minLength=1),
        "objective": _string(minLength=1),
        "inputSources": _array(_string(minLength=1)),
        "authority": _obj(
            {
                "authorityRef": _string(minLength=1),
                "exactClaim": _string(minLength=1),
                "flaggedConflicts": _array(_string(minLength=1)),
            },
            ["authorityRef", "exactClaim"],
        ),
    },
    ["contract", "draftVersion", "requestedContract", "scope", "authority"],
)
_CHANGE_SET_SCHEMA = _obj(
    {
        "contract": {"const": "change-set"},
        "draftVersion": {"const": schema.DRAFT_VERSION},
        "sourceContracts": _array({"type": "string", "enum": list(schema.ALLOWED_SOURCE_CONTRACTS)}, minItems=1),
        "viewRef": _string(minLength=1),
        "date": _date_schema(),
        "editionTrail": _array(_TRAIL_ROW_SCHEMA),
        "operations": _array({"type": "object"}, minItems=1),
        "decisions": _array({"type": "object"}),
        "authorityRef": _array(_string(minLength=1)),
        "approvalRef": {"type": "array", "maxItems": 0},
    },
    [
        "contract",
        "draftVersion",
        "sourceContracts",
        "viewRef",
        "date",
        "editionTrail",
        "operations",
        "decisions",
        "authorityRef",
        "approvalRef",
    ],
)
_STRUCTURAL_SCHEMA = _obj(
    {
        "contract": {"const": "structural-request"},
        "draftVersion": {"const": schema.DRAFT_VERSION},
        "approvalRef": _string(minLength=1),
        "editionTrail": _array(_TRAIL_ROW_SCHEMA),
        "operations": _array({"type": "object"}, minItems=1),
    },
    ["contract", "draftVersion", "approvalRef", "editionTrail", "operations"],
)
_SOURCE_EVIDENCE_SCHEMA = _obj(
    {
        "contract": {"const": "source-evidence"},
        "draftVersion": {"const": schema.DRAFT_VERSION},
        "locator": _string(minLength=1),
        "rung": {"type": "string", "enum": list(schema.ALLOWED_RUNGS)},
        "snippet": _string(minLength=1),
        "notes": _string(),
    },
    ["contract", "draftVersion", "locator", "rung", "snippet"],
)
_RESULT_DRAFT_SCHEMA = {
    "type": "object",
    "properties": {"contract": {"type": "string", "enum": list(registry.RESULT_CONTRACTS)}},
    "required": ["contract"],
    "additionalProperties": True,
}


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
        "description": "Run the lazy SDK version gate once per run; supports cacheOnly/offline modes and TTL/refresh.",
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
        "description": "Validate, seal and register an immutable research-result (Research) or scout-result (Scout).",
        "action": "msfs_result_submit",
        "contractPath": ["draft", "contract"],
        "inputSchema": _obj(
            {"draft": _RESULT_DRAFT_SCHEMA, "metadata": {"type": "object"}},
            ["draft"],
        ),
    },
    {
        "name": "result_get",
        "description": "Retrieve a registered result artifact by id; concise summary by default, full envelope only with full=true.",
        "action": "msfs_registry_read",
        "inputSchema": _obj(
            {"resultId": _string(minLength=1), "full": _bool()},
            ["resultId"],
        ),
    },
    {
        "name": "evidence_register",
        "description": "Register immutable source evidence from a source-evidence draft (Research/Scout).",
        "action": "msfs_evidence_register",
        "inputSchema": _obj(
            {"proposal": _SOURCE_EVIDENCE_SCHEMA, "context": {"type": "object"}},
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
        "name": "validate_payload",
        "description": "Validate a semantic draft/envelope/receipt payload with the Python contract validator.",
        "action": "msfs_validate_payload",
        "inputSchema": _obj(
            {
                "payload": {"type": "object"},
                "contract": {"type": "string", "enum": list(schema.DRAFT_CONTRACTS)},
                "mode": {"type": "string", "enum": ["auto", "draft", "envelope", "receipt"]},
            },
            ["payload"],
        ),
    },
    {
        "name": "validate_preconditions",
        "description": "Validate change-set/structural preconditions against the configured cache snapshot without writing.",
        "action": "msfs_validate_preconditions",
        "inputSchema": _obj({"payload": {"type": "object"}}, ["payload"]),
    },
    {
        "name": "authority_register",
        "description": "Register an immutable contract-A update-request containing the maintainer's exact claim (Updater only).",
        "action": "msfs_authority_register",
        "inputSchema": _UPDATE_REQUEST_A_SCHEMA,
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
        "inputSchema": _CHANGE_SET_SCHEMA,
    },
    {
        "name": "cache_apply_structural",
        "description": "Apply an approved structural-request draft atomically; requires Updater<-Orchestrator chain and a valid one-use local human approval record.",
        "action": "msfs_cache_apply_structural",
        "inputSchema": _STRUCTURAL_SCHEMA,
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
    "msfs_validate_payload": {"allowedRoles": list(READ_ROLES), "allowedChains": None, "roleContracts": None},
    "msfs_validate_preconditions": {"allowedRoles": list(READ_ROLES), "allowedChains": None, "roleContracts": None},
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
            if not any(
                not validate_against_schema(value, variant, path)
                for variant in variants
                if isinstance(variant, Mapping)
            ):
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
        return registry.ArtifactRegistry(config).register_result(
            arguments["draft"],
            metadata=arguments.get("metadata"),
        )
    if tool_name == "result_get":
        store = registry.ArtifactRegistry(config)
        if bool(arguments.get("full", False)):
            return store.get_result(arguments["resultId"], summary=False)
        return store.get_result(arguments["resultId"], summary=True)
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
    if tool_name == "validate_payload":
        return schema.validate_payload(
            arguments["payload"],
            arguments.get("contract"),
            mode=arguments.get("mode", "auto"),
        )
    if tool_name == "validate_preconditions":
        cache_data = _load_cache_data(config)
        frozen = validation.load_legacy_registry()
        try:
            active = journal.load_active_legacy_state(config, frozen_registry=frozen)
        except EngineError:
            active = {"stateVersion": 1, "retired": {}}
        effective = journal.effective_legacy_registry(frozen, active)
        adapted = journal.adapt_registry_for_layout(effective, cache_data)
        return validation.validate_change_preconditions(
            cache_data,
            arguments["payload"],
            legacy_registry=adapted,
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
