"""SQLite-backed V3 knowledge store (V3-1).

This module implements the deterministic foundation only:

* versioned SQLite schema and migrations;
* lossless import of the V2 JSON cache;
* deterministic JSON export (full document, category, single entry);
* read-only search/get/info services used by the future thin plugin;
* structural validation and integrity checks.

No agent write path, grant consumption or OpenCode plugin tool is implemented
in this phase. The future grant/receipt tables live in the same database so
that V3-2 can consume a grant, mutate entries, append the Edition Trail and
write the receipt in one SQLite transaction.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..errors import EngineError
from ..jsonutil import StrictJSONError, loads_strict
from ..validation import validate_cache_document
from . import V3_SCHEMA_VERSION
from .canonical import canonical_json, content_hash, sha256_text
from .schema import MIGRATIONS, pending_migrations

DB_FILENAME = "knowledge.sqlite"
DEFAULT_SNIPPET_CHARS = 240
DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 100
FTS_TABLE = "entries_fts"


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _loads(text: str) -> Any:
    return json.loads(text)


def _quote_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _db_error(code: str, message: str, **details: Any) -> EngineError:
    return EngineError(code, message, details=details)


def _remove_db_files(path: Path) -> None:
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm"), Path(str(path) + "-journal")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def connect(db_path: str | Path, *, readonly: bool = False) -> sqlite3.Connection:
    """Open a V3 knowledge database.

    Read-only connections never create the file. Writable connections enable
    foreign keys and a busy timeout. WAL is enabled lazily by callers that
    mutate the database (``import_cache_json`` / migrations).
    """
    path = Path(db_path)
    if readonly:
        if not path.is_file():
            raise _db_error("E_KNOWLEDGE_DB_NOT_FOUND", f"knowledge database not found: {path}", path=str(path))
        uri = path.resolve().as_uri() + "?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True)
        except sqlite3.Error as exc:
            raise _db_error("E_KNOWLEDGE_DB_OPEN", f"cannot open knowledge database: {exc}", path=str(path)) from exc
    else:
        if path.exists() and path.is_dir():
            raise _db_error("E_KNOWLEDGE_DB_PATH", "knowledge database path is a directory", path=str(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = sqlite3.connect(str(path))
        except sqlite3.Error as exc:
            raise _db_error("E_KNOWLEDGE_DB_OPEN", f"cannot open knowledge database: {exc}", path=str(path)) from exc
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        if not readonly:
            conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error as exc:
        conn.close()
        raise _db_error("E_KNOWLEDGE_DB_PRAGMA", f"cannot configure knowledge database: {exc}", path=str(path)) from exc
    return conn


def _applied_migrations(conn: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not exists:
        return {}
    rows = conn.execute("SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version").fetchall()
    return {int(row["version"]): row for row in rows}


def _db_file_for_connection(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if int(row[0]) == 0:
            raw = row[2]
            if raw:
                return Path(raw)
            return None
    return None


def backup_database(db_path: str | Path, output_path: str | Path | None = None) -> str:
    """Create a consistent SQLite backup (online backup API) of a knowledge DB."""
    source = Path(db_path)
    if not source.is_file():
        raise _db_error("E_KNOWLEDGE_DB_NOT_FOUND", f"knowledge database not found: {source}", path=str(source))
    if output_path is None:
        stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = source.with_name(source.name + ".backup-" + stamp)
    else:
        target = Path(output_path)
    if target.resolve(strict=False) == source.resolve(strict=False):
        raise _db_error("E_KNOWLEDGE_BACKUP", "backup target must differ from the source database", path=str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    src_conn = connect(source, readonly=True)
    dst_conn: sqlite3.Connection | None = None
    try:
        if target.exists():
            target.unlink()
        dst_conn = sqlite3.connect(str(target))
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except sqlite3.Error as exc:
        raise _db_error("E_KNOWLEDGE_BACKUP", f"database backup failed: {exc}", path=str(target)) from exc
    finally:
        if dst_conn is not None:
            dst_conn.close()
        src_conn.close()
    return str(target)


def restore_database(backup_path: str | Path, db_path: str | Path) -> dict[str, Any]:
    """Restore a knowledge DB from a previously verified SQLite backup.

    The caller is responsible for stopping sessions; the replacement is done
    with an atomic file swap and stale WAL/SHM sidecars are removed.
    """
    backup = Path(backup_path)
    target = Path(db_path)
    if not backup.is_file():
        raise _db_error("E_KNOWLEDGE_RESTORE", f"backup not found: {backup}", path=str(backup))
    check_conn = connect(backup, readonly=True)
    try:
        integrity = [r[0] for r in check_conn.execute("PRAGMA integrity_check").fetchall()]
        if integrity != ["ok"]:
            raise _db_error("E_KNOWLEDGE_RESTORE", "backup integrity check failed", backup=str(backup), result=integrity)
    finally:
        check_conn.close()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".restore-tmp")
    try:
        tmp.write_bytes(backup.read_bytes())
        os.replace(tmp, target)
        for suffix in ("-wal", "-shm", "-journal"):
            side = Path(str(target) + suffix)
            try:
                side.unlink()
            except FileNotFoundError:
                pass
    except OSError as exc:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        raise _db_error("E_KNOWLEDGE_RESTORE", f"database restore failed: {exc}", backup=str(backup), path=str(target)) from exc
    return {"ok": True, "restored": str(target), "backup": str(backup)}


def ensure_schema(conn: sqlite3.Connection) -> int:
    """Create/upgrade the schema transactionally and verify checksums."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    applied = _applied_migrations(conn)
    latest = max((m[0] for m in MIGRATIONS), default=0)
    if applied and max(applied) > latest:
        raise _db_error(
            "E_KNOWLEDGE_SCHEMA_NEWER",
            f"database schema version {max(applied)} is newer than supported {latest}",
            databaseVersion=max(applied),
            supportedVersion=latest,
        )
    for row in applied.values():
        migration = next((m for m in MIGRATIONS if m[0] == int(row["version"])), None)
        if migration is None:
            raise _db_error(
                "E_KNOWLEDGE_SCHEMA_UNKNOWN",
                f"unknown applied migration version {row['version']}",
                version=int(row["version"]),
            )
        if row["checksum"] != migration[2]:
            raise _db_error(
                "E_KNOWLEDGE_SCHEMA_CHECKSUM",
                f"migration checksum mismatch for version {row['version']}",
                version=int(row["version"]),
                expected=migration[2],
                actual=row["checksum"],
            )
    pending = pending_migrations(applied)
    if pending and applied:
        db_file = _db_file_for_connection(conn)
        if db_file is not None and db_file.is_file():
            backup_path = db_file.with_name(db_file.name + f".pre-migration-v{pending[0][0]}.bak")
            backup_database(db_file, backup_path)
    for version, name, checksum, sql in pending:
        script = (
            "BEGIN IMMEDIATE;\n"
            + sql
            + "\nINSERT INTO schema_migrations(version, name, checksum, applied_at) VALUES ("
            + str(int(version))
            + ", '"
            + name.replace("'", "''")
            + "', '"
            + checksum
            + "', '"
            + _utc_now().replace("'", "''")
            + "');\nCOMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise _db_error(
                "E_KNOWLEDGE_MIGRATION_FAILED",
                f"schema migration {version} ({name}) failed: {exc}",
                version=int(version),
            ) from exc
    conn.execute(f"PRAGMA user_version = {schema_version(conn)}")
    return schema_version(conn)


