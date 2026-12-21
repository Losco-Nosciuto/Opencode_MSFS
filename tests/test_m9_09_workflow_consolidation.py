from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from msfs_engine import ingest, registry, schema, tooling, validation, views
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
AGENT_FILES = (
    "OpenCode MSFS.md",
    "msfs-cache-updater.md",
    "MSFS-Cache-Writer-Subagent.md",
    "MSFS-Research-SubAgent.md",
    "MSFS-Source-Scout.md",
    "plan-msfs.md",
)
UPDATER_CHAIN = ["msfs-cache-updater", "OpenCode MSFS"]
WRITER_CHAIN = ["MSFS-Cache-Writer-Subagent", "msfs-cache-updater", "OpenCode MSFS"]
RESEARCH_CHAIN = ["MSFS-Research-SubAgent"]


def _runtime(agent: str, chain: list[str] | None = None) -> dict:
    return {
        "sessionID": f"ses_m909_{agent}",
        "agent": agent,
        "messageID": "msg_m909",
        "toolID": "tool_m909",
        "chainAgents": chain or [agent],
    }


def _call(tool: str, arguments: dict, config, *, agent: str = "msfs-cache-updater", chain: list[str] | None = None) -> dict:
    return tooling.call_tool(
        tool,
        arguments,
        config=config,
        runtime=_runtime(agent, chain),
    )


def _entry(title: str, claim: str = "Synthetic M9.09 fixture claim.") -> dict:
    return {
        "title": title,
        "kind": "entry",
        "claim": claim,
        "status": "`inferred`",
        "statusValues": ["inferred"],
        "confidence": None,
        "sources": ["synthetic M9.09 source"],
        "user": None,
        "added": "2026-12-19",
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": ["m9.09"],
        "_notes": None,
    }


def _insert(category: str, title: str, claim: str = "Synthetic M9.09 fixture claim.") -> dict:
    return {
        "type": "entry.insert",
        "category": category,
        "insertAfterId": None,
        "entry": _entry(title, claim),
    }


def _change_set(
    view_ref: str,
    operations: list[dict],
    trail_rows: list[dict],
    *,
    decisions: list[dict] | None = None,
) -> dict:
    return {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": view_ref,
        "date": "2026-12-19",
        "editionTrail": trail_rows,
        "operations": operations,
        "decisions": decisions
        or [{"operation": op["type"], "reason": "Synthetic M9.09 integration."} for op in operations],
        "authorityRef": [],
        "approvalRef": [],
    }


def _research_draft(
    request_ref: str,
    *,
    claim: str = "Synthetic M9.09 research claim.",
    status_values: tuple[str, ...] = ("inferred",),
    flags: list[str] | None = None,
    limitations: tuple[str, ...] = ("Synthetic limitation.",),
) -> dict:
    finding: dict = {
        "claimDraft": claim,
        "evidence": [
            {
                "rung": "sdk-sources",
                "source": "synthetic local source:1",
                "snippet": "Synthetic M9.09 snippet.",
            }
        ],
        "status": f"`{status_values[0]}`",
        "statusValues": list(status_values),
        "confidence": None,
        "notes": "Synthetic M9.09 finding.",
    }
    if flags:
        finding["flags"] = list(flags)
    return {
        "contract": "research-result",
        "draftVersion": 1,
        "requestRef": request_ref,
        "findings": [finding],
        "contradictions": [],
        "cacheObservations": [],
        "limitations": list(limitations),
    }


def _scout_draft(
    request_ref: str,
    *,
    outcome: str,
    with_finding: bool = True,
    limitations: tuple[str, ...] = ("Synthetic scout limitation.",),
) -> dict:
    findings: list[dict] = []
    if with_finding:
        findings.append(
            {
                "claim": "Synthetic M9.09 scout claim.",
                "evidence": [
                    {
                        "rung": "sdk-sources",
                        "source": "synthetic local source:2",
                        "snippet": "Synthetic M9.09 scout snippet.",
                    }
                ],
                "status": "`inferred`",
                "statusValues": ["inferred"],
                "confidence": None,
                "notes": "Synthetic M9.09 scout finding.",
            }
        )
    return {
        "contract": "scout-result",
        "draftVersion": 1,
        "requestRef": request_ref,
        "sourceRung": "sdk-sources",
        "outcome": outcome,
        "findings": findings,
        "contradictionsWithinSource": [],
        "limitations": list(limitations),
    }


def _dump_file(root: Path, name: str = "dump.txt", extra: str = "") -> Path:
    dump = root / "project" / name
    dump.parent.mkdir(parents=True, exist_ok=True)
    dump.write_text(
        "[05/12/2026 10:00] dev_fixture\n"
        "MSFS 2024 dev note: fixture staging preprocessing " + extra + "\n\n"
        "[05/12/2026 10:02] off_topic_fixture\n"
        "I love flying at sunset.\n",
        encoding="utf-8",
    )
    return dump


