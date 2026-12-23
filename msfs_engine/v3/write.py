"""V3-2 transactional write path: proposals, administrative approval, receipts.

The agent-facing path (future V3-4 ``knowledge_update``) can only submit a
proposal. Human/administrative approval happens through the separate local CLI
channel and is deliberately independent from OpenCode permissions and
``--auto``. The local TTY requirement is an operational barrier, not proof of
human origin.

Every approved batch runs in one SQLite transaction: grant verification and
consumption, entry/category mutations, FTS update, Edition Trail row and
receipt. The pre-write backup is taken while the SQLite write lock is held, so
it is the exact last committed state before the transaction.
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import sqlite3
from pathlib import Path
from typing import Any, Mapping

from ..errors import EngineError
from ..ids import canonical_entry_id
from ..jsonutil import StrictJSONError, loads_strict
from ..validation import validate_cache_document
from . import store
from .canonical import canonical_json, content_hash, sha256_text

PROPOSAL_VERSION = 1
PROPOSAL_KINDS = ("ordinary", "structural")
ORDINARY_OPS = ("entry.insert", "entry.update")
STRUCTURAL_OPS = ("category.add", "category.rename", "category.reorder", "entry.retitle", "entry.merge")
ALLOWED_UPDATE_FIELDS = (
    "claim",
    "status",
    "statusValues",
    "confidence",
    "sources",
    "user",
    "updated",
    "resolved",
    "related",
    "supersedes",
    "tags",
    "_notes",
)
DEFAULT_TTL_SECONDS = 24 * 60 * 60
APPROVAL_PREFIX = "APPROVE "


def _now(now: _dt.datetime | None = None) -> _dt.datetime:
    if now is None:
        return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
    if now.tzinfo is None:
        return now.replace(tzinfo=_dt.timezone.utc)
    return now.astimezone(_dt.timezone.utc)


def _iso(value: _dt.datetime) -> str:
    return value.replace(microsecond=0).isoformat()


def _parse_iso(value: str) -> _dt.datetime:
    parsed = _dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed.astimezone(_dt.timezone.utc)


def _err(code: str, message: str, *, details: dict[str, Any] | None = None, exit_code: int = 1) -> EngineError:
    return EngineError(code, message, details=details, exit_code=exit_code)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


# ---------------------------------------------------------------------------
# Proposal shape validation


def _require_db_file(db_path: str | Path) -> Path:
    path = Path(db_path)
    if not path.is_file():
        raise _err("E_KNOWLEDGE_DB_NOT_FOUND", f"knowledge database not found: {path}", details={"path": str(path)})
    return path


def _check_keys(obj: Mapping[str, Any], path: str, required: tuple[str, ...], optional: tuple[str, ...], errors: list[dict[str, Any]]) -> None:
    allowed = set(required) | set(optional)
    for key in required:
        if key not in obj:
            errors.append({"code": "E_PROPOSAL_REQUIRED", "path": f"{path}.{key}", "message": f"missing field `{key}`"})
    for key in sorted(set(obj) - allowed):
        errors.append({"code": "E_PROPOSAL_UNKNOWN_FIELD", "path": f"{path}.{key}", "message": f"unknown field `{key}`"})


def validate_proposal_shape(payload: Any) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(payload, dict):
        return [{"code": "E_PROPOSAL_TYPE", "path": "$", "message": "proposal root must be an object"}]
    _check_keys(
        payload,
        "$",
        ("proposalVersion", "kind", "idempotencyKey", "summary", "operations"),
        (),
        errors,
    )
    if "proposalVersion" in payload and (not _is_int(payload["proposalVersion"]) or payload["proposalVersion"] != PROPOSAL_VERSION):
        errors.append({"code": "E_PROPOSAL_VERSION", "path": "$.proposalVersion", "message": "unsupported proposalVersion"})
    kind = payload.get("kind")
    if kind not in PROPOSAL_KINDS:
        errors.append({"code": "E_PROPOSAL_KIND", "path": "$.kind", "message": "kind must be ordinary or structural"})
    if "idempotencyKey" in payload and not _nonempty_str(payload["idempotencyKey"]):
        errors.append({"code": "E_PROPOSAL_IDEMPOTENCY", "path": "$.idempotencyKey", "message": "idempotencyKey must be a non-empty string"})
    if "summary" in payload and not _nonempty_str(payload["summary"]):
        errors.append({"code": "E_PROPOSAL_SUMMARY", "path": "$.summary", "message": "summary must be a non-empty string"})
    ops = payload.get("operations")
    if not isinstance(ops, list) or not ops:
        errors.append({"code": "E_PROPOSAL_OPERATIONS", "path": "$.operations", "message": "operations must be a non-empty array"})
        return errors
    for index, op in enumerate(ops):
        path = f"$.operations[{index}]"
        if not isinstance(op, dict):
            errors.append({"code": "E_PROPOSAL_OP_TYPE", "path": path, "message": "operation must be an object"})
            continue
        op_name = op.get("op")
        if kind == "ordinary" and op_name not in ORDINARY_OPS:
            errors.append({"code": "E_PROPOSAL_OP_KIND", "path": f"{path}.op", "message": "operation not allowed in ordinary proposal"})
            continue
        if kind == "structural" and op_name not in STRUCTURAL_OPS:
            errors.append({"code": "E_PROPOSAL_OP_KIND", "path": f"{path}.op", "message": "operation not allowed in structural proposal"})
            continue
        if op_name == "entry.insert":
            _check_keys(op, path, ("op", "category", "entry"), (), errors)
            if "category" in op and not (_is_int(op["category"]) or _nonempty_str(op["category"])):
                errors.append({"code": "E_PROPOSAL_CATEGORY", "path": f"{path}.category", "message": "category must be a number or title"})
            entry = op.get("entry")
            if not isinstance(entry, dict):
                errors.append({"code": "E_PROPOSAL_ENTRY", "path": f"{path}.entry", "message": "entry must be an object"})
            elif "id" in entry:
                errors.append({"code": "E_PROPOSAL_ENTRY_ID", "path": f"{path}.entry.id", "message": "insert entry must not supply id; it is generated from the title"})
            elif not _nonempty_str(entry.get("title")):
                errors.append({"code": "E_PROPOSAL_ENTRY_TITLE", "path": f"{path}.entry.title", "message": "entry title must be a non-empty string"})
        elif op_name == "entry.update":
            _check_keys(op, path, ("op", "entryId", "expectedRevision", "changes"), (), errors)
            if "entryId" in op and not _nonempty_str(op["entryId"]):
                errors.append({"code": "E_PROPOSAL_ENTRY_ID", "path": f"{path}.entryId", "message": "entryId must be a non-empty string"})
            if "expectedRevision" in op and (not _is_int(op["expectedRevision"]) or op["expectedRevision"] < 1):
                errors.append({"code": "E_PROPOSAL_REVISION", "path": f"{path}.expectedRevision", "message": "expectedRevision must be an integer >= 1"})
            changes = op.get("changes")
            if not isinstance(changes, dict) or not changes:
                errors.append({"code": "E_PROPOSAL_CHANGES", "path": f"{path}.changes", "message": "changes must be a non-empty object"})
            else:
                for field in sorted(changes):
                    if field not in ALLOWED_UPDATE_FIELDS:
                        errors.append({"code": "E_PROPOSAL_FIELD", "path": f"{path}.changes.{field}", "message": "field is not mutable by ordinary entry.update"})
        elif op_name == "entry.retitle":
            _check_keys(op, path, ("op", "entryId", "expectedRevision", "newTitle"), (), errors)
            if "entryId" in op and not _nonempty_str(op["entryId"]):
                errors.append({"code": "E_PROPOSAL_ENTRY_ID", "path": f"{path}.entryId", "message": "entryId must be a non-empty string"})
            if "expectedRevision" in op and (not _is_int(op["expectedRevision"]) or op["expectedRevision"] < 1):
                errors.append({"code": "E_PROPOSAL_REVISION", "path": f"{path}.expectedRevision", "message": "expectedRevision must be an integer >= 1"})
            if "newTitle" in op and not _nonempty_str(op["newTitle"]):
                errors.append({"code": "E_PROPOSAL_TITLE", "path": f"{path}.newTitle", "message": "newTitle must be a non-empty string"})
        elif op_name == "category.add":
            _check_keys(op, path, ("op", "title"), ("reserved",), errors)
            if "title" in op and not _nonempty_str(op["title"]):
                errors.append({"code": "E_PROPOSAL_TITLE", "path": f"{path}.title", "message": "category title must be a non-empty string"})
            if "reserved" in op and op["reserved"] is not None and not _nonempty_str(op["reserved"]):
                errors.append({"code": "E_PROPOSAL_RESERVED", "path": f"{path}.reserved", "message": "reserved must be null or a non-empty string"})
        elif op_name == "category.rename":
            _check_keys(op, path, ("op", "category", "title"), (), errors)
            if "category" in op and not (_is_int(op["category"]) or _nonempty_str(op["category"])):
                errors.append({"code": "E_PROPOSAL_CATEGORY", "path": f"{path}.category", "message": "category must be a number or title"})
            if "title" in op and not _nonempty_str(op["title"]):
                errors.append({"code": "E_PROPOSAL_TITLE", "path": f"{path}.title", "message": "category title must be a non-empty string"})
        elif op_name == "category.reorder":
            _check_keys(op, path, ("op", "order"), (), errors)
            order = op.get("order")
            if not isinstance(order, list) or not order:
                errors.append({"code": "E_PROPOSAL_ORDER", "path": f"{path}.order", "message": "order must be a non-empty array"})
            else:
                for i, item in enumerate(order):
                    if not (_is_int(item) or _nonempty_str(item)):
                        errors.append({"code": "E_PROPOSAL_ORDER", "path": f"{path}.order[{i}]", "message": "order item must be a number or title"})
        elif op_name == "entry.merge":
            _check_keys(op, path, ("op", "category", "newEntry", "supersedes"), (), errors)
            if "category" in op and not (_is_int(op["category"]) or _nonempty_str(op["category"])):
                errors.append({"code": "E_PROPOSAL_CATEGORY", "path": f"{path}.category", "message": "category must be a number or title"})
            new_entry = op.get("newEntry")
            if not isinstance(new_entry, dict):
                errors.append({"code": "E_PROPOSAL_ENTRY", "path": f"{path}.newEntry", "message": "newEntry must be an object"})
            else:
                if "id" in new_entry:
                    errors.append({"code": "E_PROPOSAL_ENTRY_ID", "path": f"{path}.newEntry.id", "message": "newEntry must not supply id; it is generated from the title"})
                if not _nonempty_str(new_entry.get("title")):
                    errors.append({"code": "E_PROPOSAL_ENTRY_TITLE", "path": f"{path}.newEntry.title", "message": "newEntry title must be a non-empty string"})
            supersedes = op.get("supersedes")
            if not isinstance(supersedes, list) or not supersedes or not all(_nonempty_str(x) for x in supersedes):
                errors.append({"code": "E_PROPOSAL_SUPERSEDES", "path": f"{path}.supersedes", "message": "supersedes must be a non-empty array of ids"})
            elif isinstance(new_entry, dict) and new_entry.get("supersedes") != supersedes:
                errors.append({"code": "E_PROPOSAL_SUPERSEDES", "path": f"{path}.newEntry.supersedes", "message": "newEntry.supersedes must equal operation supersedes"})
    return errors


# ---------------------------------------------------------------------------
# Simulation against the current document


def _find_category(doc: Mapping[str, Any], ident: Any) -> dict[str, Any] | None:
    categories = doc.get("categories") or []
    if isinstance(ident, int):
        for cat in categories:
            if isinstance(cat, dict) and cat.get("number") == ident:
                return cat
        return None
    raw = str(ident).strip()
    if raw.isdigit():
        return _find_category(doc, int(raw))
    for cat in categories:
        if isinstance(cat, dict) and cat.get("title") == raw:
            return cat
    return None


def _find_entry(doc: Mapping[str, Any], entry_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    for cat in doc.get("categories") or []:
        if not isinstance(cat, dict):
            continue
        for entry in cat.get("entries") or []:
            if isinstance(entry, dict) and entry.get("id") == entry_id:
                return entry, cat
    return None


def _all_entry_ids(doc: Mapping[str, Any]) -> set[str]:
    return {
        e["id"]
        for c in doc.get("categories") or []
        if isinstance(c, dict)
        for e in c.get("entries") or []
        if isinstance(e, dict) and isinstance(e.get("id"), str)
    }


def _simulate_proposal(
    conn: sqlite3.Connection,
    payload: Mapping[str, Any],
    *,
    now: _dt.datetime,
    include_edition_row: bool,
) -> tuple[dict[str, Any], dict[str, int], list[dict[str, Any]]]:
    shape_errors = validate_proposal_shape(payload)
    if shape_errors:
        raise _err("E_PROPOSAL_INVALID", "proposal failed contract validation", details={"errors": shape_errors})
    doc = store.export_document(conn)
    revisions = {
        row["id"]: int(row["revision"])
        for row in conn.execute("SELECT id, revision FROM entries ORDER BY id")
    }
    touched: set[str] = set()
    results: list[dict[str, Any]] = []
    categories = doc.get("categories")
    if not isinstance(categories, list):
        raise _err("E_PROPOSAL_INVALID", "current document has no categories")

    for index, op in enumerate(payload["operations"]):
        op_name = op["op"]
        if op_name == "entry.insert":
            cat = _find_category(doc, op["category"])
            if cat is None:
                raise _err("E_CATEGORY_NOT_FOUND", "category not found", details={"operation": index, "category": op["category"]})
            raw_entry = copy.deepcopy(op["entry"])
            title = raw_entry.get("title")
            if not isinstance(title, str):
                raise _err("E_PROPOSAL_INVALID", "insert entry title is not a string", details={"operation": index})
            entry_id = canonical_entry_id(title)
            if entry_id in revisions or entry_id in _all_entry_ids(doc):
                raise _err("E_ENTRY_EXISTS", "entry id already exists", details={"entryId": entry_id, "operation": index})
            entry = {"id": entry_id}
            entry.update(raw_entry)
            revisions[entry_id] = 1
            touched.add(entry_id)
            cat.setdefault("entries", []).append(entry)
            results.append({"op": "entry.insert", "entryId": entry_id, "category": cat.get("number"), "revision": 1})
        elif op_name == "entry.update":
            entry_id = op["entryId"]
            if entry_id in touched:
                raise _err("E_PROPOSAL_DUPLICATE_TARGET", "entry is targeted by more than one operation", details={"entryId": entry_id})
            found = _find_entry(doc, entry_id)
            if found is None:
                raise _err("E_ENTRY_NOT_FOUND", "entry not found", details={"entryId": entry_id, "operation": index})
            entry, _cat = found
            actual = revisions.get(entry_id, 1)
            if actual != op["expectedRevision"]:
                raise _err(
                    "E_ENTRY_CONFLICT",
                    "entry revision does not match expectedRevision",
                    details={"entryId": entry_id, "expectedRevision": op["expectedRevision"], "actualRevision": actual},
                )
            for field, value in op["changes"].items():
                entry[field] = copy.deepcopy(value)
            revisions[entry_id] = actual + 1
            touched.add(entry_id)
            results.append({"op": "entry.update", "entryId": entry_id, "revision": revisions[entry_id], "fields": sorted(op["changes"])})
        elif op_name == "entry.retitle":
            entry_id = op["entryId"]
            if entry_id in touched:
                raise _err("E_PROPOSAL_DUPLICATE_TARGET", "entry is targeted by more than one operation", details={"entryId": entry_id})
            found = _find_entry(doc, entry_id)
            if found is None:
                raise _err("E_ENTRY_NOT_FOUND", "entry not found", details={"entryId": entry_id, "operation": index})
            entry, _cat = found
            actual = revisions.get(entry_id, 1)
            if actual != op["expectedRevision"]:
                raise _err(
                    "E_ENTRY_CONFLICT",
                    "entry revision does not match expectedRevision",
                    details={"entryId": entry_id, "expectedRevision": op["expectedRevision"], "actualRevision": actual},
                )
            new_title = op["newTitle"]
            entry["title"] = new_title
            for cat in categories:
                for xref in cat.get("crossReferences") or []:
                    if isinstance(xref, dict) and xref.get("entryId") == entry_id:
                        xref["title"] = new_title
            revisions[entry_id] = actual + 1
            touched.add(entry_id)
            results.append({"op": "entry.retitle", "entryId": entry_id, "revision": revisions[entry_id]})
        elif op_name == "entry.merge":
            cat = _find_category(doc, op["category"])
            if cat is None:
                raise _err("E_CATEGORY_NOT_FOUND", "category not found", details={"operation": index, "category": op["category"]})
            raw_entry = copy.deepcopy(op["newEntry"])
            title = raw_entry.get("title")
            if not isinstance(title, str):
                raise _err("E_PROPOSAL_INVALID", "merge entry title is not a string", details={"operation": index})
            entry_id = canonical_entry_id(title)
            if entry_id in revisions or entry_id in _all_entry_ids(doc):
                raise _err("E_ENTRY_EXISTS", "entry id already exists", details={"entryId": entry_id, "operation": index})
            existing_ids = _all_entry_ids(doc)
            missing = [sid for sid in op["supersedes"] if sid not in existing_ids]
            if missing:
                raise _err("E_REFERENCE_UNRESOLVED", "supersedes target does not exist", details={"missing": missing, "operation": index})
            entry = {"id": entry_id}
            entry.update(raw_entry)
            revisions[entry_id] = 1
            touched.add(entry_id)
            cat.setdefault("entries", []).append(entry)
            results.append({"op": "entry.merge", "entryId": entry_id, "category": cat.get("number"), "revision": 1, "supersedes": list(op["supersedes"])})
        elif op_name == "category.add":
            title = op["title"]
            if any(isinstance(c, dict) and c.get("title") == title for c in categories):
                raise _err("E_CATEGORY_EXISTS", "category title already exists", details={"title": title})
            number = len(categories) + 1
            categories.append({"number": number, "title": title, "reserved": op.get("reserved"), "entries": [], "crossReferences": []})
            results.append({"op": "category.add", "category": number, "title": title})
        elif op_name == "category.rename":
            cat = _find_category(doc, op["category"])
            if cat is None:
                raise _err("E_CATEGORY_NOT_FOUND", "category not found", details={"operation": index, "category": op["category"]})
            title = op["title"]
            if any(isinstance(c, dict) and c is not cat and c.get("title") == title for c in categories):
                raise _err("E_CATEGORY_EXISTS", "category title already exists", details={"title": title})
            old_title = cat.get("title")
            cat["title"] = title
            results.append({"op": "category.rename", "category": cat.get("number"), "oldTitle": old_title, "title": title})
        elif op_name == "category.reorder":
            resolved: list[tuple[dict[str, Any], Any]] = []
            seen_numbers: set[int] = set()
            for ident in op["order"]:
                cat = _find_category(doc, ident)
                if cat is None:
                    raise _err("E_CATEGORY_NOT_FOUND", "category not found in reorder", details={"category": ident})
                num = int(cat.get("number"))
                if num in seen_numbers:
                    raise _err("E_PROPOSAL_ORDER", "duplicate category in reorder", details={"category": ident})
                seen_numbers.add(num)
                resolved.append((cat, ident))
            existing_numbers = {int(c.get("number")) for c in categories if isinstance(c, dict)}
            if seen_numbers != existing_numbers:
                raise _err("E_PROPOSAL_ORDER", "reorder must list every category exactly once", details={"expected": sorted(existing_numbers), "got": sorted(seen_numbers)})
            doc["categories"] = [cat for cat, _ in resolved]
            categories = doc["categories"]
            for pos, cat in enumerate(categories, start=1):
                cat["number"] = pos
            results.append({"op": "category.reorder", "order": [c.get("number") for c in categories]})
        else:  # pragma: no cover - shape validation catches this
            raise _err("E_PROPOSAL_INVALID", f"unsupported operation: {op_name}")

    doc.setdefault("editionTrail", {})["number"] = len(categories) + 1
    if include_edition_row:
        rows = doc["editionTrail"].setdefault("rows", [])
        if not isinstance(rows, list):
            raise _err("E_PROPOSAL_INVALID", "current document editionTrail.rows is not an array")
        rows.insert(0, {"date": now.date().isoformat(), "summary": payload["summary"]})

    report = validate_cache_document(doc)
    if not report.get("ok", False):
        raise _err(
            "E_PROPOSAL_INVALID",
            "proposed batch failed cache validation",
            details={"errors": report.get("errors", []), "warnings": report.get("warnings", [])},
        )
    return doc, revisions, results


# ---------------------------------------------------------------------------
# Persistence of the validated document


def _replace_all(conn: sqlite3.Connection, doc: Mapping[str, Any], revisions: Mapping[str, int]) -> None:
    # Keep non-document meta keys (e.g. import provenance) untouched.
    document_keys = list(doc.keys())
    envelope = {k: v for k, v in doc.items() if k not in ("categories", "editionTrail")}
    trail = doc.get("editionTrail") or {}
    trail_keys = list(trail.keys())
    trail_header = {k: v for k, v in trail.items() if k != "rows"}
    meta_updates = {
        "document.keys": store._dumps(document_keys),
        "document.envelope": store._dumps(envelope),
        "editionTrail.keys": store._dumps(trail_keys),
        "editionTrail.header": store._dumps(trail_header),
    }
    for key, value in meta_updates.items():
        conn.execute(
            "INSERT INTO meta(key, value_json) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
            (key, value),
        )

    conn.execute("DELETE FROM entry_status_values")
    conn.execute("DELETE FROM entry_sources")
    conn.execute("DELETE FROM entry_tags")
    conn.execute("DELETE FROM entry_related")
    conn.execute("DELETE FROM entry_supersedes")
    conn.execute("DELETE FROM category_cross_references")
    conn.execute("DELETE FROM entries")
    conn.execute("DELETE FROM categories")
    conn.execute("DELETE FROM edition_trail")

    pending_related: list[tuple[str, int, str, str, str]] = []
    pending_supersedes: list[tuple[str, int, str]] = []
    pending_cross: list[tuple[int, int, str, str]] = []
    for cat_index, cat in enumerate(doc.get("categories") or []):
        number = cat.get("number")
        title = cat.get("title")
        reserved = cat.get("reserved")
        conn.execute(
            "INSERT INTO categories(number, title, reserved, reserved_present, ordinal, content_hash) VALUES (?, ?, ?, ?, ?, ?)",
            (number, title, reserved, 1 if "reserved" in cat else 0, cat_index, store._category_metadata_hash(number, title, reserved)),
        )
        for entry_index, entry in enumerate(cat.get("entries") or []):
            values = store._entry_row_values(entry)
            entry_id = values["id"]
            conn.execute(
                "INSERT INTO entries(id, category_number, ordinal, title, kind, claim, status, confidence, user, added, "
                "updated_json, resolved, notes, revision, content_hash, raw_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry_id, number, entry_index, values["title"], values["kind"], values["claim"], values["status"],
                    values["confidence"], values["user"], values["added"], values["updated_json"], values["resolved"],
                    values["notes"], int(revisions.get(entry_id, 1)), content_hash(entry), store._dumps(entry),
                ),
            )
            for i, value in enumerate(entry.get("statusValues") or []):
                conn.execute("INSERT INTO entry_status_values(entry_id, ordinal, value) VALUES (?, ?, ?)", (entry_id, i, value))
            for i, source in enumerate(entry.get("sources") or []):
                conn.execute("INSERT INTO entry_sources(entry_id, ordinal, text) VALUES (?, ?, ?)", (entry_id, i, source))
            for i, tag in enumerate(entry.get("tags") or []):
                conn.execute("INSERT INTO entry_tags(entry_id, ordinal, tag) VALUES (?, ?, ?)", (entry_id, i, tag))
            for i, related in enumerate(entry.get("related") or []):
                pending_related.append((entry_id, i, related.get("entryId"), related.get("note", ""), store._dumps(related)))
            for i, target in enumerate(entry.get("supersedes") or []):
                pending_supersedes.append((entry_id, i, target))
        for i, ref in enumerate(cat.get("crossReferences") or []):
            pending_cross.append((number, i, ref.get("entryId"), ref.get("title")))
    for entry_id, ordinal, target_id, note, raw_json in pending_related:
        conn.execute(
            "INSERT INTO entry_related(entry_id, ordinal, target_entry_id, note, raw_json) VALUES (?, ?, ?, ?, ?)",
            (entry_id, ordinal, target_id, note, raw_json),
        )
    for entry_id, ordinal, target_id in pending_supersedes:
        conn.execute(
            "INSERT INTO entry_supersedes(entry_id, ordinal, target_entry_id) VALUES (?, ?, ?)",
            (entry_id, ordinal, target_id),
        )
    for category_number, ordinal, entry_id, title in pending_cross:
        conn.execute(
            "INSERT INTO category_cross_references(category_number, ordinal, entry_id, title) VALUES (?, ?, ?, ?)",
            (category_number, ordinal, entry_id, title),
        )
    rows = trail.get("rows") or []
    total = len(rows)
    for index, row in enumerate(rows):
        conn.execute(
            "INSERT INTO edition_trail(seq, row_date, summary, raw_json) VALUES (?, ?, ?, ?)",
            (total - index, row.get("date"), row.get("summary"), store._dumps(row)),
        )
    store.setup_fts(conn)
    store.rebuild_fts(conn)


# ---------------------------------------------------------------------------
# Proposal submission / review / decisions


def _read_payload(raw: str) -> dict[str, Any]:
    try:
        payload = loads_strict(raw)
    except (json.JSONDecodeError, StrictJSONError) as exc:
        raise _err("E_PROPOSAL_INVALID", f"proposal is not valid strict JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise _err("E_PROPOSAL_INVALID", "proposal root must be an object")
    return payload


def _proposal_id(idempotency_key: str, digest: str) -> str:
    return "prop_" + sha256_text(idempotency_key + "\x00" + digest)[:24]


def _receipt_id(proposal_id: str, digest: str) -> str:
    return "rcpt_" + sha256_text(proposal_id + "\x00" + digest)[:24]


def _proposal_result(row: sqlite3.Row, *, now: _dt.datetime) -> dict[str, Any]:
    effective = row["status"]
    if effective == "pending" and _parse_iso(row["expires_at"]) <= now:
        effective = "expired"
    payload = _read_payload(row["payload_json"])
    return {
        "ok": True,
        "proposalId": row["grant_id"],
        "status": effective,
        "batchDigest": row["batch_digest"],
        "idempotencyKey": row["idempotency_key"],
        "summary": payload.get("summary"),
        "kind": payload.get("kind"),
        "proposalVersion": payload.get("proposalVersion"),
        "operationCount": len(payload.get("operations") or []),
        "createdAt": row["created_at"],
        "expiresAt": row["expires_at"],
        "receiptId": row["receipt_id"],
        "payload": payload,
    }


def submit_proposal(
    db_path: str | Path,
    payload: Any,
    *,
    session_id: str | None = None,
    agent: str | None = None,
    now: _dt.datetime | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
) -> dict[str, Any]:
    """Validate and store a pending proposal. Never mutates entries or trail."""
    current = _now(now)
    shape_errors = validate_proposal_shape(payload)
    if shape_errors:
        raise _err("E_PROPOSAL_INVALID", "proposal failed contract validation", details={"errors": shape_errors})
    assert isinstance(payload, dict)
    digest = content_hash(payload)
    key = payload["idempotencyKey"]
    proposal_id = _proposal_id(key, digest)
    expires_at = _iso(current + _dt.timedelta(seconds=int(ttl_seconds)))
    conn = store.connect(_require_db_file(db_path))
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute("SELECT * FROM write_grants WHERE idempotency_key=?", (key,)).fetchone()
            if existing is not None:
                if existing["batch_digest"] != digest:
                    raise _err(
                        "E_IDEMPOTENCY_CONFLICT",
                        "idempotencyKey was already used with a different proposal payload",
                        details={"idempotencyKey": key, "proposalId": existing["grant_id"]},
                    )
                conn.execute("ROLLBACK")
                result = _proposal_result(existing, now=current)
                result["reused"] = True
                return result
            _simulate_proposal(conn, payload, now=current, include_edition_row=False)
            summary = {
                "summary": payload["summary"],
                "kind": payload["kind"],
                "operationCount": len(payload["operations"]),
                "operations": [
                    {"op": op.get("op"), "entryId": op.get("entryId"), "category": op.get("category")}
                    for op in payload["operations"]
                ],
            }
            conn.execute(
                "INSERT INTO write_grants(grant_id, created_at, expires_at, status, batch_digest, idempotency_key, "
                "payload_json, summary_json, session_id, agent, consumed_at, receipt_id) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, NULL, NULL)",
                (
                    proposal_id,
                    _iso(current),
                    expires_at,
                    digest,
                    key,
                    canonical_json(payload),
                    canonical_json(summary),
                    session_id,
                    agent,
                ),
            )
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        return {
            "ok": True,
            "proposalId": proposal_id,
            "status": "pending",
            "batchDigest": digest,
            "idempotencyKey": key,
            "summary": payload["summary"],
            "kind": payload["kind"],
            "operationCount": len(payload["operations"]),
            "createdAt": _iso(current),
            "expiresAt": expires_at,
            "reused": False,
        }
    finally:
        conn.close()


def list_proposals(db_path: str | Path, *, status: str | None = None, now: _dt.datetime | None = None) -> dict[str, Any]:
    current = _now(now)
    conn = store.connect(db_path, readonly=True)
    try:
        store._require_readable_schema(conn)
        rows = conn.execute("SELECT * FROM write_grants ORDER BY created_at DESC, grant_id DESC").fetchall()
        items = []
        for row in rows:
            info = _proposal_result(row, now=current)
            if status is not None and info["status"] != status:
                continue
            items.append(
                {
                    "proposalId": info["proposalId"],
                    "status": info["status"],
                    "batchDigest": info["batchDigest"],
                    "summary": info["summary"],
                    "kind": info["kind"],
                    "operationCount": info["operationCount"],
                    "createdAt": info["createdAt"],
                    "expiresAt": info["expiresAt"],
                    "receiptId": info["receiptId"],
                }
            )
        return {"ok": True, "proposals": items, "count": len(items)}
    finally:
        conn.close()


def get_proposal(db_path: str | Path, proposal_id: str, *, now: _dt.datetime | None = None) -> dict[str, Any]:
    current = _now(now)
    conn = store.connect(db_path, readonly=True)
    try:
        store._require_readable_schema(conn)
        row = conn.execute("SELECT * FROM write_grants WHERE grant_id=?", (proposal_id,)).fetchone()
        if row is None:
            raise _err("E_PROPOSAL_NOT_FOUND", "proposal not found", details={"proposalId": proposal_id})
        return _proposal_result(row, now=current)
    finally:
        conn.close()


def _receipt_dict(row: sqlite3.Row) -> dict[str, Any]:
    result = json.loads(row["result_json"])
    out: dict[str, Any] = {
        "ok": True,
        "receiptId": row["receipt_id"],
        "proposalId": row["grant_id"],
        "batchDigest": row["batch_digest"],
        "idempotencyKey": row["idempotency_key"],
        "editionNumber": row["edition_number"],
        "appliedAt": row["applied_at"],
        "result": result,
    }
    for key in ("decisionChannel", "backup", "summary", "operations", "kind"):
        if isinstance(result, dict) and key in result:
            out[key] = result[key]
    return out


def get_receipt(db_path: str | Path, *, proposal_id: str | None = None, receipt_id: str | None = None) -> dict[str, Any]:
    if not proposal_id and not receipt_id:
        raise _err("E_RECEIPT_QUERY", "provide proposal_id or receipt_id")
    conn = store.connect(db_path, readonly=True)
    try:
        store._require_readable_schema(conn)
        if receipt_id:
            row = conn.execute("SELECT * FROM receipts WHERE receipt_id=?", (receipt_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM receipts WHERE grant_id=?", (proposal_id,)).fetchone()
        if row is None:
            raise _err("E_RECEIPT_NOT_FOUND", "receipt not found", details={"proposalId": proposal_id, "receiptId": receipt_id})
        return _receipt_dict(row)
    finally:
        conn.close()


def _backup_dir_for_db(db_path: Path, backup_dir: str | Path | None) -> Path:
    if backup_dir is not None:
        return Path(backup_dir)
    return db_path.with_name(db_path.name + ".backups")


def _backup_for_approval(db_path: Path, proposal_id: str, digest: str, backup_dir: str | Path | None) -> Path:
    directory = _backup_dir_for_db(db_path, backup_dir)
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"{stamp}-{proposal_id}-{digest[:12]}.sqlite"
    try:
        store.backup_database(db_path, target)
    except EngineError:
        raise
    except OSError as exc:
        raise _err("E_KNOWLEDGE_BACKUP", f"pre-write backup failed: {exc}", details={"path": str(target)}) from exc
    return target


def approve_proposal(
    db_path: str | Path,
    proposal_id: str,
    *,
    confirmation: str,
    channel: str = "cli-tty",
    now: _dt.datetime | None = None,
    backup_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Approve and apply a pending batch in one SQLite transaction.

    Repeated or concurrent approvals of the same consumed proposal return the
    existing receipt unchanged (idempotent replay), without a new backup or
    mutation.
    """
    current = _now(now)
    db = _require_db_file(db_path)
    conn = store.connect(db)
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM write_grants WHERE grant_id=?", (proposal_id,)).fetchone()
            if row is None:
                raise _err("E_PROPOSAL_NOT_FOUND", "proposal not found", details={"proposalId": proposal_id})
            if row["status"] == "consumed":
                receipt_row = conn.execute("SELECT * FROM receipts WHERE receipt_id=?", (row["receipt_id"],)).fetchone()
                conn.execute("ROLLBACK")
                if receipt_row is None:
                    raise _err("E_RECEIPT_NOT_FOUND", "consumed proposal has no receipt", details={"proposalId": proposal_id})
                out = _receipt_dict(receipt_row)
                out["replayed"] = True
                return out
            if row["status"] == "revoked":
                raise _err("E_PROPOSAL_NOT_PENDING", "proposal was denied", details={"proposalId": proposal_id, "status": "revoked"})
            if row["status"] == "expired":
                raise _err("E_PROPOSAL_EXPIRED", "proposal expired", details={"proposalId": proposal_id})
            if row["status"] == "pending" and _parse_iso(row["expires_at"]) <= current:
                conn.execute("UPDATE write_grants SET status='expired' WHERE grant_id=? AND status='pending'", (proposal_id,))
                conn.execute("COMMIT")
                raise _err("E_PROPOSAL_EXPIRED", "proposal expired", details={"proposalId": proposal_id})
            expected_phrase = APPROVAL_PREFIX + row["batch_digest"][:12]
            if confirmation != expected_phrase:
                raise _err(
                    "E_APPROVAL_PHRASE",
                    "confirmation phrase does not match the proposal digest",
                    details={"proposalId": proposal_id},
                )
            payload = _read_payload(row["payload_json"])
            digest = content_hash(payload)
            if digest != row["batch_digest"]:
                raise _err("E_PROPOSAL_TAMPERED", "stored proposal payload does not match its digest", details={"proposalId": proposal_id})
            doc, revisions, op_results = _simulate_proposal(conn, payload, now=current, include_edition_row=True)

            # We hold the SQLite write lock. A separate read-only connection
            # therefore backs up exactly the last committed state before this
            # transaction, with no other writer able to interleave.
            backup_path = _backup_for_approval(db, proposal_id, digest, backup_dir)

            _replace_all(conn, doc, revisions)
            # Verify the persisted result before inserting the receipt.
            check = store._validate_connection(conn)
            if not check.get("ok", False):
                raise _err("E_PERSIST_VALIDATION", "post-apply validation failed", details={"errors": check.get("errors", [])})

            edition_seq = int(conn.execute("SELECT max(seq) FROM edition_trail").fetchone()[0])
            receipt_id = _receipt_id(proposal_id, digest)
            receipt_result = {
                "summary": payload["summary"],
                "kind": payload["kind"],
                "operations": op_results,
                "decisionChannel": channel,
                "backup": str(backup_path),
                "editionDate": current.date().isoformat(),
            }
            conn.execute(
                "INSERT INTO receipts(receipt_id, grant_id, batch_digest, idempotency_key, edition_number, applied_at, result_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    receipt_id,
                    proposal_id,
                    digest,
                    row["idempotency_key"],
                    edition_seq,
                    _iso(current),
                    canonical_json(receipt_result),
                ),
            )
            conn.execute(
                "UPDATE write_grants SET status='consumed', consumed_at=?, receipt_id=? WHERE grant_id=? AND status='pending'",
                (_iso(current), receipt_id, proposal_id),
            )
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        receipt_row = conn.execute("SELECT * FROM receipts WHERE receipt_id=?", (receipt_id,)).fetchone()
        out = _receipt_dict(receipt_row)
        out["replayed"] = False
        return out
    finally:
        conn.close()