def schema_version(conn: sqlite3.Connection) -> int:
    applied = _applied_migrations(conn)
    return max(applied) if applied else 0


def _require_readable_schema(conn: sqlite3.Connection) -> None:
    applied = _applied_migrations(conn)
    if not applied:
        raise _db_error("E_KNOWLEDGE_SCHEMA", "knowledge database has no schema migrations")
    latest = max(m[0] for m in MIGRATIONS)
    if max(applied) > latest:
        raise _db_error(
            "E_KNOWLEDGE_SCHEMA_NEWER",
            f"database schema version {max(applied)} is newer than supported {latest}",
            databaseVersion=max(applied),
            supportedVersion=latest,
        )


# ---------------------------------------------------------------------------
# FTS5 helpers


def fts_table_exists(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (FTS_TABLE,)
    ).fetchone()
    return row is not None


def fts_available(conn: sqlite3.Connection) -> bool:
    """Return True when FTS5 is usable and the shadow table exists."""
    if not fts_table_exists(conn):
        return False
    try:
        conn.execute("SELECT count(*) FROM " + FTS_TABLE).fetchone()
        return True
    except sqlite3.Error:
        return False


def setup_fts(conn: sqlite3.Connection) -> bool:
    if fts_table_exists(conn):
        return True
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE " + FTS_TABLE + " USING fts5("
            "entry_id UNINDEXED, title, claim, tags, sources, status_values, "
            "tokenize='unicode61 remove_diacritics 2')"
        )
        return True
    except sqlite3.OperationalError:
        return False


def rebuild_fts(conn: sqlite3.Connection) -> bool:
    if not setup_fts(conn):
        return False
    conn.execute("DELETE FROM " + FTS_TABLE)
    rows = conn.execute("SELECT id, title, claim FROM entries ORDER BY category_number, ordinal, id").fetchall()
    for row in rows:
        entry_id = row["id"]
        tags = [r["tag"] for r in conn.execute("SELECT tag FROM entry_tags WHERE entry_id=? ORDER BY ordinal", (entry_id,))]
        sources = [r["text"] for r in conn.execute("SELECT text FROM entry_sources WHERE entry_id=? ORDER BY ordinal", (entry_id,))]
        statuses = [r["value"] for r in conn.execute("SELECT value FROM entry_status_values WHERE entry_id=? ORDER BY ordinal", (entry_id,))]
        conn.execute(
            "INSERT INTO " + FTS_TABLE + "(entry_id, title, claim, tags, sources, status_values) VALUES (?, ?, ?, ?, ?, ?)",
            (entry_id, row["title"], row["claim"], " ".join(tags), " ".join(sources), " ".join(statuses)),
        )
    return True


