from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from msfs_engine import registry, tooling
from msfs_engine.errors import EngineError

from _support import BASELINE_CACHE, REPO_ROOT, load_json, make_config
from test_m6_agents import last_effect, parse_frontmatter

AGENTS_DIR = REPO_ROOT / "custom agent"
ORCHESTRATOR_FILE = "OpenCode MSFS.md"
ORCHESTRATOR_AGENT = "OpenCode MSFS"
TRIAGE_FILE = "triage-dump.md"
TRIAGE_SHA256 = "eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5"
SUBAGENT_FILES = {
    "updater": "msfs-cache-updater.md",
    "writer": "MSFS-Cache-Writer-Subagent.md",
    "research": "MSFS-Research-SubAgent.md",
    "scout": "MSFS-Source-Scout.md",
    "planner": "plan-msfs.md",
    "triage": "triage-dump.md",
}
ALLOWED_DELEGATES = {
    "msfs-cache-updater",
    "plan-msfs",
    "MSFS-Research-SubAgent",
    "general",
}
ALLOWED_ORCHESTRATOR_TOOLS = {
    "schema_summary",
    "cache_lookup",
    "entry_get",
    "version_gate",
    "result_get",
    "evidence_get",
    "authority_get",
    "cache_status",
}
ALLOWED_BUILTIN_ACTIONS = {
    "execute",
    "edit",
    "shell",
    "webfetch",
    "websearch",
    "subagent",
    "question",
    "external_directory",
    "read",
    "glob",
    "grep",
}


