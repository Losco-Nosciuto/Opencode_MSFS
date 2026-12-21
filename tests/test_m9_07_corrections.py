from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from msfs_engine import apply as apply_mod
from msfs_engine import ingest, registry, tooling, validation, views, websearch
from msfs_engine.errors import EngineError

from _support import (
    BASELINE_CACHE,
    OPERATIONAL_CACHE,
    REPO_ROOT,
    load_json,
    make_config,
    run_cli,
    sha256_file,
    write_json,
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


def _research_draft(request_ref: str, claim: str = "Synthetic M9.07 research claim.") -> dict:
    return {
        "contract": "research-result",
        "draftVersion": 1,
        "requestRef": request_ref,
        "findings": [
            {
                "claimDraft": claim,
                "evidence": [
                    {
                        "rung": "sdk-sources",
                        "source": "synthetic local source:1",
                        "snippet": "Synthetic M9.07 snippet.",
                    }
                ],
                "status": "`inferred`",
                "statusValues": ["inferred"],
                "confidence": None,
                "notes": "Synthetic M9.07 recovery fixture finding.",
            }
        ],
        "contradictions": [],
        "cacheObservations": [],
        "limitations": ["Synthetic limitation."],
    }


def _scout_partial_draft(request_ref: str) -> dict:
    return {
        "contract": "scout-result",
        "draftVersion": 1,
        "requestRef": request_ref,
        "sourceRung": "sdk-sources",
        "outcome": "incomplete",
        "findings": [
            {
                "claim": "Synthetic partial M9.07 scout claim.",
                "evidence": [
                    {
                        "rung": "sdk-sources",
                        "source": "synthetic local source:2",
                        "snippet": "Synthetic partial snippet.",
                    }
                ],
                "status": "`inferred`",
                "statusValues": ["inferred"],
                "confidence": None,
                "notes": "Partial fixture finding.",
            }
        ],
        "contradictionsWithinSource": [],
        "limitations": ["Partial fixture result."],
    }


def _entry(title: str) -> dict:
    return {
        "title": title,
        "kind": "entry",
        "claim": "Synthetic M9.07 applied entry claim.",
        "status": "`inferred`",
        "statusValues": ["inferred"],
        "confidence": None,
        "sources": ["synthetic M9.07 source"],
        "user": None,
        "added": "2026-12-19",
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": ["m9.07"],
        "_notes": None,
    }


def _change_set(config) -> dict:
    view_ref = views.build_cache_view(config.paths.cache, config=config).view_ref
    return {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": view_ref,
        "date": "2026-12-19",
        "editionTrail": [{"date": "2026-12-19", "summary": "Synthetic M9.07 recovery edition."}],
        "operations": [
            {
                "type": "entry.insert",
                "category": "Scenery Objects",
                "insertAfterId": None,
                "entry": _entry("M9.07 recovery applied entry"),
            }
        ],
        "decisions": [{"operation": "entry.insert", "reason": "Synthetic M9.07 recovery test."}],
        "authorityRef": [],
        "approvalRef": [],
    }


class M907CorrectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._operational_before = sha256_file(OPERATIONAL_CACHE)
        self._fixture_before = sha256_file(BASELINE_CACHE)
        self._triage_before = hashlib.sha256(
            (REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()
        ).hexdigest()

    def tearDown(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), self._operational_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), self._fixture_before)
        self.assertEqual(
            hashlib.sha256((REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()).hexdigest(),
            self._triage_before,
        )

    def _setup_ingest(self, tmp: str):
        root = Path(tmp)
        cache = root / "MSFS2024_informations.json"
        shutil.copyfile(BASELINE_CACHE, cache)
        config, config_path = make_config(root, cache=cache)
        staging = Path(config.paths.staging)
        (staging / "extracts").mkdir(parents=True, exist_ok=True)
        (staging / "inventory").mkdir(parents=True, exist_ok=True)
        dump = root / "project" / "dump.txt"
        dump.parent.mkdir(parents=True, exist_ok=True)
        dump.write_text("[05/12/2026 10:00] fixture\nSynthetic dump fixture text.\n", encoding="utf-8")
        (staging / "extracts" / "dump_declog.txt").write_text("digested dump\n", encoding="utf-8")
        (staging / "extracts" / "cord_extract_01.md").write_text("extract text\n", encoding="utf-8")
        return root, config, config_path, cache, staging, dump

    def _write_inventory(self, staging: Path, items: list[dict], *, dump: Path, stem: str = "dump") -> Path:
        inventory = {
            "stem": stem,
            "sourceDump": str(dump),
            "sourceDumpSha256": sha256_file(dump),
            "digestPath": str(staging / "extracts" / f"{stem}_declog.txt"),
            "shaping": {"extracts": ["cord_extract_01.md"]},
            "items": items,
        }
        path = staging / "inventory" / f"{stem}_inventory.json"
        write_json(path, inventory)
        return path

    # ---- Web Search readiness ------------------------------------------------

    def test_websearch_readiness_states_and_headless_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "xdg-config" / "opencode"
            project = root / "project"
            cfg.mkdir(parents=True)
            project.mkdir()

            absent = websearch.readiness(cfg, directory=project)
            self.assertEqual(absent["status"], "absent")
            self.assertTrue(absent["valid"])
            self.assertFalse(absent["headlessProviderFormSafe"])
            self.assertFalse(absent["headlessWebSearchReady"])

            ok_cli = run_cli(
                "config",
                "websearch-readiness",
                "--opencode-config-dir",
                str(cfg),
                "--directory",
                str(project),
            )
            self.assertEqual(ok_cli.returncode, 0, msg=ok_cli.stderr)
            self.assertEqual(json.loads(ok_cli.stdout)["result"]["status"], "absent")

            headless_absent = run_cli(
                "config",
                "websearch-readiness",
                "--opencode-config-dir",
                str(cfg),
                "--directory",
                str(project),
                "--headless",
            )
            self.assertEqual(headless_absent.returncode, 1)
            self.assertEqual(
                json.loads(headless_absent.stderr)["error"]["code"],
                "E_WEBSEARCH_HEADLESS_UNSAFE",
            )

            cfg_file = cfg / "opencode.jsonc"
            cfg_file.write_text('{"websearch": {"provider": "custom-provider"}}\n', encoding="utf-8")
            before_bytes = cfg_file.read_bytes()
            configured = websearch.readiness(cfg, directory=project)
            self.assertEqual(configured["status"], "configured")
            self.assertEqual(configured["provider"], "custom-provider")
            self.assertTrue(configured["headlessProviderFormSafe"])
            self.assertTrue(configured["headlessWebSearchReady"])
            self.assertEqual(cfg_file.read_bytes(), before_bytes)
            for flags in (["--headless"], ["--headless", "--require-websearch"], ["--require-websearch"]):
                res = run_cli(
                    "config",
                    "websearch-readiness",
                    "--opencode-config-dir",
                    str(cfg),
                    "--directory",
                    str(project),
                    *flags,
                )
                self.assertEqual(res.returncode, 0, msg=res.stderr)
                self.assertEqual(json.loads(res.stdout)["result"]["status"], "configured")

            cfg_file.write_text('{"websearch": false}\n', encoding="utf-8")
            disabled = websearch.readiness(cfg, directory=project)
            self.assertEqual(disabled["status"], "disabled")
            self.assertTrue(disabled["headlessProviderFormSafe"])
            self.assertFalse(disabled["headlessWebSearchReady"])
            headless_disabled = run_cli(
                "config",
                "websearch-readiness",
                "--opencode-config-dir",
                str(cfg),
                "--directory",
                str(project),
                "--headless",
            )
            self.assertEqual(headless_disabled.returncode, 0, msg=headless_disabled.stderr)
            require_disabled = run_cli(
                "config",
                "websearch-readiness",
                "--opencode-config-dir",
                str(cfg),
                "--directory",
                str(project),
                "--headless",
                "--require-websearch",
            )
            self.assertEqual(require_disabled.returncode, 1)
            self.assertEqual(
                json.loads(require_disabled.stderr)["error"]["code"],
                "E_WEBSEARCH_NOT_READY",
            )

            invalid_payloads = [
                '{"websearch": true}\n',
                '{"websearch": []}\n',
                '{"websearch": {}}\n',
                '{"websearch": {"provider": ""}}\n',
                '{"websearch": {"provider": 42}}\n',
                '{"websearch": {"provider": "a", "extra": 1}}\n',
                '{broken\n',
            ]
            for payload in invalid_payloads:
                cfg_file.write_text(payload, encoding="utf-8")
                result = websearch.readiness(cfg, directory=project)
                self.assertEqual(result["status"], "invalid", payload)
                self.assertFalse(result["valid"], payload)
                self.assertFalse(result["headlessProviderFormSafe"], payload)
                preflight = run_cli(
                    "config",
                    "websearch-readiness",
                    "--opencode-config-dir",
                    str(cfg),
                    "--directory",
                    str(project),
                    "--headless",
                )
                self.assertEqual(preflight.returncode, 1, payload)
                self.assertEqual(
                    json.loads(preflight.stderr)["error"]["code"],
                    "E_WEBSEARCH_CONFIG_INVALID",
                )

    def test_websearch_jsonc_project_precedence_and_interactive_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "xdg-config" / "opencode"
            project = root / "project"
            nested = project / "packages" / "web"
            cfg.mkdir(parents=True)
            nested.mkdir(parents=True)
            global_file = cfg / "opencode.jsonc"
            global_text = (
                "{\n"
                "  // JSONC comment and trailing comma are supported by OpenCode V2.\n"
                '  "model": "some-provider/some-model",\n'
                '  "websearch": {"provider": "random",},\n'
                "}\n"
            )
            global_file.write_text(global_text, encoding="utf-8")
            before_global = global_file.read_bytes()
            result = websearch.readiness(cfg, directory=nested)
            self.assertEqual(result["status"], "configured")
            self.assertEqual(result["provider"], "random")
            self.assertEqual(global_file.read_bytes(), before_global)

            # Direct project config overrides global; nested .opencode overrides direct.
            (project / "opencode.json").write_text('{"websearch": {"provider": "direct"}}\n', encoding="utf-8")
            self.assertEqual(websearch.readiness(cfg, directory=nested)["provider"], "direct")
            dot = project / ".opencode"
            dot.mkdir()
            (dot / "opencode.jsonc").write_text(
                "{\n  /* project .opencode override */\n  \"websearch\": {\"provider\": \"dot-opencode\",},\n}\n",
                encoding="utf-8",
            )
            overridden = websearch.readiness(cfg, directory=nested)
            self.assertEqual(overridden["status"], "configured")
            self.assertEqual(overridden["provider"], "dot-opencode")
            self.assertTrue(any(src["kind"] == "project-opencode" for src in overridden["sources"]))
            # Interactive configuration remains compatible with absent websearch too.
            cfg_absent = root / "empty-config"
            cfg_absent.mkdir()
            isolated = root / "isolated"
            isolated.mkdir()
            interactive = websearch.readiness(cfg_absent, directory=isolated)
            self.assertEqual(interactive["status"], "absent")
            self.assertTrue(interactive["valid"])
            self.assertFalse(interactive["headlessProviderFormSafe"])
            # Unset env placeholder fails closed as invalid provider.
            global_file.write_text('{"websearch": {"provider": "{env:M9_07_UNSET_PROVIDER}"}}\n', encoding="utf-8")
            unset = websearch.readiness(cfg, directory=isolated, env={"OTHER": "x"})
            self.assertEqual(unset["status"], "invalid")
            (cfg / "opencode.jsonc").write_text(
                '{"websearch": {"provider": "{env:M9_07_PROVIDER}"}}\n', encoding="utf-8"
            )
            env_ok = websearch.readiness(cfg, directory=isolated, env={"M9_07_PROVIDER": "env-provider"})
            self.assertEqual(env_ok["status"], "configured")
            self.assertEqual(env_ok["provider"], "env-provider")

    # ---- interrupted dump recovery ------------------------------------------

    def test_ingest_recovery_classifies_interrupted_family_without_semantic_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache, staging, dump = self._setup_ingest(tmp)
            inventory = self._write_inventory(
                staging,
                [
                    {"id": "m1", "requestRef": "req_m1", "status": "done"},
                    {"id": "m2", "requestRef": "req_m2", "status": "researching"},
                    {"id": "m3", "requestRef": "req_m3", "status": "pending"},
                    {"id": "m4", "requestRef": "req_m4", "status": "cancelled"},
                ],
                dump=dump,
            )
            registry_store = registry.ArtifactRegistry(config)
            secret_claim = "SECRET_M907_CLAIM_TOKEN_" + "x" * 100
            secret_snippet = "SECRET_M907_SNIPPET_TOKEN_" + "y" * 100
            research = registry_store.register_result(
                _research_draft("req_m1", secret_claim)
            )
            scout = registry_store.register_result(_scout_partial_draft("req_m2"))
            artifact_dir = Path(config.paths.artifact)
            artifacts_before = _snapshot(artifact_dir)
            dump_before = sha256_file(dump)
            staging_before = _snapshot(staging)
            cache_before = cache.read_bytes()

            state = ingest.recover_state(config)
            by_id = {item["id"]: item for item in state["items"]}
            self.assertEqual(by_id["m1"]["category"], "completed")
            self.assertEqual(by_id["m1"]["resultRefs"], [research["resultId"]])
            self.assertEqual(by_id["m2"]["category"], "partial")
            self.assertEqual(by_id["m2"]["partialResultRefs"], [scout["resultId"]])
            self.assertEqual(by_id["m3"]["category"], "notStarted")
            self.assertEqual(by_id["m4"]["category"], "terminalNoMutation")
            self.assertEqual(state["notStarted"], ["m3"])
            self.assertEqual(state["partial"], ["m2"])
            self.assertEqual(state["completed"], ["m1"])
            self.assertIn("m1", [entry.get("itemId") for entry in state["pendingReconciliation"]])
            self.assertIn(research["resultId"], state["resume"]["reuseResultRefs"])
            self.assertIn(scout["resultId"], state["resume"]["preservePartialResultRefs"])
            self.assertTrue(state["sourceDump"]["matchesInventory"])
            self.assertFalse(state["cleanup"]["safe"])
            self.assertTrue(state["cleanup"]["candidates"])
            self.assertIn("inventory/dump_inventory.json", state["cleanup"]["candidates"])

            dumped_state = json.dumps(state, ensure_ascii=False)
            self.assertNotIn("SECRET_M907_CLAIM_TOKEN", dumped_state)
            self.assertNotIn("SECRET_M907_SNIPPET_TOKEN", dumped_state)
            self.assertNotIn(secret_snippet, dumped_state)
            # Read-only recovery and unsafe cleanup preserve everything.
            self.assertEqual(ingest.recover_state(config), state)
            attempted = ingest.recover_ingest(config, cleanup=True)
            self.assertFalse(attempted["cleanup"]["cleaned"])
            self.assertEqual(_snapshot(artifact_dir), artifacts_before)
            self.assertEqual(sha256_file(dump), dump_before)
            self.assertEqual(_snapshot(staging), staging_before)
            self.assertEqual(cache.read_bytes(), cache_before)
            # Registered artifacts are still directly recoverable without duplication.
            self.assertEqual(
                registry.ArtifactRegistry(config).find_results_by_request_ref("req_m1")["count"], 1
            )
            # Result metadata is idempotent and no duplicate artifacts appear.
            self.assertEqual(
                registry.ArtifactRegistry(config).find_results_by_request_ref("req_m2")["count"], 1
            )

    def test_ingest_safe_cleanup_after_completed_receipt_preserves_artifacts_dump(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, config_path, cache, staging, dump = self._setup_ingest(tmp)
            registry_store = registry.ArtifactRegistry(config)
            research = registry_store.register_result(_research_draft("req_applied"))
            receipt = apply_mod.CacheApplyEngine(config).apply(_change_set(config))
            self.assertTrue(receipt["ok"])
            inventory = self._write_inventory(
                staging,
                [
                    {
                        "id": "m1",
                        "requestRef": "req_applied",
                        "status": "done",
                        "resultRefs": [research["resultId"]],
                        "changeSetId": receipt["changeSetId"],
                        "receiptId": receipt["receiptId"],
                    }
                ],
                dump=dump,
            )
            artifact_dir = Path(config.paths.artifact)
            artifacts_before = _snapshot(artifact_dir)
            dump_before = sha256_file(dump)
            cache_before = cache.read_bytes()
            staging_before = _snapshot(staging)
            self.assertIn("extracts/cord_extract_01.md", staging_before)
            self.assertIn("extracts/dump_declog.txt", staging_before)

            state = ingest.recover_state(config)
            self.assertEqual(len(state["appliedChanges"]), 1)
            self.assertEqual(state["appliedChanges"][0]["changeSetId"], receipt["changeSetId"])
            self.assertEqual(state["appliedChanges"][0]["receiptId"], receipt["receiptId"])
            item = state["items"][0]
            self.assertEqual(item["category"], "completed")
            self.assertTrue(item["applied"])
            self.assertEqual(item["coverage"], "explicit-receipt")
            self.assertEqual(item["appliedReceipts"][0]["changeSetId"], receipt["changeSetId"])
            self.assertEqual(state["pendingReconciliation"], [])
            self.assertTrue(state["cacheValidation"]["ok"])
            self.assertTrue(state["cleanup"]["safe"], state["cleanup"]["reasons"])
            self.assertEqual(
                set(state["cleanup"]["candidates"]),
                {"inventory/dump_inventory.json", "extracts/dump_declog.txt", "extracts/cord_extract_01.md"},
            )
            # Repeated read-only recovery is deterministic, has one receipt, and mutates nothing.
            self.assertEqual(ingest.recover_state(config)["appliedChanges"], state["appliedChanges"])
            self.assertEqual(_snapshot(artifact_dir), artifacts_before)
            self.assertEqual(sha256_file(dump), dump_before)
            self.assertEqual(cache.read_bytes(), cache_before)

            dry = run_cli(
                "ingest",
                "recover",
                "--config",
                str(config_path),
                "--inventory",
                str(inventory),
                "--cleanup",
                "--dry-run",
            )
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            dry_result = json.loads(dry.stdout)["result"]
            self.assertTrue(dry_result["cleanup"]["safe"])
            self.assertFalse(dry_result["cleanup"]["cleaned"])
            self.assertEqual(_snapshot(staging), staging_before)

            cleaned = run_cli(
                "ingest",
                "recover",
                "--config",
                str(config_path),
                "--inventory",
                str(inventory),
                "--cleanup",
            )
            self.assertEqual(cleaned.returncode, 0, msg=cleaned.stderr)
            result = json.loads(cleaned.stdout)["result"]
            self.assertTrue(result["cleanup"]["safe"])
            self.assertTrue(result["cleanup"]["cleaned"])
            self.assertEqual(
                set(result["cleanup"]["removedFiles"]),
                {"inventory/dump_inventory.json", "extracts/dump_declog.txt", "extracts/cord_extract_01.md"},
            )
            self.assertEqual(_snapshot(staging), {})
            self.assertFalse((staging / "extracts").exists())
            self.assertFalse((staging / "inventory").exists())
            self.assertTrue(dump.is_file())
            self.assertEqual(sha256_file(dump), dump_before)
            self.assertEqual(_snapshot(artifact_dir), artifacts_before)
            self.assertEqual(cache.read_bytes(), cache_before)
            self.assertTrue(validation.validate_cache_file(cache)["ok"])

    def test_ingest_cleanup_blocks_on_pending_transaction_and_allows_terminal_no_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache, staging, dump = self._setup_ingest(tmp)
            registry_store = registry.ArtifactRegistry(config)
            research = registry_store.register_result(_research_draft("req_pending"))
            inventory = self._write_inventory(
                staging,
                [
                    {
                        "id": "m1",
                        "requestRef": "req_pending",
                        "status": "ready",
                        "resultRefs": [research["resultId"]],
                    }
                ],
                dump=dump,
            )
            # Explicit missing receipt is reported and blocks cleanup.
            inventory_data = load_json(inventory)
            inventory_data["items"][0]["changeSetId"] = "cs_missing_receipt"
            write_json(inventory, inventory_data)
            missing_receipt = ingest.recover_state(config)
            kinds = {entry["kind"] for entry in missing_receipt["pendingReconciliation"]}
            self.assertIn("receipt-missing", kinds)
            self.assertFalse(missing_receipt["cleanup"]["safe"])

            # Simulate an abruptly interrupted cache transaction (active journal).
            inventory_data["items"][0].pop("changeSetId")
            write_json(inventory, inventory_data)
            staging_before = _snapshot(staging)
            base_cache = cache.read_bytes()

            class SimulatedCrash(RuntimeError):
                pass

            def hook(stage, _record):
                if stage == "after_journal_ready":
                    raise SimulatedCrash("interrupted family before swap")

            with self.assertRaises(SimulatedCrash):
                apply_mod.CacheApplyEngine(config, fault_hook=hook).apply(_change_set(config))
            self.assertEqual(cache.read_bytes(), base_cache)
            pending_state = ingest.recover_state(config)
            kinds = {entry["kind"] for entry in pending_state["pendingReconciliation"]}
            self.assertIn("transaction-pending", kinds)
            self.assertFalse(pending_state["cleanup"]["safe"])
            attempted = ingest.recover_ingest(config, cleanup=True)
            self.assertFalse(attempted["cleanup"]["cleaned"])
            self.assertEqual(_snapshot(staging), staging_before)
            # Existing deterministic cache recovery reconciles the transaction; staging remains for resume.
            recovered = apply_mod.CacheApplyEngine(config).recover()
            self.assertTrue(recovered["recovered"])
            rolled = ingest.recover_state(config)
            self.assertIn(
                "transaction-rolled-back",
                {entry["kind"] for entry in rolled["pendingReconciliation"]},
            )
            self.assertFalse(rolled["cleanup"]["safe"])
            self.assertEqual(_snapshot(staging), staging_before)

        with tempfile.TemporaryDirectory() as tmp:
            # Terminal no-mutation outcomes are verifiable without application receipts.
            root, config, _config_path, cache, staging, dump = self._setup_ingest(tmp)
            self._write_inventory(
                staging,
                [
                    {"id": "drop-1", "requestRef": "req_drop", "status": "cancelled"},
                    {"id": "drop-2", "requestRef": "req_drop2", "status": "excluded"},
                ],
                dump=dump,
            )
            state = ingest.recover_state(config)
            self.assertEqual(state["terminalNoMutation"], ["drop-1", "drop-2"])
            self.assertEqual(state["pendingReconciliation"], [])
            self.assertTrue(state["cleanup"]["safe"], state["cleanup"]["reasons"])
            dump_before = sha256_file(dump)
            cache_before = cache.read_bytes()
            cleaned = ingest.recover_ingest(config, cleanup=True)
            self.assertTrue(cleaned["cleanup"]["cleaned"])
            self.assertEqual(_snapshot(staging), {})
            self.assertEqual(sha256_file(dump), dump_before)
            self.assertEqual(cache.read_bytes(), cache_before)

    def test_ingest_recover_tool_permissions_and_prompt_use_software_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache, staging, dump = self._setup_ingest(tmp)
            self._write_inventory(staging, [], dump=dump)
            updater_runtime = {
                "sessionID": "ses_m907_updater",
                "agent": "msfs-cache-updater",
                "messageID": "msg_m907",
                "toolID": "tool_m907",
                "chainAgents": ["msfs-cache-updater", "OpenCode MSFS"],
            }
            result = tooling.call_tool(
                "ingest_recover", {"cleanup": False}, config=config, runtime=updater_runtime
            )
            self.assertEqual(result["cleanup"]["safe"], False)
            self.assertIn("no-work-items", result["cleanup"]["reasons"])
            with self.assertRaises(EngineError) as ctx:
                tooling.call_tool(
                    "ingest_recover",
                    {},
                    config=config,
                    runtime={
                        "sessionID": "ses_m907_research",
                        "agent": "MSFS-Research-SubAgent",
                        "messageID": "msg_m907",
                        "toolID": "tool_m907",
                        "chainAgents": ["MSFS-Research-SubAgent"],
                    },
                )
            self.assertEqual(ctx.exception.code, "E_CALLER_ROLE")
            profiles = tooling.permission_profiles()["roles"]
            for role, profile in profiles.items():
                rule = next(r for r in profile["permissionRules"] if r["action"] == "msfs_ingest_recover")
                self.assertEqual(rule["effect"], "allow" if role == "updater" else "deny", role)
            updater = (REPO_ROOT / "custom agent" / "msfs-cache-updater.md").read_text(encoding="utf-8")
            self.assertIn("`ingest_recover`", updater)
            self.assertIn("cleanup=true", updater)
            self.assertNotIn("Remove-Item", updater)
            self.assertIn(
                "never manually delete staging",
                updater.lower(),
            )
            # Triage remains byte-identical.
            self.assertEqual(
                hashlib.sha256((REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()).hexdigest(),
                TRIAGE_SHA256,
            )


if __name__ == "__main__":
    unittest.main()
