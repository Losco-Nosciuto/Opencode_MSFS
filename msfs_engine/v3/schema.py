"""Versioned SQLite schema for the OpenCode MSFS V3 knowledge store."""

from __future__ import annotations

import hashlib
from typing import Iterable

MIGRATION_1_SQL = """
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

CREATE TABLE categories (
    number INTEGER PRIMARY KEY CHECK (number >= 1),
    title TEXT NOT NULL UNIQUE CHECK (length(trim(title)) > 0),
    reserved TEXT,
    reserved_present INTEGER NOT NULL DEFAULT 0 CHECK (reserved_present IN (0, 1)),
    ordinal INTEGER NOT NULL UNIQUE CHECK (ordinal >= 0),
    content_hash TEXT NOT NULL
);

CREATE TABLE entries (
    id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0),
    category_number INTEGER NOT NULL REFERENCES categories(number) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    kind TEXT NOT NULL,
    claim TEXT NOT NULL,
    status TEXT,
    confidence TEXT,
    user TEXT,
    added TEXT,
    updated_json TEXT,
    resolved TEXT,
    notes TEXT,
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    content_hash TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    UNIQUE (category_number, ordinal)
);

CREATE INDEX idx_entries_category ON entries(category_number);
CREATE INDEX idx_entries_kind ON entries(kind);
CREATE INDEX idx_entries_status ON entries(status);
CREATE INDEX idx_entries_added ON entries(added);

CREATE TABLE entry_status_values (
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    value TEXT NOT NULL CHECK (length(trim(value)) > 0),
    PRIMARY KEY (entry_id, ordinal)
);

CREATE TABLE entry_sources (
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    text TEXT NOT NULL,
    PRIMARY KEY (entry_id, ordinal)
);

CREATE TABLE entry_tags (
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    tag TEXT NOT NULL,
    PRIMARY KEY (entry_id, ordinal)
);

CREATE TABLE entry_related (
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    target_entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE RESTRICT,
    note TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    PRIMARY KEY (entry_id, ordinal)
);

CREATE INDEX idx_entry_related_target ON entry_related(target_entry_id);

CREATE TABLE entry_supersedes (
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    target_entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE RESTRICT,
    PRIMARY KEY (entry_id, ordinal)
);

CREATE INDEX idx_entry_supersedes_target ON entry_supersedes(target_entry_id);

CREATE TABLE category_cross_references (
    category_number INTEGER NOT NULL REFERENCES categories(number) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE RESTRICT,
    title TEXT NOT NULL,
    PRIMARY KEY (category_number, ordinal)
);

CREATE INDEX idx_cross_references_entry ON category_cross_references(entry_id);

CREATE TABLE edition_trail (
    seq INTEGER PRIMARY KEY CHECK (seq >= 1),
    row_date TEXT NOT NULL,
    summary TEXT NOT NULL,
    raw_json TEXT NOT NULL
);

CREATE TABLE write_grants (
    grant_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'consumed', 'revoked', 'expired')),
    batch_digest TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    session_id TEXT,
    agent TEXT,
    consumed_at TEXT,
    receipt_id TEXT,
    CHECK (status <> 'consumed' OR (consumed_at IS NOT NULL AND receipt_id IS NOT NULL)),
    CHECK (status = 'consumed' OR consumed_at IS NULL),
    CHECK (status = 'consumed' OR receipt_id IS NULL)
);

CREATE TABLE receipts (
    receipt_id TEXT PRIMARY KEY,
    grant_id TEXT NOT NULL UNIQUE REFERENCES write_grants(grant_id) ON DELETE RESTRICT,
    batch_digest TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    edition_number INTEGER NOT NULL CHECK (edition_number >= 1),
    applied_at TEXT NOT NULL,
    result_json TEXT NOT NULL
);

CREATE INDEX idx_write_grants_status ON write_grants(status);
CREATE INDEX idx_write_grants_digest ON write_grants(batch_digest);
"""


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


MIGRATIONS: tuple[tuple[int, str, str, str], ...] = (
    (
        1,
        "initial_v3_knowledge_store",
        _checksum(MIGRATION_1_SQL),
        MIGRATION_1_SQL,
    ),
)


def migration_by_version(version: int) -> tuple[int, str, str, str] | None:
    for migration in MIGRATIONS:
        if migration[0] == version:
            return migration
    return None


def pending_migrations(applied: Iterable[int]) -> list[tuple[int, str, str, str]]:
    applied_set = set(applied)
    return [m for m in MIGRATIONS if m[0] not in applied_set]
