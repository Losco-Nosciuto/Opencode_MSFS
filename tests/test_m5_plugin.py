from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from msfs_engine import approval, apply as apply_mod, authority, journal, ledger, schema, tooling, validation
from msfs_engine.errors import EngineError

from _support import BASELINE_CACHE, REPO_ROOT, load_json, make_config, run_cli, write_json


def _env(tmp: str):
    root = Path(tmp)
    cache = root / "MSFS2024_informations.json"
    shutil.copyfile(BASELINE_CACHE, cache)
    config, config_path = make_config(root, cache=cache)
    return config, config_path, cache


def _entry(title: str) -> dict:
    return {
        "title": title,
        "kind": "entry",
        "claim": "Synthetic M5 Python test claim.",
        "status": "`inferred`",
        "statusValues": ["inferred"],
        "confidence": None,
        "sources": ["synthetic"],
        "user": None,
        "added": "2026-12-19",
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": ["m5"],
        "_notes": None,
    }


def _change_set(view_ref: str, title: str = "M5 Python tool entry") -> dict:
    return {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": view_ref,
        "date": "2026-12-19",
        "editionTrail": [{"date": "2026-12-19", "summary": "M5 Python tool test."}],
        "operations": [
            {
                "type": "entry.insert",
                "category": "Scenery Objects",
                "insertAfterId": None,
                "entry": _entry(title),
            }
        ],
        "decisions": [{"operation": "entry.insert", "reason": "M5 test."}],
        "authorityRef": [],
        "approvalRef": [],
    }


def _structural(approval_ref: str, title: str = "M5 Python structural cat") -> dict:
    return {
        "contract": "structural-request",
        "draftVersion": 1,
        "approvalRef": approval_ref,
        "editionTrail": [{"date": "2026-12-19", "summary": "M5 Python structural test."}],
        "operations": [
            {"type": "category.add", "title": title, "afterCategory": "Scenery Objects", "reserved": None}
        ],
    }


def _minimal_tool_inputs() -> dict[str, dict]:
    return {
        "schema_summary": {},
        "cache_lookup": {},
        "entry_get": {"entryId": "9580789a-649e-59d7-821c-17423d1dcfe0"},
        "version_gate": {"offline": True},
        "result_submit": {
            "draft": {
                "contract": "research-result",
                "draftVersion": 1,
                "requestRef": "m5-minimal",
                "findings": [],
                "contradictions": [],
                "cacheObservations": [],
                "limitations": ["Minimal schema fixture."],
            }
        },
        "result_get": {"resultId": "res_0123456789abcdef01234567"},
        "evidence_register": {
            "proposal": {
                "contract": "source-evidence",
                "draftVersion": 1,
                "locator": "synthetic source",
                "rung": "sdk-sources",
                "snippet": "synthetic snippet",
            }
        },
        "evidence_get": {"evidenceId": "ev_0123456789abcdef01234567"},
        "evidence_mark": {"evidenceId": "ev_0123456789abcdef01234567", "state": "source-consulted"},
        "authority_register": {
            "contract": "update-request",
            "draftVersion": 1,
            "requestedContract": "A",
            "scope": "Maintainer clarification",
            "authority": {"authorityRef": "auth-1", "exactClaim": "Exact claim."},
        },
        "authority_get": {"authorityRef": "auth-1"},
        "cache_apply_ordinary": _change_set("view_000000000000000000000000"),
        "cache_apply_structural": _structural("placeholder"),
        "cache_status": {},
        "cache_recover": {},
        "ingest_recover": {},
        "root_search": {"pattern": "fixture"},
    }