def deny_proposal(db_path: str | Path, proposal_id: str, *, note: str | None = None) -> dict[str, Any]:
    conn = store.connect(_require_db_file(db_path))
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM write_grants WHERE grant_id=?", (proposal_id,)).fetchone()
            if row is None:
                raise _err("E_PROPOSAL_NOT_FOUND", "proposal not found", details={"proposalId": proposal_id})
            if row["status"] == "consumed":
                raise _err(
                    "E_PROPOSAL_ALREADY_CONSUMED",
                    "proposal was already approved and applied",
                    details={"proposalId": proposal_id, "receiptId": row["receipt_id"]},
                )
            if row["status"] == "revoked":
                conn.execute("ROLLBACK")
                return {"ok": True, "proposalId": proposal_id, "status": "revoked", "replayed": True}
            if row["status"] == "expired":
                raise _err("E_PROPOSAL_EXPIRED", "proposal expired", details={"proposalId": proposal_id})
            conn.execute(
                "UPDATE write_grants SET status='revoked', consumed_at=NULL, receipt_id=NULL WHERE grant_id=? AND status='pending'",
                (proposal_id,),
            )
            conn.execute("COMMIT")
            return {"ok": True, "proposalId": proposal_id, "status": "revoked", "replayed": False, "note": note}
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    finally:
        conn.close()


