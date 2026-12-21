"""Structured contracts, guide-derived schema and canonical digests (M2).

M2 keeps two layers separate:

* ``validate_draft`` validates semantic drafts produced by agents and rejects
  technical metadata reserved to the utility;
* ``validate_envelope`` validates utility-generated immutable envelopes around
  drafts (contract/draft version, canonical payload hash and references).

The cache field catalog, status values, kinds and field list are derived from
``utilities/MSFS2024_informations.guide.json`` rather than duplicated here.
"""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import math
import re
import uuid
from pathlib import Path
from typing import Any, Iterable, Mapping

from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M2"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GUIDE_PATH = REPO_ROOT / "utilities" / "MSFS2024_informations.guide.json"
OPEN_QUESTIONS_TITLE = "Open Questions (Unknowns)"
CONTRACT_VERSION = 1
DRAFT_VERSION = 1
ENVELOPE_VERSION = 1
MANIFEST_VERSION = 1

ALLOWED_RUNGS = ("cache", "sdk-sources", "sdk-docs-samples", "official-remote", "community")
ALLOWED_SOURCE_CONTRACTS = ("A", "B", "C")
SCOUT_OUTCOMES = (
    "findings",
    "silent",
    "source-unavailable",
    "incomplete",
    "technical-error",
    "experiment-failed",
)
FINDING_FLAGS = (
    "hypothesis",
    "workaround",
    "experimental-proposal",
    "insufficient-evidence",
    "experiment-failed",
)
UNCERTAIN_STATUSES = ("unknown", "inferred")
UNCERTAINTY_FLAGS = frozenset(
    {"hypothesis", "experimental-proposal", "insufficient-evidence", "experiment-failed"}
)
ORDINARY_OPERATION_TYPES = (
    "entry.insert",
    "entry.update",
    "entry.merge",
    "crossReference.add",
    "related.add",
    "openQuestion.resolve",
)
STRUCTURAL_OPERATION_TYPES = (
    "entry.retitle",
    "category.add",
    "category.rename",
    "category.reorder",
    "category.remove",
)
ALL_OPERATION_TYPES = ORDINARY_OPERATION_TYPES + STRUCTURAL_OPERATION_TYPES

# Names reserved to the utility. They are rejected anywhere in a semantic
# draft, including nested objects.
ALWAYS_TECHNICAL_METADATA_KEYS = frozenset(
    {
        "contractVersion",
        "payloadSha256",
        "draftSha256",
        "changeSetId",
        "opId",
        "requestId",
        "resultId",
        "scoutResultId",
        "workItemId",
        "evidenceId",
        "receiptId",
        "detailsRef",
        "approvalId",
        "snapshotId",
        "backupPath",
        "stagingPath",
        "createdAt",
        "sealedAt",
        "acquiredAt",
        "sha256",
        "contentSha256",
        "digest",
        "signature",
        "expectedCacheSha256",
        "afterSha256",
        "viewSha256",
        "lockId",
        "pid",
        "timestamp",
        "versionGateRef",
        "evidenceRef",
        "schemaRef",
        "guideVersion",
        "id",
    }
)
ENVELOPE_METADATA_KEYS = frozenset(
    {
        "contractVersion",
        "payloadSha256",
        "workItemId",
        "requestId",
        "resultId",
        "scoutResultId",
        "evidenceId",
        "versionGateRef",
        "evidenceRef",
        "sealedAt",
        "acquiredAt",
        "guideVersion",
        "schemaVersion",
    }
)
ENVELOPE_CONTRACTS = ("research-result", "scout-result", "source-evidence")
DRAFT_CONTRACTS = (
    "update-request",
    "research-request",
    "scout-request",
    "research-result",
    "scout-result",
    "change-set",
    "semantic-exception",
    "structural-request",
    "source-evidence",
)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_BACKTICK_RE = re.compile(r"`([^`]+)`")
_EXPECTED_GUIDE_FIELDS = (
    "id",
    "title",
    "kind",
    "claim",
    "status",
    "statusValues",
    "confidence",
    "sources",
    "user",
    "added",
    "updated",
    "resolved",
    "supersedes",
    "related",
    "tags",
    "_notes",
)


class ContractError(EngineError):
    """Structured error for contract/build operations (CLI exit code 2)."""

    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, details=details, exit_code=2)


def _issue(code: str, path: str, message: str, **details: Any) -> dict[str, Any]:
    issue: dict[str, Any] = {"code": code, "path": path or "$", "message": message}
    if details:
        issue["details"] = details
    return issue


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _check_type(
    value: Any,
    expected: str,
    path: str,
    errors: list[dict[str, Any]],
    *,
    nullable: bool = False,
) -> bool:
    if value is None:
        if nullable:
            return True
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected {expected}, got null"))
        return False
    ok = {
        "string": isinstance(value, str),
        "integer": _is_int(value),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
    }[expected]
    if not ok:
        errors.append(
            _issue(
                "E_SCHEMA_TYPE",
                path,
                f"expected {expected}, got {_type_name(value)}",
                expected=expected,
                actual=_type_name(value),
            )
        )
    return ok


def _check_keys(
    obj: Mapping[str, Any],
    path: str,
    errors: list[dict[str, Any]],
    *,
    required: Iterable[str],
    optional: Iterable[str] = (),
    technical: frozenset[str] = ALWAYS_TECHNICAL_METADATA_KEYS,
) -> None:
    required_set = set(required)
    allowed = required_set | set(optional)
    for key in sorted(required_set - set(obj)):
        errors.append(_issue("E_SCHEMA_REQUIRED", f"{path}.{key}", f"missing required field `{key}`"))
    for key in sorted(set(obj) - allowed):
        if key in technical:
            errors.append(
                _issue(
                    "E_TECHNICAL_METADATA",
                    f"{path}.{key}",
                    f"field `{key}` is technical metadata reserved to the utility",
                )
            )
        else:
            errors.append(_issue("E_SCHEMA_UNKNOWN_FIELD", f"{path}.{key}", f"unknown field `{key}`"))


def _scan_technical_metadata(
    value: Any,
    path: str,
    errors: list[dict[str, Any]],
    *,
    forbidden: frozenset[str] = ALWAYS_TECHNICAL_METADATA_KEYS,
) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            if key in forbidden:
                errors.append(
                    _issue(
                        "E_TECHNICAL_METADATA",
                        child_path,
                        f"field `{key}` is technical metadata reserved to the utility",
                    )
                )
            _scan_technical_metadata(child, child_path, errors, forbidden=forbidden)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _scan_technical_metadata(child, f"{path}[{index}]", errors, forbidden=forbidden)


def validate_date(value: Any, path: str, errors: list[dict[str, Any]], *, nullable: bool = False) -> bool:
    if value is None:
        if nullable:
            return True
        errors.append(_issue("E_SCHEMA_TYPE", path, "expected date string, got null"))
        return False
    if not isinstance(value, str):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected date string, got {_type_name(value)}"))
        return False
    if not _DATE_RE.match(value):
        errors.append(_issue("E_SCHEMA_FORMAT", path, "date must be YYYY-MM-DD", value=value))
        return False
    try:
        _dt.date.fromisoformat(value)
    except ValueError:
        errors.append(_issue("E_SCHEMA_FORMAT", path, "invalid calendar date", value=value))
        return False
    return True


def validate_uuid(value: Any, path: str, errors: list[dict[str, Any]], *, require_v5: bool = True) -> bool:
    if not isinstance(value, str):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected UUID string, got {_type_name(value)}"))
        return False
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        errors.append(_issue("E_SCHEMA_FORMAT", path, "must be a valid UUID", value=value))
        return False
    if str(parsed) != value:
        errors.append(_issue("E_SCHEMA_FORMAT", path, "UUID must use canonical lowercase hyphenated form", value=value))
        return False
    if require_v5 and parsed.version != 5:
        errors.append(
            _issue(
                "E_SCHEMA_FORMAT",
                path,
                f"must be a UUIDv5 (got version {parsed.version})",
                value=value,
            )
        )
        return False
    return True


