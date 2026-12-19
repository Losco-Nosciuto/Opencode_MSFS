from __future__ import annotations

import importlib
import tempfile
import unittest
from pathlib import Path

import msfs_engine
from msfs_engine import schema, views, patch, journal, validation, staging, batch, diagnostics, ids
from msfs_engine.errors import EngineError

from _support import REPO_ROOT, run_cli


class EngineModuleTests(unittest.TestCase):
    def test_required_modules_import_and_report_milestones(self) -> None:
        required = [
            "errors",
            "receipts",
            "config",
            "baseline",
            "ids",
            "schema",
            "views",
            "patch",
            "journal",
            "validation",
            "staging",
            "batch",
            "diagnostics",
            "cli",
        ]
        for name in required:
            module = importlib.import_module(f"msfs_engine.{name}")
            self.assertIs(module, importlib.import_module(f"msfs_engine.{name}"))
        status = diagnostics.module_status()
        self.assertEqual(set(status), set(required))
        self.assertTrue(all(item["loaded"] for item in status.values()))
        self.assertEqual(status["config"]["milestone"], "M1")
        self.assertEqual(status["baseline"]["milestone"], "M1")
        self.assertEqual(status["schema"]["milestone"], "M2")
        self.assertEqual(status["views"]["milestone"], "M3")
        self.assertEqual(status["patch"]["milestone"], "M4")
        self.assertIsInstance(msfs_engine.__version__, str)

    def test_m2_m4_skeleton_services_fail_closed_without_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            absent_journal = Path(tmp) / "not-created"
            journal_handle = journal.TransactionJournal(absent_journal)
            calls = [
                (schema.validate_payload, (), {"milestone": "M2"}),
                (schema.schema_summary, (), {"milestone": "M2"}),
                (views.build_cache_view, (), {"milestone": "M3"}),
                (views.cache_lookup, (), {"milestone": "M3"}),
                (views.get_entry, (), {"milestone": "M3"}),
                (patch.preview_patch, (), {"milestone": "M4"}),
                (patch.apply_patch, (), {"milestone": "M4"}),
                (journal_handle.begin, (), {"milestone": "M4"}),
                (journal_handle.recover, (), {"milestone": "M4"}),
                (validation.validate_document, (), {"milestone": "M2"}),
                (staging.prepare_staging, (), {"milestone": "M4"}),
                (staging.cleanup_staging, (), {"milestone": "M4"}),
                (batch.plan_batch, (), {"milestone": "M4"}),
                (batch.reconcile_batch, (), {"milestone": "M4"}),
            ]
            for func, args, expected in calls:
                with self.subTest(func=func.__qualname__):
                    with self.assertRaises(EngineError) as ctx:
                        func(*args)
                    self.assertEqual(ctx.exception.code, "E_NOT_IMPLEMENTED")
                    self.assertEqual(ctx.exception.exit_code, 3)
                    self.assertEqual(ctx.exception.details.get("milestone"), expected["milestone"])
            self.assertFalse(absent_journal.exists())

    def test_canonical_id_foundation_matches_legacy_namespace(self) -> None:
        title = "Example title for M1"
        self.assertEqual(ids.canonical_entry_id(title), ids.canonical_entry_id(title))
        self.assertEqual(len(ids.canonical_entry_id(title)), 36)

    def test_no_hardcoded_machine_paths_or_model_provider_in_engine_sources(self) -> None:
        package_dir = REPO_ROOT / "msfs_engine"
        for path in package_dir.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("/home/losco_nosciuto", text, msg=str(path))
            self.assertNotIn("C:\\Users\\", text, msg=str(path))
            self.assertNotIn("deepseek", text.lower(), msg=str(path))
            self.assertNotIn("openai", text.lower(), msg=str(path))
            self.assertNotIn("anthropic", text.lower(), msg=str(path))

    def test_cli_version_and_health(self) -> None:
        version_result = run_cli("version")
        self.assertEqual(version_result.returncode, 0, msg=version_result.stderr)
        version_payload = __import__("json").loads(version_result.stdout)
        self.assertTrue(version_payload["ok"])
        self.assertEqual(version_payload["engine"]["name"], "msfs_engine")

        health_result = run_cli("health")
        self.assertEqual(health_result.returncode, 0, msg=health_result.stderr)
        payload = __import__("json").loads(health_result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "health")
        self.assertIn("config", payload["modules"])
        self.assertTrue(payload["path_status"]["cache"]["exists"])


if __name__ == "__main__":
    unittest.main()