# ---------------------------------------------------------------------------
# Validation helpers


def _category_metadata_hash(number: Any, title: Any, reserved: Any) -> str:
    return content_hash({"number": number, "title": title, "reserved": reserved})


def _entry_row_values(entry: Mapping[str, Any]) -> dict[str, Any]:
    updated = entry.get("updated")
    updated_json = None if updated is None else _dumps(updated)
    status = entry.get("status")
    return {
        "id": entry.get("id"),
        "title": entry.get("title"),
        "kind": entry.get("kind"),
        "claim": entry.get("claim"),
        "status": status,
        "confidence": entry.get("confidence"),
        "user": entry.get("user"),
        "added": entry.get("added"),
        "updated_json": updated_json,
        "resolved": entry.get("resolved"),
        "notes": entry.get("_notes"),
    }


def _insert_document(conn: sqlite3.Connection, data: Mapping[str, Any], source_sha256: str) -> dict[str, int]:
    categories = data.get("categories")
    trail = data.get("editionTrail")
    if not isinstance(categories, list) or not isinstance(trail, dict):
        raise _db_error("E_KNOWLEDGE_IMPORT_INVALID", "validated cache document is missing categories or editionTrail")

    document_keys = list(data.keys())
    envelope = {k: v for k, v in data.items() if k not in ("categories", "editionTrail")}
    trail_keys = list(trail.keys())
    trail_header = {k: v for k, v in trail.items() if k != "rows"}
    meta = {
        "document.keys": _dumps(document_keys),
        "document.envelope": _dumps(envelope),
        "editionTrail.keys": _dumps(trail_keys),
        "editionTrail.header": _dumps(trail_header),
        "import.source_sha256": source_sha256,
        "import.format": "json-v2",
    }
    for key, value in meta.items():
        conn.execute("INSERT INTO meta(key, value_json) VALUES (?, ?)", (key, value))

    total_entries = 0
    total_cross = 0
    pending_related: list[tuple[str, int, str, str, str]] = []
    pending_supersedes: list[tuple[str, int, str]] = []
    pending_cross: list[tuple[int, int, str, str]] = []
    for cat_index, cat in enumerate(categories):
        number = cat.get("number")
        title = cat.get("title")
        reserved = cat.get("reserved")
        reserved_present = 1 if "reserved" in cat else 0
        conn.execute(
            "INSERT INTO categories(number, title, reserved, reserved_present, ordinal, content_hash) VALUES (?, ?, ?, ?, ?, ?)",
            (number, title, reserved, reserved_present, cat_index, _category_metadata_hash(number, title, reserved)),
        )
        entries = cat.get("entries", [])
        for entry_index, entry in enumerate(entries):
            total_entries += 1
            values = _entry_row_values(entry)
            raw_json = _dumps(entry)
            conn.execute(
                "INSERT INTO entries(id, category_number, ordinal, title, kind, claim, status, confidence, user, added, "
                "updated_json, resolved, notes, revision, content_hash, raw_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (
                    values["id"], number, entry_index, values["title"], values["kind"], values["claim"], values["status"],
                    values["confidence"], values["user"], values["added"], values["updated_json"], values["resolved"],
                    values["notes"], content_hash(entry), raw_json,
                ),
            )
            for i, value in enumerate(entry.get("statusValues") or []):
                conn.execute(
                    "INSERT INTO entry_status_values(entry_id, ordinal, value) VALUES (?, ?, ?)",
                    (values["id"], i, value),
                )
            for i, source in enumerate(entry.get("sources") or []):
                conn.execute(
                    "INSERT INTO entry_sources(entry_id, ordinal, text) VALUES (?, ?, ?)",
                    (values["id"], i, source),
                )
            for i, tag in enumerate(entry.get("tags") or []):
                conn.execute(
                    "INSERT INTO entry_tags(entry_id, ordinal, tag) VALUES (?, ?, ?)",
                    (values["id"], i, tag),
                )
            for i, related in enumerate(entry.get("related") or []):
                pending_related.append(
                    (values["id"], i, related.get("entryId"), related.get("note", ""), _dumps(related))
                )
            for i, target in enumerate(entry.get("supersedes") or []):
                pending_supersedes.append((values["id"], i, target))
        for i, ref in enumerate(cat.get("crossReferences") or []):
            total_cross += 1
            pending_cross.append((number, i, ref.get("entryId"), ref.get("title")))

    # Relations are inserted only after every entry exists, so foreign keys
    # hold regardless of category ordering.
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
    total_rows = len(rows)
    for index, row in enumerate(rows):
        seq = total_rows - index
        conn.execute(
            "INSERT INTO edition_trail(seq, row_date, summary, raw_json) VALUES (?, ?, ?, ?)",
            (seq, row.get("date"), row.get("summary"), _dumps(row)),
        )
    return {
        "categories": len(categories),
        "entries": total_entries,
        "crossReferences": total_cross,
        "editionTrailRows": total_rows,
    }


