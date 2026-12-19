"""Extended read-only cache validation and change preconditions (M2).

This module keeps four concerns distinct:

1. ``validate_cache_document`` / ``validate_cache_file``: generic cache
   structure and reference validation (never uses baseline counts as limits);
2. ``schema.validate_draft`` / ``validate_envelope`` / ``validate_payload``:
   payload contracts;
3. ``validate_change_preconditions``: semantic/structural operation
   preconditions against a read-only cache snapshot (no apply, no writes);
4. ``baseline.verify_manifest`` (M1): byte-level frozen baseline check during
   migration.

Legacy grandfathering (``confidence: "medium"``, the ten historic
non-canonical UUIDs and the one historic cross-reference title mismatch) is
validated here against a frozen registry. M2 reports preserved/retired
exceptions; transactional retirement persistence belongs to M4.
"""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any, Mapping

from . import schema
from .errors import EngineError
from .ids import canonical_entry_id
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M2"
DEFAULT_LEGACY_REGISTRY_PATH = Path(__file__).resolve().parent / "data" / "legacy_registry.json"


def _issue(code: str, path: str, message: str, **details: Any) -> dict[str, Any]:
    issue: dict[str, Any] = {"code": code, "path": path or "$", "message": message}
    if details:
        issue["details"] = details
    return issue


def _new_report(kind: str) -> dict[str, Any]:
    return {
        "ok": True,
        "kind": kind,
        "errors": [],
        "warnings": [],
        "legacy": {"preserved": [], "retired": [], "would_retire": []},
    }


def _finish_report(report: dict[str, Any]) -> dict[str, Any]:
    report["ok"] = not report["errors"]
    return report


def _load_json_file(path: Path, *, read_code: str, invalid_code: str, label: str) -> Any:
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


def load_legacy_registry(registry_path: str | Path | None = None) -> dict[str, Any]:
    """Load the frozen baseline legacy exception registry (read-only)."""
    path = Path(registry_path) if registry_path is not None else DEFAULT_LEGACY_REGISTRY_PATH
    data = _load_json_file(
        path,
        read_code="E_LEGACY_REGISTRY_READ",
        invalid_code="E_LEGACY_REGISTRY_INVALID",
        label="legacy registry",
    )
    if not isinstance(data, dict):
        raise EngineError("E_LEGACY_REGISTRY_INVALID", "legacy registry root must be a JSON object")
    for key in (
        "registry_version",
        "legacy_confidence",
        "legacy_uuids",
        "legacy_cross_reference_titles",
        "legacy_related_empty_notes",
    ):
        if key not in data:
            raise EngineError(
                "E_LEGACY_REGISTRY_INVALID",
                f"legacy registry missing `{key}`",
                details={"field": key},
            )
    if not schema._is_int(data["registry_version"]) or data["registry_version"] != 1:
        raise EngineError("E_LEGACY_REGISTRY_INVALID", "unsupported legacy registry version")
    if not isinstance(data["legacy_confidence"], list):
        raise EngineError("E_LEGACY_REGISTRY_INVALID", "legacy_confidence must be an array")
    for item in data["legacy_confidence"]:
        if not isinstance(item, dict) or set(item) != {"entry_id", "field", "value"}:
            raise EngineError("E_LEGACY_REGISTRY_INVALID", "invalid legacy_confidence entry")
        if not isinstance(item["entry_id"], str) or not isinstance(item["field"], str) or not isinstance(item["value"], str):
            raise EngineError("E_LEGACY_REGISTRY_INVALID", "legacy_confidence fields must be strings")
    if not isinstance(data["legacy_uuids"], list):
        raise EngineError("E_LEGACY_REGISTRY_INVALID", "legacy_uuids must be an array")
    for item in data["legacy_uuids"]:
        if not isinstance(item, dict) or set(item) != {"id", "title", "canonical_uuid"}:
            raise EngineError("E_LEGACY_REGISTRY_INVALID", "invalid legacy_uuids entry")
    if not isinstance(data["legacy_cross_reference_titles"], list):
        raise EngineError("E_LEGACY_REGISTRY_INVALID", "legacy_cross_reference_titles must be an array")
    for item in data["legacy_cross_reference_titles"]:
        if not isinstance(item, dict) or set(item) != {
            "category_number",
            "entry_id",
            "stored_title",
            "home_title",
        }:
            raise EngineError("E_LEGACY_REGISTRY_INVALID", "invalid legacy_cross_reference_titles entry")
    if not isinstance(data["legacy_related_empty_notes"], list):
        raise EngineError("E_LEGACY_REGISTRY_INVALID", "legacy_related_empty_notes must be an array")
    for item in data["legacy_related_empty_notes"]:
        if not isinstance(item, dict) or set(item) != {
            "entry_id",
            "related_index",
            "target_entry_id",
            "note",
        }:
            raise EngineError("E_LEGACY_REGISTRY_INVALID", "invalid legacy_related_empty_notes entry")
        if (
            not isinstance(item["entry_id"], str)
            or not schema._is_int(item["related_index"])
            or not isinstance(item["target_entry_id"], str)
            or item["note"] != ""
        ):
            raise EngineError("E_LEGACY_REGISTRY_INVALID", "invalid legacy_related_empty_notes values")
    return data


def _resolve_guide(guide: Mapping[str, Any] | str | Path | None) -> Mapping[str, Any]:
    if isinstance(guide, Mapping):
        return guide
    return schema.load_guide(guide)


def _resolve_registry(registry: Mapping[str, Any] | str | Path | None) -> Mapping[str, Any]:
    if isinstance(registry, Mapping):
        return registry
    return load_legacy_registry(registry)