def _read_json_file(path: Path, *, read_code: str, invalid_code: str, label: str) -> Any:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise EngineError(
            read_code,
            f"{label} file not found: {path}",
            details={"path": str(path), "reason": "file not found"},
        ) from exc
    except OSError as exc:
        raise EngineError(
            read_code,
            f"cannot read {label} file: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    try:
        return loads_strict(raw)
    except json.JSONDecodeError as exc:
        raise EngineError(
            invalid_code,
            f"{label} is not valid JSON: {exc.msg}",
            details={"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    except StrictJSONError as exc:
        raise EngineError(
            invalid_code,
            f"{label} is not valid JSON: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc


def load_guide(guide_path: str | Path | None = None) -> dict[str, Any]:
    """Load and validate the normative cache guide (JSON)."""
    path = Path(guide_path) if guide_path is not None else DEFAULT_GUIDE_PATH
    data = _read_json_file(
        path,
        read_code="E_SCHEMA_GUIDE_READ",
        invalid_code="E_SCHEMA_GUIDE_INVALID",
        label="guide",
    )
    if not isinstance(data, dict):
        raise EngineError("E_SCHEMA_GUIDE_INVALID", "guide root must be a JSON object", details={"path": str(path)})
    required_keys = ("formatVersion", "kinds", "statusLadder", "statusLegend", "fields", "rules")
    for key in required_keys:
        if key not in data:
            raise EngineError(
                "E_SCHEMA_GUIDE_INVALID",
                f"guide missing required key `{key}`",
                details={"path": str(path), "field": key},
            )
    if not _is_int(data["formatVersion"]):
        raise EngineError(
            "E_SCHEMA_GUIDE_INVALID",
            "guide formatVersion must be an integer",
            details={"path": str(path), "field": "formatVersion"},
        )
    if not isinstance(data["kinds"], list) or not all(isinstance(x, str) and x for x in data["kinds"]):
        raise EngineError("E_SCHEMA_GUIDE_INVALID", "guide kinds must be a list of non-empty strings")
    if not isinstance(data["statusLadder"], list) or not all(isinstance(x, str) and x for x in data["statusLadder"]):
        raise EngineError("E_SCHEMA_GUIDE_INVALID", "guide statusLadder must be a list of non-empty strings")
    legend_values: list[str] = []
    if not isinstance(data["statusLegend"], list):
        raise EngineError("E_SCHEMA_GUIDE_INVALID", "guide statusLegend must be a list")
    for item in data["statusLegend"]:
        if not isinstance(item, dict) or not isinstance(item.get("value"), str) or not item["value"]:
            raise EngineError("E_SCHEMA_GUIDE_INVALID", "each statusLegend item needs a non-empty `value`")
        legend_values.append(item["value"])
    if not isinstance(data["fields"], list):
        raise EngineError("E_SCHEMA_GUIDE_INVALID", "guide fields must be a list")
    fields: dict[str, dict[str, Any]] = {}
    for item in data["fields"]:
        if not isinstance(item, dict):
            raise EngineError("E_SCHEMA_GUIDE_INVALID", "each guide field must be an object")
        name = item.get("name")
        if not isinstance(name, str) or not name or name in fields:
            raise EngineError(
                "E_SCHEMA_GUIDE_INVALID",
                "guide field names must be unique non-empty strings",
                details={"field": name},
            )
        if not isinstance(item.get("type"), str) or not isinstance(item.get("required"), bool):
            raise EngineError(
                "E_SCHEMA_GUIDE_INVALID",
                f"guide field `{name}` needs string type and boolean required",
                details={"field": name},
            )
        if item.get("values") is not None and (
            not isinstance(item["values"], list) or not all(isinstance(v, str) for v in item["values"])
        ):
            raise EngineError(
                "E_SCHEMA_GUIDE_INVALID",
                f"guide field `{name}` values must be a list of strings or null",
                details={"field": name},
            )
        fields[name] = item
    missing_fields = [name for name in _EXPECTED_GUIDE_FIELDS if name not in fields]
    if missing_fields:
        raise EngineError(
            "E_SCHEMA_GUIDE_INVALID",
            f"guide is missing cache fields: {', '.join(missing_fields)}",
            details={"missing_fields": missing_fields},
        )
    return data


def guide_field_map(guide: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {field["name"]: field for field in guide["fields"]}


def guide_required_fields(guide: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(f["name"] for f in guide["fields"] if f.get("required"))


def guide_kinds(guide: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(guide["kinds"])


def guide_status_values(guide: Mapping[str, Any]) -> tuple[str, ...]:
    values: list[str] = []
    for value in guide.get("statusLadder", []):
        if value not in values:
            values.append(value)
    for item in guide.get("statusLegend", []):
        if item["value"] not in values:
            values.append(item["value"])
    for field in guide["fields"]:
        if field["name"] == "statusValues" and field.get("values"):
            for value in field["values"]:
                if value not in values:
                    values.append(value)
    return tuple(values)


def guide_confidence_values(guide: Mapping[str, Any]) -> tuple[str, ...]:
    values = guide_field_map(guide)["confidence"].get("values") or []
    return tuple(v for v in values if isinstance(v, str))


def _guide_signature(guide: Mapping[str, Any]) -> str:
    return canonical_digest(guide)


def _assert_json_value(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (bool, int)):
        return
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise EngineError(
                "E_CANONICALIZATION",
                f"string at {path} contains an invalid Unicode scalar value",
                details={"path": path, "offset": exc.start},
                exit_code=1,
            ) from exc
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise EngineError(
                "E_CANONICALIZATION",
                f"non-finite number at {path}",
                details={"path": path},
                exit_code=1,
            )
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            _assert_json_value(child, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise EngineError(
                    "E_CANONICALIZATION",
                    f"non-string object key at {path}",
                    details={"path": path, "keyType": type(key).__name__},
                    exit_code=1,
                )
            try:
                key.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise EngineError(
                    "E_CANONICALIZATION",
                    f"object key at {path} contains an invalid Unicode scalar value",
                    details={"path": path, "offset": exc.start},
                    exit_code=1,
                ) from exc
            _assert_json_value(child, f"{path}.{key}")
        return
    raise EngineError(
        "E_CANONICALIZATION",
        f"value at {path} is not JSON-compatible: {type(value).__name__}",
        details={"path": path, "type": type(value).__name__},
        exit_code=1,
    )


def canonical_json(value: Any) -> str:
    """Return deterministic canonical JSON (sorted keys, compact, UTF-8 text)."""
    _assert_json_value(value)
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise EngineError(
            "E_CANONICALIZATION",
            f"value cannot be canonically encoded: {exc}",
            details={"reason": str(exc)},
            exit_code=1,
        ) from exc


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_digest(value: Any) -> str:
    return sha256_text(canonical_json(value))


def operation_digest(operation: Mapping[str, Any]) -> str:
    """Canonical digest bound to one operation (domain-separated, versioned)."""
    return canonical_digest(
        {
            "domain": "msfs_engine.operation.v1",
            "version": 1,
            "operation": operation,
        }
    )


def draft_payload_sha256(draft: Mapping[str, Any]) -> str:
    return canonical_digest(draft)


def _validate_status_pair(
    status: Any,
    status_values: Any,
    path: str,
    errors: list[dict[str, Any]],
    guide: Mapping[str, Any],
    *,
    allow_empty: bool,
    require_non_null: bool = False,
) -> None:
    allowed = set(guide_status_values(guide))
    if status is not None and not isinstance(status, str):
        errors.append(_issue("E_SCHEMA_TYPE", f"{path}.status", f"expected string or null, got {_type_name(status)}"))
    if not isinstance(status_values, list):
        errors.append(_issue("E_SCHEMA_TYPE", f"{path}.statusValues", f"expected array, got {_type_name(status_values)}"))
        return
    for index, value in enumerate(status_values):
        if not isinstance(value, str):
            errors.append(
                _issue("E_SCHEMA_TYPE", f"{path}.statusValues[{index}]", f"expected string, got {_type_name(value)}")
            )
        elif value not in allowed:
            errors.append(
                _issue(
                    "E_ENUM",
                    f"{path}.statusValues[{index}]",
                    f"unknown status value `{value}`",
                    allowed=sorted(allowed),
                )
            )
    if all(isinstance(value, str) for value in status_values) and len(status_values) != len(set(status_values)):
        errors.append(_issue("E_STATUS_MISMATCH", f"{path}.statusValues", "duplicate status values"))
    if status is None:
        if require_non_null:
            errors.append(_issue("E_SCHEMA_TYPE", f"{path}.status", "status must not be null for a finding"))
        if status_values != []:
            errors.append(_issue("E_STATUS_MISMATCH", f"{path}.statusValues", "status null requires empty statusValues"))
        return
    if not isinstance(status, str):
        return
    if require_non_null and not status.strip():
        errors.append(_issue("E_SCHEMA_FORMAT", f"{path}.status", "status must be non-empty"))
        return
    tokens: list[str] = []
    for match in _BACKTICK_RE.finditer(status):
        token = match.group(1)
        if token not in allowed:
            # Descriptive backticks in explanatory status text are legacy-valid;
            # only tokens matching the guide status vocabulary are status values.
            continue
        if token in tokens:
            errors.append(
                _issue(
                    "E_STATUS_MISMATCH",
                    f"{path}.status",
                    "duplicate allowed status value in status expression",
                    value=token,
                )
            )
        else:
            tokens.append(token)
    if not tokens:
        if not (allow_empty and status_values == []):
            errors.append(
                _issue(
                    "E_STATUS_MISMATCH",
                    f"{path}.status",
                    "status must contain at least one backticked allowed status value",
                    actualStatus=status,
                    allowedStatusValues=sorted(allowed),
                    canonicalExample="`" + sorted(allowed)[0] + "`" if allowed else None,
                )
            )
        return
    if tokens != status_values:
        errors.append(
            _issue(
                "E_STATUS_MISMATCH",
                f"{path}.statusValues",
                "statusValues must match the backticked status values in status, preserving order",
                expected=tokens,
                actual=status_values,
            )
        )


def _validate_enum_value(
    value: Any,
    path: str,
    errors: list[dict[str, Any]],
    allowed: Iterable[str],
    *,
    nullable: bool = False,
    code: str = "E_ENUM",
) -> None:
    if value is None:
        if nullable:
            return
        errors.append(_issue("E_SCHEMA_TYPE", path, "value must not be null"))
        return
    allowed_list = tuple(allowed)
    if not isinstance(value, str):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected string, got {_type_name(value)}"))
        return
    if value not in allowed_list:
        errors.append(_issue(code, path, f"value `{value}` not allowed", allowed=list(allowed_list)))


def _validate_string_list(
    value: Any,
    path: str,
    errors: list[dict[str, Any]],
    *,
    allow_empty: bool = True,
    item_nonempty: bool = True,
) -> None:
    if not isinstance(value, list):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected array, got {_type_name(value)}"))
        return
    if not allow_empty and not value:
        errors.append(_issue("E_SCHEMA_REQUIRED", path, "array must not be empty"))
    for index, item in enumerate(value):
        if not isinstance(item, str):
            errors.append(_issue("E_SCHEMA_TYPE", f"{path}[{index}]", f"expected string, got {_type_name(item)}"))
        elif item_nonempty and not item.strip():
            errors.append(_issue("E_SCHEMA_FORMAT", f"{path}[{index}]", "string must not be empty"))


def _validate_related_changes(
    changes: Any,
    path: str,
    errors: list[dict[str, Any]],
    guide: Mapping[str, Any],
    *,
    allow_id_field: bool = False,
    allow_legacy_medium: bool = False,
    allow_authority_claim_ref: str | None = None,
) -> None:
    if not isinstance(changes, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object, got {_type_name(changes)}"))
        return
    immutable = {"id", "title", "kind", "added"}
    field_map = guide_field_map(guide)
    allowed = set(field_map) - immutable
    if not changes:
        errors.append(_issue("E_SCHEMA_REQUIRED", path, "changes must not be empty"))
    if "id" in changes and not allow_id_field:
        errors.append(_issue("E_TECHNICAL_METADATA", f"{path}.id", "entry id is immutable and utility-owned"))
    for key in sorted(set(changes) - allowed):
        if key in ALWAYS_TECHNICAL_METADATA_KEYS:
            errors.append(
                _issue("E_TECHNICAL_METADATA", f"{path}.{key}", f"field `{key}` is technical metadata reserved to the utility")
            )
        elif key in immutable:
            errors.append(_issue("E_IMMUTABLE_FIELD", f"{path}.{key}", f"field `{key}` is not mutable via entry.update"))
        else:
            errors.append(_issue("E_SCHEMA_UNKNOWN_FIELD", f"{path}.{key}", f"unknown field `{key}`"))
    if "status" in changes or "statusValues" in changes:
        if not ("status" in changes and "statusValues" in changes):
            errors.append(
                _issue(
                    "E_STATUS_MISMATCH",
                    path,
                    "status and statusValues must be updated together",
                )
            )
        else:
            _validate_status_pair(
                changes["status"],
                changes["statusValues"],
                path,
                errors,
                guide,
                allow_empty=False,
            )
    if "confidence" in changes:
        value = changes["confidence"]
        allowed_conf = guide_confidence_values(guide)
        if value == "medium":
            if not allow_legacy_medium:
                errors.append(
                    _issue("E_LEGACY_WRITE", f"{path}.confidence", "medium confidence is a legacy baseline value and cannot be written")
                )
        else:
            _validate_enum_value(value, f"{path}.confidence", errors, allowed_conf, nullable=True)
    if "sources" in changes:
        _validate_string_list(changes["sources"], f"{path}.sources", errors, allow_empty=True, item_nonempty=True)
    if "user" in changes:
        if changes["user"] is not None and not isinstance(changes["user"], str):
            errors.append(
                _issue("E_SCHEMA_TYPE", f"{path}.user", f"expected string or null, got {_type_name(changes['user'])}")
            )
    if "updated" in changes:
        _validate_updated(changes["updated"], f"{path}.updated", errors)
    if "resolved" in changes:
        validate_date(changes["resolved"], f"{path}.resolved", errors, nullable=True)
    if "supersedes" in changes:
        _validate_uuid_list(changes["supersedes"], f"{path}.supersedes", errors)
    if "related" in changes:
        _validate_related_list(changes["related"], f"{path}.related", errors)
    if "tags" in changes:
        _validate_string_list(changes["tags"], f"{path}.tags", errors, allow_empty=True, item_nonempty=True)
    if "_notes" in changes:
        if changes["_notes"] is not None and not isinstance(changes["_notes"], str):
            errors.append(
                _issue("E_SCHEMA_TYPE", f"{path}._notes", f"expected string or null, got {_type_name(changes['_notes'])}")
            )
    if "claim" in changes:
        claim = changes["claim"]
        if isinstance(claim, dict) and allow_authority_claim_ref is not None:
            _check_keys(claim, f"{path}.claim", errors, required=("fromAuthority",))
            if "fromAuthority" in claim:
                _validate_nonempty_string(claim["fromAuthority"], f"{path}.claim.fromAuthority", errors)
                if (
                    isinstance(claim["fromAuthority"], str)
                    and claim["fromAuthority"] != allow_authority_claim_ref
                ):
                    errors.append(
                        _issue(
                            "E_AUTHORITY_REF",
                            f"{path}.claim.fromAuthority",
                            "fromAuthority must equal the operation authorityRef",
                            expected=allow_authority_claim_ref,
                            actual=claim["fromAuthority"],
                        )
                    )
        else:
            _validate_nonempty_string(claim, f"{path}.claim", errors)


def _validate_nonempty_string(value: Any, path: str, errors: list[dict[str, Any]], *, nullable: bool = False) -> None:
    if value is None:
        if nullable:
            return
        errors.append(_issue("E_SCHEMA_TYPE", path, "expected non-empty string, got null"))
        return
    if not isinstance(value, str):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected string, got {_type_name(value)}"))
        return
    if not value.strip():
        errors.append(_issue("E_SCHEMA_FORMAT", path, "string must not be empty"))


def _validate_date_field(value: Any, path: str, errors: list[dict[str, Any]]) -> None:
    validate_date(value, path, errors, nullable=True)


def _validate_updated(value: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object or null, got {_type_name(value)}"))
        return
    _check_keys(value, path, errors, required=("date", "note"))
    if "date" in value:
        validate_date(value["date"], f"{path}.date", errors)
    if "note" in value:
        _validate_nonempty_string(value["note"], f"{path}.note", errors)


def _validate_uuid_list(value: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if not isinstance(value, list):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected array, got {_type_name(value)}"))
        return
    seen: set[str] = set()
    for index, item in enumerate(value):
        if validate_uuid(item, f"{path}[{index}]", errors):
            if item in seen:
                errors.append(_issue("E_REFERENCE_DUPLICATE", f"{path}[{index}]", "duplicate UUID reference", value=item))
            seen.add(item)


def _validate_related_list(
    value: Any,
    path: str,
    errors: list[dict[str, Any]],
    *,
    allowed_empty_entries: frozenset[tuple[int, str]] = frozenset(),
) -> None:
    if not isinstance(value, list):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected array, got {_type_name(value)}"))
        return
    seen: set[tuple[Any, Any]] = set()
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(item, dict):
            errors.append(_issue("E_SCHEMA_TYPE", item_path, f"expected object, got {_type_name(item)}"))
            continue
        _check_keys(item, item_path, errors, required=("entryId", "note"))
        if "entryId" in item:
            validate_uuid(item["entryId"], f"{item_path}.entryId", errors)
        if "note" in item:
            if not isinstance(item["note"], str):
                errors.append(_issue("E_SCHEMA_TYPE", f"{item_path}.note", f"expected string, got {_type_name(item['note'])}"))
            elif item["note"] == "":
                target = item.get("entryId")
                if not (index, target) in allowed_empty_entries:
                    errors.append(
                        _issue(
                            "E_SCHEMA_FORMAT",
                            f"{item_path}.note",
                            "related note must not be empty",
                        )
                    )
            elif not item["note"].strip():
                errors.append(_issue("E_SCHEMA_FORMAT", f"{item_path}.note", "related note must not be blank"))
        if isinstance(item.get("entryId"), str) and isinstance(item.get("note"), str):
            fingerprint = (item["entryId"], item["note"])
            if fingerprint in seen:
                errors.append(_issue("E_REFERENCE_DUPLICATE", item_path, "duplicate related item"))
            seen.add(fingerprint)


def validate_entry_fields(
    entry: Any,
    path: str,
    errors: list[dict[str, Any]],
    guide: Mapping[str, Any],
    *,
    require_id: bool = True,
    allow_legacy_medium: bool = False,
    allowed_empty_related_entries: frozenset[tuple[int, str]] = frozenset(),
    allow_authority_claim_ref: str | None = None,
) -> None:
    """Validate one cache entry against the guide-derived field spec."""
    if not isinstance(entry, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object, got {_type_name(entry)}"))
        return
    fields = guide_field_map(guide)
    required = set(guide_required_fields(guide))
    if not require_id:
        required.discard("id")
    _check_keys(entry, path, errors, required=required)
    if "id" in entry and require_id:
        validate_uuid(entry["id"], f"{path}.id", errors, require_v5=True)
    if "title" in entry:
        _validate_nonempty_string(entry["title"], f"{path}.title", errors)
    if "kind" in entry:
        _validate_enum_value(entry["kind"], f"{path}.kind", errors, guide_kinds(guide))
    if "claim" in entry:
        claim = entry["claim"]
        if isinstance(claim, dict) and allow_authority_claim_ref is not None:
            _check_keys(claim, f"{path}.claim", errors, required=("fromAuthority",))
            if "fromAuthority" in claim:
                _validate_nonempty_string(claim["fromAuthority"], f"{path}.claim.fromAuthority", errors)
                if (
                    isinstance(claim["fromAuthority"], str)
                    and claim["fromAuthority"] != allow_authority_claim_ref
                ):
                    errors.append(
                        _issue(
                            "E_AUTHORITY_REF",
                            f"{path}.claim.fromAuthority",
                            "fromAuthority must equal the operation authorityRef",
                            expected=allow_authority_claim_ref,
                            actual=claim["fromAuthority"],
                        )
                    )
        else:
            _validate_nonempty_string(claim, f"{path}.claim", errors)
    if "status" in entry or "statusValues" in entry:
        if "status" not in entry or "statusValues" not in entry:
            if "status" not in entry:
                errors.append(_issue("E_SCHEMA_REQUIRED", f"{path}.status", "missing required field `status`"))
            if "statusValues" not in entry:
                errors.append(
                    _issue("E_SCHEMA_REQUIRED", f"{path}.statusValues", "missing required field `statusValues`")
                )
        else:
            _validate_status_pair(
                entry["status"],
                entry["statusValues"],
                path,
                errors,
                guide,
                allow_empty=True,
            )
    if "confidence" in entry:
        confidence = entry["confidence"]
        allowed_conf = guide_confidence_values(guide)
        if confidence == "medium":
            if not allow_legacy_medium:
                errors.append(
                    _issue(
                        "E_LEGACY_WRITE",
                        f"{path}.confidence",
                        "`confidence: medium` is only valid for the frozen legacy baseline fingerprint",
                    )
                )
        else:
            _validate_enum_value(confidence, f"{path}.confidence", errors, allowed_conf, nullable=True)
    if "sources" in entry:
        _validate_string_list(entry["sources"], f"{path}.sources", errors, allow_empty=True, item_nonempty=True)
    if "user" in entry:
        if entry["user"] is not None:
            _validate_nonempty_string(entry["user"], f"{path}.user", errors)
    if "added" in entry:
        validate_date(entry["added"], f"{path}.added", errors, nullable=True)
        if entry.get("kind") == "entry" and entry.get("added") is None:
            errors.append(_issue("E_SCHEMA_REQUIRED", f"{path}.added", "added is mandatory for kind=entry"))
    if "updated" in entry:
        _validate_updated(entry["updated"], f"{path}.updated", errors)
    if "resolved" in entry:
        validate_date(entry["resolved"], f"{path}.resolved", errors, nullable=True)
    if "supersedes" in entry:
        _validate_uuid_list(entry["supersedes"], f"{path}.supersedes", errors)
    if "related" in entry:
        _validate_related_list(
            entry["related"],
            f"{path}.related",
            errors,
            allowed_empty_entries=allowed_empty_related_entries,
        )
    if "tags" in entry:
        _validate_string_list(entry["tags"], f"{path}.tags", errors, allow_empty=True, item_nonempty=True)
    if "_notes" in entry:
        if entry["_notes"] is not None and not isinstance(entry["_notes"], str):
            errors.append(
                _issue("E_SCHEMA_TYPE", f"{path}._notes", f"expected string or null, got {_type_name(entry['_notes'])}")
            )
    # Touch fields map for deterministic unknown-field diagnostics of guide
    # fields when an entry has missing fields.
    for name in sorted(required - set(entry)):
        # _check_keys already emitted; avoid duplicate only if guide changed.
        if name not in fields:
            errors.append(_issue("E_SCHEMA_UNKNOWN_FIELD", f"{path}.{name}", f"field `{name}` not in guide"))


def _validate_evidence_item(item: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if not isinstance(item, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object, got {_type_name(item)}"))
        return
    _check_keys(item, path, errors, required=("source", "snippet"), optional=("rung",))
    if "source" in item:
        _validate_nonempty_string(item["source"], f"{path}.source", errors)
    if "snippet" in item:
        _validate_nonempty_string(item["snippet"], f"{path}.snippet", errors)
    if "rung" in item:
        _validate_enum_value(item["rung"], f"{path}.rung", errors, ALLOWED_RUNGS)


def _validate_contradiction(item: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if not isinstance(item, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object, got {_type_name(item)}"))
        return
    _check_keys(item, path, errors, required=("description",), optional=("evidence", "notes"))
    if "description" in item:
        _validate_nonempty_string(item["description"], f"{path}.description", errors)
    if "evidence" in item:
        if not isinstance(item["evidence"], list):
            errors.append(_issue("E_SCHEMA_TYPE", f"{path}.evidence", f"expected array, got {_type_name(item['evidence'])}"))
        else:
            for index, evidence in enumerate(item["evidence"]):
                _validate_evidence_item(evidence, f"{path}.evidence[{index}]", errors)
    if "notes" in item and not isinstance(item["notes"], str):
        errors.append(_issue("E_SCHEMA_TYPE", f"{path}.notes", f"expected string, got {_type_name(item['notes'])}"))


def _validate_finding(
    item: Any,
    path: str,
    errors: list[dict[str, Any]],
    guide: Mapping[str, Any],
    *,
    claim_field: str,
) -> None:
    if not isinstance(item, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object, got {_type_name(item)}"))
        return
    _check_keys(
        item,
        path,
        errors,
        required=(claim_field, "evidence", "status", "statusValues", "confidence", "notes"),
        optional=("flags",),
    )
    if claim_field in item:
        _validate_nonempty_string(item[claim_field], f"{path}.{claim_field}", errors)
    if "evidence" in item:
        if not isinstance(item["evidence"], list):
            errors.append(_issue("E_SCHEMA_TYPE", f"{path}.evidence", f"expected array, got {_type_name(item['evidence'])}"))
        else:
            for index, evidence in enumerate(item["evidence"]):
                _validate_evidence_item(evidence, f"{path}.evidence[{index}]", errors)
    flags_valid = True
    flags: list[str] = []
    if "flags" in item:
        if not isinstance(item["flags"], list):
            errors.append(_issue("E_SCHEMA_TYPE", f"{path}.flags", f"expected array, got {_type_name(item['flags'])}"))
            flags_valid = False
        else:
            for index, flag in enumerate(item["flags"]):
                if not isinstance(flag, str):
                    errors.append(
                        _issue("E_SCHEMA_TYPE", f"{path}.flags[{index}]", f"expected string, got {_type_name(flag)}")
                    )
                    flags_valid = False
                elif flag not in FINDING_FLAGS:
                    errors.append(
                        _issue("E_ENUM", f"{path}.flags[{index}]", f"unknown flag `{flag}`", allowed=list(FINDING_FLAGS))
                    )
                    flags_valid = False
                elif flag in flags:
                    errors.append(_issue("E_SCHEMA_FORMAT", f"{path}.flags[{index}]", "duplicate flag"))
                else:
                    flags.append(flag)
    if "status" in item or "statusValues" in item:
        _validate_status_pair(
            item.get("status"),
            item.get("statusValues"),
            path,
            errors,
            guide,
            allow_empty=False,
            require_non_null=True,
        )
    if "confidence" in item:
        value = item["confidence"]
        if value == "medium":
            errors.append(_issue("E_ENUM", f"{path}.confidence", "medium is not allowed in new semantic results"))
        else:
            _validate_enum_value(
                value,
                f"{path}.confidence",
                errors,
                guide_confidence_values(guide),
                nullable=True,
            )
    if "notes" in item and not isinstance(item["notes"], str):
        errors.append(_issue("E_SCHEMA_TYPE", f"{path}.notes", f"expected string, got {_type_name(item['notes'])}"))
    if flags_valid and flags and isinstance(item.get("statusValues"), list):
        # Hypotheses/proposals/insufficient/experimental outcomes are not
        # validated facts. A workaround may later acquire a validated status
        # when evidence is present (per approved CP04.00/M2 review), but never
        # without evidence.
        if any(flag in UNCERTAINTY_FLAGS for flag in flags) and any(
            status not in UNCERTAIN_STATUSES for status in item["statusValues"]
        ):
            errors.append(
                _issue(
                    "E_FLAG_STATUS_CONFLICT",
                    f"{path}.statusValues",
                    "flagged hypotheses/proposals/experimental outcomes cannot carry validated fact statuses",
                    flags=flags,
                    allowed_status_values=list(UNCERTAIN_STATUSES),
                )
            )
        if "workaround" in flags and any(status not in UNCERTAIN_STATUSES for status in item["statusValues"]):
            evidence = item.get("evidence")
            if not isinstance(evidence, list) or not evidence:
                errors.append(
                    _issue(
                        "E_FLAG_STATUS_CONFLICT",
                        f"{path}.evidence",
                        "a workaround with a validated status requires recorded evidence",
                    )
                )


def _validate_observation(item: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if not isinstance(item, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object, got {_type_name(item)}"))
        return
    _check_keys(item, path, errors, required=("entryId",), optional=("title", "match", "relation", "notes"))
    if "entryId" in item:
        validate_uuid(item["entryId"], f"{path}.entryId", errors)
    if "title" in item:
        _validate_nonempty_string(item["title"], f"{path}.title", errors)
    for key in ("match", "relation", "notes"):
        if key in item and not isinstance(item[key], str):
            errors.append(_issue("E_SCHEMA_TYPE", f"{path}.{key}", f"expected string, got {_type_name(item[key])}"))


def _validate_trail(rows: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if not isinstance(rows, list):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected array, got {_type_name(rows)}"))
        return
    for index, row in enumerate(rows):
        row_path = f"{path}[{index}]"
        if not isinstance(row, dict):
            errors.append(_issue("E_SCHEMA_TYPE", row_path, f"expected object, got {_type_name(row)}"))
            continue
        _check_keys(row, row_path, errors, required=("date", "summary"))
        if "date" in row:
            validate_date(row["date"], f"{row_path}.date", errors)
        if "summary" in row:
            _validate_nonempty_string(row["summary"], f"{row_path}.summary", errors)


def _validate_operation(
    op: Any,
    path: str,
    errors: list[dict[str, Any]],
    guide: Mapping[str, Any],
    *,
    structural: bool,
) -> set[tuple[str, str]]:
    """Validate one typed operation and return touched (target, field) keys."""
    touched: set[tuple[str, str]] = set()
    if not isinstance(op, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object, got {_type_name(op)}"))
        return touched
    op_type = op.get("type")
    allowed_types = STRUCTURAL_OPERATION_TYPES if structural else ORDINARY_OPERATION_TYPES
    if not isinstance(op_type, str):
        errors.append(_issue("E_SCHEMA_TYPE", f"{path}.type", "operation type must be a string"))
        return touched
    if op_type not in ALL_OPERATION_TYPES:
        errors.append(_issue("E_ENUM", f"{path}.type", f"unknown operation type `{op_type}`", allowed=list(ALL_OPERATION_TYPES)))
        return touched
    if op_type not in allowed_types:
        errors.append(
            _issue(
                "E_OP_NOT_ALLOWED",
                f"{path}.type",
                f"operation `{op_type}` is not allowed in this contract",
                allowed=list(allowed_types),
            )
        )
        return touched

    if op_type == "entry.insert":
        _check_keys(op, path, errors, required=("type", "category", "entry"), optional=("insertAfterId", "authorityRef", "approvalRef"))
        if "category" in op:
            _validate_nonempty_string(op["category"], f"{path}.category", errors)
        if "insertAfterId" in op and op["insertAfterId"] is not None:
            validate_uuid(op["insertAfterId"], f"{path}.insertAfterId", errors)
        if "entry" in op:
            validate_entry_fields(
                op["entry"],
                f"{path}.entry",
                errors,
                guide,
                require_id=False,
                allow_authority_claim_ref=(
                    op.get("authorityRef") if isinstance(op.get("authorityRef"), str) else None
                ),
            )
            if isinstance(op["entry"], dict) and isinstance(op["entry"].get("title"), str):
                touched.add(("new-title", op["entry"]["title"]))
        if "authorityRef" in op:
            _validate_nonempty_string(op["authorityRef"], f"{path}.authorityRef", errors)
        if "approvalRef" in op:
            _validate_nonempty_string(op["approvalRef"], f"{path}.approvalRef", errors)
    elif op_type == "entry.update":
        _check_keys(op, path, errors, required=("type", "entryId", "changes"), optional=("authorityRef",))
        if "entryId" in op and validate_uuid(op["entryId"], f"{path}.entryId", errors):
            touched.add((op["entryId"], "entry"))
        if "authorityRef" in op:
            _validate_nonempty_string(op["authorityRef"], f"{path}.authorityRef", errors)
        if "changes" in op:
            _validate_related_changes(
                op["changes"],
                f"{path}.changes",
                errors,
                guide,
                allow_authority_claim_ref=(
                    op.get("authorityRef") if isinstance(op.get("authorityRef"), str) else None
                ),
            )
            if isinstance(op["changes"], dict):
                if "updated" not in op["changes"] or op["changes"].get("updated") is None:
                    errors.append(
                        _issue(
                            "E_SCHEMA_REQUIRED",
                            f"{path}.changes.updated",
                            "entry.update must include updated:{date,note}",
                        )
                    )
                for field in op["changes"]:
                    if isinstance(op["entryId"], str):
                        touched.add((op["entryId"], field))
    elif op_type == "entry.merge":
        _check_keys(op, path, errors, required=("type", "supersedes", "newEntry"))
        if "supersedes" in op:
            _validate_uuid_list(op["supersedes"], f"{path}.supersedes", errors)
            if isinstance(op["supersedes"], list) and not op["supersedes"]:
                errors.append(_issue("E_SCHEMA_REQUIRED", f"{path}.supersedes", "entry.merge requires at least one superseded id"))
            if isinstance(op["supersedes"], list):
                for sid in op["supersedes"]:
                    if isinstance(sid, str):
                        touched.add((sid, "superseded"))
        if "newEntry" in op:
            validate_entry_fields(op["newEntry"], f"{path}.newEntry", errors, guide, require_id=False)
            if isinstance(op["newEntry"], dict):
                supersedes_list = op["newEntry"].get("supersedes")
                if isinstance(op["newEntry"].get("title"), str):
                    touched.add(("new-title", op["newEntry"]["title"]))
                if isinstance(op.get("supersedes"), list) and isinstance(supersedes_list, list):
                    if set(op["supersedes"]) != set(supersedes_list):
                        errors.append(
                            _issue(
                                "E_REFERENCE",
                                f"{path}.newEntry.supersedes",
                                "newEntry.supersedes must match entry.merge supersedes",
                            )
                        )
    elif op_type == "crossReference.add":
        _check_keys(op, path, errors, required=("type", "entryId", "category"))
        if "entryId" in op and validate_uuid(op["entryId"], f"{path}.entryId", errors):
            touched.add((op["entryId"], "crossReferences:" + str(op.get("category"))))
        if "category" in op:
            _validate_nonempty_string(op["category"], f"{path}.category", errors)
    elif op_type == "related.add":
        _check_keys(op, path, errors, required=("type", "entryId", "targetEntryId", "note"))
        if "entryId" in op and validate_uuid(op["entryId"], f"{path}.entryId", errors):
            touched.add((op["entryId"], "related"))
        if "targetEntryId" in op and validate_uuid(op["targetEntryId"], f"{path}.targetEntryId", errors):
            touched.add((op["targetEntryId"], "related"))
        if "note" in op:
            _validate_nonempty_string(op["note"], f"{path}.note", errors)
        if isinstance(op.get("entryId"), str) and op.get("entryId") == op.get("targetEntryId"):
            errors.append(_issue("E_REFERENCE_SELF", path, "related.add cannot target the same entry"))
    elif op_type == "openQuestion.resolve":
        _check_keys(op, path, errors, required=("type", "questionId", "resolution"), optional=("owningEntryUpdate",))
        if "questionId" in op and validate_uuid(op["questionId"], f"{path}.questionId", errors):
            touched.add((op["questionId"], "resolution"))
        resolution = op.get("resolution")
        if "resolution" in op:
            if not isinstance(resolution, dict):
                errors.append(_issue("E_SCHEMA_TYPE", f"{path}.resolution", f"expected object, got {_type_name(resolution)}"))
            else:
                _check_keys(
                    resolution,
                    f"{path}.resolution",
                    errors,
                    required=("status", "statusValues", "sources", "resolved", "confidence"),
                    optional=("_notes",),
                )
                if isinstance(op.get("questionId"), str):
                    for resolution_field in ("status", "statusValues", "sources", "resolved", "confidence", "_notes"):
                        if resolution_field in resolution:
                            touched.add((op["questionId"], resolution_field))
                if "status" in resolution or "statusValues" in resolution:
                    _validate_status_pair(
                        resolution.get("status"),
                        resolution.get("statusValues"),
                        f"{path}.resolution",
                        errors,
                        guide,
                        allow_empty=False,
                        require_non_null=True,
                    )
                if "sources" in resolution:
                    _validate_string_list(resolution["sources"], f"{path}.resolution.sources", errors)
                if "resolved" in resolution:
                    validate_date(resolution["resolved"], f"{path}.resolution.resolved", errors)
                if "confidence" in resolution:
                    if resolution["confidence"] == "medium":
                        errors.append(
                            _issue("E_LEGACY_WRITE", f"{path}.resolution.confidence", "medium confidence cannot be written")
                        )
                    else:
                        _validate_enum_value(
                            resolution["confidence"],
                            f"{path}.resolution.confidence",
                            errors,
                            guide_confidence_values(guide),
                            nullable=True,
                        )
                if "_notes" in resolution and resolution["_notes"] is not None and not isinstance(resolution["_notes"], str):
                    errors.append(
                        _issue("E_SCHEMA_TYPE", f"{path}.resolution._notes", f"expected string or null, got {_type_name(resolution['_notes'])}")
                    )
        if "owningEntryUpdate" in op:
            update = op["owningEntryUpdate"]
            if not isinstance(update, dict):
                errors.append(_issue("E_SCHEMA_TYPE", f"{path}.owningEntryUpdate", f"expected object, got {_type_name(update)}"))
            else:
                _check_keys(update, f"{path}.owningEntryUpdate", errors, required=("entryId", "changes"))
                if "entryId" in update:
                    validate_uuid(update["entryId"], f"{path}.owningEntryUpdate.entryId", errors)
                if "changes" in update:
                    _validate_related_changes(update["changes"], f"{path}.owningEntryUpdate.changes", errors, guide)
                    if isinstance(update.get("entryId"), str) and isinstance(update["changes"], dict):
                        for field in update["changes"]:
                            touched.add((update["entryId"], field))
    elif op_type == "entry.retitle":
        _check_keys(op, path, errors, required=("type", "entryId", "title"), optional=("approvalRef",))
        if "entryId" in op and validate_uuid(op["entryId"], f"{path}.entryId", errors):
            touched.add((op["entryId"], "title"))
        if "title" in op:
            _validate_nonempty_string(op["title"], f"{path}.title", errors)
        if "approvalRef" in op:
            _validate_nonempty_string(op["approvalRef"], f"{path}.approvalRef", errors)
    elif op_type == "category.add":
        _check_keys(op, path, errors, required=("type", "title"), optional=("afterCategory", "reserved", "approvalRef"))
        if "title" in op:
            _validate_nonempty_string(op["title"], f"{path}.title", errors)
            touched.add(("category-title", op["title"] if isinstance(op["title"], str) else ""))
        for key in ("afterCategory", "reserved"):
            if key in op and op[key] is not None:
                _validate_nonempty_string(op[key], f"{path}.{key}", errors)
        if "approvalRef" in op:
            _validate_nonempty_string(op["approvalRef"], f"{path}.approvalRef", errors)
    elif op_type == "category.rename":
        _check_keys(op, path, errors, required=("type", "categoryNumber", "title"), optional=("approvalRef",))
        if "categoryNumber" in op and (not _is_int(op["categoryNumber"]) or op["categoryNumber"] < 1):
            errors.append(_issue("E_SCHEMA_VALUE", f"{path}.categoryNumber", "must be a positive integer"))
        if "title" in op:
            _validate_nonempty_string(op["title"], f"{path}.title", errors)
        if isinstance(op.get("categoryNumber"), int) and not isinstance(op.get("categoryNumber"), bool):
            touched.add((f"category:{op['categoryNumber']}", "title"))
        if "approvalRef" in op:
            _validate_nonempty_string(op["approvalRef"], f"{path}.approvalRef", errors)
    elif op_type == "category.reorder":
        _check_keys(op, path, errors, required=("type", "order"), optional=("approvalRef",))
        if "order" in op:
            order = op["order"]
            if not isinstance(order, list) or not order or any(not _is_int(x) or x < 1 for x in order):
                errors.append(_issue("E_SCHEMA_TYPE", f"{path}.order", "order must be a non-empty array of positive integers"))
            elif len(order) != len(set(order)):
                errors.append(_issue("E_SCHEMA_VALUE", f"{path}.order", "order must not contain duplicate numbers"))
            touched.add(("categories", "order"))
        if "approvalRef" in op:
            _validate_nonempty_string(op["approvalRef"], f"{path}.approvalRef", errors)
    elif op_type == "category.remove":
        _check_keys(op, path, errors, required=("type", "categoryNumber"), optional=("approvalRef",))
        if "categoryNumber" in op and (not _is_int(op["categoryNumber"]) or op["categoryNumber"] < 1):
            errors.append(_issue("E_SCHEMA_VALUE", f"{path}.categoryNumber", "must be a positive integer"))
        if isinstance(op.get("categoryNumber"), int) and not isinstance(op.get("categoryNumber"), bool):
            touched.add((f"category:{op['categoryNumber']}", "remove"))
        if "approvalRef" in op:
            _validate_nonempty_string(op["approvalRef"], f"{path}.approvalRef", errors)
    return touched


def _validate_operations(
    operations: Any,
    path: str,
    errors: list[dict[str, Any]],
    guide: Mapping[str, Any],
    *,
    structural: bool,
) -> None:
    if not isinstance(operations, list):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected array, got {_type_name(operations)}"))
        return
    if not operations:
        errors.append(_issue("E_SCHEMA_REQUIRED", path, "operations must not be empty"))
        return
    touched_all: dict[tuple[str, str], int] = {}
    for index, op in enumerate(operations):
        op_path = f"{path}[{index}]"
        touched = _validate_operation(op, op_path, errors, guide, structural=structural)
        for key in touched:
            if key in touched_all:
                errors.append(
                    _issue(
                        "E_OPERATION_CONFLICT",
                        op_path,
                        f"operation conflicts with earlier operation on {key[0]}.{key[1]}",
                        target=key[0],
                        field=key[1],
                    )
                )
            else:
                touched_all[key] = index


def _contract_header(payload: Any, contract: str, errors: list[dict[str, Any]], *, require_draft_version: bool = True) -> bool:
    if not isinstance(payload, dict):
        errors.append(_issue("E_SCHEMA_TYPE", "$", f"payload must be an object, got {_type_name(payload)}"))
        return False
    if "contract" not in payload:
        errors.append(_issue("E_SCHEMA_REQUIRED", "$.contract", "missing required field `contract`"))
    elif payload["contract"] != contract:
        errors.append(
            _issue(
                "E_CONTRACT_MISMATCH",
                "$.contract",
                f"contract must be `{contract}`",
                expected=contract,
                actual=payload["contract"],
            )
        )
    if require_draft_version:
        if "draftVersion" not in payload:
            errors.append(_issue("E_SCHEMA_REQUIRED", "$.draftVersion", "missing required field `draftVersion`"))
        elif not _is_int(payload["draftVersion"]):
            errors.append(_issue("E_SCHEMA_TYPE", "$.draftVersion", "draftVersion must be an integer"))
        elif payload["draftVersion"] != DRAFT_VERSION:
            errors.append(
                _issue(
                    "E_DRAFT_VERSION",
                    "$.draftVersion",
                    f"unsupported draftVersion {payload['draftVersion']}",
                    expected=DRAFT_VERSION,
                )
            )
    return True


def _validate_update_request(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=("contract", "draftVersion", "requestedContract", "scope"),
        optional=("authority", "objective", "inputSources"),
    )
    if "requestedContract" in payload:
        _validate_enum_value(payload["requestedContract"], "$.requestedContract", errors, ALLOWED_SOURCE_CONTRACTS)
    if "scope" in payload:
        _validate_nonempty_string(payload["scope"], "$.scope", errors)
    if "objective" in payload:
        _validate_nonempty_string(payload["objective"], "$.objective", errors)
    if "inputSources" in payload:
        _validate_string_list(payload["inputSources"], "$.inputSources", errors)
    if payload.get("requestedContract") == "A" and "authority" not in payload:
        errors.append(_issue("E_SCHEMA_REQUIRED", "$.authority", "authority is required for contract A"))
    if "authority" in payload:
        authority = payload["authority"]
        if not isinstance(authority, dict):
            errors.append(_issue("E_SCHEMA_TYPE", "$.authority", f"expected object, got {_type_name(authority)}"))
        else:
            _check_keys(
                authority,
                "$.authority",
                errors,
                required=("authorityRef", "exactClaim"),
                optional=("flaggedConflicts",),
            )
            if "authorityRef" in authority:
                _validate_nonempty_string(authority["authorityRef"], "$.authority.authorityRef", errors)
            if "exactClaim" in authority:
                _validate_nonempty_string(authority["exactClaim"], "$.authority.exactClaim", errors)
            if "flaggedConflicts" in authority:
                _validate_string_list(authority["flaggedConflicts"], "$.authority.flaggedConflicts", errors)


def _validate_request_constraints(value: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if not isinstance(value, dict):
        errors.append(_issue("E_SCHEMA_TYPE", path, f"expected object, got {_type_name(value)}"))
        return
    _check_keys(value, path, errors, required=(), optional=("cacheOnly", "requiredSources", "excludedSources", "dateFrom", "dateTo"))
    if "cacheOnly" in value and not isinstance(value["cacheOnly"], bool):
        errors.append(_issue("E_SCHEMA_TYPE", f"{path}.cacheOnly", f"expected boolean, got {_type_name(value['cacheOnly'])}"))
    for key in ("requiredSources", "excludedSources"):
        if key in value:
            _validate_string_list(value[key], f"{path}.{key}", errors)
    for key in ("dateFrom", "dateTo"):
        if key in value:
            validate_date(value[key], f"{path}.{key}", errors)


def _validate_research_request(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=("contract", "draftVersion", "question", "scope", "requestContract"),
        optional=("itemRef", "constraints", "path"),
    )
    for key in ("question", "scope"):
        if key in payload:
            _validate_nonempty_string(payload[key], f"$.{key}", errors)
    if "requestContract" in payload:
        _validate_enum_value(payload["requestContract"], "$.requestContract", errors, ALLOWED_SOURCE_CONTRACTS)
    if "itemRef" in payload:
        _validate_nonempty_string(payload["itemRef"], "$.itemRef", errors)
    if "path" in payload:
        _validate_enum_value(payload["path"], "$.path", errors, ("standard", "deep"))
    if "constraints" in payload:
        _validate_request_constraints(payload["constraints"], "$.constraints", errors)


def _validate_scout_request(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=("contract", "draftVersion", "question", "sourceRung", "parentRef", "scope", "escalationReason"),
    )
    for key in ("question", "parentRef", "scope", "escalationReason"):
        if key in payload:
            _validate_nonempty_string(payload[key], f"$.{key}", errors)
    if "sourceRung" in payload:
        _validate_enum_value(payload["sourceRung"], "$.sourceRung", errors, ALLOWED_RUNGS)


def _validate_findings_collection(
    payload: dict[str, Any],
    errors: list[dict[str, Any]],
    guide: Mapping[str, Any],
    *,
    claim_field: str,
) -> None:
    findings = payload.get("findings")
    if "findings" not in payload:
        return
    if not isinstance(findings, list):
        errors.append(_issue("E_SCHEMA_TYPE", "$.findings", f"expected array, got {_type_name(findings)}"))
        return
    for index, finding in enumerate(findings):
        _validate_finding(finding, f"$.findings[{index}]", errors, guide, claim_field=claim_field)


def _validate_research_result(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=("contract", "draftVersion", "requestRef", "findings", "contradictions", "cacheObservations", "limitations"),
        optional=("openQuestionCandidates", "scoutRefs"),
    )
    if "requestRef" in payload:
        _validate_nonempty_string(payload["requestRef"], "$.requestRef", errors)
    _validate_findings_collection(payload, errors, guide, claim_field="claimDraft")
    for key, item_validator in (
        ("contradictions", lambda item, path: _validate_contradiction(item, path, errors)),
        ("cacheObservations", lambda item, path: _validate_observation(item, path, errors)),
    ):
        if key not in payload:
            continue
        collection = payload[key]
        if not isinstance(collection, list):
            errors.append(_issue("E_SCHEMA_TYPE", f"$.{key}", f"expected array, got {_type_name(collection)}"))
            continue
        for index, item in enumerate(collection):
            item_validator(item, f"$.{key}[{index}]")
    if "limitations" in payload:
        _validate_string_list(payload["limitations"], "$.limitations", errors)
    if "scoutRefs" in payload:
        _validate_string_list(payload["scoutRefs"], "$.scoutRefs", errors)
    if "openQuestionCandidates" in payload:
        candidates = payload["openQuestionCandidates"]
        if not isinstance(candidates, list):
            errors.append(
                _issue("E_SCHEMA_TYPE", "$.openQuestionCandidates", f"expected array, got {_type_name(candidates)}")
            )
        else:
            for index, item in enumerate(candidates):
                item_path = f"$.openQuestionCandidates[{index}]"
                if not isinstance(item, dict):
                    errors.append(_issue("E_SCHEMA_TYPE", item_path, f"expected object, got {_type_name(item)}"))
                    continue
                _check_keys(item, item_path, errors, required=("question",), optional=("notes",))
                if "question" in item:
                    _validate_nonempty_string(item["question"], f"{item_path}.question", errors)
                if "notes" in item and not isinstance(item["notes"], str):
                    errors.append(_issue("E_SCHEMA_TYPE", f"{item_path}.notes", f"expected string, got {_type_name(item['notes'])}"))


def _validate_scout_result(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=(
            "contract",
            "draftVersion",
            "requestRef",
            "sourceRung",
            "outcome",
            "findings",
            "contradictionsWithinSource",
            "limitations",
        ),
    )
    if "requestRef" in payload:
        _validate_nonempty_string(payload["requestRef"], "$.requestRef", errors)
    if "sourceRung" in payload:
        _validate_enum_value(payload["sourceRung"], "$.sourceRung", errors, ALLOWED_RUNGS)
    if "outcome" in payload:
        _validate_enum_value(payload["outcome"], "$.outcome", errors, SCOUT_OUTCOMES)
    _validate_findings_collection(payload, errors, guide, claim_field="claim")
    if "contradictionsWithinSource" in payload:
        collection = payload["contradictionsWithinSource"]
        if not isinstance(collection, list):
            errors.append(
                _issue("E_SCHEMA_TYPE", "$.contradictionsWithinSource", f"expected array, got {_type_name(collection)}")
            )
        else:
            for index, item in enumerate(collection):
                _validate_contradiction(item, f"$.contradictionsWithinSource[{index}]", errors)
    if "limitations" in payload:
        _validate_string_list(payload["limitations"], "$.limitations", errors)
    outcome = payload.get("outcome")
    findings = payload.get("findings")
    if isinstance(outcome, str) and isinstance(findings, list):
        if outcome == "findings" and not findings:
            errors.append(_issue("E_SCHEMA_REQUIRED", "$.findings", "outcome=findings requires at least one finding"))
        # Verified partial findings may be preserved when the assigned check is
        # unfinished (`incomplete`), but outcome must remain explicitly partial.
        if outcome not in ("findings", "incomplete") and findings:
            errors.append(
                _issue(
                    "E_SCHEMA_VALUE",
                    "$.findings",
                    f"outcome={outcome} must not carry findings",
                )
            )


def _validate_change_set(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=(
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
        ),
    )
    if "sourceContracts" in payload:
        contracts = payload["sourceContracts"]
        if not isinstance(contracts, list) or not contracts:
            errors.append(_issue("E_SCHEMA_TYPE", "$.sourceContracts", "must be a non-empty array"))
        else:
            seen: set[str] = set()
            for index, value in enumerate(contracts):
                _validate_enum_value(value, f"$.sourceContracts[{index}]", errors, ALLOWED_SOURCE_CONTRACTS)
                if isinstance(value, str):
                    if value in seen:
                        errors.append(_issue("E_SCHEMA_VALUE", f"$.sourceContracts[{index}]", "duplicate source contract"))
                    seen.add(value)
    if "viewRef" in payload:
        _validate_nonempty_string(payload["viewRef"], "$.viewRef", errors)
    if "date" in payload:
        validate_date(payload["date"], "$.date", errors)
    if "editionTrail" in payload:
        _validate_trail(payload["editionTrail"], "$.editionTrail", errors)
    if "operations" in payload:
        _validate_operations(payload["operations"], "$.operations", errors, guide, structural=False)
    if "decisions" in payload:
        decisions = payload["decisions"]
        if not isinstance(decisions, list):
            errors.append(_issue("E_SCHEMA_TYPE", "$.decisions", f"expected array, got {_type_name(decisions)}"))
        else:
            for index, decision in enumerate(decisions):
                d_path = f"$.decisions[{index}]"
                if not isinstance(decision, dict):
                    errors.append(_issue("E_SCHEMA_TYPE", d_path, f"expected object, got {_type_name(decision)}"))
                    continue
                _check_keys(decision, d_path, errors, required=("operation", "reason"))
                if "operation" in decision:
                    _validate_enum_value(decision["operation"], f"{d_path}.operation", errors, ALL_OPERATION_TYPES)
                if "reason" in decision:
                    _validate_nonempty_string(decision["reason"], f"{d_path}.reason", errors)
    for key in ("authorityRef", "approvalRef"):
        if key in payload:
            _validate_string_list(payload[key], f"$.{key}", errors)
            if key == "approvalRef" and isinstance(payload[key], list) and payload[key]:
                errors.append(
                    _issue(
                        "E_OP_NOT_ALLOWED",
                        "$.approvalRef",
                        "structural approvals must use structural-request, not change-set",
                    )
                )


def _validate_semantic_exception(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=("contract", "draftVersion", "code", "question", "options"),
        optional=("context",),
    )
    for key in ("code", "question"):
        if key in payload:
            _validate_nonempty_string(payload[key], f"$.{key}", errors)
    if "context" in payload:
        _validate_nonempty_string(payload["context"], "$.context", errors)
    if "options" in payload:
        options = payload["options"]
        if not isinstance(options, list) or not options:
            errors.append(_issue("E_SCHEMA_TYPE", "$.options", "options must be a non-empty array"))
        else:
            for index, option in enumerate(options):
                option_path = f"$.options[{index}]"
                if not isinstance(option, dict):
                    errors.append(_issue("E_SCHEMA_TYPE", option_path, f"expected object, got {_type_name(option)}"))
                    continue
                _check_keys(option, option_path, errors, required=("key", "effect"), optional=("label",))
                for key in ("key", "effect"):
                    if key in option:
                        _validate_nonempty_string(option[key], f"{option_path}.{key}", errors)
                if "label" in option:
                    _validate_nonempty_string(option["label"], f"{option_path}.label", errors)


def _validate_structural_request(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=("contract", "draftVersion", "approvalRef", "editionTrail", "operations"),
    )
    if "approvalRef" in payload:
        _validate_nonempty_string(payload["approvalRef"], "$.approvalRef", errors)
    if "editionTrail" in payload:
        _validate_trail(payload["editionTrail"], "$.editionTrail", errors)
    if "operations" in payload:
        _validate_operations(payload["operations"], "$.operations", errors, guide, structural=True)


def _validate_source_evidence(payload: dict[str, Any], errors: list[dict[str, Any]], guide: Mapping[str, Any]) -> None:
    _check_keys(
        payload,
        "$",
        errors,
        required=("contract", "draftVersion", "locator", "rung", "snippet"),
        optional=("notes",),
    )
    if "locator" in payload:
        _validate_nonempty_string(payload["locator"], "$.locator", errors)
    if "rung" in payload:
        _validate_enum_value(payload["rung"], "$.rung", errors, ALLOWED_RUNGS)
    if "snippet" in payload:
        _validate_nonempty_string(payload["snippet"], "$.snippet", errors)
    if "notes" in payload and not isinstance(payload["notes"], str):
        errors.append(_issue("E_SCHEMA_TYPE", "$.notes", f"expected string, got {_type_name(payload['notes'])}"))


_DRAFT_VALIDATORS = {
    "update-request": _validate_update_request,
    "research-request": _validate_research_request,
    "scout-request": _validate_scout_request,
    "research-result": _validate_research_result,
    "scout-result": _validate_scout_result,
    "change-set": _validate_change_set,
    "semantic-exception": _validate_semantic_exception,
    "structural-request": _validate_structural_request,
    "source-evidence": _validate_source_evidence,
}


def _validate_receipt(payload: Any, errors: list[dict[str, Any]]) -> None:
    if not isinstance(payload, dict):
        errors.append(_issue("E_SCHEMA_TYPE", "$", f"payload must be an object, got {_type_name(payload)}"))
        return
    required = ("contract", "ok", "state")
    _check_keys(
        payload,
        "$",
        errors,
        required=required,
        optional=(
            "receiptId",
            "code",
            "message",
            "action",
            "detailsRef",
            "next",
            "changeSetId",
            "newEntryIds",
            "modifiedEntryIds",
            "counts",
            "flags",
        ),
    )
    if "contract" in payload and payload["contract"] != "operation-receipt":
        errors.append(_issue("E_CONTRACT_MISMATCH", "$.contract", "contract must be `operation-receipt`"))
    if "ok" in payload and not isinstance(payload["ok"], bool):
        errors.append(_issue("E_SCHEMA_TYPE", "$.ok", f"expected boolean, got {_type_name(payload['ok'])}"))
    if "state" in payload:
        _validate_enum_value(
            payload["state"],
            "$.state",
            errors,
            ("completed", "rolled_back", "escalated", "failed"),
        )
    for key in ("receiptId", "code", "message", "action", "detailsRef", "next", "changeSetId"):
        if key in payload and payload[key] is not None:
            _validate_nonempty_string(payload[key], f"$.{key}", errors)
    for key in ("newEntryIds", "modifiedEntryIds"):
        if key in payload:
            _validate_uuid_list(payload[key], f"$.{key}", errors)
    if "counts" in payload:
        counts = payload["counts"]
        if not isinstance(counts, dict):
            errors.append(_issue("E_SCHEMA_TYPE", "$.counts", f"expected object, got {_type_name(counts)}"))
        else:
            for key, value in counts.items():
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    errors.append(
                        _issue("E_SCHEMA_TYPE", f"$.counts.{key}", "counts must be non-negative integers")
                    )
    if "flags" in payload:
        _validate_string_list(payload["flags"], "$.flags", errors)


def _validation_result(mode: str, contract: str | None, errors: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "ok": not errors,
        "mode": mode,
        "contract": contract,
        "errors": errors,
    }


def render_status_values(status_values: Iterable[str]) -> str:
    """Render the canonical backticked status expression for an ordered enum list."""
    return " + ".join(f"`{value}`" for value in status_values)


def normalize_result_submit_draft(draft: Mapping[str, Any]) -> dict[str, Any]:
    """Apply the explicit structured-status input form without repairing legacy status.

    Tool callers may omit a finding's legacy ``status`` string and provide only the
    ordered enum ``statusValues``. In that structured form the canonical backticked
    status expression is generated deterministically before the unchanged contract
    validator seals the artifact. Any explicitly supplied ``status`` value is left
    untouched so malformed/incompatible legacy representations still fail closed.
    """
    normalized = copy.deepcopy(dict(draft))
    findings = normalized.get("findings")
    if not isinstance(findings, list):
        return normalized
    for finding in findings:
        if not isinstance(finding, dict) or "status" in finding:
            continue
        status_values = finding.get("statusValues")
        if (
            isinstance(status_values, list)
            and status_values
            and all(isinstance(value, str) and value for value in status_values)
        ):
            finding["status"] = render_status_values(status_values)
    return normalized


def validate_draft(
    payload: Any,
    contract: str | None = None,
    *,
    guide: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    """Validate a semantic draft and reject technical metadata."""
    errors: list[dict[str, Any]] = []
    if contract is None and isinstance(payload, dict) and isinstance(payload.get("contract"), str):
        contract = payload["contract"]
    if not isinstance(contract, str) or contract not in DRAFT_CONTRACTS:
        errors.append(_issue("E_CONTRACT_UNKNOWN", "$.contract", f"unknown draft contract: {contract!r}"))
        return _validation_result("draft", contract if isinstance(contract, str) else None, errors)
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    if not _contract_header(payload, contract, errors, require_draft_version=True):
        return _validation_result("draft", contract, errors)
    assert isinstance(payload, dict)
    _scan_technical_metadata(payload, "$", errors)
    _DRAFT_VALIDATORS[contract](payload, errors, guide_obj)
    return _validation_result("draft", contract, errors)


def _validate_envelope_metadata(metadata: Mapping[str, Any], errors: list[dict[str, Any]]) -> None:
    for key, value in metadata.items():
        path = f"$.{key}"
        if key in ("evidenceRef",):
            if not isinstance(value, str) and not (
                isinstance(value, list) and all(isinstance(x, str) and x for x in value)
            ):
                errors.append(_issue("E_SCHEMA_TYPE", path, "evidenceRef must be a non-empty string or array of strings"))
        elif key in ("guideVersion", "schemaVersion"):
            if not isinstance(value, (int, str)) or (isinstance(value, str) and not value.strip()):
                errors.append(_issue("E_SCHEMA_TYPE", path, "version reference must be a non-empty string or integer"))
        elif value is not None:
            _validate_nonempty_string(value, path, errors)


def validate_envelope(
    payload: Any,
    contract: str | None = None,
    *,
    guide: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    """Validate an immutable utility-generated envelope around a draft."""
    errors: list[dict[str, Any]] = []
    if contract is None and isinstance(payload, dict) and isinstance(payload.get("contract"), str):
        contract = payload["contract"]
    if not isinstance(contract, str) or contract not in ENVELOPE_CONTRACTS:
        errors.append(
            _issue(
                "E_CONTRACT_UNKNOWN",
                "$.contract",
                f"envelopes are defined only for: {', '.join(ENVELOPE_CONTRACTS)}",
            )
        )
        return _validation_result("envelope", contract if isinstance(contract, str) else None, errors)
    if not isinstance(payload, dict):
        errors.append(_issue("E_SCHEMA_TYPE", "$", f"envelope must be an object, got {_type_name(payload)}"))
        return _validation_result("envelope", contract, errors)
    allowed_keys = set(ENVELOPE_METADATA_KEYS) | {"contract"} | {
        "draftVersion",
        "requestRef",
        "findings",
        "contradictions",
        "cacheObservations",
        "limitations",
        "openQuestionCandidates",
        "scoutRefs",
        "sourceRung",
        "outcome",
        "contradictionsWithinSource",
        "locator",
        "rung",
        "snippet",
        "notes",
    }
    for key in sorted(set(payload) - allowed_keys):
        if key in ALWAYS_TECHNICAL_METADATA_KEYS:
            errors.append(
                _issue("E_TECHNICAL_METADATA", f"$.{key}", f"field `{key}` is not an allowed envelope metadata key")
            )
        else:
            errors.append(_issue("E_SCHEMA_UNKNOWN_FIELD", f"$.{key}", f"unknown envelope field `{key}`"))
    if payload.get("contract") != contract:
        errors.append(
            _issue(
                "E_CONTRACT_MISMATCH",
                "$.contract",
                f"contract must be `{contract}`",
                expected=contract,
                actual=payload.get("contract"),
            )
        )
    if "contractVersion" not in payload:
        errors.append(_issue("E_SCHEMA_REQUIRED", "$.contractVersion", "missing required field `contractVersion`"))
    elif not _is_int(payload["contractVersion"]):
        errors.append(_issue("E_SCHEMA_TYPE", "$.contractVersion", "contractVersion must be an integer"))
    elif payload["contractVersion"] != CONTRACT_VERSION:
        errors.append(
            _issue(
                "E_CONTRACT_VERSION",
                "$.contractVersion",
                f"unsupported contractVersion {payload['contractVersion']}",
                expected=CONTRACT_VERSION,
            )
        )
    if "draftVersion" not in payload:
        errors.append(_issue("E_SCHEMA_REQUIRED", "$.draftVersion", "missing required field `draftVersion`"))
    elif not _is_int(payload["draftVersion"]) or payload["draftVersion"] != DRAFT_VERSION:
        errors.append(_issue("E_DRAFT_VERSION", "$.draftVersion", f"draftVersion must be {DRAFT_VERSION}"))
    if "payloadSha256" not in payload:
        errors.append(_issue("E_SCHEMA_REQUIRED", "$.payloadSha256", "missing required field `payloadSha256`"))
    elif not isinstance(payload["payloadSha256"], str) or not _HEX64_RE.match(payload["payloadSha256"]):
        errors.append(_issue("E_SCHEMA_FORMAT", "$.payloadSha256", "payloadSha256 must be 64 lowercase hex chars"))
    metadata = {key: payload[key] for key in payload if key in ENVELOPE_METADATA_KEYS}
    _validate_envelope_metadata({k: v for k, v in metadata.items() if k not in ("contractVersion", "payloadSha256")}, errors)
    draft = {key: value for key, value in payload.items() if key not in ENVELOPE_METADATA_KEYS}
    draft_errors: list[dict[str, Any]] = []
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    _DRAFT_VALIDATORS[contract](draft, draft_errors, guide_obj)  # type: ignore[arg-type]
    # Contract header checks draft fields outside metadata.
    if not isinstance(draft.get("contract"), str):
        draft_errors.append(_issue("E_SCHEMA_REQUIRED", "$.contract", "missing required field `contract`"))
    if draft.get("contract") != contract:
        draft_errors.append(_issue("E_CONTRACT_MISMATCH", "$.contract", f"contract must be `{contract}`"))
    if draft.get("draftVersion") != DRAFT_VERSION:
        draft_errors.append(_issue("E_SCHEMA_REQUIRED", "$.draftVersion", "missing draftVersion"))
    _scan_technical_metadata(draft, "$", draft_errors)
    errors.extend(draft_errors)
    if isinstance(payload.get("payloadSha256"), str) and _HEX64_RE.match(payload["payloadSha256"]):
        computed = draft_payload_sha256(draft)
        if computed != payload["payloadSha256"]:
            errors.append(
                _issue(
                    "E_DIGEST_MISMATCH",
                    "$.payloadSha256",
                    "payloadSha256 does not match canonical draft content",
                    expected=computed,
                    actual=payload["payloadSha256"],
                )
            )
    return _validation_result("envelope", contract, errors)


def build_envelope(
    draft: Mapping[str, Any],
    contract: str | None = None,
    *,
    metadata: Mapping[str, Any] | None = None,
    guide: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    """Validate a draft and wrap it in a utility envelope with canonical hash."""
    if not isinstance(draft, Mapping):
        raise ContractError("E_SCHEMA_TYPE", "draft must be an object")
    if contract is None and isinstance(draft.get("contract"), str):
        contract = draft["contract"]
    if contract not in ENVELOPE_CONTRACTS:
        raise ContractError("E_CONTRACT_UNKNOWN", f"envelope contract must be one of {ENVELOPE_CONTRACTS}")
    result = validate_draft(dict(draft), contract, guide=guide)
    if not result["ok"]:
        raise ContractError(
            "E_CONTRACT_INVALID",
            "cannot build envelope from invalid draft",
            details={"errors": result["errors"]},
        )
    env: dict[str, Any] = copy.deepcopy(dict(draft))
    env["payloadSha256"] = draft_payload_sha256(dict(draft))
    env["contractVersion"] = CONTRACT_VERSION
    if metadata:
        for key, value in metadata.items():
            if key not in ENVELOPE_METADATA_KEYS:
                raise ContractError("E_TECHNICAL_METADATA", f"metadata key `{key}` is not allowed")
            if key in draft:
                raise ContractError("E_TECHNICAL_METADATA", f"metadata key `{key}` would overwrite a draft field")
            env[key] = value
    return env


def validate_payload(
    payload: Any,
    contract: str | None = None,
    *,
    mode: str = "auto",
    guide: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    """Validate payload in auto/draft/envelope/receipt mode."""
    errors: list[dict[str, Any]] = []
    if mode not in ("auto", "draft", "envelope", "receipt"):
        return _validation_result(mode, contract, [_issue("E_SCHEMA_VALUE", "$", f"unknown validation mode {mode!r}")])
    if contract is None and isinstance(payload, dict) and isinstance(payload.get("contract"), str):
        contract = payload["contract"]
    if mode == "receipt" or (mode == "auto" and contract == "operation-receipt"):
        _validate_receipt(payload, errors)
        return _validation_result("receipt", "operation-receipt", errors)
    if mode == "auto":
        if isinstance(payload, dict) and "contractVersion" in payload:
            return validate_envelope(payload, contract, guide=guide)
        return validate_draft(payload, contract, guide=guide)
    if mode == "draft":
        return validate_draft(payload, contract, guide=guide)
    return validate_envelope(payload, contract, guide=guide)


# ---------------------------------------------------------------------------
# Typed JSON Schema projections derived from the authoritative contract rules.
# The same functions feed tooling/plugin input schemas so agents see complete
# drafts without a second hand-maintained schema copy.

_UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
_DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


def _js_string(*, min_length: int | None = None, pattern: str | None = None, description: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "string"}
    if min_length is not None:
        result["minLength"] = int(min_length)
    if pattern is not None:
        result["pattern"] = pattern
    if description is not None:
        result["description"] = description
    return result


def _js_nullable(schema_obj: Mapping[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(dict(schema_obj))
    result["type"] = [result["type"], "null"]
    return result


def _js_object(
    properties: Mapping[str, Any],
    required: list[str] | tuple[str, ...] = (),
    *,
    description: str | None = None,
    additional: bool = False,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "type": "object",
        "properties": copy.deepcopy(dict(properties)),
        "required": list(required),
        "additionalProperties": bool(additional),
    }
    if description is not None:
        result["description"] = description
    return result


def _js_any_of(variants: list[Mapping[str, Any]]) -> dict[str, Any]:
    return {"anyOf": [copy.deepcopy(dict(variant)) for variant in variants]}


def _js_enum(values: Iterable[str]) -> dict[str, Any]:
    return {"type": "string", "enum": list(values)}


def _uuid_schema() -> dict[str, Any]:
    return _js_string(pattern=_UUID_PATTERN)


def _date_schema() -> dict[str, Any]:
    return _js_string(pattern=_DATE_PATTERN)


def _trail_row_schema() -> dict[str, Any]:
    return _js_object(
        {"date": _date_schema(), "summary": _js_string(min_length=1)},
        ("date", "summary"),
    )


def _related_item_schema() -> dict[str, Any]:
    return _js_object(
        {"entryId": _uuid_schema(), "note": _js_string(min_length=1)},
        ("entryId", "note"),
    )


def _updated_schema() -> dict[str, Any]:
    return _js_object(
        {"date": _date_schema(), "note": _js_string(min_length=1)},
        ("date", "note"),
    )


def _entry_fields_schema(guide: Mapping[str, Any]) -> dict[str, Any]:
    confidence = guide_confidence_values(guide)
    statuses = guide_status_values(guide)
    field_map = guide_field_map(guide)
    return {
        "id": _uuid_schema(),
        "title": _js_string(min_length=1),
        "kind": _js_enum(guide_kinds(guide)),
        "claim": _js_string(min_length=1),
        "status": {
            "type": ["string", "null"],
            "description": "Status expression with backticked statusValues from "
            + ", ".join(f"`{value}`" for value in statuses),
        },
        "statusValues": {
            "type": "array",
            "items": _js_enum(statuses),
        },
        "confidence": {
            "type": ["string", "null"],
            "enum": list(confidence) + [None],
        },
        "sources": {"type": "array", "items": _js_string(min_length=1)},
        "user": _js_nullable(_js_string(min_length=1)),
        "added": _js_nullable(_date_schema()),
        "updated": _js_any_of([_updated_schema(), {"type": "null"}]),
        "resolved": _js_nullable(_date_schema()),
        "supersedes": {"type": "array", "items": _uuid_schema()},
        "related": {"type": "array", "items": _related_item_schema()},
        "tags": {"type": "array", "items": _js_string(min_length=1)},
        "_notes": _js_nullable(_js_string(min_length=0)),
    }


def entry_json_schema(
    guide: Mapping[str, Any] | str | Path | None = None,
    *,
    require_id: bool = False,
    allow_authority_claim: bool = False,
) -> dict[str, Any]:
    """Typed schema for one cache entry draft (insert/new/merge)."""
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    properties = _entry_fields_schema(guide_obj)
    if allow_authority_claim:
        properties["claim"] = _js_any_of(
            [
                _js_string(min_length=1),
                _js_object({"fromAuthority": _js_string(min_length=1)}, ("fromAuthority",)),
            ]
        )
        properties["claim"]["description"] = "Exact claim string or {\"fromAuthority\":\"<authorityRef>\"} for Contract-A operations."
    required = [name for name in guide_required_fields(guide_obj) if name != "id" or require_id]
    if not require_id and "id" in properties:
        properties.pop("id")
    return _js_object(properties, required)


def entry_changes_json_schema(
    guide: Mapping[str, Any] | str | Path | None = None,
    *,
    allow_authority_claim: bool = False,
    require_updated: bool = True,
) -> dict[str, Any]:
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    base = _entry_fields_schema(guide_obj)
    mutable_names = (
        "claim",
        "status",
        "statusValues",
        "confidence",
        "sources",
        "user",
        "updated",
        "resolved",
        "supersedes",
        "related",
        "tags",
        "_notes",
    )
    properties = {name: base[name] for name in mutable_names}
    if allow_authority_claim:
        properties["claim"] = _js_any_of(
            [
                _js_string(min_length=1),
                _js_object({"fromAuthority": _js_string(min_length=1)}, ("fromAuthority",)),
            ]
        )
    return _js_object(properties, ("updated",) if require_updated else ())


def operation_json_schema(
    op_type: str,
    guide: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    entry_schema = entry_json_schema(guide_obj, require_id=False, allow_authority_claim=True)
    entry_schema_plain = entry_json_schema(guide_obj, require_id=False, allow_authority_claim=False)
    update_changes = entry_changes_json_schema(guide_obj, allow_authority_claim=True, require_updated=True)
    owning_changes = entry_changes_json_schema(guide_obj, allow_authority_claim=False, require_updated=False)
    if op_type == "entry.insert":
        return _js_object(
            {
                "type": {"const": op_type},
                "category": _js_string(min_length=1),
                "insertAfterId": _js_any_of([_uuid_schema(), {"type": "null"}]),
                "authorityRef": _js_string(min_length=1),
                "approvalRef": _js_string(min_length=1),
                "entry": entry_schema,
            },
            ("type", "category", "entry"),
        )
    if op_type == "entry.update":
        return _js_object(
            {
                "type": {"const": op_type},
                "entryId": _uuid_schema(),
                "changes": update_changes,
                "authorityRef": _js_string(min_length=1),
            },
            ("type", "entryId", "changes"),
        )
    if op_type == "entry.merge":
        return _js_object(
            {
                "type": {"const": op_type},
                "supersedes": {"type": "array", "items": _uuid_schema(), "minItems": 1},
                "newEntry": entry_schema_plain,
            },
            ("type", "supersedes", "newEntry"),
        )
    if op_type == "crossReference.add":
        return _js_object(
            {"type": {"const": op_type}, "entryId": _uuid_schema(), "category": _js_string(min_length=1)},
            ("type", "entryId", "category"),
        )
    if op_type == "related.add":
        return _js_object(
            {
                "type": {"const": op_type},
                "entryId": _uuid_schema(),
                "targetEntryId": _uuid_schema(),
                "note": _js_string(min_length=1),
            },
            ("type", "entryId", "targetEntryId", "note"),
        )
    if op_type == "openQuestion.resolve":
        statuses = guide_status_values(guide_obj)
        confidence = guide_confidence_values(guide_obj)
        resolution = _js_object(
            {
                "status": {"type": "string", "description": "Backticked status value from " + ", ".join(f"`{v}`" for v in statuses)},
                "statusValues": {"type": "array", "items": _js_enum(statuses)},
                "sources": {"type": "array", "items": _js_string(min_length=1)},
                "resolved": _date_schema(),
                "confidence": {"type": ["string", "null"], "enum": list(confidence) + [None]},
                "_notes": _js_nullable(_js_string(min_length=0)),
            },
            ("status", "statusValues", "sources", "resolved", "confidence"),
        )
        owning = _js_object(
            {"entryId": _uuid_schema(), "changes": owning_changes}, ("entryId", "changes")
        )
        return _js_object(
            {
                "type": {"const": op_type},
                "questionId": _uuid_schema(),
                "resolution": resolution,
                "owningEntryUpdate": owning,
            },
            ("type", "questionId", "resolution"),
        )
    if op_type == "entry.retitle":
        return _js_object(
            {
                "type": {"const": op_type},
                "entryId": _uuid_schema(),
                "title": _js_string(min_length=1),
                "approvalRef": _js_string(min_length=1),
            },
            ("type", "entryId", "title"),
        )
    if op_type == "category.add":
        return _js_object(
            {
                "type": {"const": op_type},
                "title": _js_string(min_length=1),
                "afterCategory": _js_any_of([_js_string(min_length=1), {"type": "null"}]),
                "reserved": _js_any_of([_js_string(min_length=1), {"type": "null"}]),
                "approvalRef": _js_string(min_length=1),
            },
            ("type", "title"),
        )
    if op_type == "category.rename":
        return _js_object(
            {
                "type": {"const": op_type},
                "categoryNumber": {"type": "integer", "minimum": 1},
                "title": _js_string(min_length=1),
                "approvalRef": _js_string(min_length=1),
            },
            ("type", "categoryNumber", "title"),
        )
    if op_type == "category.reorder":
        return _js_object(
            {
                "type": {"const": op_type},
                "order": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 1},
                "approvalRef": _js_string(min_length=1),
            },
            ("type", "order"),
        )
    if op_type == "category.remove":
        return _js_object(
            {
                "type": {"const": op_type},
                "categoryNumber": {"type": "integer", "minimum": 1},
                "approvalRef": _js_string(min_length=1),
            },
            ("type", "categoryNumber"),
        )
    raise EngineError("E_CONTRACT_UNKNOWN", f"unknown operation type: {op_type!r}")


def operations_json_schema(
    kinds: Iterable[str],
    guide: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": 1,
        "items": _js_any_of([operation_json_schema(op_type, guide) for op_type in kinds]),
    }


def change_set_json_schema(guide: Mapping[str, Any] | str | Path | None = None) -> dict[str, Any]:
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    return _js_object(
        {
            "contract": {"const": "change-set"},
            "draftVersion": {"const": DRAFT_VERSION},
            "sourceContracts": {
                "type": "array",
                "minItems": 1,
                "items": _js_enum(ALLOWED_SOURCE_CONTRACTS),
            },
            "viewRef": _js_string(min_length=1),
            "date": _date_schema(),
            "editionTrail": {"type": "array", "items": _trail_row_schema()},
            "operations": operations_json_schema(ORDINARY_OPERATION_TYPES, guide_obj),
            "decisions": {
                "type": "array",
                "items": _js_object(
                    {"operation": _js_enum(ALL_OPERATION_TYPES), "reason": _js_string(min_length=1)},
                    ("operation", "reason"),
                ),
            },
            "authorityRef": {"type": "array", "items": _js_string(min_length=1)},
            "approvalRef": {"type": "array", "maxItems": 0},
        },
        (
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
        ),
    )


def structural_request_json_schema(guide: Mapping[str, Any] | str | Path | None = None) -> dict[str, Any]:
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    return _js_object(
        {
            "contract": {"const": "structural-request"},
            "draftVersion": {"const": DRAFT_VERSION},
            "approvalRef": _js_string(min_length=1),
            "editionTrail": {"type": "array", "items": _trail_row_schema()},
            "operations": operations_json_schema(STRUCTURAL_OPERATION_TYPES, guide_obj),
        },
        ("contract", "draftVersion", "approvalRef", "editionTrail", "operations"),
    )


def _evidence_item_json_schema() -> dict[str, Any]:
    return _js_object(
        {
            "source": _js_string(min_length=1),
            "snippet": _js_string(min_length=1),
            "rung": _js_enum(ALLOWED_RUNGS),
        },
        ("source", "snippet"),
    )


def _finding_json_schema(
    guide: Mapping[str, Any],
    *,
    claim_field: str,
) -> dict[str, Any]:
    statuses = guide_status_values(guide)
    confidence = guide_confidence_values(guide)
    return _js_object(
        {
            claim_field: _js_string(min_length=1),
            "evidence": {"type": "array", "items": _evidence_item_json_schema()},
            "statusValues": {
                "type": "array",
                "minItems": 1,
                "items": _js_enum(statuses),
                "description": (
                    "Preferred structured ordered status enum (non-empty): provide the allowed "
                    "status value(s) here; omit legacy status and the engine deterministically "
                    "renders the canonical backticked status expression for the sealed artifact. "
                    "Explanatory qualifiers belong in notes/limitations, not in status."
                ),
            },
            "status": {
                "type": "string",
                "pattern": "`",
                "description": (
                    "Optional legacy explicit Markdown status expression; if provided it must contain "
                    "the backticked values from statusValues in the same order and is validated strictly, "
                    "never repaired or rewritten. Prefer omitting status and using statusValues alone."
                ),
            },
            "confidence": {"type": ["string", "null"], "enum": list(confidence) + [None]},
            "notes": {"type": "string"},
            "flags": {"type": "array", "items": _js_enum(FINDING_FLAGS)},
        },
        (claim_field, "evidence", "statusValues", "confidence", "notes"),
    )


def _observation_json_schema() -> dict[str, Any]:
    return _js_object(
        {
            "entryId": _uuid_schema(),
            "title": _js_string(min_length=1),
            "match": {"type": "string"},
            "relation": {"type": "string"},
            "notes": {"type": "string"},
        },
        ("entryId",),
        description="Cache observation referencing an existing entry UUID; allowed optional fields: title, match, relation, notes.",
    )


def _contradiction_json_schema(guide: Mapping[str, Any]) -> dict[str, Any]:
    return _js_object(
        {
            "description": _js_string(min_length=1),
            "evidence": {"type": "array", "items": _evidence_item_json_schema()},
            "notes": {"type": "string"},
        },
        ("description",),
    )


def research_result_json_schema(guide: Mapping[str, Any] | str | Path | None = None) -> dict[str, Any]:
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    return _js_object(
        {
            "contract": {"const": "research-result"},
            "draftVersion": {"const": DRAFT_VERSION},
            "requestRef": _js_string(min_length=1),
            "findings": {
                "type": "array",
                "items": _finding_json_schema(guide_obj, claim_field="claimDraft"),
            },
            "contradictions": {
                "type": "array",
                "items": _contradiction_json_schema(guide_obj),
            },
            "cacheObservations": {
                "type": "array",
                "items": _observation_json_schema(),
                "description": "Optional cache observations; each item requires entryId (UUID) and accepts title, match, relation, notes.",
            },
            "limitations": {"type": "array", "items": _js_string(min_length=1)},
            "openQuestionCandidates": {
                "type": "array",
                "items": _js_object(
                    {"question": _js_string(min_length=1), "notes": {"type": "string"}},
                    ("question",),
                ),
            },
            "scoutRefs": {"type": "array", "items": _js_string(min_length=1)},
        },
        ("contract", "draftVersion", "requestRef", "findings", "contradictions", "cacheObservations", "limitations"),
    )


def scout_result_json_schema(guide: Mapping[str, Any] | str | Path | None = None) -> dict[str, Any]:
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    return _js_object(
        {
            "contract": {"const": "scout-result"},
            "draftVersion": {"const": DRAFT_VERSION},
            "requestRef": _js_string(min_length=1),
            "sourceRung": _js_enum(ALLOWED_RUNGS),
            "outcome": _js_enum(SCOUT_OUTCOMES),
            "findings": {
                "type": "array",
                "items": _finding_json_schema(guide_obj, claim_field="claim"),
            },
            "contradictionsWithinSource": {
                "type": "array",
                "items": _contradiction_json_schema(guide_obj),
            },
            "limitations": {"type": "array", "items": _js_string(min_length=1)},
        },
        (
            "contract",
            "draftVersion",
            "requestRef",
            "sourceRung",
            "outcome",
            "findings",
            "contradictionsWithinSource",
            "limitations",
        ),
    )


def result_submit_input_schema(guide: Mapping[str, Any] | str | Path | None = None) -> dict[str, Any]:
    nullable_string = _js_nullable(_js_string(min_length=1))
    metadata = _js_object(
        {
            "workItemId": nullable_string,
            "requestId": nullable_string,
            "evidenceId": nullable_string,
            "versionGateRef": nullable_string,
            "evidenceRef": _js_any_of(
                [
                    _js_string(min_length=1),
                    {"type": "array", "minItems": 1, "items": _js_string(min_length=1)},
                ]
            ),
            "guideVersion": _js_any_of(
                [
                    {"type": "integer"},
                    _js_string(min_length=1),
                ]
            ),
            "schemaVersion": _js_any_of(
                [
                    {"type": "integer"},
                    _js_string(min_length=1),
                ]
            ),
        },
        description="Optional envelope metadata; utility-generated keys are rejected by the engine.",
    )
    return _js_object(
        {
            "draft": _js_any_of(
                [research_result_json_schema(guide), scout_result_json_schema(guide)]
            ),
            "metadata": metadata,
        },
        ("draft",),
    )


def update_request_json_schema() -> dict[str, Any]:
    return _js_object(
        {
            "contract": {"const": "update-request"},
            "draftVersion": {"const": DRAFT_VERSION},
            "requestedContract": {"const": "A"},
            "scope": _js_string(min_length=1),
            "objective": _js_string(min_length=1),
            "inputSources": {"type": "array", "items": _js_string(min_length=1)},
            "authority": _js_object(
                {
                    "authorityRef": _js_string(min_length=1),
                    "exactClaim": _js_string(min_length=1),
                    "flaggedConflicts": {"type": "array", "items": _js_string(min_length=1)},
                },
                ("authorityRef", "exactClaim"),
            ),
        },
        ("contract", "draftVersion", "requestedContract", "scope", "authority"),
    )


def source_evidence_json_schema() -> dict[str, Any]:
    return _js_object(
        {
            "contract": {"const": "source-evidence"},
            "draftVersion": {"const": DRAFT_VERSION},
            "locator": _js_string(min_length=1),
            "rung": _js_enum(ALLOWED_RUNGS),
            "snippet": _js_string(min_length=1),
            "notes": {"type": "string"},
        },
        ("contract", "draftVersion", "locator", "rung", "snippet"),
    )


def schema_summary(guide: Mapping[str, Any] | str | Path | None = None) -> dict[str, Any]:
    """Return a machine-readable summary derived from the guide and contracts."""
    guide_obj = load_guide(guide) if not isinstance(guide, Mapping) else guide
    fields = [
        {
            "name": f["name"],
            "type": f["type"],
            "required": f["required"],
            "values": f.get("values"),
        }
        for f in guide_obj["fields"]
    ]
    contract_summary = {
        "update-request": {
            "required": ["contract", "draftVersion", "requestedContract", "scope"],
            "optional": ["authority", "objective", "inputSources"],
        },
        "research-request": {
            "required": ["contract", "draftVersion", "question", "scope", "requestContract"],
            "optional": ["itemRef", "constraints", "path"],
        },
        "scout-request": {
            "required": ["contract", "draftVersion", "question", "sourceRung", "parentRef", "scope", "escalationReason"],
            "optional": [],
        },
        "research-result": {
            "required": ["contract", "draftVersion", "requestRef", "findings", "contradictions", "cacheObservations", "limitations"],
            "optional": ["openQuestionCandidates", "scoutRefs"],
        },
        "scout-result": {
            "required": ["contract", "draftVersion", "requestRef", "sourceRung", "outcome", "findings", "contradictionsWithinSource", "limitations"],
            "optional": [],
        },
        "change-set": {
            "required": ["contract", "draftVersion", "sourceContracts", "viewRef", "date", "editionTrail", "operations", "decisions", "authorityRef", "approvalRef"],
            "optional": [],
            "operations": list(ORDINARY_OPERATION_TYPES),
        },
        "semantic-exception": {
            "required": ["contract", "draftVersion", "code", "question", "options"],
            "optional": ["context"],
        },
        "structural-request": {
            "required": ["contract", "draftVersion", "approvalRef", "editionTrail", "operations"],
            "optional": [],
            "operations": list(STRUCTURAL_OPERATION_TYPES),
        },
        "source-evidence": {
            "required": ["contract", "draftVersion", "locator", "rung", "snippet"],
            "optional": ["notes"],
        },
    }
    return {
        "guide": {
            "format_version": guide_obj["formatVersion"],
            "sha256": _guide_signature(guide_obj),
            "fields": fields,
            "kinds": list(guide_obj["kinds"]),
            "status_values": list(guide_status_values(guide_obj)),
            "confidence_values": list(guide_confidence_values(guide_obj)),
            "rules": list(guide_obj["rules"]),
        },
        "contracts": contract_summary,
        "draft_version": DRAFT_VERSION,
        "contract_version": CONTRACT_VERSION,
        "envelope_contracts": list(ENVELOPE_CONTRACTS),
        "envelope_metadata_keys": sorted(ENVELOPE_METADATA_KEYS),
        "technical_metadata_forbidden": sorted(ALWAYS_TECHNICAL_METADATA_KEYS),
        "operation_types": {
            "ordinary": list(ORDINARY_OPERATION_TYPES),
            "structural": list(STRUCTURAL_OPERATION_TYPES),
        },
        "allowed_rungs": list(ALLOWED_RUNGS),
        "scout_outcomes": list(SCOUT_OUTCOMES),
        "finding_flags": list(FINDING_FLAGS),
        "canonicalization": "json.dumps(sort_keys=True,separators=(',',':'),ensure_ascii=False); operation domain msfs_engine.operation.v1",
    }
