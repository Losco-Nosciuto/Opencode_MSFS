from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from msfs_engine import config as config_mod
from msfs_engine import installer, registry, tooling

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


def _snapshot(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@unittest.skipIf(os.name == "nt", "POSIX sandbox tests use shell fixtures; Windows real run remains UNVERIFIED")
class M903CorrectionTests(unittest.TestCase):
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

    def test_placeholder_rendering_normalizes_separators_and_preserves_template_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root, "SDK Späce ü")
            cli = _fake_cli(root / "bin" / "opencode-cli")
            cfg_dir = root / "Config späce ü" / "opencode"
            data_dir = root / "Dati ü space" / "user"
            opts = _opts(
                root,
                src,
                cli,
                sdk_root=str(sdk),
                opencode_config_dir=cfg_dir,
                data_dir=data_dir,
            )
            installed = installer.install(opts)
            self.assertEqual(installed["status"], "installed")
            engine_data = load_json(cfg_dir / "msfs-cache" / "engine.json")
            staging = Path(engine_data["paths"]["staging"]).resolve()
            runtime_dir = (cfg_dir / "msfs-cache" / "runtime").resolve()
            self.assertFalse(staging.is_dir())  # installer never creates mutable staging upfront
            self.assertIn("Dati ü space", str(staging))

            source_updater = (src / "custom agent" / "msfs-cache-updater.md").read_text(encoding="utf-8")
            config = config_mod.load_config(cfg_dir / "msfs-cache" / "engine.json", env={})
            posix = installer._render_agent_text(
                source_updater,
                role="updater",
                source_root=runtime_dir,
                config=config,
                platform_name="posix",
            )
            self.assertIn(str(staging), posix)
            self.assertIn("`ingest_recover`", posix)
            self.assertNotIn("Remove-Item", posix)
            self.assertIn(f"resource: '{staging}/*'", posix)
            self.assertNotIn("declog_chat.py", posix)
            self.assertNotIn("split_extracts.py", posix)
            self.assertNotIn("inventory/*", posix)
            self.assertNotIn("\\<stem>", posix)
            self.assertNotIn("\\extracts", posix)
            self.assertNotIn(".cache_staging", posix)
            self.assertNotIn("{{REPO}}", posix)
            self.assertNotIn("{{STAGING}}", posix)

            windows = installer._render_agent_text(
                source_updater,
                role="updater",
                source_root=runtime_dir,
                config=config,
                platform_name="nt",
            )
            staging_win = str(staging).replace("/", "\\")
            self.assertIn(staging_win, windows)
            self.assertNotIn("{{STAGING}}", windows)
            self.assertNotIn("/extracts", windows)

            # Generic concatenation after placeholders (quotes, backticks, punctuation)
            snippet = (
                "`{{STAGING}}\\extracts\\<stem>_declog.txt`, "
                "`{{REPO}}\\utilities\\split_extracts.py`, {{SDK}}/Documentation/public. "
                "next {{STAGING}}/inventory/<stem>_inventory.json"
            )
            rendered_posix = installer._render_agent_text(
                snippet,
                role="updater",
                source_root=runtime_dir,
                config=config,
                platform_name="posix",
            )
            self.assertIn(f"`{staging}/extracts/<stem>_declog.txt`", rendered_posix)
            self.assertIn(f"`{runtime_dir}/utilities/split_extracts.py`", rendered_posix)
            self.assertIn(f"{staging}/inventory/<stem>_inventory.json", rendered_posix)
            self.assertNotIn("\\<stem>", rendered_posix)
            rendered_nt = installer._render_agent_text(
                snippet,
                role="updater",
                source_root=runtime_dir,
                config=config,
                platform_name="nt",
            )
            self.assertIn(f"`{staging_win}\\extracts\\<stem>_declog.txt`", rendered_nt)

    def test_standard_install_dump_preprocessing_and_handoff_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root, "SDK Späce ü")
            cli = _fake_cli(root / "bin" / "opencode-cli")
            cfg_dir = root / "Config späce ü" / "opencode"
            data_dir = root / "Dati ü space" / "user"
            opts = _opts(
                root,
                src,
                cli,
                sdk_root=str(sdk),
                opencode_config_dir=cfg_dir,
                data_dir=data_dir,
            )
            self.assertEqual(installer.install(opts)["status"], "installed")
            engine_data = load_json(cfg_dir / "msfs-cache" / "engine.json")
            staging = Path(engine_data["paths"]["staging"]).resolve()
            runtime_dir = (cfg_dir / "msfs-cache" / "runtime").resolve()
            updater_text = (cfg_dir / "agents" / "msfs-cache-updater.md").read_text(encoding="utf-8")
            runtime_before = _snapshot(runtime_dir)

            # Standard runtime remains self-contained without the source checkout.
            shutil.rmtree(src)
            self.assertFalse(src.exists())
            project = root / "Project späce ü"
            project.mkdir()
            dump = project / "dump späce ü.txt"
            dump.write_text(
                "[05/12/2026 10:00] dev_fixture\n"
                "MSFS 2024 dev note: fixture staging preprocessing.\n\n"
                "[05/12/2026 10:02] off_topic_fixture\n"
                "I love flying at sunset.\n",
                encoding="utf-8",
            )
            dump_hash = sha256_file(dump)

            # M9.09: the engine-owned ingestion workflow runs the canonical
            # shaping utilities from the self-contained installed runtime.
            config_path = cfg_dir / "msfs-cache" / "engine.json"
            prepared_proc = subprocess.run(
                [
                    sys_executable(),
                    "-B",
                    "-m",
                    "msfs_engine",
                    "ingest",
                    "prepare",
                    "--config",
                    str(config_path),
                    "--dump",
                    str(dump),
                ],
                cwd=runtime_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(prepared_proc.returncode, 0, msg=prepared_proc.stderr)
            prepared = json.loads(prepared_proc.stdout)["result"]
            self.assertTrue(prepared["inventoryPath"])
            inventory_path = Path(prepared["inventoryPath"])
            digest_path = Path(prepared["digestPath"])
            self.assertEqual(prepared["stem"], dump.stem)
            self.assertEqual(inventory_path, staging / "inventory" / f"{dump.stem}_inventory.json")
            self.assertEqual(digest_path, staging / "extracts" / f"{dump.stem}_declog.txt")
            self.assertTrue(inventory_path.is_file())
            self.assertTrue(digest_path.is_file())
            self.assertEqual(prepared["sourceDumpSha256"], dump_hash)
            self.assertEqual(sha256_file(dump), dump_hash)
            self.assertFalse(any("\\" in p.name for p in (staging / "extracts").iterdir()))
            self.assertFalse((runtime_dir / ".cache_staging").exists())
            self.assertEqual(_snapshot(runtime_dir), runtime_before)
            # Exact engine-returned extract paths are usable by Triage and preserve content.
            extract_path = next(Path(p) for p in prepared["extracts"] if p.endswith("_extract_01.md"))
            self.assertEqual(extract_path.parent, staging / "extracts")
            self.assertIn("dev_fixture", extract_path.read_text(encoding="utf-8"))
            # Repeated preparation for the same raw dump reuses the staged inventory.
            reuse_proc = subprocess.run(
                [
                    sys_executable(),
                    "-B",
                    "-m",
                    "msfs_engine",
                    "ingest",
                    "prepare",
                    "--config",
                    str(config_path),
                    "--dump",
                    str(dump),
                ],
                cwd=runtime_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(reuse_proc.returncode, 0, msg=reuse_proc.stderr)
            reused = json.loads(reuse_proc.stdout)["result"]
            self.assertTrue(reused["reused"])
            self.assertEqual(reused["inventoryPath"], str(inventory_path))
            self.assertEqual(reused["extracts"], prepared["extracts"])
            self.assertEqual(sha256_file(dump), dump_hash)
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["status"], "healthy")
            self.assertFalse(health["components"]["runtime"]["sourceOriginExists"])
            # Engine-managed staging remains under the configured staging root
            # and the installed runtime stays untouched.
            self.assertTrue(inventory_path.resolve().is_relative_to(staging))
            self.assertTrue(extract_path.resolve().is_relative_to(staging))
            self.assertFalse((runtime_dir / ".cache_staging").exists())
            self.assertEqual(_snapshot(runtime_dir), runtime_before)

    def test_partial_results_lookup_and_integral_long_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            config, config_path = make_config(root, cache=cache)
            before_cache = sha256_file(cache)
            long_claim = ("Synthetic long partial claim — " + "àèìòù ✓ 1234567890 " * 500 + "END-MARKER")
            long_snippet = ("Source snippet — " + "abcXYZ0123456789 " * 350 + "SNIPPET-END")
            self.assertGreater(len(long_claim), 2000)
            self.assertGreater(len(long_snippet), 2000)
            scout_draft = {
                "contract": "scout-result",
                "draftVersion": 1,
                "requestRef": "m9-partial-request",
                "sourceRung": "sdk-sources",
                "outcome": "incomplete",
                "findings": [
                    {
                        "claim": long_claim,
                        "evidence": [
                            {
                                "rung": "sdk-sources",
                                "source": "synthetic local SDK fixture:42",
                                "snippet": long_snippet,
                            }
                        ],
                        "status": "`inferred`",
                        "statusValues": ["inferred"],
                        "confidence": None,
                        "notes": "Verified partial finding retained before interruption.",
                    }
                ],
                "contradictionsWithinSource": [],
                "limitations": ["Assigned check incomplete; partial findings only."],
            }
            research_draft = {
                "contract": "research-result",
                "draftVersion": 1,
                "requestRef": "m9-partial-request",
                "findings": [
                    {
                        "claimDraft": long_claim,
                        "evidence": [
                            {
                                "rung": "sdk-sources",
                                "source": "synthetic local SDK fixture:42",
                                "snippet": long_snippet,
                            }
                        ],
                        "status": "`inferred`",
                        "statusValues": ["inferred"],
                        "confidence": None,
                        "notes": "Partial research result.",
                    }
                ],
                "contradictions": [],
                "cacheObservations": [],
                "limitations": ["Assigned research incomplete; verified findings only."],
            }
            scout_env = {
                "sessionID": "ses_m903_scout",
                "agent": "MSFS-Source-Scout",
                "chainAgents": ["MSFS-Source-Scout"],
            }
            research_env = {
                "sessionID": "ses_m903_research",
                "agent": "MSFS-Research-SubAgent",
                "chainAgents": ["MSFS-Research-SubAgent"],
            }
            submitted_scout = tooling.call_tool(
                "result_submit", {"draft": scout_draft}, config=config, runtime=scout_env
            )
            submitted_research = tooling.call_tool(
                "result_submit", {"draft": research_draft}, config=config, runtime=research_env
            )
            self.assertTrue(submitted_scout["ok"])
            self.assertTrue(submitted_research["ok"])
            self.assertNotEqual(submitted_scout["resultId"], submitted_research["resultId"])

            found = tooling.call_tool(
                "result_get", {"requestRef": "m9-partial-request"}, config=config, runtime=research_env
            )
            self.assertTrue(found["ok"])
            self.assertEqual(found["count"], 2)
            by_contract = {item["contract"]: item for item in found["results"]}
            self.assertEqual(by_contract["scout-result"]["outcome"], "incomplete")
            self.assertEqual(by_contract["scout-result"]["findingCount"], 1)
            self.assertIn("partial findings only", " ".join(by_contract["scout-result"]["limitations"]).lower())
            self.assertEqual(by_contract["research-result"]["findingCount"], 1)
            self.assertEqual(by_contract["research-result"]["requestRef"], "m9-partial-request")
            self.assertEqual(
                {item["resultRef"] for item in found["results"]},
                {submitted_scout["resultId"], submitted_research["resultId"]},
            )

            missing = tooling.call_tool(
                "result_get", {"requestRef": "no-such-request"}, config=config, runtime=research_env
            )
            self.assertEqual(missing["count"], 0)
            self.assertEqual(missing["results"], [])
            bad_lookup = tooling.validate_tool_input("result_get", {})
            self.assertTrue(bad_lookup)
            # Full envelope retrieval preserves a >2000-char claim and snippet byte-for-byte.
            full_scout = tooling.call_tool(
                "result_get",
                {"resultId": submitted_scout["resultId"], "full": True},
                config=config,
                runtime=scout_env,
            )
            self.assertEqual(full_scout["findings"][0]["claim"], long_claim)
            self.assertEqual(full_scout["findings"][0]["evidence"][0]["snippet"], long_snippet)
            self.assertTrue(full_scout["findings"][0]["claim"].endswith("END-MARKER"))
            self.assertTrue(full_scout["findings"][0]["evidence"][0]["snippet"].endswith("SNIPPET-END"))
            full_research = tooling.call_tool(
                "result_get",
                {"resultId": submitted_research["resultId"], "full": True},
                config=config,
                runtime=research_env,
            )
            self.assertEqual(full_research["findings"][0]["claimDraft"], long_claim)
            self.assertEqual(full_research["payloadSha256"], submitted_research["payloadSha256"])
            self.assertEqual(sha256_file(cache), before_cache)

            # The same full retrieval works through the canonical CLI path used by the plugin.
            envelope = {
                "arguments": {"resultId": submitted_scout["resultId"], "full": True},
                "runtime": {
                    "sessionID": "ses_m903_scout",
                    "agent": "MSFS-Source-Scout",
                    "messageID": "msg_m903",
                    "toolID": "tool_m903",
                    "chainAgents": ["MSFS-Source-Scout"],
                },
                "invocationId": "inv_m903",
            }
            cli_result = run_cli(
                "tool-call",
                "result_get",
                "--config",
                str(config_path),
                input_text=json.dumps(envelope),
            )
            self.assertEqual(cli_result.returncode, 0, msg=cli_result.stderr)
            cli_payload = json.loads(cli_result.stdout)["result"]
            self.assertEqual(cli_payload["findings"][0]["claim"], long_claim)
            self.assertEqual(cli_payload["findings"][0]["evidence"][0]["snippet"], long_snippet)
            self.assertEqual(sha256_file(cache), before_cache)

    def test_agent_prompts_require_progressive_partial_persistence_and_exact_paths(self) -> None:
        self.assertEqual(
            hashlib.sha256((REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )
        updater = (REPO_ROOT / "custom agent" / "msfs-cache-updater.md").read_text(encoding="utf-8").lower()
        for phrase in (
            "exact absolute paths printed/returned",
            "never rebuild a path",
            "exact extract path",
            "exact inventory path",
            "requestref",
            "never reconstruct",
        ):
            self.assertIn(phrase, updater, phrase)
        research = (REPO_ROOT / "custom agent" / "MSFS-Research-SubAgent.md").read_text(encoding="utf-8").lower()
        for phrase in (
            "partial `research-result`",
            "not after every tool call",
            "requestref",
            "never reconstruct truncated",
        ):
            self.assertIn(phrase, research, phrase)
        scout = (REPO_ROOT / "custom agent" / "MSFS-Source-Scout.md").read_text(encoding="utf-8").lower()
        for phrase in (
            "incomplete` scout-result may carry",
            "not after every tool call",
            "requestref",
            "never reconstruct truncated",
        ):
            self.assertIn(phrase, scout, phrase)
        orch = (REPO_ROOT / "custom agent" / "OpenCode MSFS.md").read_text(encoding="utf-8").lower()
        self.assertIn("call `result_get` with the brief's exact `requestref`", orch)
        writer = (REPO_ROOT / "custom agent" / "MSFS-Cache-Writer-Subagent.md").read_text(encoding="utf-8").lower()
        for phrase in ("never reconstruct truncated", "incomplete`/partial result"):
            self.assertIn(phrase, writer, phrase)


if __name__ == "__main__":
    unittest.main()