def _confidence_fingerprints(registry: Mapping[str, Any]) -> set[tuple[str, str, str]]:
    return {
        (item["entry_id"], item["field"], item["value"])
        for item in registry.get("legacy_confidence", [])
        if isinstance(item, dict)
    }


def _legacy_uuid_map(registry: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    return {
        item["id"]: item
        for item in registry.get("legacy_uuids", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }


def _legacy_crossref_fingerprints(registry: Mapping[str, Any]) -> set[tuple[Any, Any, Any, Any]]:
    return {
        (
            item.get("category_number"),
            item.get("entry_id"),
            item.get("stored_title"),
            item.get("home_title"),
        )
        for item in registry.get("legacy_cross_reference_titles", [])
        if isinstance(item, dict)
    }


def _legacy_related_empty_map(registry: Mapping[str, Any]) -> dict[str, set[tuple[int, str]]]:
    allowed: dict[str, set[tuple[int, str]]] = {}
    for item in registry.get("legacy_related_empty_notes", []):
        if isinstance(item, dict):
            allowed.setdefault(item.get("entry_id"), set()).add(
                (item.get("related_index"), item.get("target_entry_id"))
            )
    return allowed


def validate_cache_document(
    data: Any,
    *,
    guide: Mapping[str, Any] | str | Path | None = None,
    legacy_registry: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    """Validate cache structure and references without modifying the input."""
    guide_obj = _resolve_guide(guide)
    registry_obj = _resolve_registry(legacy_registry)
    report = _new_report("cache")
    errors = report["errors"]
    warnings = report["warnings"]
    legacy = report["legacy"]
    if not isinstance(data, dict):
        errors.append(_issue("E_SCHEMA_TYPE", "$", "cache root must be an object"))
        return _finish_report(report)

    guide_fields = schema.guide_field_map(guide_obj)
    allowed_top = {
        "formatVersion",
        "title",
        "description",
        "created",
        "usage",
        "categories",
        "editionTrail",
        "omittedMetaSections",
        "footer",
    }
    required_top = {"formatVersion", "title", "description", "created", "usage", "categories", "editionTrail", "footer"}
    for key in sorted(required_top - set(data)):
        errors.append(_issue("E_SCHEMA_REQUIRED", f"$.{key}", f"missing top-level field `{key}`"))
    for key in sorted(set(data) - allowed_top):
        errors.append(_issue("E_SCHEMA_UNKNOWN_FIELD", f"$.{key}", f"unknown top-level field `{key}`"))

    if "formatVersion" in data:
        if not schema._is_int(data["formatVersion"]):
            errors.append(_issue("E_SCHEMA_TYPE", "$.formatVersion", "formatVersion must be an integer"))
        elif data["formatVersion"] != guide_obj["formatVersion"]:
            errors.append(
                _issue(
                    "E_FORMAT_VERSION",
                    "$.formatVersion",
                    f"formatVersion {data['formatVersion']} does not match guide {guide_obj['formatVersion']}",
                )
            )
    for key in ("title", "description", "footer"):
        if key in data:
            if not isinstance(data[key], str):
                errors.append(_issue("E_SCHEMA_TYPE", f"$.{key}", f"expected string, got {schema._type_name(data[key])}"))
            elif not data[key].strip():
                errors.append(_issue("E_SCHEMA_FORMAT", f"$.{key}", "must not be empty"))
    if "created" in data:
        schema.validate_date(data["created"], "$.created", errors)
    if "usage" in data and not isinstance(data["usage"], dict):
        errors.append(_issue("E_SCHEMA_TYPE", "$.usage", f"expected object, got {schema._type_name(data['usage'])}"))
    if "omittedMetaSections" in data:
        if not isinstance(data["omittedMetaSections"], list) or not all(
            isinstance(x, str) for x in data["omittedMetaSections"]
        ):
            errors.append(_issue("E_SCHEMA_TYPE", "$.omittedMetaSections", "must be an array of strings"))

    categories = data.get("categories")
    if not isinstance(categories, list):
        if "categories" in data:
            errors.append(_issue("E_SCHEMA_TYPE", "$.categories", f"expected array, got {schema._type_name(categories)}"))
        return _finish_report(report)

    edition_trail = data.get("editionTrail")
    if isinstance(edition_trail, dict):
        allowed_trail = {"number", "title", "intro", "rows"}
        required_trail = {"number", "title", "intro", "rows"}
        for key in sorted(required_trail - set(edition_trail)):
            errors.append(_issue("E_SCHEMA_REQUIRED", f"$.editionTrail.{key}", f"missing field `{key}`"))
        for key in sorted(set(edition_trail) - allowed_trail):
            errors.append(_issue("E_SCHEMA_UNKNOWN_FIELD", f"$.editionTrail.{key}", f"unknown field `{key}`"))
        if "number" in edition_trail:
            if not schema._is_int(edition_trail["number"]):
                errors.append(_issue("E_SCHEMA_TYPE", "$.editionTrail.number", "must be an integer"))
            elif edition_trail["number"] != len(categories) + 1:
                errors.append(
                    _issue(
                        "E_CATEGORY_NUMBER",
                        "$.editionTrail.number",
                        f"expected {len(categories) + 1}",
                        actual=edition_trail["number"],
                    )
                )
        if "title" in edition_trail:
            schema._validate_nonempty_string(edition_trail["title"], "$.editionTrail.title", errors)
        if "intro" in edition_trail and not isinstance(edition_trail["intro"], str):
            errors.append(_issue("E_SCHEMA_TYPE", "$.editionTrail.intro", "must be a string"))
        if "rows" in edition_trail:
            rows = edition_trail["rows"]
            if not isinstance(rows, list):
                errors.append(_issue("E_SCHEMA_TYPE", "$.editionTrail.rows", "must be an array"))
            else:
                for index, row in enumerate(rows):
                    row_path = f"$.editionTrail.rows[{index}]"
                    if not isinstance(row, dict):
                        errors.append(_issue("E_SCHEMA_TYPE", row_path, f"expected object, got {schema._type_name(row)}"))
                        continue
                    schema._check_keys(row, row_path, errors, required=("date", "summary"))
                    if "date" in row:
                        schema.validate_date(row["date"], f"{row_path}.date", errors)
                    if "summary" in row:
                        schema._validate_nonempty_string(row["summary"], f"{row_path}.summary", errors)
    elif "editionTrail" in data:
        errors.append(_issue("E_SCHEMA_TYPE", "$.editionTrail", "must be an object"))

    oq_numbers: list[Any] = []
    seen_titles: set[str] = set()
    for index, cat in enumerate(categories):
        cpath = f"$.categories[{index}]"
        if not isinstance(cat, dict):
            errors.append(_issue("E_SCHEMA_TYPE", cpath, f"expected object, got {schema._type_name(cat)}"))
            continue
        schema._check_keys(
            cat,
            cpath,
            errors,
            required=("number", "title", "reserved", "entries", "crossReferences"),
        )
        number = cat.get("number")
        if "number" in cat:
            if not schema._is_int(number):
                errors.append(_issue("E_SCHEMA_TYPE", f"{cpath}.number", "category number must be an integer"))
            elif number != index + 1:
                errors.append(
                    _issue("E_CATEGORY_NUMBER", f"{cpath}.number", f"expected {index + 1}, got {number}")
                )
        title = cat.get("title")
        if "title" in cat:
            schema._validate_nonempty_string(title, f"{cpath}.title", errors)
            if isinstance(title, str) and title:
                if title in seen_titles:
                    errors.append(_issue("E_SCHEMA_VALUE", f"{cpath}.title", "duplicate category title", title=title))
                seen_titles.add(title)
                if title == schema.OPEN_QUESTIONS_TITLE:
                    oq_numbers.append(number)
        reserved = cat.get("reserved")
        if "reserved" in cat and reserved is not None:
            if not isinstance(reserved, str):
                errors.append(_issue("E_SCHEMA_TYPE", f"{cpath}.reserved", "reserved must be a string or null"))
            elif not reserved.strip():
                errors.append(_issue("E_SCHEMA_FORMAT", f"{cpath}.reserved", "reserved note must not be empty"))
        entries = cat.get("entries")
        if "entries" in cat and not isinstance(entries, list):
            errors.append(_issue("E_SCHEMA_TYPE", f"{cpath}.entries", "entries must be an array"))
        if "crossReferences" in cat and not isinstance(cat["crossReferences"], list):
            errors.append(_issue("E_SCHEMA_TYPE", f"{cpath}.crossReferences", "crossReferences must be an array"))
        if isinstance(entries, list) and reserved is not None and entries:
            errors.append(
                _issue("E_RESERVED_COUPLING", cpath, "reserved note must be null once entries exist")
            )
    if len(oq_numbers) != 1:
        errors.append(
            _issue(
                "E_KIND_LOCATION",
                "$.categories",
                f"expected exactly one category titled `{schema.OPEN_QUESTIONS_TITLE}`",
                found=oq_numbers,
            )
        )

    conf_fp = _confidence_fingerprints(registry_obj)
    legacy_uuid_reg = _legacy_uuid_map(registry_obj)
    legacy_xref_fp = _legacy_crossref_fingerprints(registry_obj)
    legacy_empty_related = _legacy_related_empty_map(registry_obj)
    entries_by_id: dict[str, tuple[int, str, dict[str, Any], str]] = {}
    entry_titles: set[str] = set()
    entry_count = 0
    cross_ref_count = 0
    related_count = 0
    supersedes_count = 0
    duplicate_ids: set[str] = set()

    for c_index, cat in enumerate(categories):
        if not isinstance(cat, dict) or not isinstance(cat.get("entries"), list):
            continue
        c_number = cat.get("number")
        c_title = cat.get("title")
        for e_index, entry in enumerate(cat["entries"]):
            entry_count += 1
            epath = f"$.categories[{c_index}].entries[{e_index}]"
            if not isinstance(entry, dict):
                errors.append(_issue("E_SCHEMA_TYPE", epath, f"expected object, got {schema._type_name(entry)}"))
                continue
            eid = entry.get("id")
            allow_legacy_medium = isinstance(eid, str) and (eid, "confidence", "medium") in conf_fp
            allowed_empty = (
                frozenset(legacy_empty_related.get(eid, set()))
                if isinstance(eid, str)
                else frozenset()
            )
            field_error_start = len(errors)
            schema.validate_entry_fields(
                entry,
                epath,
                errors,
                guide_obj,
                require_id=True,
                allow_legacy_medium=allow_legacy_medium,
                allowed_empty_related_entries=allowed_empty,
            )
            if isinstance(eid, str):
                for rel_index, rel_item in enumerate(entry.get("related", []) if isinstance(entry.get("related"), list) else []):
                    if (
                        isinstance(rel_item, dict)
                        and rel_item.get("note") == ""
                        and (rel_index, rel_item.get("entryId")) in legacy_empty_related.get(eid, set())
                    ):
                        legacy["preserved"].append(
                            {
                                "kind": "legacy_related_empty_note",
                                "entry_id": eid,
                                "related_index": rel_index,
                                "target_entry_id": rel_item.get("entryId"),
                            }
                        )
            if isinstance(eid, str):
                if eid in entries_by_id:
                    duplicate_ids.add(eid)
                    errors.append(_issue("E_UUID_DUPLICATE", f"{epath}.id", "duplicate entry id", value=eid))
                else:
                    entries_by_id[eid] = (c_number if isinstance(c_number, int) else -1, str(c_title or ""), entry, epath)
            title = entry.get("title")
            if isinstance(title, str):
                if title in entry_titles:
                    errors.append(
                        _issue(
                            "E_SCHEMA_VALUE",
                            f"{epath}.title",
                            "duplicate entry title",
                            value=title,
                        )
                    )
                entry_titles.add(title)
                canonical = canonical_entry_id(title)
                if isinstance(eid, str) and canonical != eid:
                    registered = legacy_uuid_reg.get(eid)
                    if (
                        registered is not None
                        and registered.get("title") == title
                        and registered.get("canonical_uuid") == canonical
                    ):
                        legacy["preserved"].append(
                            {
                                "kind": "legacy_uuid",
                                "entry_id": eid,
                                "title": title,
                                "canonical_uuid": canonical,
                            }
                        )
                    else:
                        warnings.append(
                            _issue(
                                "W_NONCANONICAL_UUID",
                                f"{epath}.id",
                                "entry id does not equal canonical UUIDv5 of title (not a frozen legacy fingerprint)",
                                canonical_uuid=canonical,
                            )
                        )
            if entry.get("confidence") == "medium" and allow_legacy_medium:
                legacy["preserved"].append(
                    {
                        "kind": "legacy_confidence",
                        "entry_id": eid,
                        "field": "confidence",
                        "value": "medium",
                    }
                )
            kind = entry.get("kind")
            if isinstance(kind, str):
                if c_title == schema.OPEN_QUESTIONS_TITLE and kind != "openQuestion":
                    errors.append(
                        _issue(
                            "E_KIND_LOCATION",
                            f"{epath}.kind",
                            "entries in the Open Questions category must have kind=openQuestion",
                        )
                    )
                elif c_title != schema.OPEN_QUESTIONS_TITLE and kind == "openQuestion":
                    errors.append(
                        _issue(
                            "E_KIND_LOCATION",
                            f"{epath}.kind",
                            "kind=openQuestion is allowed only in the Open Questions category",
                        )
                    )
            # Keep counts deterministic even when schema-level errors occur.
            related = entry.get("related")
            if isinstance(related, list):
                related_count += len(related)
            supersedes = entry.get("supersedes")
            if isinstance(supersedes, list):
                supersedes_count += len(supersedes)
            _ = field_error_start

    # Legacy confidence retirement: corrected value in an existing entry.
    preserved_conf = {
        (item.get("entry_id"), item.get("value"))
        for item in legacy["preserved"]
        if item.get("kind") == "legacy_confidence"
    }
    for entry_id, field, value in sorted(conf_fp):
        if (entry_id, value) in preserved_conf:
            continue
        found = entries_by_id.get(entry_id)
        if found is None:
            continue
        current_entry = found[2]
        current_conf = current_entry.get("confidence")
        if field == "confidence" and current_conf in (None, *schema.guide_confidence_values(guide_obj)):
            legacy["retired"].append(
                {
                    "kind": "legacy_confidence",
                    "entry_id": entry_id,
                    "field": "confidence",
                    "baseline_value": value,
                    "current_value": current_conf,
                }
            )

    # Legacy empty related notes: preserved only for the exact baseline slot
    # and target; a filled note retires the exception.
    preserved_empty = {
        (item.get("entry_id"), item.get("related_index"), item.get("target_entry_id"))
        for item in legacy["preserved"]
        if item.get("kind") == "legacy_related_empty_note"
    }
    for item in registry_obj.get("legacy_related_empty_notes", []):
        if not isinstance(item, dict):
            continue
        key = (item.get("entry_id"), item.get("related_index"), item.get("target_entry_id"))
        if key in preserved_empty:
            continue
        found = entries_by_id.get(item.get("entry_id"))
        if found is None:
            continue
        related = found[2].get("related")
        if isinstance(related, list) and item.get("related_index", -1) < len(related):
            slot = related[item.get("related_index")]
            if isinstance(slot, dict) and slot.get("entryId") == item.get("target_entry_id") and isinstance(slot.get("note"), str) and slot["note"].strip():
                legacy["retired"].append(
                    {
                        "kind": "legacy_related_empty_note",
                        "entry_id": item.get("entry_id"),
                        "related_index": item.get("related_index"),
                        "target_entry_id": item.get("target_entry_id"),
                        "current_note": slot["note"],
                    }
                )

    # Reference resolution and cross-reference title checks.
    all_ids = set(entries_by_id)
    for c_index, cat in enumerate(categories):
        if not isinstance(cat, dict):
            continue
        c_number = cat.get("number")
        c_title = cat.get("title")
        cross_refs = cat.get("crossReferences")
        if isinstance(cross_refs, list):
            cross_ref_count += len(cross_refs)
            local_ids = {
                e.get("id")
                for e in cat.get("entries", [])
                if isinstance(e, dict) and isinstance(e.get("id"), str)
            }
            seen_targets: set[str] = set()
            for x_index, xref in enumerate(cross_refs):
                xpath = f"$.categories[{c_index}].crossReferences[{x_index}]"
                if not isinstance(xref, dict):
                    errors.append(_issue("E_SCHEMA_TYPE", xpath, f"expected object, got {schema._type_name(xref)}"))
                    continue
                schema._check_keys(xref, xpath, errors, required=("title", "entryId"))
                if "title" in xref:
                    schema._validate_nonempty_string(xref["title"], f"{xpath}.title", errors)
                xid = xref.get("entryId")
                if "entryId" in xref and schema.validate_uuid(xid, f"{xpath}.entryId", errors):
                    if xid not in all_ids:
                        errors.append(
                            _issue("E_REFERENCE_UNRESOLVED", f"{xpath}.entryId", "entryId does not resolve", value=xid)
                        )
                    elif xid in local_ids:
                        errors.append(
                            _issue(
                                "E_REFERENCE_SELF",
                                f"{xpath}.entryId",
                                "cross-reference points to an entry of its own category",
                                value=xid,
                            )
                        )
                    if xid in seen_targets:
                        errors.append(
                            _issue("E_REFERENCE_DUPLICATE", f"{xpath}.entryId", "duplicate cross-reference target", value=xid)
                        )
                    seen_targets.add(xid)
                    home = entries_by_id.get(xid)
                    stored_title = xref.get("title")
                    if home is not None and isinstance(stored_title, str):
                        home_title = home[2].get("title")
                        if stored_title != home_title:
                            # category_number is a mutable position; the frozen
                            # exception identity is the historic cross-reference
                            # defect (entry id + stored/home title), not its slot.
                            matching_legacy = [
                                item
                                for item in legacy_xref_fp
                                if item[1] == xid
                                and item[2] == stored_title
                                and item[3] == home_title
                            ]
                            if matching_legacy:
                                legacy["preserved"].append(
                                    {
                                        "kind": "legacy_cross_reference_title",
                                        "category_number": c_number,
                                        "entry_id": xid,
                                        "stored_title": stored_title,
                                        "home_title": home_title,
                                    }
                                )
                            else:
                                errors.append(
                                    _issue(
                                        "E_CROSSREF_TITLE",
                                        f"{xpath}.title",
                                        "cross-reference title must equal the home entry title verbatim",
                                        expected=home_title,
                                        actual=stored_title,
                                    )
                                )
                        elif any(item[1] == xid for item in legacy_xref_fp):
                            legacy["retired"].append(
                                {
                                    "kind": "legacy_cross_reference_title",
                                    "category_number": c_number,
                                    "entry_id": xid,
                                    "current_title": stored_title,
                                }
                            )

    for eid, (_, _, entry, epath) in entries_by_id.items():
        related = entry.get("related")
        if isinstance(related, list):
            seen_pairs: set[tuple[Any, Any]] = set()
            for index, item in enumerate(related):
                if not isinstance(item, dict):
                    continue
                rid = item.get("entryId")
                rpath = f"{epath}.related[{index}]"
                if isinstance(rid, str) and schema.validate_uuid(rid, f"{rpath}.entryId", []):
                    if rid not in all_ids:
                        errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{rpath}.entryId", "related entryId does not resolve", value=rid))
                    elif rid == eid:
                        errors.append(_issue("E_REFERENCE_SELF", f"{rpath}.entryId", "entry cannot relate to itself"))
                    pair = (rid, item.get("note"))
                    if pair in seen_pairs:
                        errors.append(_issue("E_REFERENCE_DUPLICATE", rpath, "duplicate related item"))
                    seen_pairs.add(pair)
        supersedes = entry.get("supersedes")
        if isinstance(supersedes, list):
            for index, sid in enumerate(supersedes):
                spath = f"{epath}.supersedes[{index}]"
                if isinstance(sid, str) and schema.validate_uuid(sid, spath, []):
                    if sid not in all_ids:
                        errors.append(_issue("E_REFERENCE_UNRESOLVED", spath, "supersedes id does not resolve", value=sid))
                    elif sid == eid:
                        errors.append(_issue("E_REFERENCE_SELF", spath, "entry cannot supersede itself"))

    report["counts"] = {
        "categories": len(categories),
        "entries": entry_count,
        "edition_trail_rows": len(edition_trail.get("rows", [])) if isinstance(edition_trail, dict) and isinstance(edition_trail.get("rows"), list) else 0,
        "cross_references": cross_ref_count,
        "related": related_count,
        "supersedes": supersedes_count,
        "duplicate_ids": len(duplicate_ids),
    }
    return _finish_report(report)


def validate_cache_file(
    cache_path: str | Path,
    *,
    guide_path: str | Path | None = None,
    legacy_registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Read a cache JSON file and validate it without writing anything."""
    path = Path(cache_path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise EngineError(
            "E_CACHE_READ",
            f"cache file not found: {path}",
            details={"path": str(path), "reason": "file not found"},
        ) from exc
    except OSError as exc:
        raise EngineError(
            "E_CACHE_READ",
            f"cannot read cache file: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid UTF-8: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    try:
        data = loads_strict(text)
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid JSON: {exc.msg}",
            details={"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    except StrictJSONError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid JSON: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    guide_obj = schema.load_guide(guide_path) if guide_path is not None else schema.load_guide()
    registry_obj = load_legacy_registry(legacy_registry_path)
    report = validate_cache_document(data, guide=guide_obj, legacy_registry=registry_obj)
    report["cache_path"] = str(path)
    report["file"] = {
        "size_bytes": len(raw),
        "sha256": __import__("hashlib").sha256(raw).hexdigest(),
    }
    return report


# Backward-compatible alias for M1 skeleton users/tests.
def validate_document(data: Any, **kwargs: Any) -> dict[str, Any]:
    return validate_cache_document(data, **kwargs)


def _prefix_errors(errors: list[dict[str, Any]], prefix: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for error in errors:
        copy_error = copy.deepcopy(error)
        path = copy_error.get("path", "$")
        if path == "$":
            copy_error["path"] = prefix
        elif path.startswith("$."):
            copy_error["path"] = prefix + "." + path[2:]
        elif path.startswith("$["):
            copy_error["path"] = prefix + path[1:]
        else:
            copy_error["path"] = prefix + "." + path
        out.append(copy_error)
    return out


def _validate_reference_list(
    ids: Any,
    all_ids: set[str],
    path: str,
    errors: list[dict[str, Any]],
    *,
    self_id: str | None = None,
) -> None:
    if not isinstance(ids, list):
        return
    for index, ref in enumerate(ids):
        if not isinstance(ref, str):
            continue
        ref_path = f"{path}[{index}]"
        if ref not in all_ids:
            errors.append(_issue("E_REFERENCE_UNRESOLVED", ref_path, "id does not resolve", value=ref))
        elif self_id is not None and ref == self_id:
            errors.append(_issue("E_REFERENCE_SELF", ref_path, "reference points to the entry itself"))


def _validate_change_preconditions(
    cache_data: dict[str, Any],
    payload: dict[str, Any],
    contract: str,
    guide_obj: Mapping[str, Any],
    registry_obj: Mapping[str, Any],
    report: dict[str, Any],
) -> None:
    errors = report["errors"]
    cache_report = validate_cache_document(cache_data, guide=guide_obj, legacy_registry=registry_obj)
    report["legacy"]["preserved"].extend(cache_report["legacy"]["preserved"])
    report["legacy"]["retired"].extend(cache_report["legacy"]["retired"])
    report["legacy"]["would_retire"].extend(cache_report["legacy"]["retired"])
    report["warnings"].extend(cache_report["warnings"])
    if not cache_report["ok"]:
        for error in cache_report["errors"]:
            prefixed = _prefix_errors([error], "cache")[0]
            errors.append(prefixed)
        return

    categories = cache_data["categories"]
    entries_by_id: dict[str, dict[str, Any]] = {}
    entry_category: dict[str, dict[str, Any]] = {}
    categories_by_title: dict[str, dict[str, Any]] = {}
    categories_by_number: dict[int, dict[str, Any]] = {}
    for cat in categories:
        categories_by_title[cat["title"]] = cat
        categories_by_number[cat["number"]] = cat
        for entry in cat.get("entries", []):
            entries_by_id[entry["id"]] = entry
            entry_category[entry["id"]] = cat
    all_ids = set(entries_by_id)
    existing_titles = {entry["title"] for entry in entries_by_id.values()}
    related_pairs: set[frozenset[str]] = set()
    for eid, entry in entries_by_id.items():
        for item in entry.get("related", []):
            if isinstance(item, dict) and isinstance(item.get("entryId"), str):
                related_pairs.add(frozenset({eid, item["entryId"]}))
    crossref_targets: dict[str, set[str]] = {
        cat["number"]: {
            x.get("entryId")
            for x in cat.get("crossReferences", [])
            if isinstance(x, dict) and isinstance(x.get("entryId"), str)
        }
        for cat in categories
    }
    conf_fp = _confidence_fingerprints(registry_obj)
    changeset = contract == "change-set"
    operations = payload["operations"]
    if not changeset:
        category_op_indexes = [
            index
            for index, op in enumerate(operations)
            if op.get("type")
            in ("category.add", "category.rename", "category.reorder", "category.remove")
        ]
        if len(category_op_indexes) > 1:
            errors.append(
                _issue(
                    "E_OPERATION_CONFLICT",
                    f"$.operations[{category_op_indexes[1]}]",
                    "multiple category structural operations in one request are ambiguous after renumbering; split into separate approved requests",
                    indexes=category_op_indexes,
                )
            )
    authority_refs = set(payload.get("authorityRef", [])) if changeset else set()
    new_entry_ids: dict[str, str] = {}
    retitle_targets: dict[str, str] = {}

    def check_entry_refs(entry: Mapping[str, Any], entry_id: str | None, path: str) -> None:
        supersedes = entry.get("supersedes")
        if isinstance(supersedes, list):
            _validate_reference_list(supersedes, all_ids, f"{path}.supersedes", errors, self_id=entry_id)
        related = entry.get("related")
        if isinstance(related, list):
            seen: set[Any] = set()
            for index, item in enumerate(related):
                if not isinstance(item, dict):
                    continue
                rid = item.get("entryId")
                ipath = f"{path}.related[{index}].entryId"
                if isinstance(rid, str):
                    if rid not in all_ids:
                        errors.append(_issue("E_REFERENCE_UNRESOLVED", ipath, "related id does not resolve", value=rid))
                    elif entry_id is not None and rid == entry_id:
                        errors.append(_issue("E_REFERENCE_SELF", ipath, "entry cannot relate to itself"))
                key = (rid, item.get("note"))
                if key in seen:
                    errors.append(_issue("E_REFERENCE_DUPLICATE", f"{path}.related[{index}]", "duplicate related item"))
                seen.add(key)

    def register_new_entry(entry: Mapping[str, Any], path: str) -> str:
        title = entry["title"]
        cid = canonical_entry_id(title)
        if title in existing_titles or title in {e.get("title") for e in new_entry_ids.values()}:  # type: ignore[union-attr]
            errors.append(_issue("E_SCHEMA_VALUE", f"{path}.title", "title already exists (duplicate title)"))
        if cid in all_ids or cid in new_entry_ids:
            errors.append(
                _issue(
                    "E_UUID_DUPLICATE",
                    path,
                    "generated canonical UUIDv5 already exists",
                    generated_id=cid,
                )
            )
        else:
            new_entry_ids[cid] = entry  # type: ignore[assignment]
            all_ids.add(cid)
        return cid

    for index, op in enumerate(operations):
        op_path = f"$.operations[{index}]"
        op_type = op["type"]
        if op_type == "entry.insert":
            category_title = op["category"]
            category = categories_by_title.get(category_title)
            if category is None:
                errors.append(
                    _issue("E_REFERENCE_UNRESOLVED", f"{op_path}.category", "category does not exist", value=category_title)
                )
            entry = op["entry"]
            if category is not None:
                if entry.get("kind") == "openQuestion" and category["title"] != schema.OPEN_QUESTIONS_TITLE:
                    errors.append(
                        _issue(
                            "E_KIND_LOCATION",
                            f"{op_path}.entry.kind",
                            "openQuestion can only be inserted in the Open Questions category",
                        )
                    )
                if entry.get("kind") == "entry" and category["title"] == schema.OPEN_QUESTIONS_TITLE:
                    errors.append(
                        _issue(
                            "E_KIND_LOCATION",
                            f"{op_path}.entry.kind",
                            "entries in the Open Questions category must have kind=openQuestion",
                        )
                    )
            if isinstance(entry.get("title"), str):
                register_new_entry(entry, f"{op_path}.entry")
            check_entry_refs(entry, None, f"{op_path}.entry")
            if op.get("insertAfterId") is not None:
                anchor = op["insertAfterId"]
                if anchor not in all_ids:
                    errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{op_path}.insertAfterId", "anchor does not resolve"))
                elif category is not None and anchor not in {
                    e.get("id") for e in category.get("entries", []) if isinstance(e, dict)
                }:
                    errors.append(
                        _issue("E_REFERENCE", f"{op_path}.insertAfterId", "anchor is not in the target category")
                    )
            if "authorityRef" in op and changeset and op["authorityRef"] not in authority_refs:
                errors.append(
                    _issue("E_REFERENCE", f"{op_path}.authorityRef", "authorityRef not declared in change-set authorityRef")
                )
            if op.get("approvalRef") is not None:
                errors.append(_issue("E_OP_NOT_ALLOWED", f"{op_path}.approvalRef", "ordinary insert cannot carry approvalRef"))
        elif op_type == "entry.update":
            eid = op["entryId"]
            if "authorityRef" in op and changeset and op["authorityRef"] not in authority_refs:
                errors.append(
                    _issue(
                        "E_REFERENCE",
                        f"{op_path}.authorityRef",
                        "authorityRef not declared in change-set authorityRef",
                    )
                )
            entry = entries_by_id.get(eid)
            if entry is None:
                errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{op_path}.entryId", "entry does not exist", value=eid))
                continue
            changes = op["changes"]
            if not isinstance(changes, dict):
                continue
            # Validate references in changed related/supersedes fields.
            if "supersedes" in changes:
                _validate_reference_list(changes["supersedes"], all_ids, f"{op_path}.changes.supersedes", errors, self_id=eid)
            if "related" in changes and isinstance(changes["related"], list):
                for r_index, item in enumerate(changes["related"]):
                    if isinstance(item, dict) and isinstance(item.get("entryId"), str):
                        rid = item["entryId"]
                        rpath = f"{op_path}.changes.related[{r_index}].entryId"
                        if rid not in all_ids:
                            errors.append(_issue("E_REFERENCE_UNRESOLVED", rpath, "related id does not resolve", value=rid))
                        elif rid == eid:
                            errors.append(_issue("E_REFERENCE_SELF", rpath, "entry cannot relate to itself"))
            if "confidence" in changes and entry.get("confidence") == "medium":
                if (eid, "confidence", "medium") in conf_fp and changes["confidence"] in (
                    None,
                    *schema.guide_confidence_values(guide_obj),
                ):
                    report["legacy"]["would_retire"].append(
                        {
                            "kind": "legacy_confidence",
                            "entry_id": eid,
                            "field": "confidence",
                            "baseline_value": "medium",
                            "proposed_value": changes["confidence"],
                        }
                    )
        elif op_type == "entry.merge":
            supersedes = op["supersedes"]
            for s_index, sid in enumerate(supersedes if isinstance(supersedes, list) else []):
                if isinstance(sid, str) and sid not in all_ids:
                    errors.append(
                        _issue("E_REFERENCE_UNRESOLVED", f"{op_path}.supersedes[{s_index}]", "superseded id does not resolve", value=sid)
                    )
            new_entry = op["newEntry"]
            if isinstance(new_entry.get("title"), str):
                register_new_entry(new_entry, f"{op_path}.newEntry")
            check_entry_refs(new_entry, None, f"{op_path}.newEntry")
        elif op_type == "crossReference.add":
            eid = op["entryId"]
            entry = entries_by_id.get(eid)
            if entry is None:
                errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{op_path}.entryId", "entry does not exist", value=eid))
                continue
            home_cat = entry_category[eid]
            target_cat = categories_by_title.get(op["category"])
            if target_cat is None:
                errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{op_path}.category", "category does not exist"))
            else:
                if target_cat["title"] == home_cat["title"]:
                    errors.append(_issue("E_REFERENCE", f"{op_path}.category", "cross-reference target must be a secondary category"))
                if eid in crossref_targets[target_cat["number"]]:
                    errors.append(_issue("E_REFERENCE_DUPLICATE", f"{op_path}.category", "cross-reference already exists"))
                crossref_targets[target_cat["number"]].add(eid)
        elif op_type == "related.add":
            left = op["entryId"]
            right = op["targetEntryId"]
            for field_name, value in (("entryId", left), ("targetEntryId", right)):
                if value not in entries_by_id:
                    errors.append(
                        _issue("E_REFERENCE_UNRESOLVED", f"{op_path}.{field_name}", "entry does not exist", value=value)
                    )
            if left in entries_by_id and right in entries_by_id:
                pair = frozenset({left, right})
                if pair in related_pairs:
                    errors.append(_issue("E_REFERENCE_DUPLICATE", op_path, "related link already exists"))
                related_pairs.add(pair)
        elif op_type == "openQuestion.resolve":
            qid = op["questionId"]
            question = entries_by_id.get(qid)
            if question is None:
                errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{op_path}.questionId", "question entry does not exist"))
            else:
                if question.get("kind") != "openQuestion":
                    errors.append(_issue("E_REFERENCE", f"{op_path}.questionId", "target is not an openQuestion"))
                if question.get("resolved") is not None:
                    errors.append(_issue("E_OPERATION_CONFLICT", f"{op_path}.questionId", "open question is already resolved"))
            if "owningEntryUpdate" in op:
                update = op["owningEntryUpdate"]
                owner = entries_by_id.get(update["entryId"])
                if owner is None:
                    errors.append(
                        _issue("E_REFERENCE_UNRESOLVED", f"{op_path}.owningEntryUpdate.entryId", "owning entry does not exist")
                    )
                changes = update["changes"]
                if isinstance(changes, dict) and isinstance(update.get("entryId"), str):
                    if "supersedes" in changes:
                        _validate_reference_list(
                            changes["supersedes"],
                            all_ids,
                            f"{op_path}.owningEntryUpdate.changes.supersedes",
                            errors,
                            self_id=update["entryId"],
                        )
                    if "related" in changes and isinstance(changes["related"], list):
                        for r_index, item in enumerate(changes["related"]):
                            if isinstance(item, dict) and isinstance(item.get("entryId"), str):
                                rid = item["entryId"]
                                if rid not in all_ids:
                                    errors.append(
                                        _issue(
                                            "E_REFERENCE_UNRESOLVED",
                                            f"{op_path}.owningEntryUpdate.changes.related[{r_index}].entryId",
                                            "related id does not resolve",
                                        )
                                    )
                                elif rid == update["entryId"]:
                                    errors.append(
                                        _issue(
                                            "E_REFERENCE_SELF",
                                            f"{op_path}.owningEntryUpdate.changes.related[{r_index}].entryId",
                                            "entry cannot relate to itself",
                                        )
                                    )
        elif op_type == "entry.retitle":
            eid = op["entryId"]
            if eid not in entries_by_id:
                errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{op_path}.entryId", "entry does not exist", value=eid))
            new_title = op["title"]
            if new_title in existing_titles and new_title != entries_by_id.get(eid, {}).get("title"):
                errors.append(_issue("E_SCHEMA_VALUE", f"{op_path}.title", "title already exists"))
            elif new_title in retitle_targets.values():
                errors.append(
                    _issue(
                        "E_SCHEMA_VALUE",
                        f"{op_path}.title",
                        "another retitle operation in this request targets the same final title",
                        value=new_title,
                    )
                )
            elif isinstance(eid, str):
                retitle_targets[eid] = new_title
        elif op_type == "category.add":
            title = op["title"]
            if title in categories_by_title:
                errors.append(_issue("E_SCHEMA_VALUE", f"{op_path}.title", "category title already exists"))
            if op.get("afterCategory") is not None and op["afterCategory"] not in categories_by_title:
                errors.append(
                    _issue("E_REFERENCE_UNRESOLVED", f"{op_path}.afterCategory", "anchor category does not exist")
                )
        elif op_type == "category.rename":
            number = op["categoryNumber"]
            if number not in categories_by_number:
                errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{op_path}.categoryNumber", "category does not exist"))
            else:
                new_title = op["title"]
                current_title = categories_by_number[number]["title"]
                if new_title in categories_by_title and new_title != current_title:
                    errors.append(_issue("E_SCHEMA_VALUE", f"{op_path}.title", "category title already exists"))
        elif op_type == "category.reorder":
            current = sorted(categories_by_number)
            order = op["order"]
            if isinstance(order, list) and sorted(order) != current:
                errors.append(
                    _issue(
                        "E_REFERENCE",
                        f"{op_path}.order",
                        "order must be a permutation of existing category numbers",
                        expected=current,
                        actual=order,
                    )
                )
        elif op_type == "category.remove":
            number = op["categoryNumber"]
            category = categories_by_number.get(number)
            if category is None:
                errors.append(_issue("E_REFERENCE_UNRESOLVED", f"{op_path}.categoryNumber", "category does not exist"))
            elif category.get("entries") or category.get("crossReferences"):
                errors.append(
                    _issue(
                        "E_CATEGORY_NOT_EMPTY",
                        f"{op_path}.categoryNumber",
                        "category.remove refuses non-empty categories in v1",
                    )
                )


def validate_change_preconditions(
    cache_data: Any,
    payload: Any,
    *,
    guide: Mapping[str, Any] | str | Path | None = None,
    legacy_registry: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    """Validate a change-set/structural-request against a read-only cache snapshot."""
    guide_obj = _resolve_guide(guide)
    registry_obj = _resolve_registry(legacy_registry)
    report = _new_report("preconditions")
    errors = report["errors"]
    if not isinstance(cache_data, dict):
        errors.append(_issue("E_SCHEMA_TYPE", "cache", "cache snapshot must be an object"))
        return _finish_report(report)
    if not isinstance(payload, dict):
        errors.append(_issue("E_SCHEMA_TYPE", "payload", "payload must be an object"))
        return _finish_report(report)
    contract = payload.get("contract")
    if contract not in ("change-set", "structural-request"):
        errors.append(
            _issue(
                "E_CONTRACT_UNKNOWN",
                "payload.contract",
                "preconditions support change-set and structural-request",
            )
        )
        return _finish_report(report)
    payload_result = schema.validate_draft(payload, contract, guide=guide_obj)
    if not payload_result["ok"]:
        errors.extend(_prefix_errors(payload_result["errors"], "payload"))
        return _finish_report(report)

    operation_digests: list[dict[str, Any]] = []
    for index, op in enumerate(payload["operations"]):
        operation_digests.append(
            {
                "index": index,
                "type": op.get("type"),
                "digest": schema.operation_digest(op),
            }
        )
    report["operation_digests"] = operation_digests
    report["contract"] = contract
    _validate_change_preconditions(cache_data, payload, contract, guide_obj, registry_obj, report)
    return _finish_report(report)