def _row_to_category(conn: sqlite3.Connection, row: sqlite3.Row, *, include_entries: bool = True) -> dict[str, Any]:
    category: dict[str, Any] = {
        "number": row["number"],
        "title": row["title"],
        "reserved": row["reserved"],
    }
    if include_entries:
        entries = conn.execute(
            "SELECT raw_json FROM entries WHERE category_number=? ORDER BY ordinal, id", (row["number"],)
        ).fetchall()
        category["entries"] = [_loads(r["raw_json"]) for r in entries]
    cross = conn.execute(
        "SELECT title, entry_id FROM category_cross_references WHERE category_number=? ORDER BY ordinal",
        (row["number"],),
    ).fetchall()
    category["crossReferences"] = [{"title": r["title"], "entryId": r["entry_id"]} for r in cross]
    return category


def _edition_trail(conn: sqlite3.Connection) -> dict[str, Any]:
    keys = _loads(conn.execute("SELECT value_json FROM meta WHERE key='editionTrail.keys'").fetchone()["value_json"])
    header = _loads(conn.execute("SELECT value_json FROM meta WHERE key='editionTrail.header'").fetchone()["value_json"])
    rows = conn.execute("SELECT raw_json FROM edition_trail ORDER BY seq DESC").fetchall()
    result: dict[str, Any] = {}
    for key in keys:
        if key == "rows":
            result["rows"] = [_loads(r["raw_json"]) for r in rows]
        elif key in header:
            result[key] = header[key]
    for key, value in header.items():
        if key not in result:
            result[key] = value
    if "rows" not in result:
        result["rows"] = [_loads(r["raw_json"]) for r in rows]
    return result


def export_document(conn: sqlite3.Connection) -> dict[str, Any]:
    """Reconstruct the complete V2-compatible cache document from SQLite."""
    _require_readable_schema(conn)
    row = conn.execute("SELECT value_json FROM meta WHERE key='document.envelope'").fetchone()
    keys_row = conn.execute("SELECT value_json FROM meta WHERE key='document.keys'").fetchone()
    if row is None or keys_row is None:
        raise _db_error("E_KNOWLEDGE_EXPORT", "knowledge database is missing document metadata")
    envelope = _loads(row["value_json"])
    keys = _loads(keys_row["value_json"])
    categories_rows = conn.execute("SELECT * FROM categories ORDER BY ordinal").fetchall()
    categories = [_row_to_category(conn, cat) for cat in categories_rows]
    trail = _edition_trail(conn)
    result: dict[str, Any] = {}
    for key in keys:
        if key == "categories":
            result[key] = categories
        elif key == "editionTrail":
            result[key] = trail
        elif key in envelope:
            result[key] = envelope[key]
    for key, value in envelope.items():
        if key not in result:
            result[key] = value
    if "categories" not in result:
        result["categories"] = categories
    if "editionTrail" not in result:
        result["editionTrail"] = trail
    return result


def export_category(conn: sqlite3.Connection, category: int | str) -> dict[str, Any]:
    row = _find_category(conn, category)
    if row is None:
        raise _db_error("E_KNOWLEDGE_CATEGORY_NOT_FOUND", f"category not found: {category}", category=category)
    doc = export_document(conn)
    return {
        "formatVersion": doc.get("formatVersion"),
        "exportKind": "category",
        "source": {"title": doc.get("title"), "editionTrail": doc.get("editionTrail")},
        "category": _row_to_category(conn, row),
    }


def export_entry(conn: sqlite3.Connection, entry_id: str) -> dict[str, Any]:
    _require_readable_schema(conn)
    row = conn.execute(
        "SELECT e.*, c.title AS category_title, c.reserved AS category_reserved "
        "FROM entries e JOIN categories c ON c.number=e.category_number WHERE e.id=?",
        (entry_id,),
    ).fetchone()
    if row is None:
        raise _db_error("E_KNOWLEDGE_ENTRY_NOT_FOUND", f"entry not found: {entry_id}", entryId=entry_id)
    return {
        "formatVersion": 2,
        "exportKind": "entry",
        "category": {
            "number": row["category_number"],
            "title": row["category_title"],
            "reserved": row["category_reserved"],
        },
        "revision": row["revision"],
        "entry": _loads(row["raw_json"]),
    }


