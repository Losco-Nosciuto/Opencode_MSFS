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
    REPO_ROOT,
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

    def test_default_config_resolves_cache_from_another_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_cli("config", "check", cwd=Path(tmp))
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            payload = json.loads(result.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["config"]["paths"]["cache"], str(OPERATIONAL_CACHE))
            self.assertEqual(payload["config"]["base_dir"], str(REPO_ROOT.resolve()))

    def test_m2_cli_schema_and_validation_commands(self) -> None:
        summary = run_cli("schema", "summary")
        self.assertEqual(summary.returncode, 0, msg=summary.stderr)
        summary_payload = json.loads(summary.stdout)
        self.assertTrue(summary_payload["ok"])
        self.assertIn("contracts", summary_payload["schema"])
        self.assertEqual(summary_payload["schema"]["guide"]["format_version"], 2)

        cache = run_cli("validate", "cache", "--file", str(BASELINE_CACHE))
        self.assertEqual(cache.returncode, 0, msg=cache.stderr)
        cache_payload = json.loads(cache.stdout)
        self.assertTrue(cache_payload["ok"])
        self.assertTrue(cache_payload["report"]["ok"])
        self.assertEqual(cache_payload["report"]["counts"]["entries"], 65)

        with tempfile.TemporaryDirectory() as tmp:
            mutated = Path(tmp) / "bad-cache.json"
            data = load_json(BASELINE_CACHE)
            data["editionTrail"] = None
            mutated.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            failed_cache = run_cli("validate", "cache", "--file", str(mutated))
            self.assertEqual(failed_cache.returncode, 1)
            self.assertEqual(failed_cache.stdout, "")
            error_payload = json.loads(failed_cache.stderr)
            self.assertEqual(error_payload["error"]["code"], "E_CACHE_INVALID")
            report = error_payload["error"]["details"]["report"]
            self.assertIn("E_SCHEMA_TYPE", {e["code"] for e in report["errors"]})

            draft_path = Path(tmp) / "draft.json"
            draft = {
                "contract": "research-request",
                "draftVersion": 1,
                "question": "Synthetic question?",
                "scope": "scope",
                "requestContract": "C",
            }
            write_json(draft_path, draft)
            payload_ok = run_cli("validate", "payload", "--contract", "research-request", "--file", str(draft_path))
            self.assertEqual(payload_ok.returncode, 0, msg=payload_ok.stderr)
            self.assertTrue(json.loads(payload_ok.stdout)["ok"])
            payload_bad = run_cli(
                "validate",
                "payload",
                "--contract",
                "research-request",
                "--file",
                "-",
                input_text=json.dumps({"contract": "research-request"}),
            )
            self.assertEqual(payload_bad.returncode, 1)
            self.assertEqual(json.loads(payload_bad.stderr)["error"]["code"], "E_PAYLOAD_INVALID")
            payload_json_error = run_cli(
                "validate",
                "payload",
                "--contract",
                "research-request",
                "--file",
                "-",
                input_text="{bad",
            )
            self.assertEqual(payload_json_error.returncode, 2)
            self.assertEqual(json.loads(payload_json_error.stderr)["error"]["code"], "E_CLI_INVALID_JSON")
            duplicate_json = run_cli(
                "validate",
                "payload",
                "--contract",
                "research-request",
                "--file",
                "-",
                input_text='{"contract": "research-request", "draftVersion": 1, "question": "q", "scope": "s", "requestContract": "C", "question": "q2"}',
            )
            self.assertEqual(duplicate_json.returncode, 2)
            self.assertEqual(json.loads(duplicate_json.stderr)["error"]["code"], "E_CLI_INVALID_JSON")
            nan_json = run_cli(
                "validate",
                "payload",
                "--contract",
                "research-request",
                "--file",
                "-",
                input_text='{"contract": "research-request", "draftVersion": 1, "question": "q", "scope": "s", "requestContract": "C", "extra": NaN}',
            )
            self.assertEqual(nan_json.returncode, 2)
            self.assertEqual(json.loads(nan_json.stderr)["error"]["code"], "E_CLI_INVALID_JSON")

            cache_snapshot_path = Path(tmp) / "cache.json"
            cache_snapshot_path.write_bytes(BASELINE_CACHE.read_bytes())
            change = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": "view_cli_001",
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "CLI test."}],
                "operations": [
                    {
                        "type": "entry.insert",
                        "category": "Scenery Objects",
                        "entry": {
                            "title": "M2 CLI synthetic entry",
                            "kind": "entry",
                            "claim": "Synthetic claim.",
                            "status": "`inferred`",
                            "statusValues": ["inferred"],
                            "confidence": None,
                            "sources": ["local SDK"],
                            "user": None,
                            "added": "2026-12-19",
                            "updated": None,
                            "resolved": None,
                            "supersedes": [],
                            "related": [],
                            "tags": [],
                            "_notes": None,
                        },
                    }
                ],
                "decisions": [{"operation": "entry.insert", "reason": "CLI test."}],
                "authorityRef": [],
                "approvalRef": [],
            }
            change_path = Path(tmp) / "change.json"
            write_json(change_path, change)
            pre = run_cli(
                "validate",
                "preconditions",
                "--cache",
                str(cache_snapshot_path),
                "--payload",
                str(change_path),
            )
            self.assertEqual(pre.returncode, 0, msg=pre.stderr)
            self.assertTrue(json.loads(pre.stdout)["report"]["ok"])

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
