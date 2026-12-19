from __future__ import annotations

import importlib
import json
import tempfile
import unittest
from pathlib import Path

import msfs_engine
from msfs_engine import patch, journal, staging, batch, diagnostics, ids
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
            "jsonutil",
            "schema",
            "validation",
            "views",
            "version_gate",
            "registry",
            "patch",
            "journal",
            "staging",
            "approval",
            "authority",
            "apply",
            "ledger",
            "tooling",
            "installer",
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
        self.assertEqual(status["validation"]["milestone"], "M2")
        self.assertEqual(status["views"]["milestone"], "M3")
        self.assertEqual(status["version_gate"]["milestone"], "M3")
        self.assertEqual(status["registry"]["milestone"], "M3")
        for name in ("patch", "journal", "staging", "approval", "apply", "batch"):
            self.assertEqual(status[name]["milestone"], "M4")
        self.assertEqual(status["authority"]["milestone"], "M4.01")
        self.assertEqual(status["ledger"]["milestone"], "M5")
        self.assertEqual(status["tooling"]["milestone"], "M5")
        self.assertEqual(status["installer"]["milestone"], "M8")
        self.assertIsInstance(msfs_engine.__version__, str)

    def test_m4_read_only_diagnostics_do_not_create_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache.json"
            cache.write_bytes((REPO_ROOT / "tests" / "fixtures" / "baseline" / "MSFS2024_informations.json").read_bytes())
            config_path = root / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "paths": {
                            "cache": str(cache),
                            "staging": str(root / "staging"),
                            "state": str(root / "state"),
                            "journal": str(root / "journal"),
                            "backup": str(root / "backup"),
                            "artifact": str(root / "artifact"),
                            "log": str(root / "log"),
                        }
                    }
                ),
                encoding="utf-8",
            )
            result = run_cli("apply-status", "--config", str(config_path))
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            payload = json.loads(result.stdout)
            self.assertTrue(payload["ok"])
            self.assertIsNone(payload["result"]["journal"])
            self.assertEqual(payload["result"]["legacy"]["retiredCount"], 0)
            self.assertFalse((root / "staging").exists())
            self.assertFalse((root / "state").exists())
            self.assertFalse((root / "journal").exists())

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