def apply_approval_decision(
    db_path: str | Path,
    proposal_id: str,
    *,
    approval_id: str,
    channel: str = "desktop-form",
    operation_indexes: list[int] | None = None,
    now: _dt.datetime | None = None,
    backup_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Apply whole or validated selective batch and consume the original grant atomically."""
    current = _now(now)
    db = _require_db_file(db_path)
    conn = store.connect(db)
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            session_row = conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone()
            if session_row is None or session_row["proposal_id"] != proposal_id:
                raise _err("E_APPROVAL_NOT_FOUND", "approval session not found", details={"approvalId": approval_id})
            if session_row["status"] in ("cancelled", "expired", "invalidated", "denied", "superseded"):
                raise _err("E_APPROVAL_INVALID_STATE", "approval session is not actionable", details={"status": session_row["status"]})
            row = conn.execute("SELECT * FROM write_grants WHERE grant_id=?", (proposal_id,)).fetchone()
            if row is None:
                raise _err("E_PROPOSAL_NOT_FOUND", "proposal not found", details={"proposalId": proposal_id})
            if row["status"] == "consumed":
                link = conn.execute("SELECT * FROM approval_receipts WHERE approval_id=?", (approval_id,)).fetchone()
                if link is not None and row["receipt_id"] == link["receipt_id"]:
                    receipt_row = conn.execute("SELECT * FROM receipts WHERE receipt_id=?", (row["receipt_id"],)).fetchone()
                    conn.execute("ROLLBACK")
                    out = _receipt_dict(receipt_row)
                    out["replayed"] = True
                    return out
                conn.execute("UPDATE approval_sessions SET status='superseded', updated_at=? WHERE approval_id=?", (_iso(current), approval_id))
                conn.execute("COMMIT")
                raise _err("E_APPROVAL_STALE", "proposal was already consumed by another channel", details={"proposalId": proposal_id, "receiptId": row["receipt_id"]})
            if row["status"] == "revoked":
                raise _err("E_PROPOSAL_NOT_PENDING", "proposal was denied", details={"proposalId": proposal_id, "status": "revoked"})
            if row["status"] == "expired" or (row["status"] == "pending" and _parse_iso(row["expires_at"]) <= current):
                conn.execute("UPDATE write_grants SET status='expired' WHERE grant_id=? AND status='pending'", (proposal_id,))
                conn.execute("UPDATE approval_sessions SET status='expired', updated_at=? WHERE approval_id=?", (_iso(current), approval_id))
                conn.execute("COMMIT")
                raise _err("E_PROPOSAL_EXPIRED", "proposal expired", details={"proposalId": proposal_id})
            if row["batch_digest"] != session_row["batch_digest"]:
                raise _err("E_APPROVAL_STALE", "approval session digest does not match proposal")
            payload = _read_payload(row["payload_json"])
            digest = content_hash(payload)
            if digest != row["batch_digest"]:
                raise _err("E_PROPOSAL_TAMPERED", "stored proposal payload does not match its digest", details={"proposalId": proposal_id})
            operations = payload.get("operations") or []
            if operation_indexes is None:
                applied_payload = payload
                applied_digest = digest
                applied_indexes = list(range(len(operations)))
                applied_key = row["idempotency_key"]
            else:
                indexes = sorted(set(int(i) for i in operation_indexes))
                if not indexes or any(i < 0 or i >= len(operations) for i in indexes):
                    raise _err("E_APPROVAL_SUBSET", "invalid selective operation indexes", details={"indexes": indexes})
                applied_payload = copy.deepcopy(payload)
                applied_payload["operations"] = [copy.deepcopy(operations[i]) for i in indexes]
                shape_errors = validate_proposal_shape(applied_payload)
                if shape_errors:
                    raise _err("E_APPROVAL_SUBSET", "selected operations do not form a valid batch", details={"errors": shape_errors})
                applied_digest = content_hash(applied_payload)
                applied_indexes = indexes
                applied_key = str(payload["idempotencyKey"]) + ":subset:" + applied_digest[:16]
            try:
                doc, revisions, op_results = _simulate_proposal(conn, applied_payload, now=current, include_edition_row=True)
            except EngineError as exc:
                raise _err(
                    "E_APPROVAL_DEPENDENCY_UNSATISFIED",
                    "selected operations are incomplete or have unsatisfied dependencies",
                    details={"cause": exc.code, "message": exc.message, "indexes": applied_indexes},
                ) from exc
            backup_path = _backup_for_approval(db, proposal_id, applied_digest, backup_dir)
            _replace_all(conn, doc, revisions)
            check = store._validate_connection(conn)
            if not check.get("ok", False):
                raise _err("E_PERSIST_VALIDATION", "post-apply validation failed", details={"errors": check.get("errors", [])})
            edition_seq = int(conn.execute("SELECT max(seq) FROM edition_trail").fetchone()[0])
            receipt_id = _receipt_id(proposal_id, applied_digest)
            receipt_result = {
                "summary": applied_payload["summary"],
                "kind": applied_payload["kind"],
                "operations": op_results,
                "decisionChannel": channel,
                "backup": str(backup_path),
                "editionDate": current.date().isoformat(),
                "originalProposalId": proposal_id,
                "originalBatchDigest": digest,
                "appliedBatchDigest": applied_digest,
                "appliedOperationIndexes": applied_indexes,
                "selective": operation_indexes is not None,
            }
            conn.execute(
                "INSERT INTO receipts(receipt_id, grant_id, batch_digest, idempotency_key, edition_number, applied_at, result_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (receipt_id, proposal_id, applied_digest, applied_key, edition_seq, _iso(current), canonical_json(receipt_result)),
            )
            conn.execute(
                "UPDATE write_grants SET status='consumed', consumed_at=?, receipt_id=? WHERE grant_id=? AND status='pending'",
                (_iso(current), receipt_id, proposal_id),
            )
            conn.execute(
                "UPDATE approval_sessions SET status='applied', receipt_id=?, updated_at=? WHERE approval_id=?",
                (receipt_id, _iso(current), approval_id),
            )
            conn.execute(
                "INSERT INTO approval_receipts(approval_id, proposal_id, original_digest, applied_digest, applied_operation_indexes_json, receipt_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (approval_id, proposal_id, digest, applied_digest, canonical_json(applied_indexes), receipt_id, _iso(current)),
            )
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        receipt_row = conn.execute("SELECT * FROM receipts WHERE receipt_id=?", (receipt_id,)).fetchone()
        out = _receipt_dict(receipt_row)
        out["replayed"] = False
        return out
    finally:
        conn.close()