# ---------------------------------------------------------------------------
# Validation


def _validate_connection(conn: sqlite3.Connection) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}

    integrity_rows = conn.execute("PRAGMA integrity_check").fetchall()
    integrity = [r[0] for r in integrity_rows]
    checks["integrity_check"] = integrity
    if integrity != ["ok"]:
        errors.append({"code": "E_KNOWLEDGE_INTEGRITY", "message": "SQLite integrity_check failed", "details": {"result": integrity}})

    fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
    checks["foreign_key_violations"] = len(fk_rows)
    if fk_rows:
        errors.append(
            {
                "code": "E_KNOWLEDGE_FOREIGN_KEY",
                "message": "foreign key violations detected",
                "details": {"count": len(fk_rows)},
            }
        )

    try:
        document = export_document(conn)
    except EngineError as exc:
        errors.append({"code": exc.code, "message": exc.message, "details": exc.details})
        document = None
    if document is not None:
        report = validate_cache_document(document)
        if not report.get("ok", False):
            errors.extend(report.get("errors", []))
        checks["document_valid"] = bool(report.get("ok", False))

        # Verify stored entry hashes and extracted columns against raw_json.
        for row in conn.execute("SELECT id, title, category_number, content_hash, raw_json, revision FROM entries ORDER BY id"):
            raw = _loads(row["raw_json"])
            actual_hash = content_hash(raw)
            if actual_hash != row["content_hash"]:
                errors.append(
                    {
                        "code": "E_KNOWLEDGE_CONTENT_HASH",
                        "message": "entry content hash mismatch",
                        "details": {"entryId": row["id"], "expected": row["content_hash"], "actual": actual_hash},
                    }
                )
            if raw.get("id") != row["id"] or raw.get("title") != row["title"]:
                errors.append(
                    {
                        "code": "E_KNOWLEDGE_ENTRY_METADATA",
                        "message": "entry row metadata does not match raw_json",
                        "details": {"entryId": row["id"]},
                    }
                )
            if int(row["revision"]) < 1:
                errors.append({"code": "E_KNOWLEDGE_REVISION", "message": "entry revision must be >= 1", "details": {"entryId": row["id"]}})
        for row in conn.execute("SELECT number, title, reserved, content_hash FROM categories ORDER BY number"):
            expected = _category_metadata_hash(row["number"], row["title"], row["reserved"])
            if expected != row["content_hash"]:
                errors.append(
                    {
                        "code": "E_KNOWLEDGE_CATEGORY_HASH",
                        "message": "category metadata hash mismatch",
                        "details": {"categoryNumber": row["number"]},
                    }
                )

    if fts_table_exists(conn):
        try:
            entry_count = int(conn.execute("SELECT count(*) FROM entries").fetchone()[0])
            fts_count = int(conn.execute("SELECT count(*) FROM " + FTS_TABLE).fetchone()[0])
            checks["fts_rows"] = fts_count
            if fts_count != entry_count:
                errors.append(
                    {
                        "code": "E_KNOWLEDGE_FTS_COUNT",
                        "message": "FTS index row count does not match entries",
                        "details": {"entries": entry_count, "fts": fts_count},
                    }
                )
        except sqlite3.Error as exc:
            errors.append({"code": "E_KNOWLEDGE_FTS", "message": f"FTS index error: {exc}"})

    counts = {}
    if document is not None:
        counts = _counts_from_connection(conn)
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": [],
        "counts": counts,
        "checks": checks,
    }


def _counts_from_connection(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        "categories": int(conn.execute("SELECT count(*) FROM categories").fetchone()[0]),
        "entries": int(conn.execute("SELECT count(*) FROM entries").fetchone()[0]),
        "crossReferences": int(conn.execute("SELECT count(*) FROM category_cross_references").fetchone()[0]),
        "related": int(conn.execute("SELECT count(*) FROM entry_related").fetchone()[0]),
        "supersedes": int(conn.execute("SELECT count(*) FROM entry_supersedes").fetchone()[0]),
        "editionTrailRows": int(conn.execute("SELECT count(*) FROM edition_trail").fetchone()[0]),
    }


# ---------------------------------------------------------------------------
# Import / export public services


