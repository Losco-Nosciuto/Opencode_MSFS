from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

from msfs_engine import apply as apply_mod
from msfs_engine import approval, authority, tooling, views
from msfs_engine.errors import EngineError

from _support import BASELINE_CACHE, REPO_ROOT, load_json, make_config

AGENTS_DIR = REPO_ROOT / "custom agent"
AGENT_FILES = {
    "updater": "msfs-cache-updater.md",
    "writer": "MSFS-Cache-Writer-Subagent.md",
    "research": "MSFS-Research-SubAgent.md",
    "scout": "MSFS-Source-Scout.md",
    "planner": "plan-msfs.md",
    "triage": "triage-dump.md",
}
TRIAGE_SHA256 = "eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5"
ORCHESTRATOR_FILE = "OpenCode MSFS.md"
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
ALLOWED_EFFECTS = {"allow", "deny", "ask"}


def _unquote(value: str) -> str:
    value = value.strip()
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    if value.startswith('"') and value.endswith('"'):
        return json.loads(value)
    return value


def parse_frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise AssertionError(f"{path}: missing opening frontmatter delimiter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise AssertionError(f"{path}: missing closing frontmatter delimiter")
    header_lines = text[4:end].splitlines()
    body = text[end + len("\n---\n") :]
    fields: dict[str, Any] = {}
    permissions: list[dict[str, str]] = []
    index = 0
    while index < len(header_lines):
        line = header_lines[index]
        if not line.strip():
            index += 1
            continue
        if line.startswith("  "):
            raise AssertionError(f"{path}: unexpected indented line outside permissions: {line!r}")
        key, sep, raw_value = line.partition(":")
        if not sep:
            raise AssertionError(f"{path}: invalid frontmatter line {line!r}")
        key = key.strip()
        raw_value = raw_value.strip()
        if key == "permissions":
            if raw_value:
                raise AssertionError(f"{path}: permissions must be a block list")
            index += 1
            current: dict[str, str] | None = None
            while index < len(header_lines) and (
                header_lines[index].startswith("  ")
                or header_lines[index].strip().startswith("#")
                or not header_lines[index].strip()
            ):
                item_line = header_lines[index]
                if not item_line.strip() or item_line.strip().startswith("#"):
                    index += 1
                    continue
                if item_line.startswith("  - "):
                    if current is not None:
                        permissions.append(current)
                    current = {}
                    content = item_line[4:]
                    item_key, item_sep, item_value = content.partition(":")
                    if not item_sep:
                        raise AssertionError(f"{path}: invalid permission item {item_line!r}")
                    current[item_key.strip()] = _unquote(item_value)
                elif item_line.startswith("    ") and current is not None:
                    sub_key, sub_sep, sub_value = item_line.strip().partition(":")
                    if not sub_sep:
                        raise AssertionError(f"{path}: invalid permission field {item_line!r}")
                    current[sub_key.strip()] = _unquote(sub_value)
                else:
                    raise AssertionError(f"{path}: invalid permission line {item_line!r}")
                index += 1
            if current is not None:
                permissions.append(current)
            fields["permissions"] = permissions
            continue
        if key in fields:
            raise AssertionError(f"{path}: duplicate frontmatter key {key}")
        fields[key] = _unquote(raw_value)
        index += 1
    if "steps" in fields:
        fields["steps"] = int(fields["steps"])
    return fields, body


def last_effect(permissions: list[dict[str, str]], action: str, resource: str, *, default: str = "allow") -> str:
    effect = default
    for rule in permissions:
        if fnmatch.fnmatchcase(action, rule["action"]) and fnmatch.fnmatchcase(resource, rule["resource"]):
            effect = rule["effect"]
    return effect


class M6AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profiles = tooling.permission_profiles()["roles"]
        cls.manifest = tooling.tool_manifest()
        cls.tool_actions = {
            tool["name"]: (tool["action"], tool["name"]) for tool in cls.manifest["tools"]
        }
        cls.parsed = {}
        for role, filename in AGENT_FILES.items():
            cls.parsed[role] = parse_frontmatter(AGENTS_DIR / filename)

    def test_agent_set_modes_triage_unchanged_and_no_model_hardcoding(self) -> None:
        self.assertEqual(
            {p.name for p in AGENTS_DIR.glob("*.md")},
            set(AGENT_FILES.values()) | {ORCHESTRATOR_FILE},
        )
        triage_bytes = (AGENTS_DIR / AGENT_FILES["triage"]).read_bytes()
        self.assertEqual(hashlib.sha256(triage_bytes).hexdigest(), TRIAGE_SHA256)
        for role, (fields, body) in self.parsed.items():
            path = AGENTS_DIR / AGENT_FILES[role]
            self.assertIn("description", fields)
            self.assertTrue(str(fields["description"]).strip())
            self.assertEqual(fields.get("mode"), "subagent", role)
            self.assertGreater(fields.get("steps", 0), 0, role)
            self.assertNotIn("model", fields, role)
            self.assertNotIn("provider", fields, role)
            text = path.read_text(encoding="utf-8").lower()
            for forbidden in ("deepseek", "openai", "anthropic", "opencode-go/", "openrouter/"):
                self.assertNotIn(forbidden, text, f"{path}: {forbidden}")
            self.assertNotIn("/home/losco_nosciuto", path.read_text(encoding="utf-8"))
            self.assertTrue(body.strip())
            # V2 permissions: list of ordered {action, resource, effect} objects.
            self.assertIsInstance(fields.get("permissions"), list)
            self.assertGreater(len(fields["permissions"]), 0, role)
            for rule in fields["permissions"]:
                self.assertEqual(set(rule), {"action", "resource", "effect"}, f"{role}: {rule}")
                self.assertTrue(rule["action"])
                self.assertTrue(rule["resource"])
                self.assertIn(rule["effect"], ALLOWED_EFFECTS, f"{role}: {rule}")

    def test_frontmatter_permissions_match_approved_plugin_profiles_exactly(self) -> None:
        policy_by_action = dict(tooling.CAPABILITY_POLICY)
        for role in ("updater", "writer", "research", "scout", "planner"):
            fields, _body = self.parsed[role]
            permissions = fields["permissions"]
            for rule in permissions:
                action = rule["action"]
                self.assertTrue(
                    action in ALLOWED_BUILTIN_ACTIONS or action in policy_by_action,
                    f"{role}: unknown permission action {action!r}",
                )
            expected_rules = self.profiles[role]["permissionRules"]
            plugin_rules = [rule for rule in permissions if rule["action"].startswith("msfs_")]
            self.assertEqual(len(plugin_rules), len(expected_rules), role)
            for actual, expected in zip(plugin_rules, expected_rules):
                self.assertEqual(
                    (actual["action"], actual["resource"], actual["effect"]),
                    (expected["action"], expected["resource"], expected["effect"]),
                    role,
                )
            for action in policy_by_action:
                self.assertEqual(
                    last_effect(permissions, action, "*"),
                    "allow" if role in policy_by_action[action]["allowedRoles"] else "deny",
                    f"{role}: {action}",
                )
        # Role-specific capability boundaries in the frontmatter.
        updater_perms = self.parsed["updater"][0]["permissions"]
        writer_perms = self.parsed["writer"][0]["permissions"]
        research_perms = self.parsed["research"][0]["permissions"]
        scout_perms = self.parsed["scout"][0]["permissions"]
        planner_perms = self.parsed["planner"][0]["permissions"]
        self.assertEqual(last_effect(updater_perms, "msfs_cache_apply_structural", "*"), "allow")
        self.assertEqual(last_effect(updater_perms, "msfs_cache_apply_ordinary", "*"), "deny")
        self.assertEqual(last_effect(updater_perms, "msfs_authority_register", "*"), "allow")
        self.assertEqual(last_effect(writer_perms, "msfs_cache_apply_ordinary", "*"), "allow")
        self.assertEqual(last_effect(writer_perms, "msfs_cache_apply_structural", "*"), "deny")
        for role_perms in (research_perms, scout_perms, planner_perms):
            self.assertEqual(last_effect(role_perms, "msfs_cache_apply_ordinary", "*"), "deny")
            self.assertEqual(last_effect(role_perms, "msfs_cache_apply_structural", "*"), "deny")
        self.assertEqual(last_effect(research_perms, "msfs_authority_register", "*"), "deny")
        self.assertEqual(last_effect(scout_perms, "msfs_result_submit", "*"), "allow")
        self.assertEqual(last_effect(planner_perms, "msfs_cache_lookup", "*"), "allow")

    def test_builtin_permission_boundaries_preserved(self) -> None:
        expected_edit = {
            "updater": {"inventory": "deny", "cache": "deny"},
            "writer": {"cache": "deny", "staging": "deny"},
            "research": {"staging": "deny", "cache": "deny"},
            "scout": {"cache": "deny", "any": "deny"},
            "planner": {"plan": "allow", "project": "deny"},
        }
        targets = {
            "inventory": ".cache_staging/inventory/items_inventory.json",
            "cache": "MSFS2024_informations.json",
            "staging": ".cache_staging/ingestion/foo.json",
            "any": "notes.txt",
            "plan": "~/.opencode/plan/plan.md",
            "project": "src/main.py",
        }
        for role, expectations in expected_edit.items():
            perms = self.parsed[role][0]["permissions"]
            for label, expected in expectations.items():
                self.assertEqual(
                    last_effect(perms, "edit", targets[label]),
                    expected,
                    f"{role} edit {label}",
                )
        # No agent may run apply or mutate cache via shell/edit fallback.
        for role in ("writer", "research", "scout", "planner"):
            perms = self.parsed[role][0]["permissions"]
            self.assertEqual(last_effect(perms, "execute", "*"), "deny", role)
            self.assertEqual(last_effect(perms, "edit", "MSFS2024_informations.json"), "deny", role)
        # M9.09: the engine owns dump shaping/inventory; Updater has no shell
        # utility allowlist and cannot edit staged inventory JSON directly.
        updater_perms = self.parsed["updater"][0]["permissions"]
        shell_rules = [rule for rule in updater_perms if rule["action"] == "shell" and rule["effect"] == "allow"]
        self.assertEqual(shell_rules, [])
        self.assertEqual(last_effect(updater_perms, "shell", 'python "x/utilities/declog_chat.py"'), "deny")
        self.assertEqual(last_effect(updater_perms, "edit", "staging/inventory/dump_inventory.json"), "deny")
        self.assertEqual(last_effect(updater_perms, "edit", "MSFS2024_informations.json"), "deny")
        for utility in ("declog_chat.py", "declogger_FS2020_manualonly.py", "split_extracts.py"):
            self.assertTrue((REPO_ROOT / "utilities" / utility).is_file(), utility)
        # Subagent allowlist preserves the approved delegation graph.
        for role in ("updater", "writer", "research", "scout", "planner"):
            perms = self.parsed[role][0]["permissions"]
            if role == "updater":
                for allowed_agent in ("triage-dump", "MSFS-Research-SubAgent", "MSFS-Cache-Writer-Subagent", "MSFS-Source-Scout"):
                    self.assertEqual(last_effect(perms, "subagent", allowed_agent), "allow")
                self.assertEqual(last_effect(perms, "subagent", "general"), "deny")
            elif role == "planner":
                self.assertEqual(last_effect(perms, "subagent", "MSFS-Research-SubAgent"), "allow")
                self.assertEqual(last_effect(perms, "subagent", "MSFS-Source-Scout"), "deny")
            elif role == "research":
                # M9.16: Research may delegate exclusively to MSFS-Source-Scout.
                self.assertEqual(last_effect(perms, "subagent", "MSFS-Source-Scout"), "allow")
                for denied in (
                    "msfs-cache-updater",
                    "MSFS-Research-SubAgent",
                    "MSFS-Cache-Writer-Subagent",
                    "plan-msfs",
                    "triage-dump",
                    "general",
                    "*",
                ):
                    self.assertEqual(last_effect(perms, "subagent", denied), "deny", denied)
            else:
                self.assertEqual(last_effect(perms, "subagent", "MSFS-Research-SubAgent"), "deny")
                self.assertEqual(last_effect(perms, "subagent", "MSFS-Source-Scout"), "deny")
        self.assertEqual(last_effect(self.parsed["updater"][0]["permissions"], "question", "*"), "allow")
        self.assertEqual(last_effect(self.parsed["research"][0]["permissions"], "question", "*"), "deny")

    def test_referenced_tools_are_allowed_and_no_obsolete_procedures_remain(self) -> None:
        known_tool_names = set(self.tool_actions)
        obsolete_patterns = [
            r"validate_cache\.py",
            r"get_entry_id\.py",
            r"show_ready\.py",
            r"Copy-Item",
            r"Rename-Item",
            r"research_ready_",
            r"flushed_",
            r"ids_before",
            r"ids_after",
            r"cache_addition_",
            r"MSFS2024_informations\.json\.bak",
            r"msfs2024-knowledge",
        ]
        for role in ("updater", "writer", "research", "scout", "planner"):
            fields, body = self.parsed[role]
            perms = fields["permissions"]
            referenced_tools = set(re.findall(r"`([a-z][a-z0-9_]*)`", body)) & known_tool_names
            self.assertTrue(referenced_tools, role)
            for tool_name in referenced_tools:
                action, _ = self.tool_actions[tool_name]
                self.assertEqual(
                    last_effect(perms, action, "*"),
                    "allow",
                    f"{role} references disallowed tool {tool_name} ({action})",
                )
            for pattern in obsolete_patterns:
                self.assertIsNone(re.search(pattern, body), f"{role} still references obsolete {pattern}")

    def test_required_responsibilities_guardrails_and_acceptance_updates_are_present(self) -> None:
        bodies = {role: parsed[1] for role, parsed in self.parsed.items()}
        updater = bodies["updater"]
        for phrase in (
            "Contracts A/B/C",
            "authority_register",
            "flaggedConflicts",
            "cache_apply_structural",
            "E_APPROVAL_REQUIRED",
            "--auto",
            "consent approve",
            "triage-dump",
            "MSFS-Research-SubAgent",
            "MSFS-Cache-Writer-Subagent",
            "MSFS-Source-Scout",
            "cache_recover",
            "CHECKPOINT 1",
            "CHECKPOINT 2",
            "CHECKPOINT 3",
            "never poll",
            "never manually edit the cache",
            "entry.update",
            "entry.merge",
        ):
            self.assertIn(phrase.lower(), updater.lower(), phrase)
        self.assertNotIn("cache_apply_ordinary", updater)
        self.assertNotIn("contract gap", updater.lower())
        writer = bodies["writer"]
        for phrase in (
            "cache_apply_ordinary",
            "result_get",
            "entry.insert",
            "entry.update",
            "entry.merge",
            "crossReference.add",
            "related.add",
            "openQuestion.resolve",
            "E_BASE_CONFLICT",
            "authorityRef",
            "never delete",
            "do **not** rebase",
            "never to the whole batch",
            "existing authoritative claim",
        ):
            self.assertIn(phrase.lower(), writer.lower(), phrase)
        self.assertNotIn("contract gap", writer.lower())
        research = bodies["research"]
        for phrase in (
            "cache_lookup",
            "version_gate",
            "result_submit",
            "research-result",
            "scoutRefs",
            "evidence_register",
            "fact (cited)",
            "inferred",
            "unknown",
            "MSFS 2020",
            "2024",
            "contradictions",
            "limitations",
            "absence of evidence is not proof",
            "hypotheses",
            "workarounds",
        ):
            self.assertIn(phrase.lower(), research.lower(), phrase)
        self.assertNotIn("cache_apply", research.lower())
        scout = bodies["scout"]
        for phrase in (
            "scout-result",
            "result_submit",
            "outcome",
            "findings",
            "silent",
            "source-unavailable",
            "incomplete",
            "technical-error",
            "contradictionsWithinSource",
            "limitations",
            "cache_lookup",
            "version_gate",
            "never write files",
        ):
            self.assertIn(phrase.lower(), scout.lower(), phrase)
        self.assertNotIn("cache_apply", scout.lower())
        planner = bodies["planner"]
        for phrase in (
            "project-agnostic",
            "code outranks prose",
            "~/.opencode/plan",
            "absence of evidence is not proof",
            "hypotheses & pocs",
            "experiment-failed",
            "fact (cited)",
            "inferred",
            "unknown",
            "PLAN.md",
            "cache_lookup",
            "version_gate",
            "result_get",
            "never write the cache",
        ):
            self.assertIn(phrase.lower(), planner.lower(), phrase)
        self.assertNotIn("cache_apply", planner.lower())

    def test_representative_isolated_agent_workflow_and_chain_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            config, _ = make_config(root, cache=cache)

            def runtime(agent: str, chain: list[str]) -> dict:
                return {
                    "sessionID": f"ses_{agent}",
                    "agent": agent,
                    "messageID": "msg_m6",
                    "toolID": "tool_m6",
                    "chainAgents": chain,
                }

            orchestrator = "msfs-orchestrator"
            updater = "msfs-cache-updater"
            writer = "msfs-cache-writer"
            research = "MSFS-Research-SubAgent"
            scout = "MSFS-Source-Scout"
            triage = "triage-dump"
            writer_chain = [writer, updater, orchestrator]
            updater_chain = [updater, orchestrator]

            # Research submits a structured result; Writer reads the full ref directly.
            result_draft = {
                "contract": "research-result",
                "draftVersion": 1,
                "requestRef": "m6-item-1",
                "findings": [
                    {
                        "claimDraft": "M6 synthetic cited finding.",
                        "evidence": [
                            {"rung": "sdk-sources", "source": "synthetic-sdk/file.py:1", "snippet": "synthetic snippet"}
                        ],
                        "status": "`inferred`",
                        "statusValues": ["inferred"],
                        "confidence": None,
                        "notes": "Synthetic M6 fixture.",
                    }
                ],
                "contradictions": [],
                "cacheObservations": [],
                "limitations": ["Synthetic fixture only."],
            }
            submitted = tooling.call_tool(
                "result_submit",
                {"draft": result_draft},
                config=config,
                runtime=runtime(research, [research]),
            )
            self.assertTrue(submitted["ok"])
            fetched = tooling.call_tool(
                "result_get",
                {"resultId": submitted["resultId"], "full": True},
                config=config,
                runtime=runtime(writer, writer_chain),
            )
            self.assertEqual(fetched["requestRef"], "m6-item-1")

            # Contract-A registration belongs to Updater; Writer applies entry.insert with the ref.
            exact = "M6 maintainer exact claim — preserved verbatim."
            registered = tooling.call_tool(
                "authority_register",
                {
                    "contract": "update-request",
                    "draftVersion": 1,
                    "requestedContract": "A",
                    "scope": "M6 maintainer clarification",
                    "authority": {
                        "authorityRef": "auth-m6-1",
                        "exactClaim": exact,
                        "flaggedConflicts": ["synthetic research conflict"],
                    },
                },
                config=config,
                runtime=runtime(updater, updater_chain),
            )
            self.assertEqual(registered["exactClaim"], exact)
            view_ref = tooling.call_tool(
                "cache_lookup", {}, config=config, runtime=runtime(writer, writer_chain)
            )["viewRef"]
            entry = {
                "title": "M6 authoritative fixture entry",
                "kind": "entry",
                "claim": {"fromAuthority": "auth-m6-1"},
                "status": "`user-typed (authoritative)`",
                "statusValues": ["user-typed (authoritative)"],
                "confidence": None,
                "sources": ["maintainer statement"],
                "user": None,
                "added": "2026-12-19",
                "updated": None,
                "resolved": None,
                "supersedes": [],
                "related": [],
                "tags": ["m6"],
                "_notes": None,
            }
            change_set = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["A", "C"],
                "viewRef": view_ref,
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "M6 fixture edition."}],
                "operations": [
                    {
                        "type": "entry.insert",
                        "category": "Scenery Objects",
                        "insertAfterId": None,
                        "authorityRef": "auth-m6-1",
                        "entry": entry,
                    }
                ],
                "decisions": [{"operation": "entry.insert", "reason": "M6 fixture."}],
                "authorityRef": ["auth-m6-1"],
                "approvalRef": [],
            }
            receipt = tooling.call_tool(
                "cache_apply_ordinary",
                change_set,
                config=config,
                runtime=runtime(writer, writer_chain),
            )
            self.assertEqual(receipt["state"], "completed")
            data = load_json(cache)
            saved = next(
                e for c in data["categories"] for e in c["entries"] if e["title"] == "M6 authoritative fixture entry"
            )
            self.assertEqual(saved["claim"], exact)

            # Contract-A authoritative correction updates the existing entry in place
            # with operation-level authority and preserves its identity.
            exact_correction = "M6.01 corrected maintainer claim — exact subset preserved verbatim."
            registered_correction = tooling.call_tool(
                "authority_register",
                {
                    "contract": "update-request",
                    "draftVersion": 1,
                    "requestedContract": "A",
                    "scope": "M6.01 maintainer correction of an existing entry",
                    "authority": {
                        "authorityRef": "auth-m6-2",
                        "exactClaim": exact_correction,
                        "flaggedConflicts": ["synthetic correction conflict"],
                    },
                },
                config=config,
                runtime=runtime(updater, updater_chain),
            )
            self.assertEqual(registered_correction["exactClaim"], exact_correction)
            update_view_ref = tooling.call_tool(
                "cache_lookup", {}, config=config, runtime=runtime(writer, writer_chain)
            )["viewRef"]
            update_change_set = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["A", "C"],
                "viewRef": update_view_ref,
                "date": "2026-12-19",
                "editionTrail": [
                    {
                        "date": "2026-12-19",
                        "summary": "M6.01 maintainer correction; conflict flagged without altering the exact claim.",
                    }
                ],
                "operations": [
                    {
                        "type": "entry.update",
                        "entryId": saved["id"],
                        "authorityRef": "auth-m6-2",
                        "changes": {
                            "claim": {"fromAuthority": "auth-m6-2"},
                            "status": "`user-typed (authoritative)`",
                            "statusValues": ["user-typed (authoritative)"],
                            "updated": {"date": "2026-12-19", "note": "M6.01 authoritative correction."},
                        },
                    }
                ],
                "decisions": [{"operation": "entry.update", "reason": "M6.01 authoritative correction."}],
                "authorityRef": ["auth-m6-2"],
                "approvalRef": [],
            }
            update_receipt = tooling.call_tool(
                "cache_apply_ordinary",
                update_change_set,
                config=config,
                runtime=runtime(writer, writer_chain),
            )
            self.assertEqual(update_receipt["state"], "completed")
            self.assertIn("authority-a", update_receipt.get("flags", []))
            self.assertEqual(update_receipt["counts"]["entriesUpdated"], 1)
            self.assertEqual(update_receipt["modifiedEntryIds"], [saved["id"]])
            corrected = next(
                e
                for c in load_json(cache)["categories"]
                for e in c["entries"]
                if e["id"] == saved["id"]
            )
            self.assertEqual(corrected["claim"], exact_correction)
            self.assertEqual(corrected["status"], "`user-typed (authoritative)`")
            self.assertEqual(corrected["statusValues"], ["user-typed (authoritative)"])
            self.assertEqual(corrected["title"], saved["title"])
            self.assertEqual(corrected["kind"], saved["kind"])
            self.assertEqual(corrected["added"], saved["added"])
            self.assertEqual(corrected["updated"]["date"], "2026-12-19")

            # Unauthorized roles/capabilities are fail-closed before any change.
            before = cache.read_bytes()
            for tool_name, arguments, agent, chain, code in (
                ("cache_apply_ordinary", change_set, research, [research], "E_CALLER_ROLE"),
                ("cache_apply_ordinary", change_set, updater, updater_chain, "E_CALLER_ROLE"),
                ("cache_apply_ordinary", change_set, writer, [writer], "E_CALLER_CHAIN"),
                ("cache_apply_structural", {
                    "contract": "structural-request",
                    "draftVersion": 1,
                    "approvalRef": "placeholder",
                    "editionTrail": [{"date": "2026-12-19", "summary": "x"}],
                    "operations": [{"type": "category.add", "title": "M6 denied Cat"}],
                }, writer, writer_chain, "E_CALLER_ROLE"),
                ("cache_apply_structural", {
                    "contract": "structural-request",
                    "draftVersion": 1,
                    "approvalRef": "placeholder",
                    "editionTrail": [{"date": "2026-12-19", "summary": "x"}],
                    "operations": [{"type": "category.add", "title": "M6 denied Cat"}],
                }, updater, [updater], "E_CALLER_CHAIN"),
                ("authority_register", {
                    "contract": "update-request",
                    "draftVersion": 1,
                    "requestedContract": "A",
                    "scope": "denied",
                    "authority": {"authorityRef": "auth-denied", "exactClaim": "Denied claim."},
                }, research, [research], "E_CALLER_ROLE"),
                ("cache_lookup", {}, triage, [triage], "E_CALLER_ROLE"),
            ):
                with self.subTest(tool=tool_name, agent=agent):
                    with self.assertRaises(EngineError) as ctx:
                        tooling.call_tool(
                            tool_name,
                            arguments,
                            config=config,
                            runtime=runtime(agent, chain),
                        )
                    self.assertEqual(ctx.exception.code, code)
            self.assertEqual(cache.read_bytes(), before)

            # Structural workflow: Updater gets pending consent, human approves, exact replay applies once.
            structural = {
                "contract": "structural-request",
                "draftVersion": 1,
                "approvalRef": "placeholder",
                "editionTrail": [{"date": "2026-12-19", "summary": "M6 structural fixture."}],
                "operations": [{"type": "category.add", "title": "M6 Approved Category", "afterCategory": "Scenery Objects"}],
            }
            with self.assertRaises(EngineError) as ctx:
                tooling.call_tool(
                    "cache_apply_structural",
                    structural,
                    config=config,
                    runtime=runtime(updater, updater_chain),
                )
            self.assertEqual(ctx.exception.code, "E_APPROVAL_REQUIRED")
            pending_id = ctx.exception.details["pendingId"]
            approval.LocalApprovalStore(config).approve(pending_id, confirmed=True)
            structural["approvalRef"] = pending_id
            structural_receipt = tooling.call_tool(
                "cache_apply_structural",
                structural,
                config=config,
                runtime=runtime(updater, updater_chain),
            )
            self.assertEqual(structural_receipt["state"], "completed")
            data = load_json(cache)
            self.assertIn("M6 Approved Category", [c["title"] for c in data["categories"]])
            self.assertTrue((apply_mod.CacheApplyEngine(config).status()["legacy"]["retiredCount"] == 0))


if __name__ == "__main__":
    unittest.main()