def _snapshot(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class M909WorkflowConsolidationTests(unittest.TestCase):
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
        self.assertEqual(
            hashlib.sha256((REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )

    def _config(self, tmp: str):
        root = Path(tmp)
        cache = root / "MSFS2024_informations.json"
        shutil.copyfile(BASELINE_CACHE, cache)
        config, config_path = make_config(root, cache=cache)
        return root, config, config_path, cache

    # ---- R1: typed contracts and direct authoritative validation ------------

    def test_typed_contracts_remove_agent_validation_tools_and_accept_direct_calls(self) -> None:
        manifest = tooling.tool_manifest()
        names = [tool["name"] for tool in manifest["tools"]]
        self.assertEqual(len(names), 17)
        self.assertEqual(set(names), set(tooling.TOOL_BY_NAME))
        self.assertNotIn("validate_payload", names)
        self.assertNotIn("validate_preconditions", names)
        self.assertNotIn("msfs_validate_payload", manifest["policy"])
        self.assertNotIn("msfs_validate_preconditions", manifest["policy"])
        profiles = tooling.permission_profiles()["roles"]
        for role, profile in profiles.items():
            assert profile["canonicalRole"] == role
            actions = {rule["action"] for rule in profile["permissionRules"]}
            self.assertEqual(actions, set(manifest["policy"]), role)
            self.assertNotIn("msfs_validate_payload", actions)
            self.assertNotIn("msfs_validate_preconditions", actions)

        # Complete typed projections derived from schema.py/guide.
        submit = tooling.TOOL_BY_NAME["result_submit"]["inputSchema"]
        research_variant = next(
            variant
            for variant in submit["properties"]["draft"]["anyOf"]
            if variant["properties"]["contract"]["const"] == "research-result"
        )
        scout_variant = next(
            variant
            for variant in submit["properties"]["draft"]["anyOf"]
            if variant["properties"]["contract"]["const"] == "scout-result"
        )
        for field in (
            "contract",
            "draftVersion",
            "requestRef",
            "findings",
            "contradictions",
            "cacheObservations",
            "limitations",
        ):
            self.assertIn(field, research_variant["required"])
            self.assertIn(field, research_variant["properties"])
        observation = research_variant["properties"]["cacheObservations"]["items"]
        self.assertEqual(observation["required"], ["entryId"])
        self.assertFalse(observation["additionalProperties"])
        self.assertEqual(set(observation["properties"]), {"entryId", "title", "match", "relation", "notes"})
        finding = research_variant["properties"]["findings"]["items"]
        self.assertEqual(
            set(finding["properties"]["statusValues"]["items"]["enum"]),
            set(schema.guide_status_values(schema.load_guide())),
        )
        self.assertEqual(
            set(finding["properties"]["flags"]["items"]["enum"]),
            set(schema.FINDING_FLAGS),
        )
        self.assertEqual(
            set(scout_variant["properties"]["outcome"]["enum"]),
            set(schema.SCOUT_OUTCOMES),
        )
        self.assertFalse(submit["properties"]["metadata"]["additionalProperties"])
        self.assertIn("evidenceRef", submit["properties"]["metadata"]["properties"])

        ordinary = tooling.TOOL_BY_NAME["cache_apply_ordinary"]["inputSchema"]
        operation_variants = ordinary["properties"]["operations"]["items"]["anyOf"]
        self.assertEqual(
            {variant["properties"]["type"]["const"] for variant in operation_variants},
            set(schema.ORDINARY_OPERATION_TYPES),
        )
        insert_variant = next(
            variant for variant in operation_variants if variant["properties"]["type"]["const"] == "entry.insert"
        )
        self.assertEqual(set(insert_variant["required"]), {"type", "category", "entry"})
        self.assertFalse(insert_variant["properties"]["entry"]["additionalProperties"])
        structural = tooling.TOOL_BY_NAME["cache_apply_structural"]["inputSchema"]
        self.assertEqual(
            {
                variant["properties"]["type"]["const"]
                for variant in structural["properties"]["operations"]["items"]["anyOf"]
            },
            set(schema.STRUCTURAL_OPERATION_TYPES),
        )

        # Plugin/Python schema consistency on representative valid and invalid drafts.
        research = _research_draft("m909-r1")
        scout = _scout_draft("m909-r1-scout", outcome="findings")
        view_ref = views.build_cache_view(BASELINE_CACHE).view_ref
        ordinary_draft = _change_set(
            view_ref,
            [_insert("Scenery Objects", "M9.09 schema entry")],
            [{"date": "2026-12-19", "summary": "M9.09 schema trail."}],
        )
        structural_draft = {
            "contract": "structural-request",
            "draftVersion": 1,
            "approvalRef": "placeholder",
            "editionTrail": [{"date": "2026-12-19", "summary": "M9.09 structural fixture."}],
            "operations": [{"type": "category.add", "title": "M9.09 Category"}],
        }
        authority_draft = {
            "contract": "update-request",
            "draftVersion": 1,
            "requestedContract": "A",
            "scope": "M9.09 maintainer statement",
            "authority": {"authorityRef": "auth-m909", "exactClaim": "Exact M9.09 claim."},
        }
        evidence_draft = {
            "contract": "source-evidence",
            "draftVersion": 1,
            "locator": "synthetic M9.09 locator",
            "rung": "sdk-sources",
            "snippet": "Synthetic snippet.",
        }
        valid_pairs = [
            ("result_submit", {"draft": research}, research),
            ("result_submit", {"draft": scout}, scout),
            ("cache_apply_ordinary", ordinary_draft, ordinary_draft),
            ("cache_apply_structural", structural_draft, structural_draft),
            ("authority_register", authority_draft, authority_draft),
            ("evidence_register", {"proposal": evidence_draft}, evidence_draft),
        ]
        for tool_name, arguments, draft in valid_pairs:
            self.assertEqual(tooling.validate_tool_input(tool_name, arguments), [], tool_name)
            self.assertTrue(
                schema.validate_payload(draft, mode="draft")["ok"],
                (tool_name, schema.validate_payload(draft, mode="draft")),
            )
        invalid_pairs = [
            (
                "result_submit",
                {"draft": {**research, "limitations": [""]}},
                {**research, "limitations": [""]},
            ),
            (
                "result_submit",
                {
                    "draft": {
                        **research,
                        "cacheObservations": [{"entryId": "not-a-uuid", "extra": True}],
                    }
                },
                {
                    **research,
                    "cacheObservations": [{"entryId": "not-a-uuid", "extra": True}],
                },
            ),
            (
                "cache_apply_ordinary",
                {
                    **ordinary_draft,
                    "operations": [{"type": "category.add", "title": "Not ordinary"}],
                },
                {
                    **ordinary_draft,
                    "operations": [{"type": "category.add", "title": "Not ordinary"}],
                },
            ),
            (
                "cache_apply_ordinary",
                {
                    **ordinary_draft,
                    "operations": [
                        {
                            "type": "entry.update",
                            "entryId": "9580789a-649e-59d7-821c-17423d1dcfe0",
                            "changes": {"_notes": "missing updated"},
                        }
                    ],
                },
                {
                    **ordinary_draft,
                    "operations": [
                        {
                            "type": "entry.update",
                            "entryId": "9580789a-649e-59d7-821c-17423d1dcfe0",
                            "changes": {"_notes": "missing updated"},
                        }
                    ],
                },
            ),
        ]
        for tool_name, arguments, draft in invalid_pairs:
            self.assertTrue(tooling.validate_tool_input(tool_name, arguments), tool_name)
            self.assertFalse(schema.validate_payload(draft, mode="draft")["ok"], tool_name)

        # owningEntryUpdate.changes does not require updated; entry.update does.
        owning_resolve = _change_set(
            view_ref,
            [
                {
                    "type": "openQuestion.resolve",
                    "questionId": "9580789a-649e-59d7-821c-17423d1dcfe0",
                    "resolution": {
                        "status": "`fact (cited)`",
                        "statusValues": ["fact (cited)"],
                        "sources": ["synthetic source"],
                        "resolved": "2026-12-19",
                        "confidence": None,
                    },
                    "owningEntryUpdate": {
                        "entryId": "9580789a-649e-59d7-821c-17423d1dcfe0",
                        "changes": {"_notes": "owner note without updated"},
                    },
                }
            ],
            [{"date": "2026-12-19", "summary": "M9.09 resolve trail."}],
        )
        self.assertEqual(tooling.validate_tool_input("cache_apply_ordinary", owning_resolve), [])
        self.assertTrue(schema.validate_payload(owning_resolve, mode="draft")["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            _root, config, _config_path, cache = self._config(tmp)
            # Direct submit without any agent prevalidation tool: semantic mismatch
            # reaches the authoritative engine and returns fixable indexed errors.
            invalid = _research_draft("m909-direct")
            invalid["findings"][0]["status"] = "`fact (cited)`"
            invalid["findings"][0]["statusValues"] = ["inferred"]
            self.assertEqual(
                tooling.validate_tool_input("result_submit", {"draft": invalid}),
                [],
            )
            with self.assertRaises(EngineError) as submit_error:
                _call("result_submit", {"draft": invalid}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
            self.assertEqual(submit_error.exception.code, "E_CONTRACT_INVALID")
            errors = submit_error.exception.details["errors"]
            self.assertTrue(any(err.get("code") == "E_STATUS_MISMATCH" and "path" in err for err in errors))
            corrected = _research_draft("m909-direct")
            submitted = _call(
                "result_submit",
                {"draft": corrected},
                config,
                agent="MSFS-Research-SubAgent",
                chain=RESEARCH_CHAIN,
            )
            self.assertTrue(submitted["ok"])
            self.assertTrue(submitted["resultId"].startswith("res_"))

            # Direct apply without prevalidation: schema-valid but semantically
            # invalid change-set is rejected by apply and fixed directly.
            lookup = _call("cache_lookup", {}, config, agent="MSFS-Cache-Writer-Subagent", chain=WRITER_CHAIN)
            invalid_apply = _change_set(
                lookup["viewRef"],
                [_insert("Scenery Objects", "M9.09 direct apply")],
                [{"date": "2026-12-19", "summary": "M9.09 direct apply."}],
            )
            invalid_apply["operations"][0]["entry"]["status"] = "`fact (cited)`"
            invalid_apply["operations"][0]["entry"]["statusValues"] = ["inferred"]
            self.assertEqual(tooling.validate_tool_input("cache_apply_ordinary", invalid_apply), [])
            with self.assertRaises(EngineError) as apply_error:
                _call(
                    "cache_apply_ordinary",
                    invalid_apply,
                    config,
                    agent="MSFS-Cache-Writer-Subagent",
                    chain=WRITER_CHAIN,
                )
            self.assertEqual(apply_error.exception.code, "E_PAYLOAD_INVALID")
            self.assertTrue(apply_error.exception.details.get("report", {}).get("errors"))
            fixed_apply = _change_set(
                lookup["viewRef"],
                [_insert("Scenery Objects", "M9.09 direct apply")],
                [{"date": "2026-12-19", "summary": "M9.09 direct apply."}],
            )
            receipt = _call(
                "cache_apply_ordinary",
                fixed_apply,
                config,
                agent="MSFS-Cache-Writer-Subagent",
                chain=WRITER_CHAIN,
            )
            self.assertEqual(receipt["state"], "completed")
            self.assertEqual(receipt["counts"]["entriesInserted"], 1)
            self.assertTrue(validation.validate_cache_file(cache)["ok"])

    # ---- R2/R5: engine-owned preparation, atomic inventory and lifecycle ----

    def test_software_managed_dump_preparation_and_atomic_inventory_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, _cache = self._config(tmp)
            staging = Path(config.paths.staging)
            # Simulate an interrupted prior preparation: orphan extract only,
            # no inventory. The engine must recover deterministically.
            (staging / "extracts").mkdir(parents=True, exist_ok=True)
            orphan = staging / "extracts" / "dump_extract_99.md"
            orphan.write_text("orphan\n", encoding="utf-8")
            dump = _dump_file(root)
            dump_hash = sha256_file(dump)
            prepared = _call("ingest_recover", {"operation": "prepare", "dumpPath": str(dump)}, config)
            self.assertEqual(prepared["operation"], "prepare")
            self.assertFalse(prepared["reused"])
            self.assertEqual(prepared["sourceDumpSha256"], dump_hash)
            self.assertEqual(prepared["stem"], "dump")
            inventory_path = Path(prepared["inventoryPath"])
            self.assertEqual(inventory_path, staging / "inventory" / "dump_inventory.json")
            self.assertTrue(inventory_path.is_file())
            self.assertEqual(Path(prepared["digestPath"]), staging / "extracts" / "dump_declog.txt")
            self.assertTrue(Path(prepared["digestPath"]).is_file())
            self.assertTrue(prepared["extracts"])
            self.assertTrue(all(Path(p).is_file() for p in prepared["extracts"]))
            self.assertFalse(orphan.exists())
            self.assertEqual(sha256_file(dump), dump_hash)
            initial_inventory = load_json(inventory_path)
            self.assertEqual(initial_inventory["items"], [])
            self.assertIsNone(initial_inventory["activeBatch"])

            # Same dump -> reuse (no rewrite); different source same stem -> refuse safely.
            inventory_before = inventory_path.read_bytes()
            reused = _call("ingest_recover", {"operation": "prepare", "dumpPath": str(dump)}, config)
            self.assertTrue(reused["reused"])
            self.assertEqual(reused["inventoryPath"], str(inventory_path))
            self.assertEqual(reused["extracts"], prepared["extracts"])
            self.assertEqual(inventory_path.read_bytes(), inventory_before)
            other_dump = _dump_file(root, "other.txt", "changed source")
            with self.assertRaises(EngineError) as exists_error:
                ingest.prepare_dump(config, other_dump, stem="dump")
            self.assertEqual(exists_error.exception.code, "E_INGEST_INVENTORY_EXISTS")
            self.assertEqual(inventory_path.read_bytes(), inventory_before)

            items = [
                {
                    "label": "Vegetation foliage material",
                    "claimExcerpt": "vegetation foliage",
                    "categoryGuess": "Scenery Objects",
                    "priority": "high",
                    "action": "insert",
                },
                {
                    "label": "Scenery CGL tiles",
                    "claimExcerpt": "scenery",
                    "categoryGuess": "Scenery Objects",
                    "priority": "normal",
                    "action": "update",
                },
            ]
            # Engine-managed fields are refused without touching inventory.
            with self.assertRaises(EngineError) as reserved_error:
                _call(
                    "ingest_recover",
                    {
                        "operation": "consolidate",
                        "inventoryPath": str(inventory_path),
                        "items": [{**items[0], "id": "m99"}],
                    },
                    config,
                )
            self.assertEqual(reserved_error.exception.code, "E_INGEST_ITEMS_INVALID")
            self.assertEqual(inventory_path.read_bytes(), inventory_before)

            # A failed atomic write leaves the prior inventory bytes intact.
            with mock.patch.object(ingest.staging, "write_json_atomic", side_effect=OSError("disk full")):
                with self.assertRaises(EngineError) as write_error:
                    ingest.consolidate_inventory(config, inventory_path=inventory_path, items=items)
            self.assertEqual(write_error.exception.code, "E_INGEST_INVENTORY_WRITE")
            self.assertEqual(inventory_path.read_bytes(), inventory_before)
            self.assertEqual(
                [p.name for p in (staging / "inventory").iterdir()],
                ["dump_inventory.json"],
            )

            consolidated = _call(
                "ingest_recover",
                {
                    "operation": "consolidate",
                    "inventoryPath": str(inventory_path),
                    "items": items,
                },
                config,
            )
            self.assertEqual(consolidated["itemCount"], 2)
            self.assertEqual(
                consolidated["cacheViewRef"],
                views.build_cache_view(config.paths.cache, config=config).view_ref,
            )
            self.assertEqual([item["id"] for item in consolidated["items"]], ["m1", "m2"])
            self.assertEqual(
                [item["requestRef"] for item in consolidated["items"]],
                ["dump-m1", "dump-m2"],
            )
            inventory_after = load_json(inventory_path)
            by_id = {item["id"]: item for item in inventory_after["items"]}
            self.assertEqual(by_id["m1"]["status"], "pending")
            self.assertEqual(by_id["m1"]["requestRef"], "dump-m1")
            self.assertEqual(by_id["m1"]["candidateViewRef"], consolidated["cacheViewRef"])
            self.assertIsInstance(by_id["m1"]["candidates"], list)
            self.assertEqual(by_id["m2"]["label"], items[1]["label"])
            self.assertIsNone(inventory_after["activeBatch"])
            self.assertEqual(inventory_after["appliedChangeSetIds"], [])
            self.assertEqual(inventory_after["appliedReceiptIds"], [])
            # Consolidation is one-shot; existing items are never overwritten.
            consolidated_bytes = inventory_path.read_bytes()
            with self.assertRaises(EngineError) as overwrite_error:
                ingest.consolidate_inventory(config, inventory_path=inventory_path, items=items)
            self.assertEqual(overwrite_error.exception.code, "E_INGEST_INVENTORY_EXISTS")
            self.assertEqual(inventory_path.read_bytes(), consolidated_bytes)

    # ---- R3/R4: single Writer batch, candidate reuse, multi-entry trail -----

    def test_single_writer_batch_candidate_reuse_and_multi_entry_trail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache = self._config(tmp)
            dump = _dump_file(root)
            prepared = ingest.prepare_dump(config, dump)
            inventory_path = Path(prepared["inventoryPath"])
            consolidated = ingest.consolidate_inventory(
                config,
                inventory_path=inventory_path,
                items=[
                    {"label": "Vegetation foliage", "claimExcerpt": "vegetation"},
                    {"label": "Scenery tiles", "claimExcerpt": "scenery"},
                ],
            )
            self.assertTrue(all(item["candidates"] for item in consolidated["items"]))
            candidate_snapshots = {item["id"]: item["candidates"] for item in consolidated["items"]}
            request_refs = {item["id"]: item["requestRef"] for item in consolidated["items"]}
            submitted_refs: dict[str, str] = {}
            for item_id in ("m1", "m2"):
                submitted = _call(
                    "result_submit",
                    {"draft": _research_draft(request_refs[item_id], claim=f"M9.09 claim {item_id}")},
                    config,
                    agent="MSFS-Research-SubAgent",
                    chain=RESEARCH_CHAIN,
                )
                submitted_refs[item_id] = submitted["resultRef"]
            sync = _call(
                "ingest_recover",
                {"operation": "sync", "inventoryPath": str(inventory_path)},
                config,
            )
            self.assertEqual(sync["readyItemIds"], ["m1", "m2"])
            self.assertTrue(sync["flushReady"])
            self.assertEqual(sync["statuses"], {"m1": "ready", "m2": "ready"})
            batch = sync["batch"]
            self.assertTrue(batch["batchId"].startswith("batch_"))
            self.assertEqual(batch["itemIds"], ["m1", "m2"])
            self.assertEqual(batch["resultRefs"], sorted(submitted_refs.values()))
            self.assertEqual(batch["cacheViewRef"], consolidated["cacheViewRef"])
            self.assertEqual(batch["currentViewRef"], consolidated["cacheViewRef"])
            self.assertFalse(batch["viewStale"])
            self.assertFalse(sync["viewStale"])
            self.assertEqual(set(batch["candidates"]), {"m1", "m2"})
            for item_id in ("m1", "m2"):
                self.assertEqual(batch["candidates"][item_id], candidate_snapshots[item_id])
                ready_item = next(item for item in sync["readyItems"] if item["id"] == item_id)
                self.assertEqual(ready_item["resultRefs"], [submitted_refs[item_id]])
                self.assertEqual(ready_item["candidateViewRef"], consolidated["cacheViewRef"])
                self.assertFalse(ready_item["viewStale"])
            # Completed results are reused; no duplicate artifacts per requestRef.
            for item_id in ("m1", "m2"):
                found = registry.ArtifactRegistry(config).find_results_by_request_ref(request_refs[item_id])
                self.assertEqual(found["count"], 1)
            # Idempotent sync before apply yields the same deterministic batch.
            sync_again = ingest.sync_inventory(config, inventory_path=inventory_path)
            self.assertEqual(sync_again["batch"]["batchId"], batch["batchId"])
            self.assertEqual(sync_again["batch"]["resultRefs"], batch["resultRefs"])
            self.assertFalse(sync_again["batch"]["viewStale"])

            trail_rows = [
                {"date": "2026-12-19", "summary": "M9.09 batch entry one."},
                {"date": "2026-12-19", "summary": "M9.09 batch entry two."},
            ]
            payload = _change_set(
                batch["cacheViewRef"],
                [
                    _insert("Scenery Objects", "M9.09 batch entry one"),
                    _insert("Scenery Objects", "M9.09 batch entry two"),
                ],
                trail_rows,
            )
            old_trail = load_json(cache)["editionTrail"]["rows"]
            receipt = _call(
                "cache_apply_ordinary",
                payload,
                config,
                agent="MSFS-Cache-Writer-Subagent",
                chain=WRITER_CHAIN,
            )
            self.assertEqual(receipt["state"], "completed")
            self.assertEqual(receipt["counts"]["entriesInserted"], 2)
            cache_data = load_json(cache)
            titles = [entry["title"] for category in cache_data["categories"] for entry in category["entries"]]
            self.assertEqual(titles.count("M9.09 batch entry one"), 1)
            self.assertEqual(titles.count("M9.09 batch entry two"), 1)
            rows = cache_data["editionTrail"]["rows"]
            self.assertEqual(rows[:2], trail_rows)
            self.assertEqual(rows[2:], old_trail)
            self.assertEqual(len(rows), len(old_trail) + 2)

            recorded = _call(
                "ingest_recover",
                {
                    "operation": "record_receipt",
                    "inventoryPath": str(inventory_path),
                    "batchId": batch["batchId"],
                    "changeSetId": receipt["changeSetId"],
                    "receiptId": receipt["receiptId"],
                    "itemIds": ["m1", "m2"],
                },
                config,
            )
            self.assertEqual(recorded["statuses"], {"m1": "done", "m2": "done"})
            self.assertEqual(recorded["readyItemIds"], [])
            self.assertFalse(recorded["flushReady"])
            self.assertIsNone(recorded["batch"])
            self.assertEqual(recorded["recordedReceipt"]["itemIds"], ["m1", "m2"])
            self.assertEqual(recorded["recordedReceipt"]["remainingItemIds"], [])
            inventory_data = load_json(inventory_path)
            self.assertIsNone(inventory_data["activeBatch"])
            self.assertEqual(
                set(inventory_data["appliedChangeSetIds"]), {receipt["changeSetId"]}
            )
            self.assertEqual(
                set(inventory_data["appliedReceiptIds"]), {receipt["receiptId"]}
            )
            for item in inventory_data["items"]:
                self.assertEqual(item["status"], "done")
                self.assertEqual(item["changeSetId"], receipt["changeSetId"])
                self.assertEqual(item["receiptId"], receipt["receiptId"])
                self.assertEqual(item["batchId"], batch["batchId"])
            # Idempotent record_receipt after completion does not duplicate/apply.
            repeat = _call(
                "ingest_recover",
                {
                    "operation": "record_receipt",
                    "inventoryPath": str(inventory_path),
                    "batchId": batch["batchId"],
                    "changeSetId": receipt["changeSetId"],
                    "receiptId": receipt["receiptId"],
                    "itemIds": ["m1", "m2"],
                },
                config,
            )
            self.assertEqual(repeat["statuses"], {"m1": "done", "m2": "done"})
            self.assertEqual(
                len(
                    [
                        entry
                        for category in load_json(cache)["categories"]
                        for entry in category["entries"]
                        if entry["title"] in ("M9.09 batch entry one", "M9.09 batch entry two")
                    ]
                ),
                2,
            )
            self.assertTrue(validation.validate_cache_file(cache)["ok"])

    # ---- R3/R4: stale views are signaled but never auto-rebased -----------

    def test_stale_view_signal_without_automatic_semantic_rebase(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache = self._config(tmp)
            dump = _dump_file(root)
            prepared = ingest.prepare_dump(config, dump)
            inventory_path = Path(prepared["inventoryPath"])
            consolidated = ingest.consolidate_inventory(
                config,
                inventory_path=inventory_path,
                items=[
                    {"label": "Vegetation foliage", "claimExcerpt": "vegetation"},
                    {"label": "Scenery tiles", "claimExcerpt": "scenery"},
                ],
            )
            original_ref = consolidated["cacheViewRef"]
            original_candidates = {
                item["id"]: item["candidates"] for item in consolidated["items"]
            }
            request_refs = {item["id"]: item["requestRef"] for item in consolidated["items"]}
            for item_id in ("m1", "m2"):
                registry.ArtifactRegistry(config).register_result(
                    _research_draft(request_refs[item_id], claim=f"M9.09 stale claim {item_id}")
                )
            first_sync = ingest.sync_inventory(config, inventory_path=inventory_path)
            first_batch = first_sync["batch"]
            self.assertEqual(first_batch["itemIds"], ["m1", "m2"])
            self.assertFalse(first_batch["viewStale"])

            first_payload = _change_set(
                first_batch["cacheViewRef"],
                [_insert("Scenery Objects", "M9.09 stale first entry")],
                [{"date": "2026-12-19", "summary": "M9.09 stale first entry trail."}],
            )
            first_receipt = _call(
                "cache_apply_ordinary",
                first_payload,
                config,
                agent="MSFS-Cache-Writer-Subagent",
                chain=WRITER_CHAIN,
            )
            self.assertEqual(first_receipt["state"], "completed")
            after_first = _call(
                "ingest_recover",
                {
                    "operation": "record_receipt",
                    "inventoryPath": str(inventory_path),
                    "batchId": first_batch["batchId"],
                    "changeSetId": first_receipt["changeSetId"],
                    "itemIds": ["m1"],
                },
                config,
            )
            self.assertEqual(after_first["statuses"], {"m1": "done", "m2": "ready"})
            self.assertEqual(after_first["readyItemIds"], ["m2"])
            second_batch = after_first["batch"]
            self.assertIsNotNone(second_batch)
            self.assertEqual(second_batch["itemIds"], ["m2"])
            self.assertTrue(second_batch["viewStale"])
            self.assertTrue(after_first["viewStale"])
            self.assertEqual(second_batch["cacheViewRef"], original_ref)
            self.assertNotEqual(second_batch["currentViewRef"], original_ref)
            self.assertEqual(second_batch["currentViewRef"], views.build_cache_view(cache, config=config).view_ref)
            self.assertEqual(second_batch["candidates"]["m2"], original_candidates["m2"])
            inventory_data = load_json(inventory_path)
            m2 = next(item for item in inventory_data["items"] if item["id"] == "m2")
            self.assertEqual(m2["candidateViewRef"], original_ref)
            self.assertEqual(m2["candidates"], original_candidates["m2"])
            self.assertEqual(inventory_data["activeBatch"]["cacheViewRef"], original_ref)
            self.assertTrue(inventory_data["activeBatch"]["viewStale"])

            # Applying with the stale candidate viewRef fails closed; no auto-rebase.
            stale_payload = _change_set(
                original_ref,
                [_insert("Scenery Objects", "M9.09 stale second entry")],
                [{"date": "2026-12-19", "summary": "M9.09 stale second entry trail."}],
            )
            cache_before_stale = cache.read_bytes()
            with self.assertRaises(EngineError) as stale_error:
                _call(
                    "cache_apply_ordinary",
                    stale_payload,
                    config,
                    agent="MSFS-Cache-Writer-Subagent",
                    chain=WRITER_CHAIN,
                )
            self.assertEqual(stale_error.exception.code, "E_BASE_CONFLICT")
            self.assertEqual(cache.read_bytes(), cache_before_stale)

            # Explicit semantic re-verification uses the fresh current viewRef.
            fresh = _call(
                "cache_lookup",
                {"query": "M9.09 stale first entry"},
                config,
                agent="MSFS-Cache-Writer-Subagent",
                chain=WRITER_CHAIN,
            )
            self.assertEqual(fresh["viewRef"], second_batch["currentViewRef"])
            reintegrated = _change_set(
                fresh["viewRef"],
                [_insert("Scenery Objects", "M9.09 stale second entry")],
                [{"date": "2026-12-19", "summary": "M9.09 stale second entry trail."}],
            )
            second_receipt = _call(
                "cache_apply_ordinary",
                reintegrated,
                config,
                agent="MSFS-Cache-Writer-Subagent",
                chain=WRITER_CHAIN,
            )
            self.assertEqual(second_receipt["state"], "completed")
            final = _call(
                "ingest_recover",
                {
                    "operation": "record_receipt",
                    "inventoryPath": str(inventory_path),
                    "batchId": second_batch["batchId"],
                    "changeSetId": second_receipt["changeSetId"],
                    "itemIds": ["m2"],
                },
                config,
            )
            self.assertEqual(final["statuses"], {"m1": "done", "m2": "done"})
            self.assertEqual(final["readyItemIds"], [])
            self.assertIsNone(final["batch"])
            titles = [entry["title"] for category in load_json(cache)["categories"] for entry in category["entries"]]
            self.assertEqual(titles.count("M9.09 stale first entry"), 1)
            self.assertEqual(titles.count("M9.09 stale second entry"), 1)

    # ---- R3/R4: engine never infers DROP; explicit traceable disposition ---

    def test_engine_never_infers_drop_and_records_explicit_traceable_disposition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, _cache = self._config(tmp)
            dump = _dump_file(root)
            prepared = ingest.prepare_dump(config, dump)
            inventory_path = Path(prepared["inventoryPath"])
            consolidated = ingest.consolidate_inventory(
                config,
                inventory_path=inventory_path,
                items=[
                    {"label": "Experimental hypothesis"},
                    {"label": "Silent scout check"},
                    {"label": "Incomplete scout check"},
                ],
            )
            request_refs = {item["id"]: item["requestRef"] for item in consolidated["items"]}
            research_ref = registry.ArtifactRegistry(config).register_result(
                _research_draft(
                    request_refs["m1"],
                    claim="Experimental hypothesis not yet cache-ready.",
                    status_values=("unknown",),
                    flags=["hypothesis"],
                )
            )["resultRef"]
            silent_ref = registry.ArtifactRegistry(config).register_result(
                _scout_draft(request_refs["m2"], outcome="silent", with_finding=False)
            )["resultRef"]
            incomplete_ref = registry.ArtifactRegistry(config).register_result(
                _scout_draft(request_refs["m3"], outcome="incomplete", with_finding=True)
            )["resultRef"]

            sync = ingest.sync_inventory(config, inventory_path=inventory_path)
            self.assertEqual(sync["statuses"]["m1"], "ready")
            self.assertEqual(sync["statuses"]["m2"], "ready")
            self.assertEqual(sync["statuses"]["m3"], "partial")
            self.assertEqual(sync["readyItemIds"], ["m1", "m2"])
            self.assertEqual(sync["batch"]["itemIds"], ["m1", "m2"])
            state = ingest.recover_state(config, inventory_path=inventory_path)
            by_id = {item["id"]: item for item in state["items"]}
            self.assertEqual(state["terminalNoMutation"], [])
            self.assertFalse(by_id["m1"]["noMutationProof"])
            self.assertFalse(by_id["m2"]["noMutationProof"])
            self.assertEqual(by_id["m2"]["category"], "completed")
            self.assertEqual(by_id["m3"]["category"], "partial")
            self.assertFalse(state["cleanup"]["safe"])
            self.assertIn("work-items-partial:m3", state["cleanup"]["reasons"])
            # Invalid dispositions/reasons fail without editing inventory.
            inventory_before = inventory_path.read_bytes()
            with self.assertRaises(EngineError) as bad_disposition:
                ingest.record_disposition(
                    config,
                    inventory_path=inventory_path,
                    item_id="m1",
                    disposition="DROP",
                    reason="invalid disposition",
                )
            self.assertEqual(bad_disposition.exception.code, "E_INGEST_DISPOSITION")
            with self.assertRaises(EngineError) as bad_reason:
                ingest.record_disposition(
                    config,
                    inventory_path=inventory_path,
                    item_id="m1",
                    disposition="dropped",
                    reason="   ",
                )
            self.assertEqual(bad_reason.exception.code, "E_INGEST_DISPOSITION_REASON")
            self.assertEqual(inventory_path.read_bytes(), inventory_before)

            # Explicit drop for experimental/unknown hypothesis item.
            drop_reason = "Explicit semantic DROP: hypothesis/unknown finding is not cache-ready."
            dropped = _call(
                "ingest_recover",
                {
                    "operation": "resolve",
                    "inventoryPath": str(inventory_path),
                    "itemId": "m1",
                    "disposition": "dropped",
                    "reason": drop_reason,
                },
                config,
            )
            self.assertEqual(dropped["statuses"]["m1"], "dropped")
            self.assertEqual(dropped["readyItemIds"], ["m2"])
            self.assertEqual(dropped["batch"]["itemIds"], ["m2"])
            self.assertEqual(dropped["recordedDisposition"]["itemId"], "m1")
            self.assertEqual(dropped["recordedDisposition"]["reason"], drop_reason)
            self.assertEqual(dropped["recordedDisposition"]["resultRefs"], [research_ref])
            inventory_data = load_json(inventory_path)
            m1 = next(item for item in inventory_data["items"] if item["id"] == "m1")
            self.assertEqual(m1["disposition"], "dropped")
            self.assertEqual(m1["dispositionReason"], drop_reason)
            self.assertEqual(m1["dispositionResultRefs"], [research_ref])
            self.assertEqual(m1["status"], "dropped")

            # Explicit no-mutation for silent scout result; no Writer batch remains.
            silent_reason = "Explicit no-mutation: Scout source silent, no cache fact supported."
            resolved = _call(
                "ingest_recover",
                {
                    "operation": "resolve",
                    "inventoryPath": str(inventory_path),
                    "itemId": "m2",
                    "disposition": "no-mutation",
                    "reason": silent_reason,
                },
                config,
            )
            self.assertEqual(resolved["statuses"], {"m1": "dropped", "m2": "done", "m3": "partial"})
            self.assertEqual(resolved["readyItemIds"], [])
            self.assertFalse(resolved["flushReady"])
            self.assertIsNone(resolved["batch"])
            self.assertEqual(
                resolved["recordedDisposition"]["resultRefs"], [silent_ref]
            )
            self.assertEqual(
                resolved["recordedDisposition"]["reason"], silent_reason
            )
            # Partial/incomplete work still blocks cleanup; nothing was inferred as DROP.
            still_partial = ingest.recover_state(config, inventory_path=inventory_path)
            self.assertEqual(still_partial["partial"], ["m3"])
            self.assertFalse(still_partial["cleanup"]["safe"])
            self.assertIn("work-items-partial:m3", still_partial["cleanup"]["reasons"])
            m3 = next(item for item in still_partial["items"] if item["id"] == "m3")
            self.assertEqual(m3["partialResultRefs"], [incomplete_ref])

    # ---- R5/R2: interrupted apply recovery, no double apply, safe cleanup ---

    def test_interrupted_apply_recovery_no_double_apply_and_cleanup_preserves_other_ingestions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache = self._config(tmp)
            staging = Path(config.paths.staging)
            dump_a = _dump_file(root, "dump_a.txt")
            prepared = ingest.prepare_dump(config, dump_a, stem="dump_a")
            inventory_a = Path(prepared["inventoryPath"])
            consolidated = ingest.consolidate_inventory(
                config,
                inventory_path=inventory_a,
                items=[
                    {"label": "Vegetation foliage", "claimExcerpt": "vegetation"},
                    {"label": "Scenery tiles", "claimExcerpt": "scenery"},
                ],
            )
            request_refs = {item["id"]: item["requestRef"] for item in consolidated["items"]}
            for item_id in ("m1", "m2"):
                registry.ArtifactRegistry(config).register_result(
                    _research_draft(request_refs[item_id], claim=f"M9.09 recover claim {item_id}")
                )
            # Decoy ingestion B under the same staging root must survive cleanup.
            staging_other_inventory = staging / "inventory" / "other_active_inventory.json"
            write_json(
                staging_other_inventory,
                {
                    "stem": "other_active",
                    "sourceDump": str(_dump_file(root, "other_dump.txt")),
                    "items": [{"id": "x1", "requestRef": "other-x1", "status": "researching"}],
                },
            )
            other_extract = staging / "extracts" / "other_active_extract_01.md"
            other_extract.write_text("other ingestion extract\n", encoding="utf-8")
            other_declog = staging / "extracts" / "other_active_declog.txt"
            other_declog.write_text("other ingestion digest\n", encoding="utf-8")
            dump_b = Path(load_json(staging_other_inventory)["sourceDump"])
            decoys_before = {
                path: path.read_bytes()
                for path in (staging_other_inventory, other_extract, other_declog, dump_a, dump_b)
            }
            artifact_dir = Path(config.paths.artifact)
            artifacts_before = _snapshot(artifact_dir)

            sync = ingest.sync_inventory(config, inventory_path=inventory_a)
            batch = sync["batch"]
            self.assertEqual(batch["itemIds"], ["m1", "m2"])
            # Writer applies one item and returns a completed receipt, but the
            # process is interrupted before record_receipt links it in inventory.
            receipt = _call(
                "cache_apply_ordinary",
                _change_set(
                    batch["cacheViewRef"],
                    [_insert("Scenery Objects", "M9.09 interrupted applied entry")],
                    [{"date": "2026-12-19", "summary": "M9.09 interrupted apply."}],
                ),
                config,
                agent="MSFS-Cache-Writer-Subagent",
                chain=WRITER_CHAIN,
            )
            self.assertEqual(receipt["state"], "completed")

            recovery = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_a), "cleanup": True},
                config,
            )
            self.assertFalse(recovery["cleanup"]["safe"])
            self.assertFalse(recovery["cleanup"]["cleaned"])
            self.assertIn(
                receipt["changeSetId"],
                {entry["changeSetId"] for entry in recovery["appliedChanges"]},
            )
            self.assertEqual(
                {
                    entry["receiptId"]
                    for entry in recovery["appliedChanges"]
                    if entry["changeSetId"] == receipt["changeSetId"]
                },
                {receipt["receiptId"]},
            )
            kinds = {entry["kind"] for entry in recovery["pendingReconciliation"]}
            self.assertIn("item-not-applied", kinds)
            self.assertIn("work-items-not-applied:m1,m2", recovery["cleanup"]["reasons"])

            # After resume sync, link the already-committed receipt instead of
            # spawning/redoing Writer apply: no double mutation.
            resumed = _call(
                "ingest_recover",
                {"operation": "sync", "inventoryPath": str(inventory_a)},
                config,
            )
            resumed_batch = resumed["batch"]
            self.assertEqual(resumed_batch["itemIds"], ["m1", "m2"])
            linked = _call(
                "ingest_recover",
                {
                    "operation": "record_receipt",
                    "inventoryPath": str(inventory_a),
                    "batchId": resumed_batch["batchId"],
                    "changeSetId": receipt["changeSetId"],
                    "receiptId": receipt["receiptId"],
                    "itemIds": ["m1"],
                },
                config,
            )
            self.assertEqual(linked["statuses"], {"m1": "done", "m2": "ready"})
            self.assertEqual(linked["recordedReceipt"]["itemIds"], ["m1"])
            self.assertEqual(linked["recordedReceipt"]["remainingItemIds"], ["m2"])
            self.assertEqual(linked["readyItemIds"], ["m2"])
            self.assertTrue(linked["batch"]["viewStale"])
            cache_data = load_json(cache)
            titles = [entry["title"] for category in cache_data["categories"] for entry in category["entries"]]
            self.assertEqual(titles.count("M9.09 interrupted applied entry"), 1)

            # Remaining ready item keeps cleanup blocked and staging untouched.
            staging_before_block = _snapshot(staging)
            blocked = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_a), "cleanup": True},
                config,
            )
            self.assertFalse(blocked["cleanup"]["cleaned"])
            self.assertFalse(blocked["cleanup"]["safe"])
            self.assertEqual(_snapshot(staging), staging_before_block)

            # Explicit semantic resolution finishes the workflow; cleanup then
            # removes only this ingestion's transient files.
            resolved = _call(
                "ingest_recover",
                {
                    "operation": "resolve",
                    "inventoryPath": str(inventory_a),
                    "itemId": "m2",
                    "disposition": "dropped",
                    "reason": "Explicit DROP: duplicate scenery candidate already represented in cache.",
                },
                config,
            )
            self.assertEqual(resolved["statuses"], {"m1": "done", "m2": "dropped"})
            self.assertEqual(resolved["readyItemIds"], [])
            cleaned = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_a), "cleanup": True},
                config,
            )
            self.assertTrue(cleaned["cleanup"]["safe"], cleaned["cleanup"]["reasons"])
            self.assertTrue(cleaned["cleanup"]["cleaned"])
            self.assertEqual(
                set(cleaned["cleanup"]["removedFiles"]),
                {
                    "inventory/dump_a_inventory.json",
                    "extracts/dump_a_declog.txt",
                    "extracts/dump_a_extract_01.md",
                },
            )
            self.assertFalse(inventory_a.exists())
            for path, content in decoys_before.items():
                self.assertTrue(path.is_file(), str(path))
                self.assertEqual(path.read_bytes(), content, str(path))
            self.assertEqual(_snapshot(artifact_dir), artifacts_before)
            self.assertTrue(validation.validate_cache_file(cache)["ok"])
            titles = [entry["title"] for category in load_json(cache)["categories"] for entry in category["entries"]]
            self.assertEqual(titles.count("M9.09 interrupted applied entry"), 1)

    # ---- prompts/permissions align with consolidated deterministic services --

    def test_agent_prompts_reflect_engine_workflow_without_validation_tools(self) -> None:
        agent_dir = REPO_ROOT / "custom agent"
        texts = {name: (agent_dir / name).read_text(encoding="utf-8") for name in AGENT_FILES}
        for name, text in texts.items():
            lowered = text.lower()
            for removed in ("validate_payload", "validate_preconditions", "msfs_validate"):
                self.assertNotIn(removed, lowered, f"{name}: {removed}")
        updater = texts["msfs-cache-updater.md"].lower()
        for phrase in (
            "ingest_recover",
            "operation=\"prepare\"",
            "operation=\"consolidate\"",
            "operation=\"sync\"",
            "operation=\"resolve\"",
            "operation=\"record_receipt\"",
            "for the whole compatible batch",
            "never one writer per entry",
            "viewstale",
            "explicit semantically motivated",
            "engine ingestion service",
            "never edit the inventory json manually",
            "never read opencode/plugin config or permission profiles",
            "link it with `record_receipt` before dispatching anything and never re-apply it",
        ):
            self.assertIn(phrase, updater, phrase)
        # Updater no longer receives shell utility or inventory edit capabilities.
        self.assertNotIn("declog_chat.py", updater)
        self.assertNotIn("split_extracts.py", updater)
        self.assertNotIn("inventory/*", updater)
        writer = texts["MSFS-Cache-Writer-Subagent.md"].lower()
        for phrase in (
            "batchid",
            "resultrefs",
            "cacheviewref",
            "currentviewref",
            "viewstale",
            "one semantic integration/batch and one `change-set`",
            "do not trust stale candidates or silently rebase",
            "only the updater records an explicit traceable disposition",
        ):
            self.assertIn(phrase, writer, phrase)
        research = texts["MSFS-Research-SubAgent.md"].lower()
        for phrase in (
            "cacheviewref",
            "reuse them with that viewref",
            "complete typed draft contract",
            "without pre-validation loops",
        ):
            self.assertIn(phrase, research, phrase)
        scout = texts["MSFS-Source-Scout.md"].lower()
        for phrase in ("typed `scout-result` schema", "directly", "outcome"):
            self.assertIn(phrase, scout, phrase)
        # CLI admin validation commands still exist even though tools are gone.
        cli = (REPO_ROOT / "msfs_engine" / "cli.py").read_text(encoding="utf-8")
        self.assertIn("_cmd_validate_payload", cli)
        self.assertIn("_cmd_validate_preconditions", cli)
        self.assertEqual(
            hashlib.sha256((agent_dir / "triage-dump.md").read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )
        # The private admin validation path remains reachable from CLI.
        result = run_cli("validate", "payload", "--file", "-", input_text=json.dumps(_research_draft("cli-m909")))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(json.loads(result.stdout)["report"]["ok"])


if __name__ == "__main__":
    unittest.main()