def _read_source_json(json_path: str | Path) -> tuple[bytes, Any]:
    path = Path(json_path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise _db_error("E_KNOWLEDGE_IMPORT_READ", f"source cache not found: {path}", path=str(path)) from exc
    except OSError as exc:
        raise _db_error("E_KNOWLEDGE_IMPORT_READ", f"cannot read source cache: {exc}", path=str(path)) from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _db_error("E_KNOWLEDGE_IMPORT_INVALID_JSON", "source cache is not valid UTF-8", path=str(path), reason=str(exc)) from exc
    try:
        data = loads_strict(text)
    except json.JSONDecodeError as exc:
        raise _db_error(
            "E_KNOWLEDGE_IMPORT_INVALID_JSON",
            f"source cache is not valid JSON: {exc.msg}",
            path=str(path),
            line=exc.lineno,
            column=exc.colno,
        ) from exc
    except StrictJSONError as exc:
        raise _db_error("E_KNOWLEDGE_IMPORT_INVALID_JSON", f"source cache is not valid JSON: {exc}", path=str(path)) from exc
    return raw, data


def import_cache_json(json_path: str | Path, db_path: str | Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Validate a V2 cache JSON and import it losslessly into a new SQLite DB."""
    raw, data = _read_source_json(json_path)
    source_hash_bytes = hashlib.sha256(raw).hexdigest()
    report = validate_cache_document(data)
    if not report.get("ok", False):
        raise _db_error(
            "E_KNOWLEDGE_IMPORT_INVALID",
            "source cache failed V2 validation",
            errors=report.get("errors", []),
            warnings=report.get("warnings", []),
        )
    categories = data.get("categories") if isinstance(data, dict) else []
    entries = sum(len(c.get("entries", [])) for c in categories if isinstance(c, dict))
    cross = sum(len(c.get("crossReferences", [])) for c in categories if isinstance(c, dict))
    trail = data.get("editionTrail", {}).get("rows", []) if isinstance(data, dict) else []
    counts = {
        "categories": len(categories),
        "entries": entries,
        "crossReferences": cross,
        "editionTrailRows": len(trail),
    }
    if dry_run:
        return {
            "ok": True,
            "dryRun": True,
            "source": str(Path(json_path)),
            "database": str(Path(db_path)),
            "sourceSha256": source_hash_bytes,
            "counts": counts,
        }
    db = Path(db_path)
    if db.exists() and db.stat().st_size > 0:
        raise _db_error("E_KNOWLEDGE_DB_EXISTS", f"target database already exists and is not empty: {db}", path=str(db))
    existed = db.exists()
    conn: sqlite3.Connection | None = None
    try:
        conn = connect(db)
        ensure_schema(conn)
        setup_fts(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            _insert_document(conn, data, source_hash_bytes)
            setup_fts(conn)
            rebuild_fts(conn)
            validation = _validate_connection(conn)
            if not validation["ok"]:
                raise _db_error(
                    "E_KNOWLEDGE_IMPORT_INVALID",
                    "imported knowledge database failed post-import validation",
                    errors=validation["errors"],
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
            "dryRun": False,
            "source": str(Path(json_path)),
            "database": str(db),
            "sourceSha256": source_hash_bytes,
            "counts": _counts_from_connection(conn),
            "schemaVersion": schema_version(conn),
            "ftsAvailable": fts_available(conn),
        }
    except Exception:
        if conn is not None:
            conn.close()
            conn = None
        if not existed:
            _remove_db_files(db)
        raise
    finally:
        if conn is not None:
            conn.close()


def validate_database(db_path: str | Path) -> dict[str, Any]:
    conn = connect(db_path, readonly=True)
    try:
        applied = _applied_migrations(conn)
        if not applied:
            raise _db_error("E_KNOWLEDGE_SCHEMA", "knowledge database has no schema migrations", path=str(db_path))
        latest = max(m[0] for m in MIGRATIONS)
        if max(applied) > latest:
            raise _db_error(
                "E_KNOWLEDGE_SCHEMA_NEWER",
                f"database schema version {max(applied)} is newer than supported {latest}",
                databaseVersion=max(applied),
                supportedVersion=latest,
            )
        for row in applied.values():
            migration = next((m for m in MIGRATIONS if m[0] == int(row["version"])), None)
            if migration is None:
                raise _db_error(
                    "E_KNOWLEDGE_SCHEMA_UNKNOWN",
                    f"unknown applied migration version {row['version']}",
                    version=int(row["version"]),
                )
            if row["checksum"] != migration[2]:
                raise _db_error(
                    "E_KNOWLEDGE_SCHEMA_CHECKSUM",
                    f"migration checksum mismatch for version {row['version']}",
                    version=int(row["version"]),
                    expected=migration[2],
                    actual=row["checksum"],
                )
        result = _validate_connection(conn)
        result["schemaVersion"] = max(applied)
        result["database"] = str(Path(db_path))
        return result
    finally:
        conn.close()


def export_db(db_path: str | Path, *, kind: str = "all", category: int | str | None = None, entry_id: str | None = None) -> dict[str, Any]:
    conn = connect(db_path, readonly=True)
    try:
        if kind == "all":
            return export_document(conn)
        if kind == "category":
            if category is None:
                raise _db_error("E_KNOWLEDGE_EXPORT", "category export requires a category number or title")
            return export_category(conn, category)
        if kind == "entry":
            if not entry_id:
                raise _db_error("E_KNOWLEDGE_EXPORT", "entry export requires an entry id")
            return export_entry(conn, entry_id)
        raise _db_error("E_KNOWLEDGE_EXPORT", f"unsupported export kind: {kind}")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Read-only services


def _find_category(conn: sqlite3.Connection, category: int | str) -> sqlite3.Row | None:
    if isinstance(category, int):
        return conn.execute("SELECT * FROM categories WHERE number=?", (category,)).fetchone()
    raw = str(category).strip()
    if raw.isdigit():
        return conn.execute("SELECT * FROM categories WHERE number=?", (int(raw),)).fetchone()
    return conn.execute("SELECT * FROM categories WHERE lower(title)=lower(?)", (raw,)).fetchone()


def _like_escape(value: str) -> str:
    return "%" + value.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _fts_query(tokens: list[str]) -> str:
    return " AND ".join('"' + token.replace('"', '""') + '"' for token in tokens)


def _snippet(text: str, limit: int) -> str:
    collapsed = " ".join(str(text).split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit].rstrip() + "…"


def search_entries(
    conn: sqlite3.Connection,
    *,
    query: str = "",
    category: int | str | None = None,
    tag: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
    offset: int = 0,
    snippet_chars: int = DEFAULT_SNIPPET_CHARS,
    force_fallback: bool = False,
) -> dict[str, Any]:
    """Deterministic candidate lookup; a candidate is never a semantic verdict."""
    _require_readable_schema(conn)
    limit = max(1, min(int(limit), MAX_SEARCH_LIMIT))
    offset = max(0, int(offset))
    snippet_chars = max(1, min(int(snippet_chars), 4000))
    tokens = [t for t in str(query or "").split() if t]

    filters: list[str] = []
    params: list[Any] = []
    if category is not None:
        cat = _find_category(conn, category)
        if cat is None:
            return {
                "ok": True,
                "query": query,
                "filters": {"category": category, "tag": tag, "status": status, "kind": kind},
                "total": 0,
                "limit": limit,
                "offset": offset,
                "results": [],
            }
        filters.append("e.category_number = ?")
        params.append(int(cat["number"]))
    if tag is not None:
        filters.append("EXISTS (SELECT 1 FROM entry_tags t WHERE t.entry_id=e.id AND lower(t.tag)=lower(?))")
        params.append(str(tag))
    if status is not None:
        filters.append("EXISTS (SELECT 1 FROM entry_status_values sv WHERE sv.entry_id=e.id AND sv.value=?)")
        params.append(str(status))
    if kind is not None:
        filters.append("e.kind = ?")
        params.append(str(kind))

    use_fts = bool(tokens) and not force_fallback and fts_available(conn)
    base_from = "FROM entries e JOIN categories c ON c.number=e.category_number"
    where: list[str] = list(filters)
    count_params: list[Any] = []
    row_params: list[Any] = []
    if tokens:
        if use_fts:
            where.insert(0, "e.id IN (SELECT entry_id FROM " + FTS_TABLE + " WHERE " + FTS_TABLE + " MATCH ?)")
            count_params.append(_fts_query(tokens))
            row_params.append(_fts_query(tokens))
        else:
            for token in tokens:
                pattern = _like_escape(token)
                where.append(
                    "("
                    "lower(e.title) LIKE ? ESCAPE '\\' OR lower(e.claim) LIKE ? ESCAPE '\\' "
                    "OR EXISTS (SELECT 1 FROM entry_tags t WHERE t.entry_id=e.id AND lower(t.tag) LIKE ? ESCAPE '\\') "
                    "OR EXISTS (SELECT 1 FROM entry_sources s WHERE s.entry_id=e.id AND lower(s.text) LIKE ? ESCAPE '\\') "
                    "OR EXISTS (SELECT 1 FROM entry_status_values sv WHERE sv.entry_id=e.id AND lower(sv.value) LIKE ? ESCAPE '\\')"
                    ")"
                )
                count_params.extend([pattern] * 5)
                row_params.extend([pattern] * 5)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    count_sql = "SELECT count(*) " + base_from + where_sql
    total = int(conn.execute(count_sql, count_params + params).fetchone()[0])

    if use_fts:
        join_fts = " JOIN " + FTS_TABLE + " ON " + FTS_TABLE + ".entry_id=e.id"
        where_fts = [" " + FTS_TABLE + " MATCH ?"] + filters
        sql = (
            "SELECT e.*, c.title AS category_title, c.reserved AS category_reserved, "
            "bm25(" + FTS_TABLE + ") AS rank "
            + base_from + join_fts + " WHERE " + " AND ".join(where_fts)
            + " ORDER BY rank ASC, c.ordinal ASC, e.ordinal ASC, e.id ASC LIMIT ? OFFSET ?"
        )
        execute_params = row_params + params + [limit, offset]
    else:
        order = "c.ordinal ASC, e.ordinal ASC, e.id ASC"
        sql = (
            "SELECT e.*, c.title AS category_title, c.reserved AS category_reserved "
            + base_from + where_sql + " ORDER BY " + order + " LIMIT ? OFFSET ?"
        )
        execute_params = row_params + params + [limit, offset]
    rows = conn.execute(sql, execute_params).fetchall()
    results = []
    for row in rows:
        statuses = [r["value"] for r in conn.execute(
            "SELECT value FROM entry_status_values WHERE entry_id=? ORDER BY ordinal", (row["id"],)
        )]
        tags = [r["tag"] for r in conn.execute(
            "SELECT tag FROM entry_tags WHERE entry_id=? ORDER BY ordinal", (row["id"],)
        )]
        results.append(
            {
                "id": row["id"],
                "title": row["title"],
                "category": {"number": row["category_number"], "title": row["category_title"]},
                "kind": row["kind"],
                "status": row["status"],
                "statusValues": statuses,
                "confidence": row["confidence"],
                "added": row["added"],
                "revision": row["revision"],
                "tags": tags,
                "snippet": _snippet(row["claim"], snippet_chars),
            }
        )
    return {
        "ok": True,
        "query": query,
        "filters": {"category": category, "tag": tag, "status": status, "kind": kind},
        "total": total,
        "limit": limit,
        "offset": offset,
        "searchMode": "fts5" if use_fts else ("fallback" if tokens else "browse"),
        "results": results,
    }


def get_entry(conn: sqlite3.Connection, entry_id: str) -> dict[str, Any]:
    _require_readable_schema(conn)
    row = conn.execute(
        "SELECT e.*, c.title AS category_title, c.reserved AS category_reserved "
        "FROM entries e JOIN categories c ON c.number=e.category_number WHERE e.id=?",
        (entry_id,),
    ).fetchone()
    if row is None:
        raise _db_error("E_KNOWLEDGE_ENTRY_NOT_FOUND", f"entry not found: {entry_id}", entryId=entry_id)
    referenced_by = conn.execute(
        "SELECT x.category_number, c.title AS category_title, x.title FROM category_cross_references x "
        "JOIN categories c ON c.number=x.category_number WHERE x.entry_id=? ORDER BY c.ordinal, x.ordinal",
        (entry_id,),
    ).fetchall()
    return {
        "ok": True,
        "entry": _loads(row["raw_json"]),
        "revision": row["revision"],
        "contentHash": row["content_hash"],
        "category": {
            "number": row["category_number"],
            "title": row["category_title"],
            "reserved": row["category_reserved"],
        },
        "referencedBy": [
            {"categoryNumber": r["category_number"], "categoryTitle": r["category_title"], "title": r["title"]}
            for r in referenced_by
        ],
    }


def info(conn: sqlite3.Connection, *, database: str | None = None, check_fts: bool = True) -> dict[str, Any]:
    _require_readable_schema(conn)
    envelope_row = conn.execute("SELECT value_json FROM meta WHERE key='document.envelope'").fetchone()
    envelope = _loads(envelope_row["value_json"]) if envelope_row is not None else {}
    quick = [r[0] for r in conn.execute("PRAGMA quick_check").fetchall()]
    fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    result = {
        "ok": True,
        "product": "OpenCode MSFS",
        "phase": "V3-4",
        "schemaVersion": schema_version(conn),
        "formatVersion": envelope.get("formatVersion"),
        "title": envelope.get("title"),
        "created": envelope.get("created"),
        "counts": _counts_from_connection(conn),
        "integrity": {"quickCheck": quick, "foreignKeyViolations": len(fk), "ok": quick == ["ok"] and not fk},
        "ftsAvailable": fts_available(conn) if check_fts else None,
        "grants": int(conn.execute("SELECT count(*) FROM write_grants").fetchone()[0]),
        "receipts": int(conn.execute("SELECT count(*) FROM receipts").fetchone()[0]),
    }
    if database:
        result["database"] = database
    return result


def search_db(db_path: str | Path, **kwargs: Any) -> dict[str, Any]:
    conn = connect(db_path, readonly=True)
    try:
        result = search_entries(conn, **kwargs)
        result["database"] = str(Path(db_path))
        return result
    finally:
        conn.close()


def get_db_entry(db_path: str | Path, entry_id: str) -> dict[str, Any]:
    conn = connect(db_path, readonly=True)
    try:
        result = get_entry(conn, entry_id)
        result["database"] = str(Path(db_path))
        return result
    finally:
        conn.close()


def info_db(db_path: str | Path) -> dict[str, Any]:
    conn = connect(db_path, readonly=True)
    try:
        return info(conn, database=str(Path(db_path)))
    finally:
        conn.close()
