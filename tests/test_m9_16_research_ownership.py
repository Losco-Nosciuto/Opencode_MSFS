from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from msfs_engine import installer

from _support import BASELINE_CACHE, OPERATIONAL_CACHE, REPO_ROOT, sha256_file
from test_m6_agents import last_effect, parse_frontmatter
from test_m8_installer import _fake_cli, _make_sdk, _opts, _source_tree

TRIAGE_SHA256 = "eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5"
AGENTS_DIR = REPO_ROOT / "custom agent"
OPERATIONAL_SHA = "9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb"


class M916ResearchOwnershipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.parsed = {
            "orchestrator": parse_frontmatter(AGENTS_DIR / "OpenCode MSFS.md"),
            "updater": parse_frontmatter(AGENTS_DIR / "msfs-cache-updater.md"),
            "writer": parse_frontmatter(AGENTS_DIR / "MSFS-Cache-Writer-Subagent.md"),
            "research": parse_frontmatter(AGENTS_DIR / "MSFS-Research-SubAgent.md"),
            "scout": parse_frontmatter(AGENTS_DIR / "MSFS-Source-Scout.md"),
            "planner": parse_frontmatter(AGENTS_DIR / "plan-msfs.md"),
        }

    def test_operational_cache_and_triage_are_not_modified_by_tests(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), OPERATIONAL_SHA)
        self.assertEqual(sha256_file(BASELINE_CACHE), OPERATIONAL_SHA)
        self.assertEqual(
            hashlib.sha256((AGENTS_DIR / "triage-dump.md").read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )

    def test_native_ownership_topology_and_depth_boundaries(self) -> None:
        root = self.parsed["orchestrator"][0]["permissions"]
        research = self.parsed["research"][0]["permissions"]
        updater = self.parsed["updater"][0]["permissions"]
        scout = self.parsed["scout"][0]["permissions"]
        planner = self.parsed["planner"][0]["permissions"]
        writer = self.parsed["writer"][0]["permissions"]

        # Orchestrator -> Research is allowed; direct Orchestrator -> Scout fan-out is removed.
        self.assertEqual(last_effect(root, "subagent", "MSFS-Research-SubAgent"), "allow")
        self.assertEqual(last_effect(root, "subagent", "MSFS-Source-Scout"), "deny")
        self.assertEqual(last_effect(root, "subagent", "msfs-cache-updater"), "allow")
        self.assertEqual(last_effect(root, "subagent", "plan-msfs"), "allow")
        self.assertEqual(last_effect(root, "subagent", "general"), "allow")
        for denied in ("MSFS-Cache-Writer-Subagent", "triage-dump", "build"):
            self.assertEqual(last_effect(root, "subagent", denied), "deny", denied)

        # Research may delegate exclusively to MSFS-Source-Scout.
        self.assertEqual(last_effect(research, "subagent", "MSFS-Source-Scout"), "allow")
        for denied in (
            "OpenCode MSFS",
            "msfs-cache-updater",
            "MSFS-Research-SubAgent",
            "MSFS-Cache-Writer-Subagent",
            "plan-msfs",
            "triage-dump",
            "general",
            "*",
        ):
            self.assertEqual(last_effect(research, "subagent", denied), "deny", f"research->{denied}")

        # Dump-ingestion topology is preserved: Updater still coordinates Scout directly,
        # while Research/Scout/Writer retain their read-only/no-write boundaries.
        for allowed in ("triage-dump", "MSFS-Research-SubAgent", "MSFS-Cache-Writer-Subagent", "MSFS-Source-Scout"):
            self.assertEqual(last_effect(updater, "subagent", allowed), "allow", f"updater->{allowed}")
        self.assertEqual(last_effect(updater, "subagent", "general"), "deny")
        self.assertEqual(last_effect(planner, "subagent", "MSFS-Research-SubAgent"), "allow")
        self.assertEqual(last_effect(planner, "subagent", "MSFS-Source-Scout"), "deny")
        self.assertEqual(last_effect(scout, "subagent", "*"), "deny")
        self.assertEqual(last_effect(writer, "subagent", "*"), "deny")
        for role, perms in (("research", research), ("scout", scout), ("writer", writer)):
            self.assertEqual(last_effect(perms, "execute", "*"), "deny", role)
            self.assertEqual(last_effect(perms, "edit", "*"), "deny", role)
            self.assertEqual(last_effect(perms, "shell", "**"), "deny", role)

    def test_orchestrator_prompt_keeps_adaptive_routes_and_removes_root_scout_fanout(self) -> None:
        text = self.parsed["orchestrator"][1]
        raw = (AGENTS_DIR / "OpenCode MSFS.md").read_text(encoding="utf-8")
        lowered = raw.lower()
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
            self.assertIn(route, lowered, route)
        for phrase in (
            "research owns the investigation end-to-end",
            "delegate once to `msfs-research-subagent`",
            "only to `msfs-source-scout`",
            "do not spawn scout yourself",
            "do not pre-read full scout envelopes or re-transfer results research will consolidate",
            "receive predominantly refs plus concise operational summaries",
            "`outcome`/counts/limits",
            "version_gate",
            "do not delegate research/scout or manually select/fetch official endpoints",
            "no tools or subagents",
            "never call `msfs-cache-writer-subagent` or `triage-dump` directly",
            "never call `msfs-source-scout` directly",
        ):
            self.assertIn(phrase, lowered, phrase)
        self.assertNotIn("coordinate `msfs-source-scout`", lowered)
        self.assertLess(len(raw.encode("utf-8")), 16000)

    def test_research_prompt_owns_end_to_end_research_and_brief_fidelity(self) -> None:
        raw = (AGENTS_DIR / "MSFS-Research-SubAgent.md").read_text(encoding="utf-8")
        lowered = raw.lower()
        for phrase in (
            "own the investigation end-to-end",
            "`subagent` may delegate only to `msfs-source-scout`",
            "orchestrator→research→scout",
            "under updater dump ingestion report the need to the updater instead",
            "depth 2",
            "brief's quoted claim/excerpt",
            "claim to verify, not evidence or authority",
            "preserve its exact wording and original qualifiers",
            "never attempt to read them or seek broader filesystem permission",
            "reuse references/results already acquired in the same cache view",
            "empty-query full-cache scan",
            "pagination beyond `hasmore=false`",
            "single failed url does not establish that an entire domain or source rung is unavailable",
            "never automatic fan-out, never other targets, never recursive delegation",
            "immutable artifact is the primary home",
            "`unknown` is honest evidence insufficiency, never by itself a reason to persist a cache entry",
            "`openquestioncandidates` are optional suggestions",
            "consolidate and stop when evidence answers or relevant sources cannot progress",
        ):
            self.assertIn(phrase, lowered, phrase)
        self.assertNotIn("never spawn scout yourself", lowered)
        self.assertNotIn("never spawn sub-agents", lowered)

    def test_updater_and_writer_prompts_encode_verbatim_brief_and_semantic_persistence(self) -> None:
        updater = self.parsed["updater"][1].lower()
        writer = self.parsed["writer"][1].lower()
        for phrase in (
            "research brief fidelity",
            "must include the relevant claim/excerpt **verbatim**",
            "original qualifiers",
            "the excerpt is the claim to verify, never evidence or authority",
            "never strengthen or rewrite it",
            "do not ask research to read staging extracts or broaden its filesystem permissions",
            "semantic persistence",
            "`unknown` status alone is not a justification to insert a cache entry",
            "`openquestioncandidates` are optional suggestions, not mandatory inserts",
            "avoid semantically overlapping persistent representations",
            "do not spawn a writer; record explicit `resolve` no-mutation per item",
            "reuse references/results already acquired in the same cache view",
            "pagination beyond `hasmore=false`",
            "do not impose rigid fetch caps or infer an entire domain unavailable from one failed url",
            "orchestrator→research→scout",
            "research under the updater must not attempt a third-level scout delegation",
        ):
            self.assertIn(phrase, updater, phrase)
        self.assertNotIn("cache_apply_ordinary", updater)
        for phrase in (
            "research artifacts are primary; `unknown` is not a mutation reason",
            "synthetic/benchmark-only claims",
            "meta-claims about verification failure",
            "terminal no-mutation recommendation",
            "avoid semantically overlapping persistent representations",
            "do not blanket-ban `unknown` entries or open questions",
            "`openquestioncandidates` are optional suggestions, not mandatory insertions",
            "concrete unresolved msfs/sdk question with real knowledge value",
            "reuse that candidate snapshot, referenced result artifacts and their `cacheobservations` with the same viewref",
            "never scan the whole cache, issue empty-query/high-limit scans",
            "repeat substantially the same lookup already answered in the same cache view",
            "paginate beyond `hasmore=false`/`total`",
            "further consultations must address a concrete gap, contradiction, cache-view change or necessary verification",
        ):
            self.assertIn(phrase, writer, phrase)

    def test_scout_single_url_limit_and_no_domain_inference(self) -> None:
        lowered = self.parsed["scout"][1].lower()
        for phrase in (
            "single failed url establishes only that locator failed, not that the entire domain/source rung is unavailable",
            "record the exact failure and try only a known/targeted alternative for a concrete new locator/reason, without sweeping",
            "unless concrete conditions changed",
            "never write files",
            "scout-result",
        ):
            self.assertIn(phrase, lowered, phrase)

    def test_standard_install_health_accepts_topology_and_check_agents_rejects_broken_delegation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            opts = _opts(root, src, cli, sdk_root=str(sdk))
            installed = installer.install(opts)
            self.assertEqual(installed["status"], "installed")
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["status"], "healthy")
            paths = installer._resolve_install_paths(opts)
            agent_path = paths.agents_dir / "MSFS-Research-SubAgent.md"
            original_research = agent_path.read_text(encoding="utf-8")
            self.assertIn("resource: MSFS-Source-Scout\n    effect: allow", original_research)

            def check_codes():
                _report, issues = installer._check_agents(paths, runtime_root=paths.runtime_dir)
                return {item.get("code") for item in issues}

            # Missing Research -> Scout allow is detected directly by _check_agents.
            broken = original_research.replace(
                "  - action: subagent\n    resource: MSFS-Source-Scout\n    effect: allow\n",
                "  - action: subagent\n    resource: MSFS-Source-Scout\n    effect: deny\n",
            )
            self.assertNotEqual(broken, original_research)
            agent_path.write_text(broken, encoding="utf-8")
            self.assertIn("agent-research-delegate-missing", check_codes())
            agent_path.write_text(original_research, encoding="utf-8")

            # Extra Research target allow (even after wildcard deny) is rejected by exact allow-list.
            extra_research = original_research.replace(
                "  - action: subagent\n    resource: MSFS-Source-Scout\n    effect: allow\n",
                "  - action: subagent\n    resource: MSFS-Source-Scout\n    effect: allow\n"
                "  - action: subagent\n    resource: general\n    effect: allow\n",
            )
            self.assertNotEqual(extra_research, original_research)
            agent_path.write_text(extra_research, encoding="utf-8")
            self.assertIn("agent-research-delegate-unexpected", check_codes())
            agent_path.write_text(original_research, encoding="utf-8")

            # Root direct Scout allow is rejected.
            root_path = paths.agents_dir / "OpenCode MSFS.md"
            original_root = root_path.read_text(encoding="utf-8")
            extra_root = original_root.replace(
                "  - action: subagent\n    resource: MSFS-Research-SubAgent\n    effect: allow\n",
                "  - action: subagent\n    resource: MSFS-Research-SubAgent\n    effect: allow\n"
                "  - action: subagent\n    resource: MSFS-Source-Scout\n    effect: allow\n",
            )
            self.assertNotEqual(extra_root, original_root)
            root_path.write_text(extra_root, encoding="utf-8")
            self.assertIn("agent-orchestrator-delegate-unexpected", check_codes())
            root_path.write_text(original_root, encoding="utf-8")
            self.assertTrue(installer._check_agents(paths, runtime_root=paths.runtime_dir)[0]["status"] == "ok")


if __name__ == "__main__":
    unittest.main()