class M7OrchestratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profiles = tooling.permission_profiles()["roles"]
        cls.manifest = tooling.tool_manifest()
        cls.tool_actions = {
            tool["name"]: (tool["action"], tool["name"]) for tool in cls.manifest["tools"]
        }
        cls.orchestrator_path = AGENTS_DIR / ORCHESTRATOR_FILE
        cls.orchestrator_fields, cls.orchestrator_body = parse_frontmatter(
            cls.orchestrator_path
        )
        cls.orchestrator_text = cls.orchestrator_path.read_text(encoding="utf-8")
        cls.subagents = {
            role: parse_frontmatter(AGENTS_DIR / filename)
            for role, filename in SUBAGENT_FILES.items()
        }

    def test_single_primary_orchestrator_subagent_modes_and_triage_unchanged(self) -> None:
        files = {path.name for path in AGENTS_DIR.glob("*.md")}
        self.assertEqual(files, {ORCHESTRATOR_FILE, *SUBAGENT_FILES.values()})
        self.assertEqual(self.orchestrator_fields.get("mode"), "primary")
        self.assertGreater(self.orchestrator_fields.get("steps", 0), 0)
        self.assertTrue(str(self.orchestrator_fields.get("description", "")).strip())
        self.assertIn("OpenCode MSFS", self.orchestrator_fields["description"])
        for role, (fields, body) in self.subagents.items():
            self.assertEqual(fields.get("mode"), "subagent", role)
            self.assertTrue(body.strip(), role)
        primaries = []
        for path in AGENTS_DIR.glob("*.md"):
            fields, _body = parse_frontmatter(path)
            self.assertNotIn("model", fields, path.name)
            self.assertNotIn("provider", fields, path.name)
            self.assertNotIn("reasoning", fields, path.name)
            if fields.get("mode") == "primary":
                primaries.append(path.name)
            text = path.read_text(encoding="utf-8").lower()
            for forbidden in (
                "deepseek",
                "openai",
                "anthropic",
                "opencode-go/",
                "openrouter/",
            ):
                self.assertNotIn(forbidden, text, f"{path.name}: {forbidden}")
            self.assertNotIn("/home/losco_nosciuto", path.read_text(encoding="utf-8"))
        self.assertEqual(primaries, [ORCHESTRATOR_FILE])
        self.assertEqual(
            hashlib.sha256((AGENTS_DIR / TRIAGE_FILE).read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )

    def test_orchestrator_permissions_match_profiles_and_least_privilege_boundaries(self) -> None:
        permissions = self.orchestrator_fields["permissions"]
        for rule in permissions:
            self.assertEqual(set(rule), {"action", "resource", "effect"}, rule)
            self.assertIn(rule["effect"], {"allow", "deny", "ask"}, rule)
            self.assertTrue(
                rule["action"] in ALLOWED_BUILTIN_ACTIONS
                or rule["action"] in tooling.CAPABILITY_POLICY,
                rule,
            )
        # Plugin rules are exactly the generated orchestrator profile.
        plugin_rules = [rule for rule in permissions if rule["action"].startswith("msfs_")]
        expected_rules = self.profiles["orchestrator"]["permissionRules"]
        self.assertEqual(len(plugin_rules), len(expected_rules))
        for actual, expected in zip(plugin_rules, expected_rules):
            self.assertEqual(
                (actual["action"], actual["resource"], actual["effect"]),
                (expected["action"], expected["resource"], expected["effect"]),
            )
        # Built-in boundaries: no mutation, no network, no external SDK reads, no generic execute.
        for action, resource in (
            ("execute", "*"),
            ("edit", "*"),
            ("edit", "MSFS2024_informations.json"),
            ("shell", "**"),
            ("shell", "python3 -c print(1)"),
            ("webfetch", "*"),
            ("websearch", "*"),
            ("external_directory", "*"),
        ):
            self.assertEqual(
                last_effect(permissions, action, resource),
                "deny",
                f"{action} {resource}",
            )
        self.assertEqual(last_effect(permissions, "read", "*"), "allow")
        self.assertEqual(last_effect(permissions, "glob", "*"), "allow")
        self.assertEqual(last_effect(permissions, "grep", "*"), "allow")
        self.assertEqual(last_effect(permissions, "question", "*"), "allow")
        # Delegation allowlist preserves the approved graph and excludes direct Writer/Triage/Build.
        for delegate in ALLOWED_DELEGATES:
            self.assertEqual(
                last_effect(permissions, "subagent", delegate),
                "allow",
                delegate,
            )
        for delegate in (
            "MSFS-Cache-Writer-Subagent",
            "triage-dump",
            "MSFS-Source-Scout",
            "build",
            "general-child",
            "*",
        ):
            self.assertEqual(
                last_effect(permissions, "subagent", delegate),
                "deny",
                delegate,
            )
        # Orchestrator cannot apply or register authority.
        for action in (
            "msfs_cache_apply_ordinary",
            "msfs_cache_apply_structural",
            "msfs_authority_register",
            "msfs_result_submit",
            "msfs_evidence_register",
            "msfs_cache_recover",
        ):
            self.assertEqual(
                last_effect(permissions, action, "*"),
                "deny",
                action,
            )
        for action in (
            "msfs_schema_summary",
            "msfs_cache_lookup",
            "msfs_version_gate",
            "msfs_registry_read",
            "msfs_authority_get",
            "msfs_cache_diagnostics",
        ):
            self.assertEqual(
                last_effect(permissions, action, "*"),
                "allow",
                action,
            )
        self.assertEqual(
            load_json(REPO_ROOT / "plugin" / "msfs-cache" / "permission-profiles.json"),
            tooling.permission_profiles(),
        )
        for removed in ("validate_payload", "validate_preconditions"):
            self.assertNotIn(removed, tooling.TOOL_BY_NAME)
        for removed_action in ("msfs_validate_payload", "msfs_validate_preconditions"):
            self.assertNotIn(removed_action, tooling.CAPABILITY_POLICY)
            self.assertNotIn(removed_action, self.tool_actions.values())

    def test_orchestrator_alias_profile_and_runtime_chains(self) -> None:
        self.assertEqual(tooling.canonical_role(ORCHESTRATOR_AGENT), "orchestrator")
        self.assertEqual(tooling.canonical_role("msfs-orchestrator"), "orchestrator")
        self.assertIn(ORCHESTRATOR_AGENT, self.profiles["orchestrator"]["aliases"])

        def policy(tool: str, arguments: dict, agent: str, chain: list[str]) -> dict:
            return tooling.evaluate_runtime_policy(
                tool,
                arguments,
                agent=agent,
                chain_agents=chain,
            )

        self.assertTrue(policy("cache_lookup", {}, ORCHESTRATOR_AGENT, [ORCHESTRATOR_AGENT])["ok"])
        self.assertTrue(
            policy(
                "result_get",
                {"resultId": "res_0123456789abcdef01234567"},
                ORCHESTRATOR_AGENT,
                [ORCHESTRATOR_AGENT],
            )["ok"]
        )
        denied_role = policy(
            "cache_apply_ordinary",
            {"contract": "change-set"},
            ORCHESTRATOR_AGENT,
            [ORCHESTRATOR_AGENT],
        )
        self.assertFalse(denied_role["ok"])
        self.assertEqual(denied_role["code"], "E_CALLER_ROLE")
        self.assertEqual(
            policy(
                "authority_register",
                {"contract": "update-request"},
                ORCHESTRATOR_AGENT,
                [ORCHESTRATOR_AGENT],
            )["code"],
            "E_CALLER_ROLE",
        )
        self.assertEqual(
            policy(
                "result_submit",
                {"draft": {"contract": "research-result"}},
                ORCHESTRATOR_AGENT,
                [ORCHESTRATOR_AGENT],
            )["code"],
            "E_CALLER_ROLE",
        )
        self.assertTrue(
            policy(
                "cache_apply_ordinary",
                {"contract": "change-set"},
                "MSFS-Cache-Writer-Subagent",
                ["MSFS-Cache-Writer-Subagent", "msfs-cache-updater", ORCHESTRATOR_AGENT],
            )["ok"]
        )
        self.assertEqual(
            policy(
                "cache_apply_ordinary",
                {"contract": "change-set"},
                "MSFS-Cache-Writer-Subagent",
                ["MSFS-Cache-Writer-Subagent", "msfs-cache-updater"],
            )["code"],
            "E_CALLER_CHAIN",
        )
        self.assertTrue(
            policy(
                "cache_apply_structural",
                {"contract": "structural-request"},
                "msfs-cache-updater",
                ["msfs-cache-updater", ORCHESTRATOR_AGENT],
            )["ok"]
        )
        self.assertEqual(
            policy(
                "cache_apply_structural",
                {"contract": "structural-request"},
                "msfs-cache-updater",
                ["msfs-cache-updater"],
            )["code"],
            "E_CALLER_CHAIN",
        )
        self.assertTrue(
            policy(
                "result_submit",
                {"draft": {"contract": "research-result"}},
                "MSFS-Research-SubAgent",
                ["MSFS-Research-SubAgent", "plan-msfs", ORCHESTRATOR_AGENT],
            )["ok"]
        )
        self.assertEqual(
            policy(
                "cache_apply_ordinary",
                {"contract": "change-set"},
                "plan-msfs",
                ["plan-msfs", ORCHESTRATOR_AGENT],
            )["code"],
            "E_CALLER_ROLE",
        )
        self.assertEqual(
            policy(
                "cache_apply_ordinary",
                {"contract": "change-set"},
                "general",
                ["general", ORCHESTRATOR_AGENT],
            )["code"],
            "E_CALLER_ROLE",
        )

    def test_prompt_routes_guardrails_and_lightweight_scope(self) -> None:
        body = self.orchestrator_body
        lower = body.lower()
        for route in (
            "direct response",
            "cache consultation",
            "technical research",
            "development planning",
            "cache update",
            "dump ingestion",
            "implementation",
            "composite workflows",
        ):
            self.assertIn(route, lower, route)
        for phrase in (
            "shortest compatible path",
            "no tools or subagents",
            "never auto-start a cache update",
            "without implicit cache writing",
            "do not ask redundant approval",
            "msfs-cache-updater",
            "plan-msfs",
            "MSFS-Research-SubAgent",
            "MSFS-Source-Scout",
            "general",
            "build",
            "never call `MSFS-Cache-Writer-Subagent` or `triage-dump` directly",
            "build is delegable as a subagent",
            "never create an msfs-developer agent",
            "full sessionid exactly",
            "never retry the same failing call repeatedly",
            "do not spawn research on the planner's behalf",
            "contracts a/b/c",
            "fact (cited)",
            "inferred",
            "unknown",
            "msfs 2020",
            "msfs 2024",
            "absence of evidence is not proof",
            "hypotheses",
            "workarounds",
            "proof-of-concept",
            "experiment-failed",
            "model/provider/reasoning",
            "answered",
            "plan_ready",
            "change_set_completed",
            "needs_user_decision",
            "limited",
            "handoff_to_build",
        ):
            self.assertIn(phrase.lower(), lower, phrase)
        # Prompt stays lightweight and does not duplicate legacy engine procedures.
        self.assertLess(len(self.orchestrator_text.encode("utf-8")), 16000)
        for obsolete in (
            r"validate_cache\.py",
            r"get_entry_id\.py",
            r"show_ready\.py",
            r"Copy-Item",
            r"Rename-Item",
            r"ids_before",
            r"ids_after",
            r"cache_addition_",
        ):
            self.assertIsNone(re.search(obsolete, body), obsolete)
        known_tools = set(self.tool_actions)
        referenced = set(re.findall(r"`([a-z][a-z0-9_]*)`", body)) & known_tools
        self.assertTrue(referenced)
        for tool_name in referenced:
            self.assertIn(tool_name, ALLOWED_ORCHESTRATOR_TOOLS, tool_name)
            action, _ = self.tool_actions[tool_name]
            self.assertEqual(
                last_effect(
                    self.orchestrator_fields["permissions"], action, "*"
                ),
                "allow",
                tool_name,
            )

    def test_orchestrator_tool_calls_delegate_and_fail_closed_by_role(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            config, _ = make_config(root, cache=cache)

            def runtime(agent: str, chain: list[str]) -> dict:
                return {
                    "sessionID": f"ses_{agent}",
                    "agent": agent,
                    "messageID": "msg_m7",
                    "toolID": "tool_m7",
                    "chainAgents": chain,
                }

            lookup = tooling.call_tool(
                "cache_lookup",
                {"query": "vegetation", "limit": 1},
                config=config,
                runtime=runtime(ORCHESTRATOR_AGENT, [ORCHESTRATOR_AGENT]),
            )
            self.assertTrue(lookup["viewRef"].startswith("view_"))
            gate = tooling.call_tool(
                "version_gate",
                {"offline": True, "runId": "m7-orchestrator"},
                config=config,
                runtime=runtime(ORCHESTRATOR_AGENT, [ORCHESTRATOR_AGENT]),
            )
            self.assertEqual(gate["online"]["status"], "offline")

            store = registry.ArtifactRegistry(config)
            submitted = store.register_result(
                {
                    "contract": "research-result",
                    "draftVersion": 1,
                    "requestRef": "m7-item",
                    "findings": [],
                    "contradictions": [],
                    "cacheObservations": [],
                    "limitations": ["M7 synthetic result."],
                }
            )
            read_back = tooling.call_tool(
                "result_get",
                {"resultId": submitted["resultId"]},
                config=config,
                runtime=runtime(ORCHESTRATOR_AGENT, [ORCHESTRATOR_AGENT]),
            )
            self.assertEqual(read_back["resultId"], submitted["resultId"])
            self.assertEqual(read_back["contract"], "research-result")

            before = cache.read_bytes()
            denied_change_set = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": lookup["viewRef"],
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "M7 denied apply."}],
                "operations": [
                    {
                        "type": "entry.insert",
                        "category": "Scenery Objects",
                        "insertAfterId": None,
                        "entry": {
                            "title": "M7 denied entry",
                            "kind": "entry",
                            "claim": "M7 denied claim.",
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
                            "tags": [],
                            "_notes": None,
                        },
                    }
                ],
                "decisions": [{"operation": "entry.insert", "reason": "Denied role test."}],
                "authorityRef": [],
                "approvalRef": [],
            }
            with self.assertRaises(EngineError) as ctx:
                tooling.call_tool(
                    "cache_apply_ordinary",
                    denied_change_set,
                    config=config,
                    runtime=runtime(ORCHESTRATOR_AGENT, [ORCHESTRATOR_AGENT]),
                )
            self.assertEqual(ctx.exception.code, "E_CALLER_ROLE")
            with self.assertRaises(EngineError) as ctx:
                tooling.call_tool(
                    "authority_register",
                    {
                        "contract": "update-request",
                        "draftVersion": 1,
                        "requestedContract": "A",
                        "scope": "denied",
                        "authority": {"authorityRef": "auth-denied", "exactClaim": "Denied."},
                    },
                    config=config,
                    runtime=runtime(ORCHESTRATOR_AGENT, [ORCHESTRATOR_AGENT]),
                )
            self.assertEqual(ctx.exception.code, "E_CALLER_ROLE")
            self.assertEqual(cache.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
