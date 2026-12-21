from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from msfs_engine import installer, registry, tooling
from msfs_engine.version_gate import VersionGate

from _support import (
    BASELINE_CACHE,
    OPERATIONAL_CACHE,
    REPO_ROOT,
    load_json,
    make_config,
    run_cli,
    sha256_file,
)
from test_m8_installer import (
    _fake_cli,
    _make_sdk,
    _opts,
    _source_tree,
    sys_executable,
)

TRIAGE_SHA256 = "eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5"
AGENT_FILES = {
    "orchestrator": "OpenCode MSFS.md",
    "updater": "msfs-cache-updater.md",
    "research": "MSFS-Research-SubAgent.md",
    "scout": "MSFS-Source-Scout.md",
    "planner": "plan-msfs.md",
    "triage": "triage-dump.md",
}


def _agent_text(role: str) -> str:
    return (REPO_ROOT / "custom agent" / AGENT_FILES[role]).read_text(encoding="utf-8")


@unittest.skipIf(os.name == "nt", "POSIX sandbox tests use shell fixtures; Windows real run remains UNVERIFIED")
class M901CorrectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._operational_before = sha256_file(OPERATIONAL_CACHE)
        self._fixture_before = sha256_file(BASELINE_CACHE)
        self._triage_before = hashlib.sha256((REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()).hexdigest()

    def tearDown(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), self._operational_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), self._fixture_before)
        self.assertEqual(
            hashlib.sha256((REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()).hexdigest(),
            self._triage_before,
        )

    def test_version_gate_uses_configured_endpoints_without_manual_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / "SDK"
            (sdk / "Documentation" / "public").mkdir(parents=True)
            (sdk / "Samples").mkdir()
            (sdk / "version.txt").write_text("1.7.3\n", encoding="utf-8")
            release_url = "https://configured.example/msfs2024/retail/introduction/sdk-release-notes/"
            manifest_url = "https://configured.example/msfs2024/files/sdk.json"
            config, _ = make_config(
                root,
                cache=BASELINE_CACHE,
                sdk={
                    "root": str(sdk),
                    "release_notes_url": release_url,
                    "manifest_url": manifest_url,
                },
            )
            release_html = (
                f"<html><head><link rel=canonical href={release_url}></head><body><main>"
                "<h2>SDK Release 1.8.2</h2></main></body></html>"
            )
            manifest = {
                "game_versions": [
                    {
                        "version": "1.9.0.0",
                        "online_doc": release_url,
                        "release_notes": ["1.8.2"],
                        "downloads_menu": {
                            "SDK Installer (Core)": {
                                "type": "DownloadURL",
                                "value": "installers/1.8.2/MSFS2024_SDK_Core_Installer_1.8.2.zip",
                            },
                            "SDK Installer (Documentation)": {
                                "type": "DownloadURL",
                                "value": "installers/1.8.2/MSFS2024_SDK_Documentation_Installer_1.8.2.zip",
                            },
                            "Samples": {
                                "type": "MenuItem",
                                "items": {
                                    "Samples": {
                                        "type": "DownloadURL",
                                        "value": "installers/1.8.2/MSFS2024_SDK_Samples_Installer_1.8.2.zip",
                                    }
                                },
                            },
                        },
                    }
                ]
            }
            calls: list[str] = []

            def fetch(url: str, _timeout: float) -> bytes:
                calls.append(url)
                if url == release_url:
                    return release_html.encode("utf-8")
                if url == manifest_url:
                    return json.dumps(manifest).encode("utf-8")
                raise AssertionError(f"unexpected URL fetched: {url}")

            result = VersionGate(config, fetch=fetch).evaluate("m9-version-task")
            self.assertEqual(set(calls), {release_url, manifest_url})
            self.assertEqual(len(calls), 2)
            self.assertEqual(result["online"]["status"], "available")
            self.assertEqual(result["online"]["version"]["normalized"], "1.8.2")
            self.assertEqual(result["manifest"]["status"], "available")
            self.assertEqual(result["comparisons"]["sdkVsOnline"], "right_newer")
            self.assertTrue(result["versionGateRef"].startswith("vg_"))

    def test_agent_prompts_prioritize_version_gate_and_partial_result_honesty(self) -> None:
        self.assertEqual(
            hashlib.sha256((REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )
        orch = _agent_text("orchestrator").lower()
        for phrase in (
            "deterministic first path",
            "sdk version/current-release",
            "version_gate",
            "release-notes/manifest",
            "do not delegate research/scout",
            "partial",
            "resultref",
            "avoid a sequential pre-verification",
        ):
            self.assertIn(phrase, orch, phrase)
        research = _agent_text("research").lower()
        for phrase in (
            "deterministic first path",
            "version_gate",
            "release-notes/manifest endpoints",
            "semantic research freedom",
            "limitations",
            "partial/incomplete",
        ):
            self.assertIn(phrase, research, phrase)
        scout = _agent_text("scout").lower()
        for phrase in (
            "version_gate",
            "release-notes/manifest endpoints",
            "never guess a url",
            "incomplete",
            "limitations",
        ):
            self.assertIn(phrase, scout, phrase)
        planner = _agent_text("planner").lower()
        for phrase in (
            "deterministic first path",
            "sdk version/current-release",
            "version_gate",
            "never manually",
            "semantic research/delegation freedom",
        ):
            self.assertIn(phrase, planner, phrase)
        updater = _agent_text("updater").lower()
        for phrase in (
            "deterministic first path",
            "version_gate",
            "release-notes/manifest endpoints",
            "configured staging root",
            "{{staging}}",
            "explicitly partial",
            "never present partial output as complete",
        ):
            self.assertIn(phrase, updater, phrase)
        description = next(
            tool["description"]
            for tool in tooling.tool_manifest()["tools"]
            if tool["name"] == "version_gate"
        )
        self.assertIn("Deterministic first path", description)
        self.assertIn("configured official endpoints", description)
        self.assertIn("Do not manually fetch release-notes/manifest", description)

    def test_standard_runtime_uses_configured_staging_without_source_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            opts = _opts(root, src, cli, sdk_root=str(sdk))
            installed = installer.install(opts)
            self.assertEqual(installed["status"], "installed")
            cfg_dir = root / "xdg-config" / "opencode"
            engine_cfg = load_json(cfg_dir / "msfs-cache" / "engine.json")
            staging = Path(engine_cfg["paths"]["staging"]).resolve()
            runtime_dir = (cfg_dir / "msfs-cache" / "runtime").resolve()
            updater_path = cfg_dir / "agents" / "msfs-cache-updater.md"
            updater_text = updater_path.read_text(encoding="utf-8")
            self.assertIn(str(staging), updater_text)
            self.assertNotIn(".cache_staging", updater_text)
            self.assertIn("msfs_ingest_recover", updater_text)
            self.assertIn("`ingest_recover`", updater_text)
            self.assertNotIn("Remove-Item", updater_text)
            self.assertIn(f"resource: '{staging}", updater_text)
            self.assertNotIn(str(runtime_dir / ".cache_staging"), updater_text)
            # M9.09: shaping utilities and inventory edits are engine-managed,
            # not agent shell/edit permissions.
            self.assertNotIn("declog_chat.py", updater_text)
            self.assertNotIn("split_extracts.py", updater_text)
            self.assertNotIn("inventory/*", updater_text)
            self.assertTrue(installer.health_check(opts)["ok"])

            shutil.rmtree(src)
            self.assertFalse(src.exists())
            project = root / "project"
            project.mkdir()
            dump = project / "dump.txt"
            dump.write_text(
                "[05/12/2026 10:00] dev_fixture\n"
                "Synthetic dev note for staging path test.\n\n"
                "[05/12/2026 10:02] off_topic\n"
                "I like flying at sunset.\n",
                encoding="utf-8",
            )
            dump_hash = sha256_file(dump)
            nested = staging / "extracts"
            declogged = nested / "dump_declog.txt"
            runtime_python = sys_executable()
            declog = subprocess.run(
                [
                    runtime_python,
                    "-B",
                    str(runtime_dir / "utilities" / "declog_chat.py"),
                    str(dump),
                    "-o",
                    str(declogged),
                ],
                cwd=project,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(declog.returncode, 0, msg=declog.stderr)
            self.assertTrue(declogged.is_file())
            self.assertTrue(declogged.resolve().is_relative_to(staging))
            self.assertFalse((runtime_dir / ".cache_staging").exists())
            self.assertEqual(sha256_file(dump), dump_hash)

            split = subprocess.run(
                [
                    runtime_python,
                    "-B",
                    str(runtime_dir / "utilities" / "split_extracts.py"),
                    str(declogged),
                    "-o",
                    str(staging / "extracts"),
                ],
                cwd=project,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(split.returncode, 0, msg=split.stderr)
            self.assertTrue(any((staging / "extracts").glob("cord_extract_*.md")))
            self.assertFalse((runtime_dir / ".cache_staging").exists())

            manual_out = staging / "extracts" / "manual" / "dump_manual.txt"
            manual = subprocess.run(
                [
                    runtime_python,
                    "-B",
                    str(runtime_dir / "utilities" / "declogger_FS2020_manualonly.py"),
                    str(dump),
                    "-o",
                    str(manual_out),
                ],
                cwd=project,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(manual.returncode, 0, msg=manual.stderr)
            self.assertTrue(manual_out.is_file())
            self.assertFalse((runtime_dir / ".cache_staging").exists())
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["status"], "healthy")
            self.assertFalse(health["components"]["runtime"]["sourceOriginExists"])

    def test_feature_toggle_cli_keeps_health_valid_without_reinstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            opts = _opts(root, src, cli, sdk_root=str(sdk))
            installed = installer.install(opts)
            self.assertEqual(installed["status"], "installed")
            cfg_dir = root / "xdg-config" / "opencode"
            config_path = cfg_dir / "msfs-cache" / "engine.json"
            manifest_path = cfg_dir / "msfs-cache" / "installation.json"
            runtime_file = cfg_dir / "msfs-cache" / "runtime" / "msfs_engine" / "__init__.py"
            initial_config = load_json(config_path)
            self.assertTrue(all(value is False for value in initial_config["features"].values()))
            manifest_before = manifest_path.read_bytes()
            runtime_hash = sha256_file(runtime_file)
            manifest = load_json(manifest_path)
            config_record = next(
                rec for rec in manifest["files"] if rec.get("component") == "config"
            )
            recorded_config_hash = config_record["sha256"]

            toggled = run_cli(
                "config", "set-feature", "cache_apply_ordinary", "on", "--config", str(config_path)
            )
            self.assertEqual(toggled.returncode, 0, msg=toggled.stderr)
            payload = json.loads(toggled.stdout)["result"]
            self.assertTrue(payload["changed"])
            self.assertTrue(payload["enabled"])
            self.assertFalse(payload["previous"])
            self.assertTrue(payload["features"]["cache_apply_ordinary"])
            self.assertTrue(payload["features"]["cache_apply_structural"] is False)
            updated = load_json(config_path)
            self.assertTrue(updated["features"]["cache_apply_ordinary"])
            self.assertEqual(
                {key: value for key, value in updated.items() if key != "features"},
                {key: value for key, value in initial_config.items() if key != "features"},
            )
            self.assertEqual(manifest_path.read_bytes(), manifest_before)
            self.assertNotEqual(sha256_file(config_path), recorded_config_hash)
            self.assertEqual(sha256_file(runtime_file), runtime_hash)
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["status"], "healthy")
            self.assertTrue(health["components"]["config"]["features"]["cache_apply_ordinary"])
            self.assertIn(str(config_path.resolve()), health["components"]["consistency"]["mutableConfig"])

            # Documented boolean spellings and no-op are accepted.
            noop = run_cli(
                "config", "set-feature", "cache_apply_ordinary", "true", "--config", str(config_path)
            )
            self.assertEqual(noop.returncode, 0, msg=noop.stderr)
            self.assertFalse(json.loads(noop.stdout)["result"]["changed"])
            disabled = run_cli(
                "config", "set-feature", "cache_apply_ordinary", "off", "--config", str(config_path)
            )
            self.assertEqual(disabled.returncode, 0, msg=disabled.stderr)
            self.assertFalse(load_json(config_path)["features"]["cache_apply_ordinary"])
            self.assertTrue(installer.health_check(opts)["ok"])

            before_invalid = config_path.read_bytes()
            unknown = run_cli(
                "config", "set-feature", "not_a_feature", "on", "--config", str(config_path)
            )
            self.assertEqual(unknown.returncode, 2)
            self.assertEqual(json.loads(unknown.stderr)["error"]["code"], "E_CONFIG_UNKNOWN_KEY")
            self.assertEqual(config_path.read_bytes(), before_invalid)
            bad_value = run_cli(
                "config", "set-feature", "cache_apply_ordinary", "maybe", "--config", str(config_path)
            )
            self.assertEqual(bad_value.returncode, 2)
            self.assertEqual(json.loads(bad_value.stderr)["error"]["code"], "E_CLI_ARGUMENT")
            self.assertEqual(config_path.read_bytes(), before_invalid)

            # A genuinely invalid config is still unhealthy (not hidden by the mutable-config exception).
            corrupted = load_json(config_path)
            corrupted["features"]["cache_apply_ordinary"] = "yes"
            config_path.write_text(json.dumps(corrupted, indent=2) + "\n", encoding="utf-8")
            broken_config = installer.health_check(opts)
            self.assertFalse(broken_config["ok"])
            self.assertIn(
                "config-invalid",
                {item["code"] for item in broken_config["blocking"]},
            )
            config_path.write_bytes(before_invalid)
            self.assertTrue(installer.health_check(opts)["ok"])

            # Immutable runtime files keep hash enforcement.
            runtime_file.write_text(runtime_file.read_text(encoding="utf-8") + "\n# tamper\n", encoding="utf-8")
            broken_runtime = installer.health_check(opts)
            self.assertFalse(broken_runtime["ok"])
            self.assertIn(
                "installed-file-mismatch",
                {item["code"] for item in broken_runtime["blocking"]},
            )

    def test_partial_result_artifacts_remain_retrievable_without_cache_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            before = sha256_file(cache)
            config, _ = make_config(tmp, cache=cache)
            store = registry.ArtifactRegistry(config)
            submitted = store.register_result(
                {
                    "contract": "research-result",
                    "draftVersion": 1,
                    "requestRef": "m9-partial-brief",
                    "findings": [
                        {
                            "claimDraft": "Partial validated finding retained before interruption.",
                            "evidence": [
                                {
                                    "rung": "sdk-docs-samples",
                                    "source": "synthetic local docs",
                                    "snippet": "local fixture line",
                                }
                            ],
                            "status": "`inferred`",
                            "statusValues": ["inferred"],
                            "confidence": None,
                            "notes": "Partial research result fixture.",
                        }
                    ],
                    "contradictions": [],
                    "cacheObservations": [],
                    "limitations": ["Simulated child interruption after partial evidence collection."],
                }
            )
            self.assertTrue(submitted["ok"])
            fetched = store.get_result(submitted["resultRef"], summary=False)
            self.assertEqual(fetched["resultId"], submitted["resultRef"])
            self.assertEqual(fetched["requestRef"], "m9-partial-brief")
            self.assertEqual(len(fetched["findings"]), 1)
            self.assertIn("Simulated child interruption", " ".join(fetched.get("limitations") or []))
            self.assertEqual(sha256_file(cache), before)


if __name__ == "__main__":
    unittest.main()