class M5ToolingTests(unittest.TestCase):
    def test_tool_manifest_profiles_and_single_source_policy(self) -> None:
        manifest = tooling.tool_manifest()
        self.assertEqual(manifest["manifestVersion"], tooling.TOOL_MANIFEST_VERSION)
        names = [tool["name"] for tool in manifest["tools"]]
        self.assertEqual(len(names), len(set(names)))
        actions = {tool["action"] for tool in manifest["tools"]}
        self.assertEqual(actions, set(manifest["policy"]))
        self.assertTrue({"msfs_cache_lookup", "msfs_result_submit", "msfs_cache_apply_ordinary", "msfs_cache_apply_structural", "msfs_authority_register"} <= actions)
        # Profiles file is generated from the same source and every role has every action.
        file_profiles = load_json(REPO_ROOT / "plugin" / "msfs-cache" / "permission-profiles.json")
        self.assertEqual(file_profiles, tooling.permission_profiles())
        profile_roles = file_profiles["roles"]
        self.assertEqual(set(profile_roles), set(manifest["roles"]))
        for role, profile in profile_roles.items():
            rule_actions = {rule["action"] for rule in profile["permissionRules"]}
            self.assertEqual(rule_actions, actions, role)
            for action in actions:
                rule = next(r for r in profile["permissionRules"] if r["action"] == action)
                allowed = role in manifest["policy"][action]["allowedRoles"]
                self.assertEqual(rule["effect"], "allow" if allowed else "deny", (role, action))
        # Matrix-required deny edges.
        for role in ("triage", "general"):
            self.assertTrue(all(rule["effect"] == "deny" for rule in profile_roles[role]["permissionRules"]))
        for role in ("research", "scout", "writer", "orchestrator", "updater", "planner"):
            self.assertEqual(
                next(r["effect"] for r in profile_roles[role]["permissionRules"] if r["action"] == "msfs_cache_apply_ordinary"),
                "allow" if role == "writer" else "deny",
            )
            self.assertEqual(
                next(r["effect"] for r in profile_roles[role]["permissionRules"] if r["action"] == "msfs_cache_apply_structural"),
                "allow" if role == "updater" else "deny",
            )
        self.assertEqual(manifest["policy"]["msfs_cache_apply_ordinary"]["allowedChains"], [["writer", "updater", "orchestrator"]])
        self.assertEqual(manifest["policy"]["msfs_cache_apply_structural"]["allowedChains"], [["updater", "orchestrator"]])
        self.assertEqual(manifest["policy"]["msfs_result_submit"]["roleContracts"], {"research": "research-result", "scout": "scout-result"})
        self.assertEqual(manifest["policy"]["msfs_authority_register"]["allowedRoles"], ["updater"])

        # Every tool input schema is valid for a minimal input and rejects unknown fields.
        minimal = _minimal_tool_inputs()
        self.assertEqual(set(minimal), set(names))
        for name, sample in minimal.items():
            self.assertEqual(tooling.validate_tool_input(name, sample), [], name)
            invalid = dict(sample)
            invalid["__unexpected_extra_field__"] = True
            self.assertTrue(tooling.validate_tool_input(name, invalid), name)

        # Schema and policy rules are also enforced when the engine is called directly.
        self.assertEqual(tooling.validate_tool_input("no_such_tool", {}), [{"path": "$.tool", "message": "unknown tool: 'no_such_tool'"}])
        denied = tooling.evaluate_runtime_policy(
            "cache_apply_ordinary",
            minimal["cache_apply_ordinary"],
            agent="msfs-cache-writer",
            chain_agents=["msfs-cache-writer"],
        )
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["code"], "E_CALLER_CHAIN")
        allowed = tooling.evaluate_runtime_policy(
            "cache_apply_ordinary",
            minimal["cache_apply_ordinary"],
            agent="MSFS-Cache-Writer-Subagent",
            chain_agents=["MSFS-Cache-Writer-Subagent", "msfs-cache-updater", "msfs-orchestrator"],
        )
        self.assertTrue(allowed["ok"], allowed)
        contract_denied = tooling.evaluate_runtime_policy(
            "result_submit",
            {"draft": {"contract": "scout-result"}},
            agent="MSFS-Research-SubAgent",
            chain_agents=["MSFS-Research-SubAgent"],
        )
        self.assertFalse(contract_denied["ok"])
        self.assertEqual(contract_denied["code"], "E_CALLER_CONTRACT")

    def test_tool_call_cli_dispatches_services_and_records_structured_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, config_path, cache = _env(tmp)
            runtime = {
                "sessionID": "ses_tool_test",
                "agent": "msfs-research",
                "messageID": "msg_1",
                "toolID": "tool_1",
                "chainAgents": ["msfs-research"],
            }
            envelope = {"arguments": {"query": "vegetation", "limit": 1}, "runtime": runtime, "invocationId": "inv_m5_1"}
            ok = run_cli(
                "tool-call", "cache_lookup", "--config", str(config_path), input_text=json.dumps(envelope)
            )
            self.assertEqual(ok.returncode, 0, msg=ok.stderr)
            payload = json.loads(ok.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["tool"], "cache_lookup")
            self.assertTrue(payload["result"]["viewRef"].startswith("view_"))

            # Invalid tool arguments are rejected with the engine error envelope and ledger failure.
            bad_env = {"arguments": {"query": "x", "bogus": 1}, "runtime": runtime, "invocationId": "inv_m5_2"}
            bad = run_cli(
                "tool-call", "cache_lookup", "--config", str(config_path), input_text=json.dumps(bad_env)
            )
            self.assertEqual(bad.returncode, 2)
            self.assertEqual(json.loads(bad.stderr)["error"]["code"], "E_TOOL_ARGUMENT")

            # Runtime policy is enforced again by Python even if CLI tool-call is called directly.
            denied_env = {
                "arguments": _change_set(payload["result"]["viewRef"]),
                "runtime": {
                    "sessionID": "ses_denied",
                    "agent": "msfs-research",
                    "messageID": "msg_2",
                    "toolID": "tool_2",
                    "chainAgents": ["msfs-research"],
                },
                "invocationId": "inv_m5_3",
            }
            denied = run_cli(
                "tool-call", "cache_apply_ordinary", "--config", str(config_path), input_text=json.dumps(denied_env)
            )
            self.assertEqual(denied.returncode, 1)
            self.assertEqual(json.loads(denied.stderr)["error"]["code"], "E_CALLER_ROLE")

            ledger_data = load_json(Path(config.paths.state) / "tool_ledger.json")
            self.assertEqual(ledger_data["counters"]["attempts"], 3)
            self.assertEqual(ledger_data["counters"]["executed"], 1)
            self.assertEqual(ledger_data["counters"]["failed"], 2)
            summary = run_cli("ledger", "summary", "--config", str(config_path))
            self.assertEqual(summary.returncode, 0, msg=summary.stderr)
            summary_data = json.loads(summary.stdout)["result"]
            self.assertEqual(summary_data["counters"]["attempts"], 3)

    def test_tool_call_services_for_schema_version_registry_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, config_path, cache = _env(tmp)
            runtime = {
                "sessionID": "ses_services",
                "agent": "MSFS-Research-SubAgent",
                "messageID": "msg_s",
                "toolID": "tool_s",
                "chainAgents": ["MSFS-Research-SubAgent"],
            }

            def call(tool: str, arguments: dict, agent: str = "MSFS-Research-SubAgent", chain=None) -> dict:
                env = {
                    "arguments": arguments,
                    "runtime": {
                        **runtime,
                        "agent": agent,
                        "chainAgents": chain or [agent],
                    },
                    "invocationId": f"inv_{tool}_{os.urandom(4).hex()}",
                }
                result = run_cli(
                    "tool-call", tool, "--config", str(config_path), input_text=json.dumps(env)
                )
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                return json.loads(result.stdout)["result"]

            summary = call("schema_summary", {})
            self.assertIn("guide", summary)
            importable_fields = {f["name"] for f in summary["guide"]["fields"]}
            self.assertIn("claim", importable_fields)

            gate = call("version_gate", {"runId": "m5-test", "offline": True})
            self.assertEqual(gate["online"]["status"], "offline")
            self.assertFalse(gate["remoteChecked"])

            result_draft = {
                "contract": "research-result",
                "draftVersion": 1,
                "requestRef": "request-1",
                "findings": [
                    {
                        "claimDraft": "Synthetic research finding.",
                        "evidence": [
                            {"rung": "sdk-sources", "source": "synthetic source", "snippet": "snippet"}
                        ],
                        "status": "`inferred`",
                        "statusValues": ["inferred"],
                        "confidence": None,
                        "notes": "Synthetic M5 test.",
                    }
                ],
                "contradictions": [],
                "cacheObservations": [],
                "limitations": [],
            }
            submitted = call("result_submit", {"draft": result_draft})
            self.assertTrue(submitted["ok"])
            result_id = submitted["resultId"]
            got = call("result_get", {"resultId": result_id})
            self.assertEqual(got["resultId"], result_id)

            evidence = call(
                "evidence_register",
                {
                    "proposal": {
                        "contract": "source-evidence",
                        "draftVersion": 1,
                        "locator": "synthetic source",
                        "rung": "sdk-sources",
                        "snippet": "synthetic snippet",
                    }
                },
            )
            self.assertTrue(evidence["ok"])
            evidence_id = evidence["evidenceId"]
            found = call("evidence_get", {"locator": "synthetic source", "rung": "sdk-sources"})
            self.assertGreaterEqual(found["total"], 1)
            marked = call("evidence_mark", {"evidenceId": evidence_id, "state": "source-consulted", "note": "test"})
            self.assertTrue(marked["updated"])

            # Agent-facing validation catalog entries are removed; validation remains
            # in the authoritative submit/apply engines and CLI admin commands.
            with self.assertRaises(EngineError) as unknown_tool:
                tooling.call_tool("validate_payload", {"payload": result_draft}, config=config, runtime=runtime)
            self.assertEqual(unknown_tool.exception.code, "E_TOOL_UNKNOWN")
            self.assertNotIn("validate_payload", tooling.TOOL_BY_NAME)
            self.assertNotIn("validate_preconditions", tooling.TOOL_BY_NAME)
            from msfs_engine import views

            cache_data = load_json(cache)
            view_ref = views._make_view_ref(__import__("hashlib").sha256(cache.read_bytes()).hexdigest())
            # CLI admin validation commands remain available without agent catalog tools.
            admin_payload = Path(tmp) / "admin_validation.json"
            write_json(admin_payload, result_draft)
            cli_validate = run_cli(
                "validate",
                "payload",
                "--file",
                str(admin_payload),
                "--contract",
                "research-result",
            )
            self.assertEqual(cli_validate.returncode, 0, msg=cli_validate.stderr)
            self.assertTrue(json.loads(cli_validate.stdout)["report"]["ok"])
            pre_payload = Path(tmp) / "preconditions.json"
            write_json(pre_payload, _change_set(view_ref, "M5 precondition validation"))
            cli_pre = run_cli(
                "validate",
                "preconditions",
                "--config",
                str(config_path),
                "--payload",
                str(pre_payload),
            )
            self.assertEqual(cli_pre.returncode, 0, msg=cli_pre.stderr)
            self.assertTrue(json.loads(cli_pre.stdout)["report"]["ok"])

    def test_consent_mutating_cli_checks_cache_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "shared_cache.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            config_a, _ = make_config(root / "a", cache=cache)
            config_b, cfg_b_path = make_config(root / "b", cache=cache)
            engine = apply_mod.CacheApplyEngine(config_a)
            with self.assertRaises(EngineError) as ctx:
                engine.apply(_structural("placeholder", "Consent Binding Cat"))
            self.assertEqual(ctx.exception.code, "E_APPROVAL_REQUIRED")
            pending_id = ctx.exception.details["pendingId"]
            # Incompatible configuration cannot deny/approve consent under another state layout.
            denied = run_cli(
                "consent", "deny", "--config", str(cfg_b_path), "--pending-id", pending_id
            )
            self.assertEqual(denied.returncode, 1)
            self.assertEqual(json.loads(denied.stderr)["error"]["code"], "E_CACHE_CONFIG_CONFLICT")
            record = approval.LocalApprovalStore(config_a).get(pending_id)
            self.assertEqual(record["status"], "pending")

    def test_no_model_provider_or_hardcoded_home_paths_in_plugin_sources(self) -> None:
        plugin_root = REPO_ROOT / "plugin"
        self.assertTrue(plugin_root.is_dir())
        for path in plugin_root.rglob("*"):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("/home/losco_nosciuto", text, msg=str(path))
            lowered = text.lower()
            for forbidden in ("deepseek", "openai", "anthropic", "opencode-go/"):
                self.assertNotIn(forbidden, lowered, msg=f"{path}: {forbidden}")

    def test_node_plugin_runtime_suite(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node executable unavailable")
        result = subprocess.run(
            [node, "--test", str(REPO_ROOT / "plugin" / "msfs-cache" / "tests" / "runtime.test.mjs")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=180,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(result.returncode, 0, msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}")


if __name__ == "__main__":
    unittest.main()
