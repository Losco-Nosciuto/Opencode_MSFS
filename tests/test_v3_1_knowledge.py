"""V3-1 foundation tests: SQLite store, lossless import/export, read services, CLI."""

from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from _support import BASELINE_CACHE, REPO_ROOT, load_json, run_python, write_json
from msfs_engine.errors import EngineError
from msfs_engine.v3 import store
from msfs_engine.v3.schema import MIGRATIONS, MIGRATION_1_SQL


class V3KnowledgeFoundationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "knowledge.sqlite"
        self.source = BASELINE_CACHE
        self.baseline = load_json(self.source)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _import(self, **kwargs):
        return store.import_cache_json(self.source, self.db, **kwargs)

    def test_lossless_import_export_and_baseline_invariants(self) -> None:
        result = self._import()
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["counts"],
            {
                "categories": 18,
                "entries": 65,
                "crossReferences": 24,
                "related": 77,
                "supersedes": 0,
                "editionTrailRows": 47,
            },
        )
        self.assertTrue(result["ftsAvailable"])

        exported = store.export_db(self.db, kind="all")
        self.assertEqual(exported, self.baseline)
        self.assertEqual(exported["formatVersion"], 2)
        self.assertEqual(exported["editionTrail"]["number"], 19)

        validation = store.validate_database(self.db)
        self.assertTrue(validation["ok"], validation)
        self.assertEqual(validation["counts"]["entries"], 65)
        self.assertTrue(validation["checks"]["document_valid"])

        medium = [
            e
            for c in exported["categories"]
            for e in c["entries"]
            if e.get("confidence") == "medium"
        ]
        self.assertEqual(len(medium), 1)
        self.assertIn(medium[0]["id"], {e["id"] for c in exported["categories"] for e in c["entries"]})

    def test_import_dry_run_invalid_source_and_existing_db(self) -> None:
        dry = self._import(dry_run=True)
        self.assertTrue(dry["dryRun"])
        self.assertFalse(self.db.exists())
        self.assertEqual(dry["counts"]["entries"], 65)

        missing = self.root / "missing.json"
        with self.assertRaises(EngineError) as ctx:
            store.import_cache_json(missing, self.db)
        self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_IMPORT_READ")

        bad = self.root / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        with self.assertRaises(EngineError) as ctx:
            store.import_cache_json(bad, self.db)
        self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_IMPORT_INVALID_JSON")

        broken = copy.deepcopy(self.baseline)
        broken["categories"][0]["entries"][0]["statusValues"] = ["not-a-status"]
        bad_cache = self.root / "broken.json"
        write_json(bad_cache, broken)
        with self.assertRaises(EngineError) as ctx:
            store.import_cache_json(bad_cache, self.db)
        self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_IMPORT_INVALID")
        self.assertFalse(self.db.exists())

        self._import()
        with self.assertRaises(EngineError) as ctx:
            self._import()
        self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_DB_EXISTS")

    def test_read_services_filters_get_and_fallback(self) -> None:
        self._import()
        fts = store.search_db(self.db, query="SimConnect", limit=10)
        fallback = store.search_db(self.db, query="SimConnect", limit=10, force_fallback=True)
        self.assertTrue(fts["ok"])
        self.assertGreater(fts["total"], 0)
        self.assertEqual(fts["total"], fallback["total"])
        self.assertEqual(fts["searchMode"], "fts5")
        self.assertEqual(fallback["searchMode"], "fallback")
        self.assertEqual({r["id"] for r in fts["results"]}, {r["id"] for r in fallback["results"]})
        for result in fts["results"]:
            self.assertIn("revision", result)
            self.assertEqual(result["revision"], 1)
            self.assertLessEqual(len(result["snippet"]), 241)

        paged = store.search_db(self.db, query="SimConnect", limit=1, offset=1)
        self.assertEqual(len(paged["results"]), 1)
        self.assertEqual(paged["total"], fts["total"])
        self.assertGreaterEqual(len(store.search_db(self.db, query="SimConnect", limit=10)["results"]), 1)

        cat = store.search_db(self.db, category=1, limit=100)
        self.assertGreater(cat["total"], 0)
        self.assertTrue(all(r["category"]["number"] == 1 for r in cat["results"]))
        title_filtered = store.search_db(self.db, category="Scenery Objects", limit=100)
        self.assertEqual(cat["total"], title_filtered["total"])

        tagged = store.search_db(self.db, tag="simconnect", limit=100)
        self.assertGreater(tagged["total"], 0)
        status_filtered = store.search_db(self.db, status="fact (cited)", limit=100)
        self.assertGreater(status_filtered["total"], 0)
        kinds = store.search_db(self.db, kind="entry", limit=100)
        self.assertGreater(kinds["total"], 0)

        sample = cat["results"][0]
        got = store.get_db_entry(self.db, sample["id"])
        original_entry = next(
            e for c in self.baseline["categories"] for e in c["entries"] if e["id"] == sample["id"]
        )
        self.assertEqual(got["entry"], original_entry)
        self.assertEqual(got["revision"], 1)
        self.assertEqual(got["category"]["number"], 1)

        with self.assertRaises(EngineError) as ctx:
            store.get_db_entry(self.db, "00000000-0000-0000-0000-000000000000")
        self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_ENTRY_NOT_FOUND")

        info = store.info_db(self.db)
        self.assertTrue(info["ok"])
        self.assertTrue(info["integrity"]["ok"])
        self.assertEqual(info["schemaVersion"], max(m[0] for m in MIGRATIONS))
        self.assertEqual(info["counts"]["entries"], 65)

    def test_category_and_entry_export_shapes(self) -> None:
        self._import()
        cat = store.export_db(self.db, kind="category", category=1)
        self.assertEqual(cat["exportKind"], "category")
        self.assertEqual(cat["category"]["number"], 1)
        self.assertEqual(cat["category"]["entries"], self.baseline["categories"][0]["entries"])
        self.assertEqual(cat["category"]["crossReferences"], self.baseline["categories"][0]["crossReferences"])

        by_title = store.export_db(self.db, kind="category", category="Scenery Objects")
        self.assertEqual(by_title["category"], cat["category"])

        entry_id = self.baseline["categories"][0]["entries"][0]["id"]
        entry = store.export_db(self.db, kind="entry", entry_id=entry_id)
        self.assertEqual(entry["exportKind"], "entry")
        self.assertEqual(entry["entry"], self.baseline["categories"][0]["entries"][0])
        self.assertEqual(entry["revision"], 1)

        with self.assertRaises(EngineError) as ctx:
            store.export_db(self.db, kind="category", category=999)
        self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_CATEGORY_NOT_FOUND")

    def test_readonly_concurrent_readers_do_not_modify_database(self) -> None:
        self._import()
        import concurrent.futures
        import hashlib

        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        queries = ["SimConnect", "vegetation", "LOD", "SimVar", "Blender", "material"]

        def run_query(q: str) -> int:
            return store.search_db(self.db, query=q, limit=3)["total"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            totals = list(pool.map(run_query, queries))
        self.assertEqual(len(totals), len(queries))
        self.assertTrue(all(isinstance(t, int) and t >= 0 for t in totals))
        after = hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.assertEqual(before, after)
        self.assertEqual(store.export_db(self.db, kind="all"), self.baseline)

    def test_validate_detects_tampering_and_supports_fts_absent(self) -> None:
        self._import()
        conn = store.connect(self.db)
        try:
            row = conn.execute("SELECT raw_json FROM entries ORDER BY id LIMIT 1").fetchone()
            entry = json.loads(row["raw_json"])
            entry["claim"] = entry["claim"] + " TAMPERED"
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE entries SET raw_json=? WHERE id=?", (json.dumps(entry, ensure_ascii=False), entry["id"]))
            conn.execute("COMMIT")
        finally:
            conn.close()
        report = store.validate_database(self.db)
        self.assertFalse(report["ok"])
        codes = {e["code"] for e in report["errors"]}
        self.assertIn("E_KNOWLEDGE_CONTENT_HASH", codes)

        # FTS is optional: dropping the shadow table enables deterministic fallback.
        conn = store.connect(self.db)
        conn.execute("DROP TABLE " + store.FTS_TABLE)
        conn.commit()
        conn.close()
        ok_report = store.validate_database(self.db)
        self.assertIn("E_KNOWLEDGE_CONTENT_HASH", {e["code"] for e in ok_report["errors"]})
        search = store.search_db(self.db, query="SimConnect", force_fallback=False)
        self.assertEqual(search["searchMode"], "fallback")

    def test_migrations_are_idempotent_and_checksum_verified(self) -> None:
        latest = max(m[0] for m in MIGRATIONS)
        conn = store.connect(self.db)
        try:
            self.assertEqual(store.ensure_schema(conn), latest)
            self.assertEqual(store.ensure_schema(conn), latest)
            self.assertEqual(store.schema_version(conn), latest)
            self.assertEqual(conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0], len(MIGRATIONS))
            conn.execute("UPDATE schema_migrations SET checksum='deadbeef' WHERE version=1")
        finally:
            conn.close()
        conn = store.connect(self.db)
        try:
            with self.assertRaises(EngineError) as ctx:
                store.ensure_schema(conn)
            self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_SCHEMA_CHECKSUM")
            conn.execute("UPDATE schema_migrations SET checksum=? WHERE version=1", (MIGRATIONS[0][2],))
            conn.execute("INSERT INTO schema_migrations(version, name, checksum, applied_at) VALUES (99, 'future', 'x', 'x')")
            with self.assertRaises(EngineError) as ctx:
                store.ensure_schema(conn)
            self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_SCHEMA_NEWER")
        finally:
            conn.close()

    def test_pending_migration_backs_up_existing_db_and_restore_works(self) -> None:
        self._import()
        import hashlib as _hashlib
        from msfs_engine.v3 import store as store_mod

        latest = max(m[0] for m in MIGRATIONS)
        future = latest + 1
        fake_sql = "CREATE TABLE future_probe (value TEXT NOT NULL);"
        fake = (future, "future_probe", _hashlib.sha256(fake_sql.encode()).hexdigest(), fake_sql)
        original = store_mod.pending_migrations
        store_mod.pending_migrations = lambda applied: [fake] if future not in applied else []
        try:
            conn = store_mod.connect(self.db)
            try:
                self.assertEqual(store_mod.ensure_schema(conn), future)
                self.assertEqual(store_mod.schema_version(conn), future)
            finally:
                conn.close()
        finally:
            store_mod.pending_migrations = original
        backup = self.db.with_name(self.db.name + f".pre-migration-v{future}.bak")
        self.assertTrue(backup.is_file())
        restored = self.root / "restored.sqlite"
        store.restore_database(backup, restored)
        self.assertTrue(store.validate_database(restored)["ok"])
        self.assertEqual(store.export_db(restored, kind="all"), self.baseline)

        explicit = self.root / "explicit-backup.sqlite"
        path = store.backup_database(self.db, explicit)
        self.assertEqual(path, str(explicit))
        self.assertTrue(explicit.is_file())
        with self.assertRaises(EngineError) as ctx:
            store.backup_database(self.db, self.db)
        self.assertEqual(ctx.exception.code, "E_KNOWLEDGE_BACKUP")

    def test_grant_and_receipt_schema_supports_single_transaction_rollback(self) -> None:
        """V3-1 freezes the tables; V3-2 will consume them atomically with mutations."""
        conn = store.connect(self.db)
        try:
            store.ensure_schema(conn)
            entry_id = "grant-schema-probe"
            # The transaction is intentionally synthetic and fully rolled back.
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO write_grants(grant_id, created_at, expires_at, status, batch_digest, idempotency_key, "
                "payload_json, summary_json) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?)",
                ("g1", "2026-01-01T00:00:00+00:00", "2026-01-01T00:05:00+00:00", "d1", "idem1", "{}", "{}"),
            )
            conn.execute(
                "UPDATE write_grants SET status='consumed', consumed_at=?, receipt_id=? WHERE grant_id=? AND status='pending'",
                ("2026-01-01T00:00:01+00:00", "r1", "g1"),
            )
            conn.execute(
                "INSERT INTO receipts(receipt_id, grant_id, batch_digest, idempotency_key, edition_number, applied_at, result_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("r1", "g1", "d1", "idem1", 48, "2026-01-01T00:00:01+00:00", "{}"),
            )
            self.assertEqual(conn.execute("SELECT count(*) FROM receipts").fetchone()[0], 1)
            conn.execute("ROLLBACK")
            self.assertEqual(conn.execute("SELECT count(*) FROM receipts").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM write_grants").fetchone()[0], 0)
        finally:
            conn.close()

    def test_cli_import_export_info_search_get_and_errors(self) -> None:
        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "import", "--json", str(self.source), "--db", str(self.db)]
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(json.loads(res.stdout)["ok"])

        res = run_python(["-m", "msfs_engine.v3", "knowledge", "info", "--db", str(self.db)])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["counts"]["entries"], 65)

        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "search", "SimConnect", "--db", str(self.db), "--limit", "2"]
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertLessEqual(len(payload["results"]), 2)

        entry_id = self.baseline["categories"][0]["entries"][0]["id"]
        res = run_python(["-m", "msfs_engine.v3", "knowledge", "get", "--db", str(self.db), "--id", entry_id])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["entry"]["id"], entry_id)

        out = self.root / "exported.json"
        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "export", "--db", str(self.db), "--all", "--output", str(out)]
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(load_json(out), self.baseline)

        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "export", "--db", str(self.db), "--entry", entry_id, "--compact"]
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["entry"]["id"], entry_id)

        res = run_python(["-m", "msfs_engine.v3", "knowledge", "validate", "--db", str(self.db)])
        self.assertEqual(res.returncode, 0, res.stderr)

        res = run_python(["-m", "msfs_engine.v3", "knowledge", "info", "--db", str(self.root / "missing.sqlite")])
        self.assertNotEqual(res.returncode, 0)
        err = json.loads(res.stderr)
        self.assertFalse(err["ok"])
        self.assertEqual(err["error"]["code"], "E_KNOWLEDGE_DB_NOT_FOUND")

        res = run_python(["-m", "msfs_engine.v3", "knowledge", "search"])
        self.assertEqual(res.returncode, 2)
        self.assertEqual(json.loads(res.stderr)["error"]["code"], "E_V3_CLI_ARGUMENT")

    def test_no_schema_table_named_model_or_provider_and_v3_imports(self) -> None:
        # Guardrail: V3-1 code must not embed model/provider selection.
        for path in (REPO_ROOT / "msfs_engine" / "v3").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("deepseek", text.lower())
            self.assertNotIn("openai", text.lower())
        self.assertIn("CREATE TABLE entries", MIGRATION_1_SQL)
        self.assertIn("CREATE TABLE write_grants", MIGRATION_1_SQL)
        self.assertIn("CREATE TABLE receipts", MIGRATION_1_SQL)


if __name__ == "__main__":
    unittest.main()
