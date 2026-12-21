from __future__ import annotations

import hashlib
import json
import re
import unittest
from pathlib import Path

from msfs_engine import installer, tooling

from _support import REPO_ROOT

TRIAGE_SHA256 = "eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5"
PRODUCT_AGENT_IDS = [
    "OpenCode MSFS",
    "msfs-cache-updater",
    "MSFS-Research-SubAgent",
    "MSFS-Source-Scout",
    "MSFS-Cache-Writer-Subagent",
    "plan-msfs",
    "triage-dump",
]
NATIVE_EXTRA_ACTIONS = [
    "automation_create",
    "automation_delete",
    "automation_list",
    "automation_pause",
    "automation_resume",
    "automation_update",
    "classify",
    "generate_image",
    "generate_video",
    "opencode_list_mcp_events",
    "opencode_list_mcp_resources",
    "opencode_models",
    "opencode_read_mcp_resource",
    "opencode_session_create",
    "opencode_session_interrupt",
    "opencode_session_move",
    "opencode_session_prompt",
    "opencode_session_rename",
    "opencode_worktree_create",
    "opencode_worktree_list",
]


def _extract_quoted_list(source: str, name: str) -> list[str]:
    match = re.search(rf"export const {name} = Object\.freeze\(\[(.*?)\]\)", source, re.S)
    if not match:
        raise AssertionError(f"{name} not found in runtime.mjs")
    return re.findall(r'"([^"]+)"', match.group(1))


class M915ExposureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.plugin_dir = REPO_ROOT / "plugin" / "msfs-cache"
        cls.index_source = (cls.plugin_dir / "index.ts").read_text(encoding="utf-8")
        cls.runtime_source = (cls.plugin_dir / "runtime.mjs").read_text(encoding="utf-8")
        cls.manifest = tooling.tool_manifest()

    def test_triage_file_hash_is_locked_and_unchanged(self) -> None:
        triage_path = REPO_ROOT / "custom agent" / "triage-dump.md"
        self.assertEqual(hashlib.sha256(triage_path.read_bytes()).hexdigest(), TRIAGE_SHA256)
        self.assertEqual(installer.TRIAGE_SHA256, TRIAGE_SHA256)

    def test_plugin_tool_registration_sets_permission_metadata_from_manifest_action(self) -> None:
        self.assertRegex(self.index_source, r"options:\s*\{\s*permission:\s*spec\.action\s*\}")
        self.assertIn("for (const registeredSpec of manifest.tools)", self.index_source)
        self.assertLess(
            self.index_source.index("applyRuntimeExposureTightening(ctx, manifest)"),
            self.index_source.index("ctx.tool.transform"),
        )
        self.assertIn('ctx.tool.hook("execute.before", (event: any) => exposureGuard.before(event))', self.index_source)
        self.assertIn("createExposureGuard({ manifest })", self.index_source)
        # Single-source manifest catalog: 17 tools share 15 permission actions.
        tools = self.manifest["tools"]
        self.assertEqual(len(tools), 17)
        actions = {tool["action"] for tool in tools}
        self.assertEqual(len(actions), 15)
        self.assertEqual(set(self.manifest["policy"]), actions)
        by_name = {tool["name"]: tool["action"] for tool in tools}
        self.assertEqual(by_name["cache_lookup"], by_name["entry_get"])
        self.assertEqual(by_name["result_get"], by_name["evidence_get"])
        self.assertEqual(by_name["cache_lookup"], "msfs_cache_lookup")
        self.assertEqual(by_name["result_get"], "msfs_registry_read")

    def test_runtime_exposure_constants_target_exact_product_agents_and_native_extras(self) -> None:
        self.assertEqual(_extract_quoted_list(self.runtime_source, "PRODUCT_AGENT_IDS"), PRODUCT_AGENT_IDS)
        self.assertEqual(_extract_quoted_list(self.runtime_source, "NATIVE_EXTRA_DENY_ACTIONS"), NATIVE_EXTRA_ACTIONS)
        for excluded in ("build", "plan", "general", "explore", "architect", "developer", "auditor"):
            self.assertNotIn(excluded, PRODUCT_AGENT_IDS)
        self.assertEqual(len(NATIVE_EXTRA_ACTIONS), 20)
        self.assertNotIn("opencode_worktree_remove", NATIVE_EXTRA_ACTIONS)

    def test_runtime_exposure_helpers_and_fail_closed_messages_are_present(self) -> None:
        for exported in (
            "export function applyAgentExposureTightening",
            "export async function applyRuntimeExposureTightening",
            "export function createExposureGuard",
            "export function exposureDenyActionsForAgent",
            "export function triageMsfsActions",
        ):
            self.assertIn(exported, self.runtime_source)
        self.assertIn("ctx.agent.transform is unavailable", self.runtime_source)
        self.assertIn('"execute"', self.runtime_source)
        self.assertIn('"subagent"', self.runtime_source)
        self.assertIn("E_TOOL_EXPOSURE", self.runtime_source)

    def test_permission_profiles_and_capability_policy_remain_single_source(self) -> None:
        profiles_file = self.plugin_dir / "permission-profiles.json"
        self.assertEqual(json.loads(profiles_file.read_text(encoding="utf-8")), tooling.permission_profiles())
        for action, policy in self.manifest["policy"].items():
            self.assertIn("allowedRoles", policy, action)
            self.assertIn("allowedChains", policy, action)
            self.assertIn("roleContracts", policy, action)
        self.assertEqual(self.manifest["policy"]["msfs_root_search"]["allowedRoles"], ["research", "scout", "planner"])
        self.assertEqual(self.manifest["policy"]["msfs_cache_apply_ordinary"]["allowedChains"], [["writer", "updater", "orchestrator"]])


if __name__ == "__main__":
    unittest.main()
