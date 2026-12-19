from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from _support import (
    BASELINE_CACHE,
    BASELINE_MANIFEST,
    OPERATIONAL_CACHE,
    load_json,
    run_cli,
    sha256_file,
    write_json,
)


class CliTests(unittest.TestCase):
    def test_config_check_success_and_structured_error(self) -> None:
        result = run_cli("config", "check")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["config"]["paths"]["cache"], str(OPERATIONAL_CACHE))
        self.assertTrue(payload["path_status"]["cache"]["exists"])
        self.assertEqual(result.stderr, "")

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad config.json"
            bad.write_text("{broken", encoding="utf-8")
            failed = run_cli("config", "check", "--config", str(bad))
            self.assertEqual(failed.returncode, 2)
            self.assertEqual(failed.stdout, "")
            error_payload = json.loads(failed.stderr)
            self.assertFalse(error_payload["ok"])
            self.assertEqual(error_payload["error"]["code"], "E_CONFIG_INVALID_JSON")
            self.assertIn("line", error_payload["error"]["details"])

            # Root-level --config and leaf-level --config are both accepted.
            ok_path = Path(tmp) / "ok config.json"
            write_json(ok_path, {"paths": {"cache": str(BASELINE_CACHE)}})
            root_pos = run_cli("--config", str(ok_path), "config", "check")
            leaf_pos = run_cli("config", "check", "--config", str(ok_path))
            self.assertEqual(root_pos.returncode, 0, msg=root_pos.stderr)
            self.assertEqual(leaf_pos.returncode, 0, msg=leaf_pos.stderr)
            self.assertEqual(json.loads(root_pos.stdout), json.loads(leaf_pos.stdout))

    def test_baseline_manifest_and_verify_are_read_only(self) -> None:
        fixture_before = sha256_file(BASELINE_CACHE)
        operational_before = sha256_file(OPERATIONAL_CACHE)

        manifest_result = run_cli("baseline", "manifest", "--cache", str(BASELINE_CACHE))
        self.assertEqual(manifest_result.returncode, 0, msg=manifest_result.stderr)
        manifest_payload = json.loads(manifest_result.stdout)
        self.assertTrue(manifest_payload["ok"])
        self.assertEqual(manifest_payload["manifest"], load_json(BASELINE_MANIFEST))
        self.assertEqual(sha256_file(BASELINE_CACHE), fixture_before)
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), operational_before)

        verify_result = run_cli(
            "baseline",
            "verify",
            "--cache",
            str(BASELINE_CACHE),
            "--manifest",
            str(BASELINE_MANIFEST),
        )
        self.assertEqual(verify_result.returncode, 0, msg=verify_result.stderr)
        verify_payload = json.loads(verify_result.stdout)
        self.assertTrue(verify_payload["ok"])
        self.assertEqual(verify_payload["counts"]["entries"], 65)
        self.assertEqual(verify_payload["file"]["sha256"], fixture_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), fixture_before)
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), operational_before)

    def test_baseline_verify_mismatch_and_manifest_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mutated = Path(tmp) / "MSFS2024_informations.json"
            shutil.copyfile(BASELINE_CACHE, mutated)
            raw = mutated.read_bytes()
            mutated.write_bytes(raw + b"\n")
            result = run_cli(
                "baseline",
                "verify",
                "--cache",
                str(mutated),
                "--manifest",
                str(BASELINE_MANIFEST),
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            error = json.loads(result.stderr)
            self.assertEqual(error["error"]["code"], "E_BASELINE_MISMATCH")
            self.assertTrue(error["error"]["details"]["differences"])

            missing_result = run_cli(
                "baseline",
                "verify",
                "--cache",
                str(BASELINE_CACHE),
                "--manifest",
                str(Path(tmp) / "missing-manifest.json"),
            )
            self.assertEqual(missing_result.returncode, 1)
            self.assertEqual(
                json.loads(missing_result.stderr)["error"]["code"],
                "E_BASELINE_MANIFEST_READ",
            )

    def test_cli_argument_errors_are_structured(self) -> None:
        result = run_cli("does-not-exist")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        payload = json.loads(result.stderr)
        self.assertEqual(payload["error"]["code"], "E_CLI_ARGUMENT")

        missing_manifest = run_cli("baseline", "verify")
        self.assertEqual(missing_manifest.returncode, 2)
        self.assertEqual(json.loads(missing_manifest.stderr)["error"]["code"], "E_CLI_ARGUMENT")


if __name__ == "__main__":
    unittest.main()
